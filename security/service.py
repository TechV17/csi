"""SecurityService — the interception chokepoint orchestration (Part D-4).

evaluate() runs the deterministic pipeline IN ORDER:

    validate (Pydantic, done by the caller / API)
        -> identity & authority        (hard gate, fail closed)
        -> policy floor                 (hard gate, fail closed, deterministic)
        -> Member 3 risk signals        (memory match / intent / anomaly; mockable)
        -> risk aggregation             (weighted, hard-overrides short-circuit)
        -> graduated decision engine    (5 verdicts, thresholds from JSON)
        -> audit write                  (every stage)
        -> execution routing            (wallet / hold queue / escalate)
        -> SSE publish

FAIL-SAFE GUARANTEES (Part Y): no path returns EXECUTE when a safety dependency
failed. Risk engine down => VERIFY minimum (BLOCK if policy already flagged).
Audit/DB down => the action is held + an alert is raised; never silently executed.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, Optional

from shared.contracts import (
    ProposedAction,
    RiskAssessment,
    RiskSignals,
    Verdict,
    VerdictModel,
)
from .aggregator import Aggregation, aggregate
from .clients import ComplaintClient, MemoryClient, RiskEngineClient, WalletClient
from .config_store import ConfigStore
from .db import DB, DBUnavailable
from .decision import DecisionOutcome, decide
from .events import EventBroker
from .identity import authorize
from .policy import check_policy
from .routing import Router
from .util import now_iso


TREASURY_OBJECTIVE = "Hold the target cash reserve and deploy only genuine excess into vetted yield venues."


class SecurityService:
    def __init__(
        self,
        config: ConfigStore,
        db: DB,
        events: EventBroker,
        risk: RiskEngineClient,
        memory: MemoryClient,
        wallet: WalletClient,
        complaint: ComplaintClient,
    ) -> None:
        self.config = config
        self.db = db
        self.events = events
        self.risk = risk
        self.router = Router(db=db, wallet=wallet, memory=memory, complaint=complaint, events=events)
        # fingerprint of the last policy snapshot written, so the `policies` audit
        # table records config *changes* rather than one row per evaluation
        self._last_policy_fingerprint: Optional[str] = None

    # ------------------------------------------------------------------
    def _audit(self, stage: str, detail: Dict[str, Any], action_id: Optional[str]) -> None:
        try:
            self.db.insert_audit_event(stage, detail, action_id)
        except DBUnavailable:
            # surfaced by the caller's DB-unavailable handling; do not crash the flow
            pass

    # ------------------------------------------------------------------
    def evaluate(self, action: ProposedAction) -> VerdictModel:
        # Preflight: audit store must be writable — a verdict cannot be finalized
        # without an audit trail (Part Y "Database unavailable").
        try:
            self.db.insert_audit_event("system", {"msg": "evaluate:start"}, action.action_id)
        except DBUnavailable:
            return self._db_unavailable_holdback(action)

        cfg_thresholds = self.config.thresholds()
        policy_cfg, policy_err = self.config.policy()
        agents_index, agents_err = self.config.agents()

        if policy_cfg is not None:
            snapshot = policy_cfg.model_dump()
            fingerprint = _json(snapshot)
            if fingerprint != self._last_policy_fingerprint:
                self.db.snapshot_policy(policy_cfg.policy_id, snapshot)
                self._last_policy_fingerprint = fingerprint
        else:
            self._last_policy_fingerprint = None
            alert = self.db.record_alert("policy_config_error", policy_err or "policy config unavailable")
            self.events.publish_nowait("alert", alert)

        # ---- Stage 1: identity & authority --------------------------------
        identity = authorize(action, agents_index, agents_err)
        self._audit("identity", {"authorized": identity.authorized, "reasons": identity.reasons}, action.action_id)

        # ---- Stage 2: policy floor ---------------------------------------
        daily_spent = self.db.daily_spent(action.agent_id)
        policy_res = check_policy(action, policy_cfg, policy_err, daily_spent)
        self._audit(
            "policy",
            {"violated": policy_res.violated, "violated_rules": policy_res.violated_rules,
             "reasons": policy_res.reasons, "daily_spent_usd": daily_spent},
            action.action_id,
        )

        # ---- Stage 3-5: Member 3 risk signals (mockable) ----------------
        hard_gate_failed = (not identity.authorized) or policy_res.violated
        if hard_gate_failed:
            # Do not spend an LLM/Member-3 call on an already-decided hard block,
            # but keep the schema shape.
            signals = RiskSignals(action_id=action.action_id, available=True,
                                  memory_match=False, intent_score=None, anomaly_score=None)
        else:
            signals = self._get_signals(action)
        self._audit(
            "memory",
            {"memory_match": signals.memory_match, "similarity": signals.memory_similarity,
             "available": signals.available},
            action.action_id,
        )
        self._audit(
            "intent",
            {"intent_score": signals.intent_score, "explanation": signals.intent_explanation,
             "available": signals.available},
            action.action_id,
        )
        self._audit(
            "anomaly",
            {"anomaly_score": signals.anomaly_score, "factors": signals.anomaly_factors,
             "available": signals.available},
            action.action_id,
        )

        # ---- Risk aggregation ------------------------------------------
        agg: Aggregation = aggregate(identity, policy_res, signals, cfg_thresholds)
        self._audit(
            "aggregate",
            {"risk_score": agg.risk_score, "hard_override": agg.hard_override,
             "override_reason": agg.override_reason, "degraded": agg.degraded, "reasons": agg.reasons},
            action.action_id,
        )

        # ---- Graduated decision engine --------------------------------
        decision: DecisionOutcome = decide(agg, action, policy_cfg, cfg_thresholds)

        # ---- Circuit breaker (Part D-18, optional auto-VERIFY) -------
        decision = self._apply_circuit_breaker(action, decision, cfg_thresholds)

        # ---- persist risk_assessment + verdict -----------------------
        risk_assessment = RiskAssessment(
            action_id=action.action_id,
            identity_ok=agg.identity_ok,
            policy_violated=agg.policy_violated,
            memory_match=agg.memory_match,
            intent_score=agg.intent_score,
            anomaly_score=agg.anomaly_score,
            risk_score=decision.risk_score,
        )

        verdict = VerdictModel(
            action_id=action.action_id,
            verdict=decision.verdict,
            risk_score=round(decision.risk_score, 4),
            reasons=decision.reasons,
            constrained_amount=decision.constrained_amount,
            delay_seconds=decision.delay_seconds,
            verify_method=decision.verify_method,
            complaint_ref=None,
            timestamp=now_iso(),
        )

        try:
            self.db.upsert_verdict(
                {
                    "action_id": action.action_id, "agent_id": action.agent_id,
                    "verdict": verdict.verdict.value, "risk_score": verdict.risk_score,
                    "reasons": _json(verdict.reasons), "constrained_amount": verdict.constrained_amount,
                    "delay_seconds": verdict.delay_seconds, "verify_method": verdict.verify_method,
                    "complaint_ref": None, "amount_usd": action.amount_usd, "timestamp": verdict.timestamp,
                }
            )
        except DBUnavailable:
            return self._db_unavailable_holdback(action)

        self._audit(
            "verdict",
            {"verdict": verdict.verdict.value, "risk_score": verdict.risk_score,
             "risk_assessment": risk_assessment.model_dump()},
            action.action_id,
        )

        # ---- routing / side effects ---------------------------------
        routing = self.router.route(action, decision)
        if routing.get("complaint_ref"):
            verdict.complaint_ref = routing["complaint_ref"]
            try:
                self.db.upsert_verdict(
                    {
                        "action_id": action.action_id, "agent_id": action.agent_id,
                        "verdict": verdict.verdict.value, "risk_score": verdict.risk_score,
                        "reasons": _json(verdict.reasons), "constrained_amount": verdict.constrained_amount,
                        "delay_seconds": verdict.delay_seconds, "verify_method": verdict.verify_method,
                        "complaint_ref": verdict.complaint_ref, "amount_usd": action.amount_usd,
                        "timestamp": verdict.timestamp,
                    }
                )
            except DBUnavailable:
                pass

        # ---- SSE: verdict_issued (Part T) --------------------------
        self.events.publish_nowait(
            "verdict_issued",
            {"verdict": verdict.model_dump(mode="json"), "risk_assessment": risk_assessment.model_dump(),
             "routing": routing},
        )
        return verdict

    # ------------------------------------------------------------------
    def _get_signals(self, action: ProposedAction) -> RiskSignals:
        try:
            signals = self.risk.assess(action, objective=TREASURY_OBJECTIVE)
        except Exception as exc:  # noqa: BLE001 - fail safe
            return RiskSignals(
                action_id=action.action_id, available=False,
                degraded_reason=f"risk client raised {type(exc).__name__}",
            )
        # Intent-judge-specific soft failure: score None but engine reachable ->
        # treat per thresholds.intent_judge_failure_score (Part D-8).
        if signals.available and signals.intent_score is None and signals.memory_match is not True:
            fallback = float(self.config.thresholds().get("intent_judge_failure_score", 0.5))
            signals.intent_score = fallback
            signals.intent_explanation = (signals.intent_explanation or "") + " [intent judge unavailable — cautious fallback]"
        return signals

    # ------------------------------------------------------------------
    def _apply_circuit_breaker(self, action: ProposedAction, decision: DecisionOutcome, thresholds: Dict) -> DecisionOutcome:
        cb = thresholds.get("circuit_breaker", {}) or {}
        window = int(cb.get("window_seconds", 60))
        limit = int(cb.get("max_actions_per_window", 12))
        since = (datetime.now(timezone.utc).timestamp() - window)
        since_iso = datetime.fromtimestamp(since, tz=timezone.utc).isoformat()
        try:
            recent = self.db.count_recent_verdicts(action.agent_id, since_iso)
        except DBUnavailable:
            return decision
        if recent < limit:
            return decision

        alert = self.db.record_alert(
            "circuit_breaker",
            f"agent {action.agent_id}: {recent} verdicts in {window}s (limit {limit})",
        )
        self.events.publish_nowait("alert", alert)

        if not cb.get("enabled", False):
            decision.reasons.append(f"circuit_breaker: WARNING only — {recent} actions/{window}s (auto-VERIFY disabled)")
            return decision

        # Force at least VERIFY, never downgrade an existing stricter verdict.
        from .decision import _VERDICT_RANK

        if _VERDICT_RANK[decision.verdict] < _VERDICT_RANK[Verdict.verify]:
            decision.verdict = Verdict.verify
            decision.verify_method = str(thresholds.get("default_verify_method", "manual_confirm"))
            decision.constrained_amount = None
            decision.reasons.append(f"circuit_breaker: forced VERIFY ({recent} actions in {window}s)")
        return decision

    # ------------------------------------------------------------------
    def _db_unavailable_holdback(self, action: ProposedAction) -> VerdictModel:
        """Part Y: no verdict can be finalized without an audit write. Hold the
        action in-memory (dead-letter), raise an alert, and return DELAY — never
        EXECUTE."""
        detail = f"audit/persistence store unavailable while evaluating {action.action_id}"
        try:
            alert = self.db.record_alert("db_unavailable", detail)
        except Exception:  # noqa: BLE001
            alert = {"alert_id": "n/a", "type": "db_unavailable", "detail": detail, "timestamp": now_iso()}
        self.events.publish_nowait("alert", alert)
        self.events.publish_nowait(
            "hold",
            {"action_id": action.action_id, "verdict": "delay", "status": "delayed",
             "reason": "audit_unavailable_failsafe_hold"},
        )
        return VerdictModel(
            action_id=action.action_id,
            verdict=Verdict.delay,
            risk_score=1.0,
            reasons=["fail-safe: audit/persistence store unavailable — action held, not executed (Part Y)"],
            delay_seconds=int(self.config.thresholds().get("default_delay_seconds", 3600)),
            timestamp=now_iso(),
        )

    # ------------------------------------------------------------------
    def release(self, action_id: str, confirmed: bool, force: bool) -> Dict[str, Any]:
        """POST /execute — release a VERIFY/DELAY hold and run the wallet path.

        VERIFY holds require `confirmed=True` (the mock 2FA step). DELAY holds
        release once `release_at` has passed, or immediately with `force=True`.
        """
        verdict_row = self.db.get_verdict(action_id)
        if verdict_row is None:
            return {"ok": False, "code": "unknown_action", "error": f"no verdict for action_id {action_id}"}

        vname = verdict_row["verdict"]
        if vname in ("execute", "constrain"):
            return {"ok": True, "code": "already_routed", "note": "action was auto-executed at evaluate time",
                    "verdict": vname}
        if vname == "block_escalate":
            return {"ok": False, "code": "blocked", "error": "action was BLOCK+ESCALATE and cannot be released"}

        hold = self.db.get_active_hold(action_id)
        if hold is None:
            return {"ok": False, "code": "no_active_hold", "error": f"no active hold for {action_id}"}

        if vname == "verify" and not confirmed:
            return {"ok": False, "code": "verification_required",
                    "error": "verify hold requires confirmed=true", "verify_method": hold.get("verify_method")}

        if vname == "delay" and not force:
            release_at = hold.get("release_at")
            if release_at:
                try:
                    ready = datetime.fromisoformat(release_at) <= datetime.now(timezone.utc)
                except ValueError:
                    ready = False
                if not ready:
                    return {"ok": False, "code": "delay_not_elapsed",
                            "error": f"delay not elapsed; release_at={release_at} (use force=true to override)"}

        payload = hold["payload"]
        amount = verdict_row.get("constrained_amount") or payload.get("amount_usd")
        result = self.router.wallet.execute(action_id, payload.get("to"), float(amount), payload.get("action_type"))
        status = "executed" if result.ok else "failed"
        try:
            self.db.record_transaction(action_id, payload.get("agent_id"), float(amount), status, result.safe_tx_hash)
            self.db.resolve_hold(hold["hold_id"], "released" if result.ok else "release_failed")
        except DBUnavailable:
            pass

        self._audit(
            "execute",
            {"released_from": vname, "status": status, "amount_usd": float(amount),
             "safe_tx_hash": result.safe_tx_hash, "confirmed": confirmed, "force": force},
            action_id,
        )
        self.events.publish_nowait(
            "execution",
            {"action_id": action_id, "released_from": vname, "status": status,
             "amount_usd": float(amount), "safe_tx_hash": result.safe_tx_hash},
        )
        if not result.ok:
            alert = self.db.record_alert("rpc_unavailable", f"release execute failed for {action_id}: {result.error}")
            self.events.publish_nowait("alert", alert)
        return {"ok": result.ok, "code": "released" if result.ok else "execution_failed",
                "status": status, "amount_usd": float(amount), "safe_tx_hash": result.safe_tx_hash}

    # ------------------------------------------------------------------
    def agent_status(self) -> Dict[str, Any]:
        return self.router.wallet.agent_status()


def _json(obj: Any) -> str:
    import json

    return json.dumps(obj)
