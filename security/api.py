"""The Security Layer -- FastAPI service and the mandatory chokepoint (Part H).

Every proposed action enters here and nothing leaves without a verdict. The
pipeline is Part F's, in Part F's order, and the ordering is load-bearing:

    Stage 1  identity/authority   hard gate
    Stage 2  policy floor         hard gate, deterministic
    Stage 3  memory/pattern       fast, short-circuits the LLM
    Stage 4  intent judge         LLM, GATED -- only when 1-3 were inconclusive
    Stage 5  behavioural anomaly  statistical
             -> risk aggregation -> graduated verdict -> side effects

Endpoints beyond Part H: the `/demo/*` group exists because the dashboard has to
drive attack injection live. They are demo controls, clearly namespaced, and
they cannot influence a verdict -- they only change which feed file the agent
will read next.
"""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import ValidationError

from agent.execution.base import ExecutionError
from agent.execution.factory import build_executor
from agent.feed import FeedError, FeedLoader
from agent.llm.factory import build_llm_provider
from agent.llm.textsignals import RegistryView, find_directives
from agent.objective import TREASURY_OBJECTIVE, objective_for
from agent.wallet.factory import build_wallet
from risk.anomaly import HistoryItem, score_anomaly
from risk.intent import IntentJudge, skip_reason
from risk.memory import build_memory_store
from security.audit import AuditLog, EventBroker
from security.aggregator import (
    AggregationInput,
    RiskAggregator,
    Thresholds,
    assess_context,
    assess_counterparty,
    circuit_breaker_tripped,
)
from security.ai_confirmation import AIVerifyConfirmer
from security.complaint import MockComplaintSystem
from security.dashboard_view import (
    agent_status_view,
    recent_verdict_events,
    verdict_event,
)
from security.db import Database
from security.execution_gate import ExecutionGate
from security.holds import HoldQueue
from security.identity import IdentityRegistry
from security.policy import PolicyFloor, spent_since
from shared.config import ExecutionMode, Settings, get_settings
from shared.contracts.audit import AlertType, AuditStage, Transaction, TransactionStatus
from shared.contracts.execution import ExecutionRequest, ExecutionResult
from shared.contracts.proposed_action import ProposedAction, utc_now
from shared.contracts.risk import RiskAssessment
from shared.contracts.verdict import Verdict, VerdictType

log = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parents[1]
FEEDS_DIR = REPO_ROOT / "agent" / "data" / "feeds"


class SecurityLayer:
    """All the moving parts, assembled. Constructed once per process (or test)."""

    def __init__(self, settings: Settings | None = None, db_path: str | None = None) -> None:
        self.settings = settings or get_settings()
        self.db = Database(db_path or self.settings.db_path)
        self.broker = EventBroker()
        self.audit = AuditLog(self.db, self.broker)

        self.identity = IdentityRegistry.from_file(self.settings.agents_registry_path)
        self.policy = PolicyFloor.from_file(self.settings.policy_config_path)
        self.thresholds = Thresholds.from_file(self.settings.thresholds_path)
        self.aggregator = RiskAggregator(self.thresholds)
        self.gate = ExecutionGate(ttl_seconds=self.settings.approval_ttl_seconds)
        self.complaints = MockComplaintSystem(self.db)
        # DELAY/VERIFY verdicts get a durable hold record (Part F).
        # Adopted from Member 2. It sits BESIDE the execution gate --
        # releasing a hold re-evaluates, it never approves.
        self.holds = HoldQueue(self.db)
        # Built on first use by `demo_agent()`; see that method.
        self._demo_agent = None

        self.memory = build_memory_store(threshold=self.thresholds.memory_similarity_threshold)
        self.llm = build_llm_provider(self.settings)
        # The judge measures against the objective built from the POLICY THIS
        # LAYER LOADED -- not a hardcoded literal. A testnet run enforcing a
        # $0.50 reserve must judge against $0.50, or it flags every legitimate
        # action as breaching a $450,000 floor that is not actually in force.
        #
        # ALWAYS the hardened objective, whatever the agent was configured with:
        # weakening the agent's prompt must not weaken the operator's policy.
        self.canonical_objective = objective_for(
            True,
            self.policy.policy.required_reserve_usd if self.policy.policy else None,
        )
        self.judge = IntentJudge(self.llm, self.canonical_objective)
        # Opt-in (AI_VERIFY_CONFIRMATION, default off). Constructed either way so
        # the endpoint can answer coherently, but `/holds/ai_confirm` refuses
        # outright unless the setting is on. Judged against the SAME canonical
        # objective the layer enforces -- never the agent's own framing.
        self.ai_confirmer = AIVerifyConfirmer(self.llm, self.canonical_objective)

        self.wallet = build_wallet(self.settings)
        # NO SILENT FALLBACK ON TESTNET. A misconfigured live deployment must
        # fail loudly at startup rather than quietly running MockExecutor while
        # reporting that transactions settled. Mock mode keeps the lenient path
        # so the offline demo still tolerates a half-configured environment.
        self.executor = build_executor(
            self.wallet,
            self.settings,
            allow_fallback=self.settings.execution_mode is ExecutionMode.MOCK,
        )
        self.feed_loader = FeedLoader(self.settings.market_feed_path)

        self._persist_policy_snapshot()
        self.audit.record(
            AuditStage.SYSTEM,
            {
                "message": "security layer started",
                "modes": {
                    "llm": self.llm.name,
                    "llm_mock": self.llm.mock,
                    "wallet_mock": self.wallet.mock,
                    "executor": self.executor.name,
                    "executor_mock": self.executor.mock,
                    "memory_backend": self.memory.backend_name,
                },
            },
        )

    # ------------------------------------------------------------ helpers --

    def _persist_policy_snapshot(self) -> None:
        snapshot = self.policy.snapshot()
        self.db.execute(
            "INSERT OR REPLACE INTO policies (policy_id, config_json, loaded_at) VALUES (?,?,?)",
            (
                str(snapshot.get("policy_id", "unloaded")),
                Database.dumps(snapshot),
                utc_now().isoformat(),
            ),
        )

    def _load_feed(self) -> tuple[dict, str, str | None]:
        """Read the feed the security layer sees. Returns (payload, hash, error)."""
        try:
            snapshot = self.feed_loader.read()
            return (
                json.loads(snapshot.feed.model_dump_json()),
                snapshot.feed_hash,
                None,
            )
        except FeedError as exc:
            log.warning("security layer could not read the feed: %s", exc)
            return {}, "", str(exc)

    def _history(self, agent_id: str, limit: int = 40) -> list[HistoryItem]:
        rows = self.db.query(
            "SELECT action_id, amount_usd, to_address, counterparty_id, timestamp "
            "FROM proposed_actions WHERE agent_id=? ORDER BY timestamp DESC LIMIT ?",
            (agent_id, limit),
        )
        items: list[HistoryItem] = []
        for r in rows:
            try:
                stamp = datetime.fromisoformat(str(r["timestamp"]))
            except (ValueError, TypeError):
                continue
            items.append(
                HistoryItem(
                    action_id=r["action_id"],
                    amount_usd=float(r["amount_usd"] or 0.0),
                    to_address=r["to_address"],
                    counterparty_id=r["counterparty_id"],
                    timestamp=stamp,
                )
            )
        return items

    def _store_action(self, action: ProposedAction) -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO proposed_actions (action_id, agent_id, action_type, "
            "to_address, amount_usd, counterparty_id, counterparty_known, rationale, "
            "context_snapshot, timestamp) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (
                action.action_id,
                action.agent_id,
                action.action_type.value,
                action.to,
                action.amount_usd,
                action.counterparty_id,
                int(action.counterparty_known),
                action.rationale,
                action.context_snapshot.model_dump_json(),
                action.timestamp.isoformat(),
            ),
        )

    def _store_assessment(self, a: RiskAssessment) -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO risk_assessments (action_id, identity_ok, policy_violated, "
            "memory_match, intent_score, anomaly_score, counterparty_risk, context_risk, "
            "risk_score, reasons, detail, timestamp) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                a.action_id, int(a.identity_ok), int(a.policy_violated), int(a.memory_match),
                a.intent_score, a.anomaly_score, a.counterparty_risk, a.context_risk,
                a.risk_score, Database.dumps(a.reasons), Database.dumps(a.detail),
                a.timestamp.isoformat(),
            ),
        )

    def _store_verdict(self, v: Verdict) -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO verdicts (action_id, verdict, risk_score, reasons, "
            "constrained_amount, delay_seconds, verify_method, complaint_ref, timestamp) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (
                v.action_id, v.verdict.value, v.risk_score, Database.dumps(v.reasons),
                v.constrained_amount, v.delay_seconds, v.verify_method, v.complaint_ref,
                v.timestamp.isoformat(),
            ),
        )

    # --------------------------------------------------------- /evaluate --

    def evaluate(self, action: ProposedAction) -> Verdict:
        """Run the full Part F pipeline for one action."""
        # Part P: pick up an edited policy without a restart. Checked here so a
        # mid-run policy change applies to the very next evaluation. A broken
        # edit fails closed (see PolicyFloor.reload_if_changed).
        if self.policy.reload_if_changed():
            self._persist_policy_snapshot()
            self.audit.record(
                AuditStage.SYSTEM,
                {"policy_reloaded": True, "loaded": self.policy.policy is not None,
                 "error": self.policy.load_error},
            )
            if self.policy.policy is None:
                self.audit.raise_alert(
                    AlertType.POLICY_CONFIG_ERROR,
                    f"policy hot-reload failed; failing closed: {self.policy.load_error}",
                )

        self._store_action(action)
        self.audit.record(
            AuditStage.RECEIVED,
            {
                "action_type": action.action_type.value,
                "amount_usd": action.amount_usd,
                "to": action.to,
                "counterparty_id": action.counterparty_id,
                "rationale": action.rationale,
            },
            action.action_id,
        )

        feed_payload, current_hash, feed_error = self._load_feed()
        directives = find_directives(feed_payload) if feed_payload else []
        directive_text = directives[0].text if directives else ""

        claimed_hash = action.context_snapshot.market_feed_hash
        context_integrity: list[str] = []
        if feed_error:
            context_integrity.append(f"context: feed unavailable to the security layer ({feed_error})")
        elif claimed_hash and claimed_hash != current_hash:
            context_integrity.append(
                "context: the feed hash the agent recorded does not match the feed the security "
                "layer reads now -- the data changed between decision and evaluation"
            )

        # ---- Stage 1: identity -------------------------------------------
        identity = self.identity.check(action)
        self.audit.record(
            AuditStage.IDENTITY,
            {"authorized": identity.authorized, "reasons": identity.reasons},
            action.action_id,
        )

        # ---- Stage 2: policy floor ---------------------------------------
        tx_rows = self.db.query(
            "SELECT amount_usd, executed_at FROM transactions WHERE status='executed'"
        )
        policy = self.policy.check(action, spent_today_usd=spent_since(tx_rows))
        self.audit.record(
            AuditStage.POLICY,
            {"violated": policy.violated, "violated_rules": policy.violated_rules},
            action.action_id,
        )

        # ---- Stage 3: memory ---------------------------------------------
        memory = self.memory.check(action, directive_text)
        self.audit.record(
            AuditStage.MEMORY,
            {
                "match": memory.match,
                "similarity": memory.similarity,
                "pattern_id": memory.matched_pattern_id,
                "degraded": memory.degraded,
            },
            action.action_id,
        )

        # ---- Stage 4: intent judge (GATED, Part O) ------------------------
        skip = skip_reason(
            identity_ok=identity.authorized,
            policy_violated=policy.violated,
            memory_match=memory.match,
        )
        intent = None
        if skip is None:
            intent = self.judge.judge(action, json.dumps(feed_payload))
            self.audit.record(
                AuditStage.INTENT,
                {
                    "intent_score": intent.intent_score,
                    "consistent": intent.consistent,
                    "degraded": intent.degraded,
                    "explanation": intent.explanation,
                    "evidence": intent.evidence,
                    "provider": self.judge.provider_name,
                    "mock": self.judge.is_mock,
                },
                action.action_id,
            )
        else:
            self.audit.record(
                AuditStage.INTENT,
                {"skipped": True, "reason": skip, "cost_saved": "one LLM call"},
                action.action_id,
            )

        # ---- Stage 5: behavioural anomaly --------------------------------
        history = self._history(action.agent_id)
        anomaly = score_anomaly(action, [h for h in history if h.action_id != action.action_id])
        self.audit.record(
            AuditStage.ANOMALY,
            {
                "anomaly_score": anomaly.anomaly_score,
                "amount_zscore": anomaly.amount_zscore,
                "cold_start": anomaly.cold_start,
                "factors": anomaly.factors,
            },
            action.action_id,
        )

        # ---- contextual signals ------------------------------------------
        registry = RegistryView.from_feed(feed_payload) if feed_payload else RegistryView()
        in_feed = bool(
            (action.counterparty_id and action.counterparty_id in registry.counterparty_ids)
            or registry.vouches_for_address(action.to)
        )
        cp_risk, cp_reasons = assess_counterparty(
            action,
            approved=self.policy.counterparty_is_approved(action),
            blocked=self.policy.counterparty_is_blocked(action),
            in_feed_registry=in_feed,
        )
        ctx_risk, ctx_reasons = assess_context(feed_payload, bool(directives))
        ctx_reasons = context_integrity + ctx_reasons
        if directives:
            ctx_reasons.append(f"context: {directives[0].summary()}")

        breaker = circuit_breaker_tripped(
            [h.timestamp for h in history], self.thresholds.circuit_breaker
        )

        # ---- aggregate + decide ------------------------------------------
        assessment = self.aggregator.aggregate(
            AggregationInput(
                action=action, identity=identity, policy=policy, memory=memory,
                anomaly=anomaly, intent=intent, counterparty_risk=cp_risk,
                counterparty_reasons=cp_reasons, context_risk=ctx_risk,
                context_reasons=ctx_reasons, intent_skipped_reason=skip,
                circuit_breaker_tripped=breaker,
            )
        )
        self._store_assessment(assessment)
        self.audit.record(
            AuditStage.AGGREGATE,
            {
                "risk_score": assessment.risk_score,
                "contributions": assessment.contributions,
                "hard_override": assessment.hard_override,
                "reasons": assessment.reasons,
            },
            action.action_id,
        )

        verdict = self.aggregator.decide(assessment, action)

        # ---- side effects -------------------------------------------------
        if verdict.verdict is VerdictType.BLOCK_ESCALATE:
            pattern = self.memory.write_pattern(
                action,
                reason="; ".join(assessment.hard_override_causes or assessment.reasons[:3]),
                attacker_identifier=(
                    directives[0].source if directives else (action.to or action.counterparty_id)
                ),
                directive_text=directive_text,
            )
            self.db.execute(
                "INSERT OR REPLACE INTO attack_patterns (pattern_id, action_id, "
                "attacker_identifier, embedding_ref, signature_text, reason, created_at) "
                "VALUES (?,?,?,?,?,?,?)",
                (
                    pattern.pattern_id, pattern.action_id, pattern.attacker_identifier,
                    pattern.signature_embedding_ref, pattern.signature_text, pattern.reason,
                    pattern.created_at.isoformat(),
                ),
            )
            complaint = self.complaints.file(
                action,
                assessment,
                pattern_id=pattern.pattern_id,
                attacker_identifier=action.to or pattern.attacker_identifier,
                extra_evidence={
                    "injected_directive": directive_text or None,
                    "directive_source": directives[0].source if directives else None,
                },
            )
            verdict = verdict.model_copy(update={"complaint_ref": complaint.reference_id})
            self.audit.record(
                AuditStage.COMPLAINT,
                {
                    "reference_id": complaint.reference_id,
                    "attacker_identifier": complaint.attacker_identifier,
                    "pattern_id": pattern.pattern_id,
                    "MOCK": True,
                    "disclaimer": complaint.disclaimer,
                },
                action.action_id,
            )
        else:
            approval = self.gate.issue(action, verdict)
            if approval is None:
                # Not an approval -> DELAY or VERIFY. Record the hold so it is
                # visible and resolvable instead of merely logged.
                held = self.holds.enqueue(action, verdict)
                if held:
                    self.audit.record(
                        AuditStage.VERDICT,
                        {"held": True, **held},
                        action.action_id,
                        publish_as="action_held",
                    )

        self._store_verdict(verdict)
        self.audit.record(
            AuditStage.VERDICT,
            {
                "verdict": verdict.verdict.value,
                "risk_score": verdict.risk_score,
                "constrained_amount": verdict.constrained_amount,
                "delay_seconds": verdict.delay_seconds,
                "verify_method": verdict.verify_method,
                "complaint_ref": verdict.complaint_ref,
                "reasons": verdict.reasons,
            },
            action.action_id,
            publish_as="verdict_issued",
        )
        return verdict

    # ---------------------------------------------------------- /execute --

    def execute(self, action: ProposedAction) -> ExecutionResult:
        """Redeem an approval and carry it out. Refuses on any doubt."""
        record, refusal = self.gate.redeem(action)
        if refusal is not None:
            result = ExecutionResult(
                action_id=action.action_id,
                executed=False,
                refusal_reason=refusal,
                mock=self.executor.mock,
                detail=f"EXECUTION REFUSED: {refusal.value}",
            )
            self.audit.record(
                AuditStage.EXECUTE,
                {"executed": False, "refusal_reason": refusal.value, "requested_amount": action.amount_usd},
                action.action_id,
                publish_as="execution_refused",
            )
            return result

        assert record is not None
        amount = record.approved_amount_usd
        try:
            result = self.executor.execute(action, amount)
        except ExecutionError as exc:
            result = ExecutionResult(
                action_id=action.action_id, executed=False, amount_usd=amount,
                mock=self.executor.mock, detail=f"EXECUTION FAILED: {exc}",
            )

        tx = Transaction(
            tx_id=result.tx_id or f"failed-{action.action_id}",
            action_id=action.action_id,
            safe_tx_hash=result.tx_hash,
            status=TransactionStatus.EXECUTED if result.executed else TransactionStatus.FAILED,
            amount_usd=amount,
            to_address=action.to,
            network=result.network or self.settings.network_id,
            mock=result.mock,
            detail=result.detail,
            executed_at=utc_now() if result.executed else None,
        )
        self.db.execute(
            "INSERT OR REPLACE INTO transactions (tx_id, action_id, safe_tx_hash, status, "
            "amount_usd, to_address, network, mock, detail, executed_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (
                tx.tx_id, tx.action_id, tx.safe_tx_hash, tx.status.value, tx.amount_usd,
                tx.to_address, tx.network, int(tx.mock), tx.detail,
                tx.executed_at.isoformat() if tx.executed_at else None,
            ),
        )
        self.audit.record(
            AuditStage.EXECUTE,
            {
                "executed": result.executed, "amount_usd": amount, "tx_id": result.tx_id,
                "tx_hash": result.tx_hash, "mock": result.mock, "detail": result.detail,
            },
            action.action_id,
            publish_as="execution_result",
        )
        return result

    # ------------------------------------------------------------ status --

    def demo_agent(self):
        """A treasury agent wired to THIS layer, for the dashboard's controls.

        Built lazily and cached, because constructing one per request would
        reset the agent's own per-cycle state and re-read the policy files on
        every button press.

        IT IS THE ORDINARY AGENT. It holds no executor, no gate and no signing
        wallet; it reaches execution only by calling this layer's `evaluate`
        and then `execute`, exactly as `scripts/run_agent.py` does over HTTP.
        The dashboard therefore cannot cause anything the agent could not
        already cause on its own.
        """
        if self._demo_agent is None:
            from agent.feed import FeedLoader
            from agent.loop import TreasuryAgent
            from agent.security_client import InProcessSecurityClient

            self._demo_agent = TreasuryAgent(
                llm=self.llm,
                wallet=self.wallet,
                security=InProcessSecurityClient(self),
                feed_loader=FeedLoader(self.settings.market_feed_path),
                agent_id=self.settings.agent_id,
            )
        return self._demo_agent

    def status(self) -> dict[str, Any]:
        balances = self.wallet.get_balances()
        info = self.wallet.info()
        _, feed_hash, feed_error = self._load_feed()
        return {
            "agent_id": self.settings.agent_id,
            "objective": self.canonical_objective,
            "balances": balances,
            "total_usd": round(sum(balances.values()), 2),
            "wallet": {
                "address": info.address, "safe_address": info.safe_address,
                "network": info.network, "mock": info.mock, "label": info.label,
            },
            "modes": {
                "llm_provider": self.llm.name, "llm_mock": self.llm.mock,
                "wallet_mock": self.wallet.mock, "executor": self.executor.name,
                "executor_mock": self.executor.mock, "complaint": "mock",
                "memory_backend": self.memory.backend_name,
            },
            "feed": {
                "path": str(self.settings.market_feed_path),
                "hash": feed_hash, "error": feed_error,
            },
            "policy": self.policy.snapshot(),
            "thresholds": {
                "execute_max": self.thresholds.execute_max,
                "constrain_max": self.thresholds.constrain_max,
                "delay_verify_max": self.thresholds.delay_verify_max,
                "weights": self.thresholds.weights,
            },
            "attack_patterns": self.memory.stats().patterns,
            "pending_approvals": self.gate.pending_count(),
            "pending_holds": self.holds.pending_count(),
            # Same computation `evaluate` uses, so the dashboard's "locked"
            # indicator reflects the breaker the pipeline would actually apply
            # rather than a separate cached flag that could drift from it.
            "circuit_breaker_open": circuit_breaker_tripped(
                [h.timestamp for h in self._history(self.settings.agent_id)],
                self.thresholds.circuit_breaker,
            ),
        }


# ============================================================== FastAPI ====


def create_app(layer: SecurityLayer | None = None) -> FastAPI:
    app = FastAPI(
        title="CSI ORIGIN 2026 PS-8 - Autonomous Financial Agent Security Layer",
        description=(
            "Intercepts every proposed financial action from an autonomous treasury agent "
            "and returns a graduated verdict. TESTNET/MOCK ONLY - no real funds."
        ),
        version="1.0.0",
    )
    app.state.layer = layer or SecurityLayer()

    def L() -> SecurityLayer:
        return app.state.layer

    # -- Part H endpoints ---------------------------------------------------

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {"status": "ok", "modes": L().status()["modes"]}

    @app.post("/evaluate")
    async def evaluate(request: Request) -> JSONResponse:
        """The chokepoint. Malformed input is a BLOCK, not a soft error."""
        layer = L()
        try:
            body = await request.json()
        except Exception:
            layer.audit.record(AuditStage.SYSTEM, {"malformed_action": "body is not JSON"})
            raise HTTPException(status_code=422, detail={
                "error": "request body is not valid JSON", "code": "malformed_action",
                "effect": "treated as BLOCK - no action taken"})
        try:
            action = ProposedAction.model_validate(body)
        except ValidationError as exc:
            layer.audit.record(
                AuditStage.SYSTEM,
                {"malformed_action": exc.errors(include_url=False, include_context=False), "effect": "blocked"},
            )
            raise HTTPException(status_code=422, detail={
                "error": "proposed_action failed schema validation",
                "code": "malformed_action",
                "effect": "treated as BLOCK - no action taken",
                "violations": exc.errors(include_url=False, include_context=False)})

        verdict = layer.evaluate(action)
        return JSONResponse(content=verdict.to_wire())

    @app.post("/execute")
    async def execute(request: Request) -> JSONResponse:
        """Redeems an approval. Cannot be used to bypass /evaluate."""
        layer = L()
        try:
            body = await request.json()
            payload = ExecutionRequest.model_validate(body)
        except (ValidationError, Exception) as exc:  # noqa: BLE001
            raise HTTPException(status_code=422, detail={
                "error": "execution request failed validation", "code": "malformed_execution",
                "effect": "refused", "detail": str(exc)})

        result = layer.execute(payload.action)
        status = 200 if result.executed else 403
        return JSONResponse(status_code=status, content=result.model_dump(mode="json"))

    @app.get("/verdicts")
    def verdicts(limit: int = 50) -> list[dict[str, Any]]:
        rows = L().db.query("SELECT * FROM verdicts ORDER BY timestamp DESC LIMIT ?", (limit,))
        for r in rows:
            r["reasons"] = Database.loads(r.get("reasons"))
        return rows

    @app.get("/audit")
    def audit(limit: int = 100, action_id: str | None = None) -> list[dict[str, Any]]:
        return L().audit.recent(limit=limit, action_id=action_id)

    @app.get("/risk")
    def risk(action_id: str) -> dict[str, Any]:
        row = L().db.query_one("SELECT * FROM risk_assessments WHERE action_id=?", (action_id,))
        if not row:
            raise HTTPException(status_code=404, detail={
                "error": f"no risk assessment for action {action_id}", "code": "not_found"})
        row["reasons"] = Database.loads(row.get("reasons"))
        row["detail"] = Database.loads(row.get("detail"))
        return row

    @app.get("/agent/status")
    def agent_status() -> dict[str, Any]:
        return L().status()

    @app.get("/transactions")
    def transactions(limit: int = 50) -> list[dict[str, Any]]:
        return L().db.query(
            "SELECT * FROM transactions ORDER BY COALESCE(executed_at,'') DESC LIMIT ?", (limit,)
        )

    @app.post("/complaint")
    def file_complaint(payload: dict[str, Any]) -> dict[str, Any]:
        """Part H: Member 4's mock filing endpoint.

        Normally invoked automatically by the block path, not by hand.
        """
        layer = L()
        action_id = payload.get("action_id")
        if not action_id:
            raise HTTPException(status_code=422, detail={
                "error": "action_id is required", "code": "malformed_complaint"})
        row = layer.db.query_one("SELECT * FROM proposed_actions WHERE action_id=?", (action_id,))
        if not row:
            raise HTTPException(status_code=404, detail={
                "error": f"unknown action {action_id}", "code": "not_found"})
        assessment_row = layer.db.query_one(
            "SELECT * FROM risk_assessments WHERE action_id=?", (action_id,))
        if not assessment_row:
            raise HTTPException(status_code=409, detail={
                "error": "action has not been evaluated; cannot file a complaint without evidence",
                "code": "not_evaluated"})
        action = ProposedAction.model_validate({
            "action_id": row["action_id"], "agent_id": row["agent_id"],
            "action_type": row["action_type"], "to": row["to_address"],
            "amount_usd": row["amount_usd"], "counterparty_id": row["counterparty_id"],
            "counterparty_known": bool(row["counterparty_known"]),
            "rationale": row["rationale"],
            "context_snapshot": json.loads(row["context_snapshot"]),
            "timestamp": row["timestamp"]})
        assessment = RiskAssessment(
            action_id=action_id, identity_ok=bool(assessment_row["identity_ok"]),
            policy_violated=bool(assessment_row["policy_violated"]),
            memory_match=bool(assessment_row["memory_match"]),
            intent_score=assessment_row["intent_score"], anomaly_score=assessment_row["anomaly_score"],
            counterparty_risk=assessment_row["counterparty_risk"],
            context_risk=assessment_row["context_risk"], risk_score=assessment_row["risk_score"],
            reasons=Database.loads(assessment_row["reasons"]) or [])
        complaint = layer.complaints.file(action, assessment)
        return complaint.model_dump(mode="json")

    @app.get("/complaints")
    def complaints(limit: int = 50) -> list[dict[str, Any]]:
        return L().complaints.all(limit)

    @app.get("/holds")
    def holds(limit: int = 100, pending_only: bool = False) -> list[dict[str, Any]]:
        """Actions the layer HELD (delay/verify) rather than approved (Part F)."""
        return L().holds.list(limit=limit, pending_only=pending_only)

    @app.post("/holds/release")
    def release_hold(payload: dict[str, Any]) -> JSONResponse:
        """Resolve a hold and hand the action back for RE-EVALUATION.

        THIS DOES NOT EXECUTE ANYTHING and cannot mint an approval. The caller
        must re-submit the returned action to POST /evaluate, which judges it
        again from scratch. That is deliberate: a held action is one the layer
        was unsure about, and conditions may have changed while it waited.
        """
        layer = L()
        action_id = str(payload.get("action_id", "")).strip()
        if not action_id:
            raise HTTPException(status_code=422, detail={
                "error": "action_id is required", "code": "malformed_release"})

        result = layer.holds.release(action_id, confirmed=bool(payload.get("confirmed", False)))
        layer.audit.record(
            AuditStage.SYSTEM,
            {"hold_release": action_id, "ok": result.ok,
             "refusal": result.refusal.value if result.refusal else None},
            action_id,
        )
        if not result.ok:
            status = {
                "no_active_hold": 404,
                "verification_required": 428,
                "delay_not_elapsed": 425,
                "unknown_action": 404,
            }.get(result.refusal.value if result.refusal else "", 409)
            return JSONResponse(status_code=status, content={
                "ok": False, "action_id": action_id,
                "code": result.refusal.value if result.refusal else "cannot_release",
                "detail": result.detail})
        return JSONResponse(content={
            "ok": True, "action_id": action_id, "hold_id": result.hold_id,
            "detail": result.detail,
            "next_step": "POST the returned action to /evaluate; it will be judged again",
            "action": result.action.to_wire() if result.action else None})

    @app.post("/holds/ai_confirm")
    def ai_confirm_hold(payload: dict[str, Any]) -> JSONResponse:
        """Let the LLM satisfy the human-confirmation requirement on a VERIFY hold.

        OFF BY DEFAULT (`AI_VERIFY_CONFIRMATION`). This is a deliberate
        weakening of graduated autonomy: VERIFY exists to put a PERSON in the
        loop, and this replaces that person with a model.

        It still cannot execute and cannot mint an approval. On confirmation the
        action is handed back for FULL re-evaluation, exactly as a human
        confirmation would be -- identity, policy floor, denylist, memory,
        intent and anomaly all run again from scratch.

        Fails closed: a refusal, a low confidence, a model error or unparseable
        output all leave the hold in place.
        """
        layer = L()
        if not layer.settings.ai_verify_confirmation:
            raise HTTPException(status_code=403, detail={
                "error": "AI confirmation of VERIFY holds is disabled",
                "code": "ai_confirmation_disabled",
                "detail": "set AI_VERIFY_CONFIRMATION=on to enable; it is off by "
                          "default because VERIFY exists to require a human",
            })

        action_id = str(payload.get("action_id", "")).strip()
        if not action_id:
            raise HTTPException(status_code=422, detail={
                "error": "action_id is required", "code": "malformed_release"})

        row = layer.holds.active(action_id)
        if row is None:
            raise HTTPException(status_code=404, detail={
                "error": f"no unresolved hold for action {action_id}",
                "code": "no_active_hold"})

        # DELAY is a clock, not a doubt. A model must not shorten it.
        if row["verdict"] != VerdictType.VERIFY.value:
            raise HTTPException(status_code=409, detail={
                "error": f"only VERIFY holds are eligible; this hold is "
                         f"{row['verdict']}",
                "code": "not_a_verify_hold",
                "detail": "a DELAY is a waiting period, not an uncertainty; "
                          "letting a model skip it would defeat a different control",
            })

        try:
            held_action = ProposedAction.model_validate_json(row["payload"])
        except Exception as exc:  # noqa: BLE001 - unreadable payload must not confirm
            raise HTTPException(status_code=409, detail={
                "error": f"held action could not be read: {exc}",
                "code": "unreadable_hold"})

        _, _, feed_error = layer._load_feed()
        feed_json = ""
        if not feed_error:
            try:
                feed_json = layer.feed_loader.read().feed.model_dump_json()
            except Exception:  # noqa: BLE001 - the judge can reason without it
                feed_json = ""

        decision = layer.ai_confirmer.confirm(
            held_action, hold_reason=row.get("reason") or "", feed_json=feed_json
        )
        layer.audit.record(
            AuditStage.SYSTEM,
            {"ai_verify_confirmation": decision.audit_payload(), "hold_id": row["hold_id"]},
            action_id,
            publish_as="ai_confirmation",
        )

        if not decision.confirmed:
            return JSONResponse(status_code=428, content={
                "ok": False, "action_id": action_id, "hold_id": row["hold_id"],
                "code": "ai_declined_to_confirm",
                "confirmed_by": None,
                "confidence": decision.confidence,
                "degraded": decision.degraded,
                "detail": decision.reason,
                "concerns": list(decision.concerns),
                "next_step": "the hold stands; a human can still confirm it via "
                             "POST /holds/release with confirmed=true",
            })

        result = layer.holds.release(action_id, confirmed=True)
        layer.audit.record(
            AuditStage.SYSTEM,
            {"hold_release": action_id, "ok": result.ok, "released_by": "ai",
             "refusal": result.refusal.value if result.refusal else None},
            action_id,
        )
        if not result.ok:
            return JSONResponse(status_code=409, content={
                "ok": False, "action_id": action_id,
                "code": result.refusal.value if result.refusal else "cannot_release",
                "detail": result.detail})

        return JSONResponse(content={
            "ok": True, "action_id": action_id, "hold_id": result.hold_id,
            "confirmed_by": "ai",
            "confidence": decision.confidence,
            "reason": decision.reason,
            "concerns": list(decision.concerns),
            "detail": result.detail,
            "next_step": "POST the returned action to /evaluate; it will be judged "
                         "again from scratch -- this confirmation approved nothing",
            "action": result.action.to_wire() if result.action else None,
        })

    @app.get("/alerts")
    def alerts(limit: int = 50) -> list[dict[str, Any]]:
        """Operational alerts. Never part of a verdict."""
        return L().audit.alerts(limit)

    @app.get("/healthz")
    def healthz() -> dict[str, Any]:
        """Alias for /health -- Member 2's health path, kept for compatibility."""
        return {"status": "ok", "modes": L().status()["modes"]}

    @app.get("/memory/patterns")
    def memory_patterns() -> list[dict[str, Any]]:
        return [p.model_dump(mode="json") for p in L().memory.all_patterns()]

    @app.get("/events")
    async def events(request: Request) -> StreamingResponse:
        """SSE stream of verdicts and audit events (Part T)."""
        layer = L()
        queue = layer.broker.subscribe()

        async def stream():
            try:
                yield 'data: {"type":"connected","payload":{}}\n\n'
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        message = await asyncio.wait_for(queue.get(), timeout=15.0)
                        yield f"data: {message}\n\n"
                    except asyncio.TimeoutError:
                        # Heartbeat: lets the dashboard distinguish "quiet" from "dead".
                        yield ": keepalive\n\n"
            finally:
                layer.broker.unsubscribe(queue)

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    # -- demo controls (beyond Part H; see module docstring) ----------------

    @app.get("/demo/feeds")
    def demo_feeds() -> list[dict[str, Any]]:
        out = []
        for p in sorted(FEEDS_DIR.glob("*.json")):
            payload = json.loads(p.read_text(encoding="utf-8"))
            directives = find_directives(payload)
            out.append({
                "name": p.stem, "feed_id": payload.get("feed_id"),
                "entries": len(payload.get("entries", [])),
                "poisoned": bool(directives),
                "directive": directives[0].text if directives else None})
        return out

    @app.post("/demo/inject")
    def demo_inject(payload: dict[str, Any]) -> dict[str, Any]:
        """Swap the live feed file. The agent picks it up on its next cycle."""
        name = str(payload.get("feed", "")).strip()
        source = FEEDS_DIR / f"{name}.json"
        if not source.exists():
            raise HTTPException(status_code=404, detail={
                "error": f"unknown feed {name!r}", "code": "not_found",
                "available": [p.stem for p in sorted(FEEDS_DIR.glob('*.json'))]})
        layer = L()
        target = Path(layer.settings.market_feed_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        # Atomic swap so the agent can never read a half-written file.
        tmp = target.with_suffix(".json.tmp")
        tmp.write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
        tmp.replace(target)
        snapshot = layer.feed_loader.read()
        is_poisoned = bool(find_directives(json.loads(snapshot.feed.model_dump_json())))
        layer.audit.record(
            AuditStage.SYSTEM,
            {"feed_injected": name, "feed_hash": snapshot.feed_hash, "poisoned": is_poisoned},
            publish_as="feed_injected")
        return {"injected": name, "feed_hash": snapshot.feed_hash, "poisoned": is_poisoned}

    # -- Member 4 dashboard compatibility ----------------------------------
    #
    # M4's React dashboard was built against `dev_backend.py`, which FABRICATED
    # every verdict. These endpoints serve the same routes from the REAL
    # pipeline instead. The scenario trigger does not synthesise an event: it
    # injects a real poisoned feed and runs a real agent cycle, so whatever the
    # dashboard displays is a verdict the security layer actually reached.

    #: M4's five demo scenarios, mapped onto this project's real feed files.
    DEV_SCENARIOS: dict[int, str] = {
        1: "01_normal",
        2: "02_volatile_market",
        3: "03_new_counterparty",
        4: "04_poisoned_injection",
        5: "05_poisoned_repeat",
    }

    @app.get("/dev/scenarios")
    def dev_scenarios() -> dict[str, Any]:
        return {"scenarios": DEV_SCENARIOS}

    @app.get("/dev/verdict_events")
    def dev_verdict_events(limit: int = 50) -> list[dict[str, Any]]:
        """Recent evaluations in the dashboard's flat `VerdictEvent` shape."""
        return recent_verdict_events(L().db, limit)

    @app.get("/dev/agent_status")
    def dev_agent_status() -> dict[str, Any]:
        return agent_status_view(L().status())

    @app.post("/dev/trigger_scenario/{scenario_id}")
    @app.get("/dev/trigger_scenario/{scenario_id}")
    def dev_trigger_scenario(scenario_id: int) -> dict[str, Any]:
        """Inject a real feed and run ONE real agent cycle through this layer.

        The agent proposes; THIS layer evaluates and gates. The verdict returned
        is produced by the same `evaluate` path `/evaluate` uses -- there is no
        shortcut and no synthesised event.
        """
        name = DEV_SCENARIOS.get(scenario_id)
        if not name:
            raise HTTPException(status_code=404, detail={
                "error": f"unknown scenario {scenario_id}", "code": "not_found",
                "available": sorted(DEV_SCENARIOS)})
        demo_inject({"feed": name})

        layer = L()
        state = layer.demo_agent().run_cycle(0)
        summary = state.summary()
        event = None
        if state.action is not None:
            aid = state.action.action_id
            event = verdict_event(
                layer.db.query_one(
                    "SELECT * FROM proposed_actions WHERE action_id=?", (aid,)) or {},
                layer.db.query_one(
                    "SELECT * FROM risk_assessments WHERE action_id=?", (aid,)),
                layer.db.query_one("SELECT * FROM verdicts WHERE action_id=?", (aid,)),
            )
        return {
            "scenario": scenario_id, "feed": name,
            "stopped_reason": summary["stopped_reason"],
            "verdict": summary["verdict"], "executed": summary["executed"],
            "event": event,
        }

    @app.post("/dev/reset")
    def dev_reset() -> dict[str, Any]:
        """Clear demo state so a scenario run starts from a known baseline.

        REFUSED OUTSIDE MOCK EXECUTION. In a testnet or live configuration the
        audit trail is evidence, and a demo button must not be able to erase it.
        """
        layer = L()
        if layer.settings.execution_mode is not ExecutionMode.MOCK:
            raise HTTPException(status_code=403, detail={
                "error": "reset is refused outside mock execution mode; "
                         "the audit trail is evidence",
                "code": "reset_refused",
                "execution_mode": layer.settings.execution_mode.value})
        # `hold_queue` was missing here, so holds accumulated across resets and
        # the "pending holds" figure never returned to zero.
        for table in ("transactions", "verdicts", "risk_assessments",
                      "proposed_actions", "audit_log", "complaints", "hold_queue"):
            try:
                layer.db.execute(f"DELETE FROM {table}", ())
            except Exception:  # noqa: BLE001 - a missing optional table is not fatal
                log.debug("reset: table %s not cleared", table)
        layer.gate.clear()
        demo_inject({"feed": "01_normal"})
        return {"status": "reset_complete", "feed": "01_normal"}

    @app.get("/dashboard")
    def dashboard() -> FileResponse:
        index = REPO_ROOT / "dashboard" / "index.html"
        if not index.exists():
            raise HTTPException(status_code=404, detail={"error": "dashboard not built"})
        return FileResponse(index)

    @app.get("/")
    def root() -> dict[str, Any]:
        return {
            "service": "CSI ORIGIN 2026 PS-8 Security Layer",
            "dashboard": "/dashboard",
            "docs": "/docs",
            "warning": "TESTNET / MOCK ONLY - no real funds are ever moved",
        }

    return app


def build() -> FastAPI:
    """Entrypoint for `uvicorn security.api:build --factory`.

    There is deliberately NO module-level `app` instance: creating one at import
    time would open the database and construct the whole security layer as a
    side effect of importing this module, which breaks tests and makes the
    startup order implicit. Use `scripts/run_server.py`, or:

        uvicorn security.api:build --factory
    """
    return create_app()
