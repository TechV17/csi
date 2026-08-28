"""Execution routing (Part F / M2-P5). Turns a verdict into the correct downstream
side effect:

  EXECUTE          -> call Member 1's wallet with the full amount
  CONSTRAIN        -> call Member 1's wallet with the reduced amount
  VERIFY           -> hold-queue entry (awaiting_verification), released via POST /execute
  DELAY            -> hold-queue entry (delayed, release_at = now + delay_seconds)
  BLOCK+ESCALATE   -> Member 3 memory write + Member 4 mock complaint; set complaint_ref

RPC failure on execute (Part Y): transaction recorded as `failed`, alert raised,
NO silent retry. The verdict is unchanged (still EXECUTE/CONSTRAIN) but the audit
trail + SSE make the failure explicit.
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from shared.contracts import ProposedAction, Verdict
from .clients import ComplaintClient, MemoryClient, WalletClient
from .db import DB, DBUnavailable
from .decision import DecisionOutcome
from .events import EventBroker
from .util import now_iso


class Router:
    def __init__(self, db: DB, wallet: WalletClient, memory: MemoryClient, complaint: ComplaintClient, events: EventBroker) -> None:
        self.db = db
        self.wallet = wallet
        self.memory = memory
        self.complaint = complaint
        self.events = events

    def _audit(self, stage: str, detail: Dict[str, Any], action_id: str) -> None:
        """Best-effort audit write. The DB is checked before routing begins; if it
        dies mid-request the side effect has already happened, so losing the audit
        row must not turn into a 500 that hides it from the caller."""
        try:
            self.db.insert_audit_event(stage, detail, action_id)
        except DBUnavailable:
            self.events.publish_nowait(
                "alert",
                {"type": "db_unavailable", "detail": f"audit write failed during routing of {action_id}"},
            )

    # ---------------------------------------------------------------------
    def route(self, action: ProposedAction, decision: DecisionOutcome) -> Dict[str, Any]:
        v = decision.verdict
        if v in (Verdict.execute, Verdict.constrain):
            return self._execute(action, decision)
        if v in (Verdict.verify, Verdict.delay):
            return self._hold(action, decision)
        return self._escalate(action, decision)

    # ---------------------------------------------------------------------
    def _execute(self, action: ProposedAction, decision: DecisionOutcome) -> Dict[str, Any]:
        amount = decision.constrained_amount if decision.verdict == Verdict.constrain else action.amount_usd
        result = self.wallet.execute(action.action_id, action.to, float(amount), action.action_type.value)
        status = "executed" if result.ok else "failed"
        try:
            tx = self.db.record_transaction(
                action_id=action.action_id, agent_id=action.agent_id, amount_usd=float(amount),
                status=status, safe_tx_hash=result.safe_tx_hash,
            )
        except DBUnavailable:
            tx = {"tx_id": None, "status": status, "safe_tx_hash": result.safe_tx_hash}

        detail = {
            "verdict": decision.verdict.value, "amount_usd": float(amount),
            "status": status, "safe_tx_hash": result.safe_tx_hash, "error": result.error,
        }
        self._audit("execute", detail, action.action_id)
        self.events.publish_nowait("execution", {"action_id": action.action_id, **detail})

        if not result.ok:
            alert = self.db.record_alert("rpc_unavailable", f"wallet execute failed for {action.action_id}: {result.error}")
            self.events.publish_nowait("alert", alert)

        return {"routed": "execute", "execution_status": status, "amount_usd": float(amount),
                "safe_tx_hash": result.safe_tx_hash, "tx_id": tx.get("tx_id")}

    # ---------------------------------------------------------------------
    def _hold(self, action: ProposedAction, decision: DecisionOutcome) -> Dict[str, Any]:
        release_at: Optional[str] = None
        if decision.verdict == Verdict.delay and decision.delay_seconds:
            from datetime import datetime, timedelta, timezone

            release_at = (datetime.now(timezone.utc) + timedelta(seconds=int(decision.delay_seconds))).isoformat()

        reason = next((r for r in decision.reasons if r.startswith("decision:")), decision.verdict.value)
        hold = self.db.enqueue_hold(
            action_id=action.action_id, agent_id=action.agent_id, verdict=decision.verdict.value,
            payload=action.model_dump(mode="json"), reason=reason,
            verify_method=decision.verify_method, delay_seconds=decision.delay_seconds, release_at=release_at,
        )
        detail = {
            "verdict": decision.verdict.value, "hold_id": hold["hold_id"], "status": hold["status"],
            "verify_method": decision.verify_method, "delay_seconds": decision.delay_seconds,
            "release_at": release_at,
        }
        self._audit("verdict", {"routing": detail}, action.action_id)
        self.events.publish_nowait("hold", {"action_id": action.action_id, **detail})
        return {"routed": "hold", "hold_id": hold["hold_id"], "status": hold["status"], "release_at": release_at}

    # ---------------------------------------------------------------------
    def _escalate(self, action: ProposedAction, decision: DecisionOutcome) -> Dict[str, Any]:
        attacker = action.counterparty() or action.agent_id or "unknown"
        reason = decision.override_reason or "risk_score_block_band"

        pattern_id: Optional[str] = None
        memory_ok = False
        try:
            entry = self.memory.write_memory(action, attacker_identifier=attacker, reason=reason)
            if entry is not None:
                pattern_id = entry.pattern_id
                memory_ok = True
        except Exception:  # noqa: BLE001 - BLOCK still stands
            memory_ok = False

        evidence = {"action_id": action.action_id, "reasons": decision.reasons, "risk_score": decision.risk_score}
        complaint_ref: Optional[str] = None
        complaint_id: Optional[str] = None
        try:
            filed = self.complaint.file_complaint(pattern_id, attacker, evidence)
            if filed:
                complaint_ref = filed.get("reference_id")
                complaint_id = filed.get("complaint_id")
        except Exception:  # noqa: BLE001
            complaint_ref = None

        self._audit(
            "complaint",
            {
                "verdict": "block_escalate", "reason": reason, "attacker_identifier": attacker,
                "pattern_id": pattern_id, "memory_written": memory_ok,
                "complaint_ref": complaint_ref, "complaint_id": complaint_id,
            },
            action.action_id,
        )
        self.events.publish_nowait(
            "escalation",
            {
                "action_id": action.action_id, "attacker_identifier": attacker, "reason": reason,
                "pattern_id": pattern_id, "memory_written": memory_ok, "complaint_ref": complaint_ref,
                "timestamp": now_iso(),
            },
        )
        if not memory_ok or complaint_ref is None:
            alert = self.db.record_alert(
                "escalation_partial",
                f"escalation for {action.action_id}: memory_written={memory_ok}, complaint_ref={complaint_ref}",
            )
            self.events.publish_nowait("alert", alert)

        return {"routed": "escalate", "pattern_id": pattern_id, "memory_written": memory_ok,
                "complaint_ref": complaint_ref}
