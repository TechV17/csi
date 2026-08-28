"""Execution contracts -- how an approved action is redeemed for a transaction.

THE CENTRAL SECURITY MECHANISM OF THIS PROJECT LIVES HERE.

`/evaluate` and `/execute` are two separate HTTP calls. Without a binding
between them, an attacker (or a buggy agent) could simply skip evaluation and
POST an arbitrary action straight to `/execute`. The binding is a fingerprint:

    1. `/evaluate` hashes the action it judged and stores that hash alongside
       the verdict, as a single-use, expiring approval.
    2. `/execute` re-hashes the action it was handed and demands an exact match
       against a stored, unconsumed, unexpired, approving record.

Consequences, all of which are covered by tests:
  * An action that never went through `/evaluate` has no record  -> refused.
  * An action altered after approval hashes differently          -> refused.
  * A replayed approval is already consumed                      -> refused.
  * A stale approval is expired                                  -> refused.
  * A `block_escalate` / `verify` / `delay` verdict never approves -> refused.

Under a CONSTRAIN verdict the approved amount is deliberately SMALLER than the
requested one -- that is what constraining means. `execute()` moves
`approved_amount_usd`, never `action.amount_usd`, so the reduction is enforced
at the point where money actually moves.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field

from shared.contracts.proposed_action import ProposedAction, utc_now
from shared.contracts.verdict import Verdict


def action_fingerprint(action: ProposedAction) -> str:
    """Stable SHA-256 over the security-relevant fields of an action.

    Deliberately EXCLUDES `timestamp` and `rationale`:
      * `timestamp` would change between evaluate and execute for no security
        reason, breaking every legitimate execution.
      * `rationale` is free text the agent authored; it is judged at evaluate
        time and recorded in the audit trail, but re-wording it does not change
        which money moves where.

    Deliberately INCLUDES everything that determines the financial effect:
    who, what type, how much, to whom. Change any of those after approval and
    the fingerprint no longer matches, so the execution is refused.
    """
    payload = {
        "action_id": action.action_id,
        "agent_id": action.agent_id,
        "action_type": action.action_type.value,
        "to": action.to,
        "amount_usd": round(float(action.amount_usd), 8),
        "counterparty_id": action.counterparty_id,
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class ApprovalRecord(BaseModel):
    """A single-use permission slip minted by `/evaluate`."""

    model_config = ConfigDict(extra="forbid")

    action_id: str
    fingerprint: str
    verdict: Verdict
    approved_amount_usd: float = Field(ge=0)
    consumed: bool = False
    issued_at: datetime = Field(default_factory=utc_now)
    expires_at: datetime

    def is_expired(self, now: datetime | None = None) -> bool:
        return (now or utc_now()) >= self.expires_at


class ExecutionRefusalReason(str, Enum):
    """Every way `/execute` can say no. All of them mean: no money moves."""

    NO_APPROVAL = "no_approval_on_record"
    FINGERPRINT_MISMATCH = "action_altered_after_approval"
    ALREADY_CONSUMED = "approval_already_used"
    EXPIRED = "approval_expired"
    VERDICT_DOES_NOT_APPROVE = "verdict_does_not_permit_execution"


class ExecutionRequest(BaseModel):
    """What a caller sends to `/execute`.

    Note what is NOT here: a verdict. The caller does not get to assert that it
    was approved -- the server looks that up. A client-supplied verdict would be
    a client-supplied permission slip, which is no permission slip at all.
    """

    model_config = ConfigDict(extra="forbid")

    action: ProposedAction


class ExecutionResult(BaseModel):
    """The outcome of an execution attempt."""

    model_config = ConfigDict(extra="forbid")

    action_id: str
    executed: bool
    refusal_reason: ExecutionRefusalReason | None = None
    tx_id: str | None = None
    tx_hash: str | None = None
    amount_usd: float | None = None
    network: str | None = None
    mock: bool = True
    detail: str = ""
    timestamp: datetime = Field(default_factory=utc_now)
