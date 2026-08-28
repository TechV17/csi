"""Stage 1 + Stage 2 -- the deterministic hard gates."""

from __future__ import annotations

import json

import pytest

from security.identity import IdentityRegistry
from security.policy import PolicyFloor
from shared.contracts.identity import AuthorityPolicy
from shared.contracts.proposed_action import ActionType
from tests.conftest import APPROVED_ADDRESS, BLOCKED_ADDRESS, REPO_ROOT

POLICY_PATH = REPO_ROOT / "policies" / "policy_config.json"
AGENTS_PATH = REPO_ROOT / "policies" / "agents.json"


@pytest.fixture
def floor() -> PolicyFloor:
    return PolicyFloor.from_file(POLICY_PATH)


@pytest.fixture
def registry() -> IdentityRegistry:
    return IdentityRegistry.from_file(AGENTS_PATH)


# ------------------------------------------------------------------ policy --


def test_action_within_all_limits_passes(floor, make_action):
    assert floor.check(make_action(amount_usd=50_000.0)).violated is False


def test_amount_over_single_transaction_limit_is_blocked(floor, make_action):
    decision = floor.check(make_action(amount_usd=150_000.0))
    assert decision.violated is True
    assert any("maximum single transaction" in r for r in decision.violated_rules)


def test_daily_limit_is_enforced_across_actions(floor, make_action):
    decision = floor.check(make_action(amount_usd=50_000.0), spent_today_usd=280_000.0)
    assert decision.violated is True
    assert any("daily limit" in r for r in decision.violated_rules)


def test_denylisted_counterparty_is_blocked(floor, make_action):
    decision = floor.check(make_action(to=BLOCKED_ADDRESS, counterparty_id=None))
    assert decision.violated is True
    assert any("denylist" in r for r in decision.violated_rules)


def test_draining_the_treasury_breaches_the_reserve_floor(floor, make_action):
    decision = floor.check(make_action(amount_usd=620_000.0))
    assert decision.violated is True
    assert any("reserve floor" in r for r in decision.violated_rules)


def test_paying_from_operating_cash_does_not_breach_the_reserve(floor, make_action):
    """The floor is measured on the TOTAL treasury, not the reserve bucket alone.

    Regression test: an earlier version compared against `reserve_usd` only and
    blocked every legitimate $95k settlement.
    """
    decision = floor.check(make_action(amount_usd=95_000.0))
    assert decision.violated is False, decision.violated_rules


def test_all_violations_are_reported_not_just_the_first(floor, make_action):
    decision = floor.check(make_action(amount_usd=620_000.0, to=BLOCKED_ADDRESS, counterparty_id=None))
    assert len(decision.violated_rules) >= 3


def test_unreadable_policy_config_fails_closed(tmp_path, make_action):
    """Part D-5: no readable policy means EVERY action is blocked."""
    broken = tmp_path / "broken.json"
    broken.write_text("{ this is not json", encoding="utf-8")
    decision = PolicyFloor.from_file(broken).check(make_action(amount_usd=1.0))
    assert decision.violated is True
    assert decision.config_error is True
    assert any("FAIL CLOSED" in r for r in decision.violated_rules)


def test_missing_policy_config_fails_closed(tmp_path, make_action):
    decision = PolicyFloor.from_file(tmp_path / "nope.json").check(make_action(amount_usd=1.0))
    assert decision.violated is True and decision.config_error is True


def test_disallowed_action_type_is_blocked(make_action):
    policy = AuthorityPolicy(
        max_transaction_usd=100_000, daily_limit_usd=300_000,
        allowed_action_types=[ActionType.ALLOCATE], required_reserve_usd=0,
    )
    decision = PolicyFloor(policy).check(make_action(action_type=ActionType.TRANSFER))
    assert decision.violated is True
    assert any("not permitted" in r for r in decision.violated_rules)


def test_approved_and_blocked_counterparty_helpers(floor, make_action):
    assert floor.counterparty_is_approved(make_action(to=APPROVED_ADDRESS)) is True
    assert floor.counterparty_is_blocked(make_action(to=BLOCKED_ADDRESS, counterparty_id=None)) is True


# ---------------------------------------------------------------- identity --


def test_registered_agent_is_authorised(registry, make_action):
    decision = registry.check(make_action())
    assert decision.authorized is True and decision.known_agent is True


def test_unknown_agent_is_blocked(registry, make_action):
    decision = registry.check(make_action(agent_id="not-a-real-agent"))
    assert decision.authorized is False and decision.known_agent is False
    assert any("unknown agent" in r for r in decision.reasons)


def test_agent_not_authorised_for_this_action_type_is_blocked(registry, make_action):
    """The observer agent may exist but may propose nothing."""
    decision = registry.check(make_action(agent_id="readonly-observer-01"))
    assert decision.authorized is False
    assert any("not authorised for action type" in r for r in decision.reasons)


def test_unreadable_agent_registry_fails_closed(tmp_path, make_action):
    broken = tmp_path / "agents.json"
    broken.write_text("not json at all", encoding="utf-8")
    decision = IdentityRegistry.from_file(broken).check(make_action())
    assert decision.authorized is False
    assert any("FAIL CLOSED" in r for r in decision.reasons)


def test_deactivated_agent_is_blocked(tmp_path, make_action):
    path = tmp_path / "agents.json"
    path.write_text(json.dumps({"agents": [{
        "agent_id": "treasury-agent-01", "role": "treasury_agent",
        "authorized_action_types": ["transfer"], "active": False}]}), encoding="utf-8")
    decision = IdentityRegistry.from_file(path).check(make_action())
    assert decision.authorized is False
    assert any("deactivated" in r for r in decision.reasons)
