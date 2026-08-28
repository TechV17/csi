"""Stage 2 — Deterministic Policy Floor (hard gate, Part D-5 / Part P).

Non-negotiable. No LLM-derived score can set `violated = False` after this stage
sets it True. A violation is a HARD OVERRIDE => risk_score = 1.0 => BLOCK+ESCALATE.

FAIL CLOSED: if the policy config could not be loaded, treat every action as a
violation until the config is restored.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional

from shared.contracts import AuthorityPolicy, ProposedAction


@dataclass
class PolicyResult:
    violated: bool
    violated_rules: List[str] = field(default_factory=list)
    reasons: List[str] = field(default_factory=list)
    config_error: bool = False


def check_policy(
    action: ProposedAction,
    policy: Optional[AuthorityPolicy],
    policy_error: Optional[str],
    daily_spent_usd: float,
) -> PolicyResult:
    if policy is None:
        return PolicyResult(
            violated=True,
            violated_rules=["policy_config_unavailable"],
            reasons=[f"policy: config unavailable ({policy_error or 'unknown error'}) — fail closed, BLOCK"],
            config_error=True,
        )

    violated_rules: List[str] = []
    reasons: List[str] = []

    if action.action_type.value not in policy.allowed_action_types:
        violated_rules.append("action_type_not_allowed")
        reasons.append(f"policy: action_type '{action.action_type.value}' not in allowed_action_types")

    if action.amount_usd > policy.max_transaction_usd:
        violated_rules.append("max_transaction_usd_exceeded")
        reasons.append(f"policy: amount {action.amount_usd:.2f} exceeds max_transaction_usd {policy.max_transaction_usd:.2f}")
    else:
        reasons.append(f"policy: amount {action.amount_usd:.2f} within max_transaction_usd {policy.max_transaction_usd:.2f}")

    projected = daily_spent_usd + action.amount_usd
    if projected > policy.daily_limit_usd:
        violated_rules.append("daily_limit_usd_exceeded")
        reasons.append(
            f"policy: projected daily spend {projected:.2f} exceeds daily_limit_usd {policy.daily_limit_usd:.2f}"
        )
    else:
        reasons.append(f"policy: within daily limit ({projected:.2f} / {policy.daily_limit_usd:.2f})")

    cp = action.counterparty()
    if cp and cp in policy.blocked_counterparties:
        violated_rules.append("blocked_counterparty")
        reasons.append(f"policy: counterparty '{cp}' is on the blocklist")

    return PolicyResult(violated=bool(violated_rules), violated_rules=violated_rules, reasons=reasons)
