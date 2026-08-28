"""Hold queue for DELAY and VERIFY verdicts (Part F, Part B).

ADAPTED FROM MEMBER 2'S IMPLEMENTATION (`security/routing.py`, `security/db.py`).

WHAT THIS ADDS
--------------
Part F's data flow shows DELAY/VERIFY producing a "hold queue entry (awaits mock
verify/timer)". Our implementation issued those verdicts correctly but only
logged them -- a held action left no durable record, and there was no way to
enumerate what was waiting or to resolve it. Member 2 built exactly that piece,
so it is adopted here rather than reinvented.

WHAT WAS DELIBERATELY *NOT* ADOPTED, AND WHY
-------------------------------------------
Member 2's `POST /execute` IS the hold-release endpoint: it takes
`{action_id, confirmed, force}` and, on success, proceeds to execution.

Our `/execute` is something else entirely -- it redeems a single-use,
fingerprint-bound, expiring approval minted by `/evaluate`. Adopting M2's shape
would have removed:

  * the action fingerprint (so a released hold could execute a DIFFERENT action
    than the one that was judged),
  * single-use consumption (replay),
  * approval expiry.

M2 has no equivalent of any of those -- there is no fingerprint, no `consumed`
flag and no TTL anywhere in its security package. So the hold queue is added
BESIDE our execution gate, never in place of it.

RELEASING A HOLD DOES NOT EXECUTE ANYTHING
------------------------------------------
`release()` marks the hold resolved and returns the recorded action so the
caller can RE-SUBMIT it through `/evaluate`. It cannot mint an approval, and it
has no reference to an executor. A released action is re-judged from scratch --
conditions may have changed, and a hold that has been sitting for five minutes
is exactly the case where re-judging matters.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import Enum
from typing import Any
from uuid import uuid4

from security.db import Database
from shared.contracts.proposed_action import ProposedAction, utc_now
from shared.contracts.verdict import Verdict, VerdictType

log = logging.getLogger(__name__)

HOLD_SCHEMA = """
CREATE TABLE IF NOT EXISTS hold_queue (
    hold_id       TEXT PRIMARY KEY,
    action_id     TEXT NOT NULL,
    agent_id      TEXT,
    verdict       TEXT NOT NULL,
    status        TEXT NOT NULL,
    payload       TEXT NOT NULL,
    reason        TEXT,
    verify_method TEXT,
    delay_seconds INTEGER,
    created_at    TEXT NOT NULL,
    release_at    TEXT,
    resolved_at   TEXT
);
CREATE INDEX IF NOT EXISTS idx_hold_action ON hold_queue(action_id);
CREATE INDEX IF NOT EXISTS idx_hold_status ON hold_queue(status);

CREATE TABLE IF NOT EXISTS alerts (
    alert_id  TEXT PRIMARY KEY,
    type      TEXT NOT NULL,
    detail    TEXT NOT NULL,
    timestamp TEXT NOT NULL
);
"""


class HoldStatus(str, Enum):
    PENDING = "pending"
    RELEASED = "released"
    CANCELLED = "cancelled"
    EXPIRED = "expired"


class ReleaseRefusal(str, Enum):
    """Every way a release can be refused. None of them move money."""

    UNKNOWN_ACTION = "unknown_action"
    NO_ACTIVE_HOLD = "no_active_hold"
    DELAY_NOT_ELAPSED = "delay_not_elapsed"
    VERIFICATION_REQUIRED = "verification_required"


@dataclass(frozen=True)
class ReleaseResult:
    ok: bool
    action_id: str
    hold_id: str | None = None
    refusal: ReleaseRefusal | None = None
    detail: str = ""
    #: The recorded action, for RE-SUBMISSION through /evaluate. Never an approval.
    action: ProposedAction | None = None


class HoldQueue:
    """Durable record of actions the security layer held rather than approved."""

    def __init__(self, db: Database) -> None:
        self._db = db
        self._db.executescript(HOLD_SCHEMA)

    # ------------------------------------------------------------ enqueue --

    def enqueue(self, action: ProposedAction, verdict: Verdict) -> dict[str, Any] | None:
        """Record a DELAY/VERIFY hold. Returns None for any other verdict.

        EXECUTE and CONSTRAIN are approvals and belong to the execution gate.
        BLOCK+ESCALATE is terminal -- nothing to wait for.
        """
        if verdict.verdict not in (VerdictType.DELAY, VerdictType.VERIFY):
            return None

        release_at = None
        if verdict.verdict is VerdictType.DELAY and verdict.delay_seconds:
            release_at = (utc_now() + timedelta(seconds=verdict.delay_seconds)).isoformat()

        hold_id = f"hold_{uuid4().hex[:12]}"
        self._db.execute(
            "INSERT INTO hold_queue (hold_id, action_id, agent_id, verdict, status, payload, "
            "reason, verify_method, delay_seconds, created_at, release_at, resolved_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,NULL)",
            (
                hold_id, action.action_id, action.agent_id, verdict.verdict.value,
                HoldStatus.PENDING.value, action.model_dump_json(),
                "; ".join(verdict.reasons[:3]), verdict.verify_method,
                verdict.delay_seconds, utc_now().isoformat(), release_at,
            ),
        )
        log.info("held %s as %s (hold %s)", action.action_id, verdict.verdict.value, hold_id)
        return {
            "hold_id": hold_id,
            "action_id": action.action_id,
            "verdict": verdict.verdict.value,
            "release_at": release_at,
            "verify_method": verdict.verify_method,
        }

    # ------------------------------------------------------------- query --

    def active(self, action_id: str) -> dict[str, Any] | None:
        return self._db.query_one(
            "SELECT * FROM hold_queue WHERE action_id=? AND resolved_at IS NULL "
            "ORDER BY rowid DESC LIMIT 1",
            (action_id,),
        )

    def list(self, limit: int = 100, pending_only: bool = False) -> list[dict[str, Any]]:
        sql = "SELECT * FROM hold_queue"
        if pending_only:
            sql += " WHERE resolved_at IS NULL"
        rows = self._db.query(sql + " ORDER BY rowid DESC LIMIT ?", (limit,))
        for r in rows:
            r.pop("payload", None)  # the full action is available via /audit
        return rows

    # ----------------------------------------------------------- release --

    def release(self, action_id: str, *, confirmed: bool = False,
                now: datetime | None = None) -> ReleaseResult:
        """Resolve a hold and hand back the action for RE-EVALUATION.

        This never approves anything. The returned action must be re-submitted
        to `/evaluate`, which judges it again from scratch.
        """
        now = now or utc_now()
        row = self.active(action_id)
        if row is None:
            return ReleaseResult(
                ok=False, action_id=action_id, refusal=ReleaseRefusal.NO_ACTIVE_HOLD,
                detail=f"no unresolved hold for action {action_id}",
            )

        verdict = row["verdict"]
        if verdict == VerdictType.VERIFY.value and not confirmed:
            return ReleaseResult(
                ok=False, action_id=action_id, hold_id=row["hold_id"],
                refusal=ReleaseRefusal.VERIFICATION_REQUIRED,
                detail=(
                    f"this hold requires explicit confirmation via "
                    f"'{row['verify_method']}'; re-send with confirmed=true"
                ),
            )

        if verdict == VerdictType.DELAY.value and row.get("release_at"):
            try:
                release_at = datetime.fromisoformat(str(row["release_at"]))
            except ValueError:
                release_at = None
            if release_at is not None and now < release_at:
                remaining = (release_at - now).total_seconds()
                return ReleaseResult(
                    ok=False, action_id=action_id, hold_id=row["hold_id"],
                    refusal=ReleaseRefusal.DELAY_NOT_ELAPSED,
                    detail=f"{remaining:.0f}s of the delay remain",
                )

        try:
            action = ProposedAction.model_validate_json(row["payload"])
        except Exception as exc:  # noqa: BLE001
            return ReleaseResult(
                ok=False, action_id=action_id, hold_id=row["hold_id"],
                refusal=ReleaseRefusal.UNKNOWN_ACTION,
                detail=f"stored action failed validation: {exc}",
            )

        self._db.execute(
            "UPDATE hold_queue SET status=?, resolved_at=? WHERE hold_id=?",
            (HoldStatus.RELEASED.value, now.isoformat(), row["hold_id"]),
        )
        return ReleaseResult(
            ok=True, action_id=action_id, hold_id=row["hold_id"], action=action,
            detail=(
                "hold released. The action must now be re-submitted to /evaluate -- "
                "releasing a hold does not approve or execute anything."
            ),
        )

    def cancel(self, action_id: str, reason: str = "cancelled") -> bool:
        row = self.active(action_id)
        if row is None:
            return False
        self._db.execute(
            "UPDATE hold_queue SET status=?, resolved_at=?, reason=? WHERE hold_id=?",
            (HoldStatus.CANCELLED.value, utc_now().isoformat(), reason, row["hold_id"]),
        )
        return True

    def pending_count(self) -> int:
        row = self._db.query_one(
            "SELECT COUNT(*) AS n FROM hold_queue WHERE resolved_at IS NULL"
        )
        return int(row["n"]) if row else 0
