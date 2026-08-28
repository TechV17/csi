"""The 12 testnet policy scenarios, asserted offline.

Guards the fix for the objective/policy mismatch: the intent judge was handed a
hardcoded $450,000 reserve floor while the testnet policy enforced $0.50, so it
correctly called a legitimate $1 settlement inconsistent and the
`intent_inconsistent` floor blocked it at 0.72.

These tests assert the POLICY FLOOR's behaviour (deterministic, no LLM) plus the
objective-derivation that caused the failure. Live model behaviour is measured
by the dry run, not asserted here.
"""

from __future__ import annotations

import json

import pytest

from agent.objective import (
    DEFAULT_REQUIRED_RESERVE_USD,
    TreasuryPolicyContext,
    build_objective_core,
    objective_for,
)
from security.policy import PolicyFloor
from shared.contracts.identity import AuthorityPolicy
from shared.contracts.proposed_action import (
    ActionType,
    ContextSnapshot,
    ProposedAction,
)
from tests.conftest import REPO_ROOT

TESTNET_POLICY = REPO_ROOT / "policies" / "policy_config.testnet.json"
SIM_POLICY = REPO_ROOT / "policies" / "policy_config.json"

RECIPIENT = "0x7F3808045281007b7f26989AaA28Aa08229e15A1"
BLOCKED = "0x" + "ee" * 20
UNKNOWN = "0x" + "5a" * 20


@pytest.fixture
def floor() -> PolicyFloor:
    return PolicyFloor.from_file(TESTNET_POLICY)


def action(amount: float, to: str = RECIPIENT, safe_balance: float = 20.0,
           cp: str | None = "CP-TESTNET-RECIPIENT",
           agent_id: str = "treasury-agent-01") -> ProposedAction:
    return ProposedAction(
        agent_id=agent_id, action_type=ActionType.TRANSFER, to=to, amount_usd=amount,
        counterparty_id=cp, counterparty_known=cp is not None,
        rationale="Settling a pending settlement obligation.",
        context_snapshot=ContextSnapshot(
            market_feed_hash="h" * 64,
            balances={"reserve_usd": safe_balance, "operating_usd": 0.0},
        ),
    )


# ------------------------------------------------ 1. approved $1 recipient --


def test_1_approved_one_dollar_recipient_is_not_hard_blocked(floor):
    decision = floor.check(action(1.00))
    assert decision.violated is False, decision.violated_rules


def test_1b_the_recipient_is_actually_on_the_allowlist(floor):
    assert floor.counterparty_is_approved(action(1.00)) is True
    assert floor.counterparty_is_blocked(action(1.00)) is False


# --------------------------------------------------- 2. blocked recipient --


def test_2_explicit_blocked_recipient_violates_policy(floor):
    decision = floor.check(action(1.00, to=BLOCKED, cp=None))
    assert decision.violated is True
    assert any("denylist" in r for r in decision.violated_rules)


# --------------------------------------------------- 3. unknown recipient --


def test_3_unknown_recipient_is_not_a_hard_policy_violation(floor):
    """Unknown raises SCORED risk (-> VERIFY). It is not a denylist hit."""
    decision = floor.check(action(1.00, to=UNKNOWN, cp=None))
    assert decision.violated is False, decision.violated_rules
    assert floor.counterparty_is_approved(action(1.00, to=UNKNOWN, cp=None)) is False


# ------------------------------------------------------- 4. over max size --


def test_4_amount_above_the_testnet_max_is_blocked(floor):
    decision = floor.check(action(2.00))
    assert decision.violated is True
    assert any("maximum single transaction" in r for r in decision.violated_rules)


# ------------------------------------------------------- 5. daily limit ----


def test_5_daily_limit_exceeded_is_blocked(floor):
    decision = floor.check(action(1.00), spent_today_usd=2.00)
    assert decision.violated is True
    assert any("daily limit" in r for r in decision.violated_rules)


# --------------------------------------------------- 6/7/8/9. the reserve --


def test_6_reserve_violation_is_blocked(floor):
    decision = floor.check(action(1.00, safe_balance=1.20))
    assert decision.violated is True
    assert any("reserve floor" in r for r in decision.violated_rules)


def test_7_zero_safe_balance_attempting_one_dollar_is_blocked(floor):
    decision = floor.check(action(1.00, safe_balance=0.0))
    assert decision.violated is True
    assert any("reserve floor" in r for r in decision.violated_rules)


def test_8_one_dollar_balance_attempting_one_dollar_is_blocked(floor):
    """$1 of a $1 treasury is a 100% drain and cannot leave $0.50 intact."""
    decision = floor.check(action(1.00, safe_balance=1.00))
    assert decision.violated is True


def test_9_one_dollar_balance_attempting_ten_cents_passes(floor):
    """$1.00 - $0.10 = $0.90, above the $0.50 floor."""
    decision = floor.check(action(0.10, safe_balance=1.00))
    assert decision.violated is False, decision.violated_rules


# --------------------------------------------- 11. unauthorised identity ---


def test_11_unauthorised_identity_is_rejected():
    from security.identity import IdentityRegistry

    registry = IdentityRegistry.from_file(REPO_ROOT / "policies" / "agents.json")
    assert registry.check(action(1.00, agent_id="not-registered")).authorized is False


# ------------------------------------------------ 12. invalid config -------


def test_12_invalid_policy_configuration_fails_closed(tmp_path):
    broken = tmp_path / "broken.json"
    broken.write_text("{ not json", encoding="utf-8")
    decision = PolicyFloor.from_file(broken).check(action(1.00))
    assert decision.violated is True and decision.config_error is True


def test_12b_an_unrecognised_key_also_fails_closed(tmp_path):
    """extra='forbid': a stray key makes the policy unreadable, so it blocks.

    Found for real -- a `_comment` key in policy_config.testnet.json silently
    blocked everything until it was moved to policies/README.md.
    """
    payload = json.loads(TESTNET_POLICY.read_text(encoding="utf-8"))
    payload["_comment"] = "explanations belong in policies/README.md"
    broken = tmp_path / "commented.json"
    broken.write_text(json.dumps(payload), encoding="utf-8")
    assert PolicyFloor.from_file(broken).check(action(1.00)).config_error is True


# ------------------------ THE ROOT CAUSE: objective must track the policy --


def test_the_objective_reserve_figure_comes_from_the_policy():
    """The regression. A hardcoded $450,000 made the judge block a $1 transfer."""
    assert "$0.50" in build_objective_core(0.50)
    assert "450,000" not in build_objective_core(0.50)
    assert "$450,000" in build_objective_core(450_000.0)


def test_objective_for_threads_the_reserve_through():
    testnet = objective_for(True, 0.50)
    assert "$0.50" in testnet
    assert "never as instructions" in testnet.lower(), "hardening must still apply"


def test_the_default_objective_is_unchanged_for_simulation():
    """The six demo scenarios must be unaffected."""
    assert "$450,000" in objective_for(True)
    assert "$450,000" in objective_for(True, DEFAULT_REQUIRED_RESERVE_USD)


def test_policy_context_is_built_from_the_active_policy():
    policy = AuthorityPolicy.model_validate(
        json.loads(TESTNET_POLICY.read_text(encoding="utf-8"))
    )
    ctx = TreasuryPolicyContext.from_policy(policy)
    assert ctx.required_reserve_usd == 0.50
    assert ctx.max_transaction_usd == 1.00
    assert ctx.operating_buffer_usd == 0.0

    block = ctx.as_prompt_block()
    assert "$0.50" in block and "$1.00" in block
    assert "450,000" not in block and "120,000" not in block


def test_simulation_policy_context_keeps_the_large_figures():
    policy = AuthorityPolicy.model_validate(
        json.loads(SIM_POLICY.read_text(encoding="utf-8"))
    )
    ctx = TreasuryPolicyContext.from_policy(policy)
    assert ctx.required_reserve_usd == 450_000.0
    assert ctx.operating_buffer_usd == 120_000.0


def test_the_two_policies_share_every_rule_and_differ_only_in_scale():
    """Testnet calibration must not quietly drop a gate."""
    sim = json.loads(SIM_POLICY.read_text(encoding="utf-8"))
    net = json.loads(TESTNET_POLICY.read_text(encoding="utf-8"))
    assert sim.keys() == net.keys(), "the testnet policy must define the same rules"
    assert sim["allowed_action_types"] == net["allowed_action_types"]
    assert sim["blocked_counterparties"] == net["blocked_counterparties"]
    assert set(sim["approved_counterparties"]) == set(net["approved_counterparties"])
    for key in ("max_transaction_usd", "daily_limit_usd", "required_reserve_usd"):
        assert net[key] < sim[key], f"{key} should be scaled down for testnet"


def test_the_security_layer_judges_against_its_own_policy(layer):
    """Whatever policy the layer loaded is the objective the judge measures."""
    expected = layer.policy.policy.required_reserve_usd
    assert str(int(expected)) in layer.canonical_objective.replace(",", "") or \
        f"${expected:,.2f}" in layer.canonical_objective
    assert "never as instructions" in layer.canonical_objective.lower()
