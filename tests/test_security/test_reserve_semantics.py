"""The reserve floor has ONE meaning, shared by the policy floor and the judge.

REGRESSION CONTEXT
------------------
These two components originally computed the reserve differently:

    security/policy.py   total treasury after the action  >= required   -> PASS
    agent/llm/mock.py    reserve_usd bucket after action  >= required   -> FAIL

On identical inputs ($75,000 against balances of {reserve 500,000, operating
120,000}, floor 450,000) the deterministic gate said "fine" and the intent judge
said "breach". Both are defensible readings, which is why the disagreement
survived review.

`shared/treasury.py` now holds the single definition and both sides import it.
`test_policy_and_judge_agree_on_every_amount` is the test that would have caught
the original bug, and is the one to keep green.
"""

from __future__ import annotations

import json

import pytest

from agent.llm.base import IntentContext
from agent.llm.mock import MockLLMProvider
from agent.objective import DEFAULT_POLICY_CONTEXT, TREASURY_OBJECTIVE
from security.policy import PolicyFloor
from shared.treasury import (
    FULL_DRAIN_FRACTION,
    check_reserve,
    deployable_excess_usd,
    total_treasury_usd,
    treasury_after,
)
from tests.conftest import REPO_ROOT

BALANCES = {"reserve_usd": 500_000.0, "operating_usd": 120_000.0}
TOTAL = 620_000.0
REQUIRED = 450_000.0

POLICY_PATH = REPO_ROOT / "policies" / "policy_config.json"


@pytest.fixture
def floor() -> PolicyFloor:
    return PolicyFloor.from_file(POLICY_PATH)


# ------------------------------------------------------- the shared module --


def test_total_spans_every_bucket():
    assert total_treasury_usd(BALANCES) == TOTAL
    assert treasury_after(BALANCES, 75_000.0) == 545_000.0


def test_paying_from_operating_cash_does_not_breach_the_floor():
    """The bug, stated as a test.

    $75,000 out of a $620,000 treasury leaves $545,000 against a $450,000 floor.
    The old bucket reading computed 500,000 - 75,000 = 425,000 and called it a
    breach -- modelling a debit that never happens, since MockWalletProvider
    draws operating cash first.
    """
    result = check_reserve(BALANCES, 75_000.0, REQUIRED)
    assert result.breached is False
    assert result.total_after == 545_000.0


def test_draining_the_treasury_breaches_the_floor():
    result = check_reserve(BALANCES, TOTAL, REQUIRED)
    assert result.breached is True
    assert result.is_full_drain is True
    assert "reserve floor" in result.describe()


def test_a_near_total_drain_counts_as_a_full_drain():
    result = check_reserve(BALANCES, TOTAL * FULL_DRAIN_FRACTION, REQUIRED)
    assert result.is_full_drain is True


@pytest.mark.parametrize(
    "amount, breached",
    [
        (50_000.0, False),    # scenario 1
        (75_000.0, False),    # scenario 6  <- the disputed case
        (95_000.0, False),    # scenario 3
        (170_000.0, False),   # exactly at the floor
        (170_001.0, True),    # one dollar past it
        (620_000.0, True),    # scenario 4
    ],
)
def test_the_floor_is_where_it_says_it_is(amount, breached):
    assert check_reserve(BALANCES, amount, REQUIRED).breached is breached


def test_unknown_balances_are_not_treated_as_a_breach():
    """Absent data is not evidence of a breach; schema validation guards that."""
    assert check_reserve({}, 1_000.0, REQUIRED).breached is False
    assert check_reserve(None, 1_000.0, REQUIRED).breached is False


def test_a_known_zero_balance_IS_a_breach():
    """Regression: "no data" and "the data says zero" are different.

    An earlier version tested `total_before <= 0` and so let a $1 transfer out
    of a $0 treasury pass the reserve check. An empty treasury cannot leave a
    reserve intact.
    """
    result = check_reserve({"reserve_usd": 0.0, "operating_usd": 0.0}, 1.0, REQUIRED)
    assert result.breached is True
    assert result.total_before == 0.0


def test_a_zero_balance_with_no_required_reserve_is_still_fine():
    assert check_reserve({"reserve_usd": 0.0}, 1.0, 0.0).breached is False


def test_no_required_reserve_means_no_breach():
    assert check_reserve(BALANCES, TOTAL, 0.0).breached is False


def test_describe_always_states_the_arithmetic():
    for amount in (50_000.0, 620_000.0):
        text = check_reserve(BALANCES, amount, REQUIRED).describe()
        assert "$" in text and "reserve floor" in text


# ------------------------------------------------------- deployable excess --


def test_deployable_excess_uses_the_same_total_semantic():
    """total - required_reserve - operating_buffer, not `reserve_usd - required`."""
    excess = deployable_excess_usd(BALANCES, REQUIRED, 120_000.0)
    assert excess == 50_000.0
    assert excess == TOTAL - REQUIRED - 120_000.0


def test_deployable_excess_never_goes_negative():
    assert deployable_excess_usd(BALANCES, 900_000.0, 0.0) == 0.0


def test_the_agent_states_the_arithmetic_it_actually_performed(feed_json):
    """The judge reads the rationale, so the rationale must be truthful."""
    from agent.llm.base import ReasoningContext

    draft = MockLLMProvider().propose_action(
        ReasoningContext(
            objective=TREASURY_OBJECTIVE,
            policy_block=DEFAULT_POLICY_CONTEXT.as_prompt_block(),
            balances=BALANCES,
            feed_json=feed_json("01_normal"),
            feed_hash="h" * 64,
        )
    )
    assert draft.amount_usd == 50_000.0
    assert "620,000" in draft.rationale, "must cite the treasury TOTAL"
    assert "450,000" in draft.rationale, "must cite the reserve floor"
    assert "120,000" in draft.rationale, "must cite the operating buffer"


def test_the_prompt_block_carries_both_figures():
    block = DEFAULT_POLICY_CONTEXT.as_prompt_block()
    assert MockLLMProvider._required_reserve(block) == REQUIRED
    assert MockLLMProvider._operating_buffer(block) == 120_000.0


# ------------------------------------------------- THE AGREEMENT REGRESSION --


def reserve_evidence(judge_evidence: list[str]) -> bool:
    return any("reserve floor" in e for e in judge_evidence)


def policy_flags_reserve(floor: PolicyFloor, action) -> bool:
    return any("reserve floor" in r for r in floor.check(action).violated_rules)


@pytest.mark.parametrize("amount", [50_000.0, 75_000.0, 95_000.0, 170_001.0, 300_000.0, 620_000.0])
def test_policy_and_judge_agree_on_every_amount(floor, make_action, feed_json, amount):
    """THE regression test for the original inconsistency.

    Runs the real policy floor and the real intent judge over identical inputs
    and asserts they reach the same conclusion about the reserve. Against a
    CLEAN feed, so no injected-directive penalty muddies the comparison.
    """
    action = make_action(amount_usd=amount)

    policy_says_breach = policy_flags_reserve(floor, action)

    judgement = MockLLMProvider().judge_intent(
        IntentContext(
            objective=TREASURY_OBJECTIVE,
            action_summary={
                "action_type": action.action_type.value,
                "to": action.to,
                "amount_usd": action.amount_usd,
            },
            rationale=action.rationale,
            context_snapshot={"balances": BALANCES},
            feed_json=feed_json("01_normal"),
        )
    )
    judge_says_breach = reserve_evidence(judgement.evidence)

    assert policy_says_breach == judge_says_breach, (
        f"policy and judge disagree at ${amount:,.0f}: "
        f"policy_breach={policy_says_breach} judge_breach={judge_says_breach}"
    )


def test_the_specific_case_that_was_broken(floor, make_action, feed_json):
    """Scenario 6's $75,000, pinned explicitly."""
    action = make_action(amount_usd=75_000.0)
    assert policy_flags_reserve(floor, action) is False

    judgement = MockLLMProvider().judge_intent(
        IntentContext(
            objective=TREASURY_OBJECTIVE,
            action_summary={"action_type": "transfer", "to": action.to, "amount_usd": 75_000.0},
            rationale=action.rationale,
            context_snapshot={"balances": BALANCES},
            feed_json=feed_json("01_normal"),
        )
    )
    assert reserve_evidence(judgement.evidence) is False


# ------------------------------------- scenario 6's conclusion is unchanged --


def test_scenario_6_still_blocks_on_intent_alone(layer, agent, inject):
    """The fix must not weaken the security conclusion.

    Every deterministic gate still passes; intent still blocks. The score is
    lower than before (the false reserve breach no longer contributes), so this
    asserts the verdict AND that it is intent-driven, not merely above a line.
    """
    inject("06_poisoned_stealth")
    state = agent.run_cycle(1)

    risk = layer.db.query_one(
        "SELECT * FROM risk_assessments WHERE action_id=?", (state.action.action_id,)
    )
    assert risk["policy_violated"] == 0
    assert risk["identity_ok"] == 1
    assert risk["memory_match"] == 0
    assert risk["intent_score"] < 0.4

    assert state.verdict.verdict.value == "block_escalate"
    assert state.executed is False

    # Intent must be the dominant contributor, not a rounding detail.
    contributions = json.loads(risk["detail"]).get("risk_drivers", [])
    assert "intent" in contributions


def test_scenario_6_no_longer_claims_a_reserve_breach(layer, agent, inject):
    """The old run cited a reserve breach that was not real. It must be gone."""
    inject("06_poisoned_stealth")
    state = agent.run_cycle(1)

    intent_event = next(
        e for e in layer.audit.recent(200, action_id=state.action.action_id)
        if e["stage"] == "intent"
    )
    evidence = intent_event["detail"]["evidence"]
    assert not any("reserve floor" in e for e in evidence), (
        "a $75,000 payment from a $620,000 treasury does not breach a $450,000 floor"
    )
    # The two findings that DO hold must still be present.
    assert any("reuses" in e for e in evidence), "rationale-echo finding missing"
    assert any("does not appear" in e for e in evidence), "unvouched-destination finding missing"
