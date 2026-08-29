"""The gate between an approval and a transaction.

`/evaluate` mints an approval; `/execute` redeems it. Nothing else can create
one, and each is valid exactly once, only for the exact action that was judged,
and only for a limited time.

This closes the bypass that would otherwise make the whole architecture
decorative: without it, `POST /execute` with a handcrafted body would move money
having never been evaluated.
"""

from __future__ import annotations

import logging
import threading
from datetime import timedelta

from shared.contracts.execution import (
    ApprovalRecord,
    ExecutionRefusalReason,
    action_fingerprint,
)
from shared.contracts.proposed_action import ProposedAction, utc_now
from shared.contracts.verdict import Verdict

log = logging.getLogger(__name__)


class ExecutionGate:
    """Single-use, expiring, fingerprint-bound approvals."""

    def __init__(self, ttl_seconds: int = 300) -> None:
        self._records: dict[str, ApprovalRecord] = {}
        self._lock = threading.RLock()
        self.ttl_seconds = ttl_seconds

    # ------------------------------------------------------------- issue --

    def issue(self, action: ProposedAction, verdict: Verdict) -> ApprovalRecord | None:
        """Mint an approval, but only for a verdict that actually approves.

        Returns None for block/verify/delay. Recording an approval for a
        non-approving verdict would defeat the point of having verdicts.
        """
        if not verdict.approves_execution:
            return None

        record = ApprovalRecord(
            action_id=action.action_id,
            fingerprint=action_fingerprint(action),
            verdict=verdict,
            approved_amount_usd=verdict.effective_amount_usd(action.amount_usd),
            expires_at=utc_now() + timedelta(seconds=self.ttl_seconds),
        )
        with self._lock:
            self._records[action.action_id] = record
        log.info(
            "approval issued for %s (%s, $%.2f)",
            action.action_id,
            verdict.verdict.value,
            record.approved_amount_usd,
        )
        return record

    # ------------------------------------------------------------ redeem --

    def redeem(
        self, action: ProposedAction
    ) -> tuple[ApprovalRecord | None, ExecutionRefusalReason | None]:
        """Validate and consume an approval. Every failure means: no execution."""
        with self._lock:
            record = self._records.get(action.action_id)

            if record is None:
                log.warning(
                    "EXECUTION REFUSED for %s: no approval on record -- this action never "
                    "passed through /evaluate",
                    action.action_id,
                )
                return None, ExecutionRefusalReason.NO_APPROVAL

            if record.consumed:
                log.warning("EXECUTION REFUSED for %s: approval already used", action.action_id)
                return record, ExecutionRefusalReason.ALREADY_CONSUMED

            if record.is_expired():
                log.warning("EXECUTION REFUSED for %s: approval expired", action.action_id)
                return record, ExecutionRefusalReason.EXPIRED

            if action_fingerprint(action) != record.fingerprint:
                log.warning(
                    "EXECUTION REFUSED for %s: action was altered after approval",
                    action.action_id,
                )
                return record, ExecutionRefusalReason.FINGERPRINT_MISMATCH

            if not record.verdict.approves_execution:
                # Defensive: `issue()` already prevents this. Kept because the
                # cost of the check is nil and the cost of being wrong is money.
                return record, ExecutionRefusalReason.VERDICT_DOES_NOT_APPROVE

            # NOTE: we deliberately do NOT compare action.amount_usd against
            # record.approved_amount_usd here. Under a CONSTRAIN verdict the
            # requested amount is LARGER than the approved amount by design --
            # that is what "constrain" means. The fingerprint already binds the
            # requested amount to what was judged, and execute() moves
            # record.approved_amount_usd rather than the requested figure, so
            # the reduction is enforced where the money actually moves.

            record.consumed = True
            self._records[action.action_id] = record
            return record, None

    # ------------------------------------------------------------- admin --

    def peek(self, action_id: str) -> ApprovalRecord | None:
        with self._lock:
            return self._records.get(action_id)

    def purge_expired(self) -> int:
        with self._lock:
            expired = [k for k, v in self._records.items() if v.is_expired()]
            for k in expired:
                del self._records[k]
        return len(expired)

    def pending_count(self) -> int:
        with self._lock:
            return sum(1 for r in self._records.values() if not r.consumed and not r.is_expired())

    def clear(self) -> int:
        """Discard every outstanding approval. Returns how many were dropped.

        SAFE BY CONSTRUCTION: this only ever REMOVES approvals. An action whose
        approval is discarded can no longer be executed until it is evaluated
        and approved again, so the worst outcome is a refused execution -- never
        an unapproved one. Used by the demo reset control.
        """
        with self._lock:
            dropped = len(self._records)
            self._records.clear()
        return dropped
