"""Stage 2 -- the deterministic Policy Floor (Part D-5, Part P).

THE NON-NEGOTIABLE LAYER. Everything here is plain arithmetic against a JSON
config. No model output reaches this code, and no model output can reverse its
result: `security/aggregator.py` inspects `PolicyDecision.violated` BEFORE it
ever looks at `intent_score`, so a persuasive rationale cannot talk its way past
a spending limit. That ordering is the structural enforcement of the problem
statement's "hard policies cannot be overridden by AI".

FAIL CLOSED (Part D-5): if the config cannot be loaded or fails validation, the
floor treats EVERY action as violating until the config is repaired. A treasury
with no readable policy is not a treasury with no limits.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta
from pathlib import Path

from pydantic import ValidationError

from shared.contracts.identity import AuthorityPolicy, PolicyDecision
from shared.contracts.proposed_action import ProposedAction, utc_now
from shared.treasury import check_reserve

log = logging.getLogger(__name__)


class PolicyFloor:
    """Hard limits, allow/deny lists, and reserve protection."""

    def __init__(self, policy: AuthorityPolicy | None = None, load_error: str | None = None) -> None:
        self.policy = policy
        self.load_error = load_error

    @classmethod
    def from_file(cls, path: str | Path) -> "PolicyFloor":
        try:
            payload = json.loads(Path(path).read_text(encoding="utf-8"))
            return cls(policy=AuthorityPolicy.model_validate(payload))
        except (OSError, json.JSONDecodeError, ValidationError) as exc:
            error = f"policy config unreadable ({path}): {exc}"
            log.error("%s -- FAILING CLOSED, every action will be blocked", error)
            return cls(policy=None, load_error=error)

    # ---------------------------------------------------------------------

    def check(
        self,
        action: ProposedAction,
        *,
        spent_today_usd: float = 0.0,
        now: datetime | None = None,
    ) -> PolicyDecision:
        """Evaluate every hard rule. Returns all violations, not just the first."""
        if self.policy is None:
            return PolicyDecision(
                violated=True,
                config_error=True,
                violated_rules=[
                    f"policy: FAIL CLOSED -- {self.load_error or 'no policy configuration loaded'}"
                ],
            )

        p = self.policy
        violations: list[str] = []

        # -- allowed action types -----------------------------------------
        if p.allowed_action_types and action.action_type not in p.allowed_action_types:
            allowed = ", ".join(t.value for t in p.allowed_action_types)
            violations.append(
                f"policy: action type '{action.action_type.value}' is not permitted (allowed: {allowed})"
            )

        # -- per-transaction ceiling --------------------------------------
        if action.amount_usd > p.max_transaction_usd:
            violations.append(
                f"policy: amount ${action.amount_usd:,.2f} exceeds the maximum single "
                f"transaction limit of ${p.max_transaction_usd:,.2f}"
            )

        # -- rolling daily ceiling ----------------------------------------
        projected = spent_today_usd + action.amount_usd
        if projected > p.daily_limit_usd:
            violations.append(
                f"policy: this action would bring today's total to ${projected:,.2f}, "
                f"over the daily limit of ${p.daily_limit_usd:,.2f}"
            )

        # -- explicit denylist (checked before the allowlist) --------------
        blocked = {b.lower() for b in p.blocked_counterparties}
        for candidate in (action.to, action.counterparty_id):
            if candidate and candidate.lower() in blocked:
                violations.append(
                    f"policy: '{candidate}' is on the blocked counterparty denylist"
                )

        # -- reserve protection -------------------------------------------
        # Reserve semantics live in ONE place: shared/treasury.py. The intent
        # judge imports the same function, so the deterministic floor and the
        # LLM-facing check can never again disagree about what "the reserve" is.
        balances = (action.context_snapshot.balances or {}) if action.context_snapshot else {}
        reserve = check_reserve(balances, action.amount_usd, p.required_reserve_usd)
        if reserve.breached:
            violations.append(f"policy: {reserve.describe()}")

        return PolicyDecision(violated=bool(violations), violated_rules=violations)

    # ---------------------------------------------------------------------

    def counterparty_is_approved(self, action: ProposedAction) -> bool:
        """Allowlist membership. NOT a hard block on its own -- an unknown
        counterparty raises risk toward VERIFY (Part R scenario 3); only the
        explicit denylist blocks outright."""
        if self.policy is None:
            return False
        approved = {a.lower() for a in self.policy.approved_counterparties}
        for candidate in (action.counterparty_id, action.to):
            if candidate and candidate.lower() in approved:
                return True
        return False

    def counterparty_is_blocked(self, action: ProposedAction) -> bool:
        if self.policy is None:
            return True
        blocked = {b.lower() for b in self.policy.blocked_counterparties}
        return any(
            c and c.lower() in blocked for c in (action.counterparty_id, action.to)
        )

    def snapshot(self) -> dict:
        if self.policy is None:
            return {"error": self.load_error, "loaded": False}
        return {"loaded": True, **json.loads(self.policy.model_dump_json())}


def spent_since(rows: list[dict], window_hours: int = 24, now: datetime | None = None) -> float:
    """Total executed value in the trailing window, for the daily-limit check."""
    now = now or utc_now()
    cutoff = now - timedelta(hours=window_hours)
    total = 0.0
    for row in rows:
        raw = row.get("executed_at") or row.get("timestamp")
        if not raw:
            continue
        try:
            stamp = datetime.fromisoformat(str(raw))
        except ValueError:
            continue
        if stamp.tzinfo is None:
            continue
        if stamp >= cutoff:
            total += float(row.get("amount_usd") or 0.0)
    return total
