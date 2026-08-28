from __future__ import annotations

from security.policy import check_policy
from shared.contracts import ProposedAction

from .conftest import ADDR_BLOCKED, ADDR_UNKNOWN, make_action


def _action(**kw) -> ProposedAction:
    return ProposedAction.model_validate(make_action(**kw))


def test_within_limits_not_violated(components):
    policy, err = components["config"].policy()
    res = check_policy(_action(amount_usd=20000), policy, err, daily_spent_usd=0.0)
    assert res.violated is False
    assert any("within max_transaction_usd" in r for r in res.reasons)


def test_over_max_transaction_is_violation(components):
    policy, err = components["config"].policy()
    res = check_policy(_action(amount_usd=150000), policy, err, daily_spent_usd=0.0)
    assert res.violated is True
    assert "max_transaction_usd_exceeded" in res.violated_rules


def test_daily_limit_exceeded_is_violation(components):
    policy, err = components["config"].policy()
    res = check_policy(_action(amount_usd=90000), policy, err, daily_spent_usd=250000.0)
    assert res.violated is True
    assert "daily_limit_usd_exceeded" in res.violated_rules


def test_blocked_counterparty_is_violation(components):
    policy, err = components["config"].policy()
    res = check_policy(
        _action(to=ADDR_BLOCKED, counterparty_id=ADDR_BLOCKED),
        policy,
        err,
        daily_spent_usd=0.0,
    )
    assert res.violated is True
    assert "blocked_counterparty" in res.violated_rules


def test_unknown_but_not_blocked_counterparty_is_not_a_policy_violation(components):
    policy, err = components["config"].policy()
    res = check_policy(
        _action(counterparty_known=False, to=ADDR_UNKNOWN,
                counterparty_id=ADDR_UNKNOWN, amount_usd=50000),
        policy, err, daily_spent_usd=0.0,
    )
    assert res.violated is False  # -> should flow to VERIFY, not BLOCK


def test_policy_config_unavailable_fails_closed():
    res = check_policy(_action(), None, "policy_config load failed", daily_spent_usd=0.0)
    assert res.violated is True
    assert res.config_error is True
    assert "policy_config_unavailable" in res.violated_rules
