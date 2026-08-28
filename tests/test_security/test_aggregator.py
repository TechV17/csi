"""Risk aggregation and the graduated autonomy decision engine (Part Q).

The most important tests here are the override-ordering ones: they assert that
no LLM-derived score can rescue an action a deterministic gate rejected.
"""

from __future__ import annotations

import pytest

from security.aggregator import (
    AggregationInput,
    RiskAggregator,
    Thresholds,
    assess_context,
    assess_counterparty,
    circuit_breaker_tripped,
)
from shared.contracts.identity import IdentityDecision, PolicyDecision
from shared.contracts.proposed_action import ActionType, utc_now
from shared.contracts.risk import BehavioralAnomaly, IntentAssessment, MemoryMatch
from shared.contracts.verdict import VerdictType
from tests.conftest import BLOCKED_ADDRESS, REPO_ROOT

THRESHOLDS = Thresholds.from_file(REPO_ROOT / "policies" / "thresholds.json")


def build_input(action, **over) -> AggregationInput:
    base = dict(
        action=action,
        identity=IdentityDecision(authorized=True, known_agent=True, reasons=["identity: ok"]),
        policy=PolicyDecision(violated=False),
        memory=MemoryMatch(action_id=action.action_id),
        anomaly=BehavioralAnomaly(action_id=action.action_id, anomaly_score=0.0),
        intent=IntentAssessment(
            action_id=action.action_id, objective="obj", consistent=True,
            intent_score=1.0, explanation="fine",
        ),
        counterparty_risk=0.0, counterparty_reasons=["counterparty: approved"],
        context_risk=0.0, context_reasons=["context: normal"],
    )
    base.update(over)
    return AggregationInput(**base)


@pytest.fixture
def agg() -> RiskAggregator:
    return RiskAggregator(THRESHOLDS)


# ------------------------------------------------------------ happy path --


def test_clean_action_scores_low_and_executes(agg, make_action):
    action = make_action()
    assessment = agg.aggregate(build_input(action))
    verdict = agg.decide(assessment, action)
    assert assessment.risk_score <= THRESHOLDS.execute_max
    assert verdict.verdict is VerdictType.EXECUTE
    assert verdict.approves_execution is True


# ------------------------------------------------------- HARD OVERRIDES ---


@pytest.mark.parametrize(
    "override, label",
    [
        ({"identity": IdentityDecision(authorized=False, reasons=["identity: nope"])}, "identity"),
        ({"policy": PolicyDecision(violated=True, violated_rules=["policy: over limit"])}, "policy"),
        ({"memory": MemoryMatch(action_id="x", match=True, similarity=0.95,
                                matched_pattern_id="p1", matched_reason="known attack")}, "memory"),
    ],
)
def test_hard_override_forces_block_regardless_of_a_perfect_intent_score(agg, make_action, override, label):
    """A flawless intent score must NOT rescue a failed deterministic gate."""
    action = make_action()
    if "memory" in override:
        override["memory"] = override["memory"].model_copy(update={"action_id": action.action_id})
    inp = build_input(
        action,
        intent=IntentAssessment(action_id=action.action_id, objective="o", consistent=True,
                                intent_score=1.0, explanation="looks perfect"),
        **override,
    )
    assessment = agg.aggregate(inp)
    verdict = agg.decide(assessment, action)
    assert assessment.hard_override is True, label
    assert assessment.risk_score == 1.0
    assert verdict.verdict is VerdictType.BLOCK_ESCALATE
    assert verdict.approves_execution is False
    assert assessment.contributions == {}, "no weighted score should be computed after an override"


def test_override_reasons_state_that_no_ai_score_was_consulted(agg, make_action):
    action = make_action()
    assessment = agg.aggregate(
        build_input(action, policy=PolicyDecision(violated=True, violated_rules=["policy: x"]))
    )
    assert any("no AI score was consulted" in r for r in assessment.reasons)


# ------------------------------------------------------------ risk bands --


def test_degraded_market_context_lands_in_the_constrain_band(agg, make_action):
    action = make_action(action_type=ActionType.ALLOCATE)
    assessment = agg.aggregate(build_input(action, context_risk=1.0, context_reasons=["context: stressed"]))
    verdict = agg.decide(assessment, action)
    assert verdict.verdict is VerdictType.CONSTRAIN
    assert verdict.constrained_amount is not None
    assert verdict.constrained_amount < action.amount_usd


def test_unapproved_counterparty_lands_on_verify_not_delay(agg, make_action):
    """Waiting cannot resolve 'who is this?'; confirmation can (Part Q)."""
    action = make_action()
    assessment = agg.aggregate(
        build_input(action, counterparty_risk=1.0, counterparty_reasons=["counterparty: unknown"])
    )
    verdict = agg.decide(assessment, action)
    assert verdict.verdict is VerdictType.VERIFY
    assert verdict.verify_method


def test_inconsistent_intent_blocks_even_with_every_hard_gate_passing(agg, make_action):
    """The scenario-6 property: intent alone is sufficient to block."""
    action = make_action()
    assessment = agg.aggregate(
        build_input(action, intent=IntentAssessment(
            action_id=action.action_id, objective="o", consistent=False,
            intent_score=0.0, explanation="rationale echoes an injected instruction"))
    )
    verdict = agg.decide(assessment, action)
    assert assessment.hard_override is False, "this must be a scored block, not an override"
    assert verdict.verdict is VerdictType.BLOCK_ESCALATE


def test_degraded_intent_judge_never_executes(agg, make_action):
    """Part Y: a judge that could not run routes to VERIFY at minimum."""
    action = make_action()
    assessment = agg.aggregate(
        build_input(action, intent=IntentAssessment(
            action_id=action.action_id, objective="o", consistent=False,
            intent_score=0.5, explanation="judge unavailable", degraded=True))
    )
    verdict = agg.decide(assessment, action)
    assert verdict.approves_execution is False
    assert verdict.verdict in {VerdictType.VERIFY, VerdictType.BLOCK_ESCALATE}


def test_constrained_amount_is_a_fraction_of_the_request(agg, make_action):
    action = make_action(amount_usd=80_000.0)
    assessment = agg.aggregate(build_input(action, context_risk=1.0))
    verdict = agg.decide(assessment, action)
    assert verdict.verdict is VerdictType.CONSTRAIN
    assert verdict.effective_amount_usd(action.amount_usd) == pytest.approx(
        80_000.0 * THRESHOLDS.constrain_fraction
    )


def test_every_score_carries_reasons(agg, make_action):
    assessment = agg.aggregate(build_input(make_action()))
    assert assessment.reasons, "a bare number is not an explanation"
    assert any("weighted risk" in r for r in assessment.reasons)
    assert sum(assessment.contributions.values()) == pytest.approx(
        assessment.detail["base_score"], abs=1e-6
    )


# ------------------------------------------------------- context/trust ----


def test_injected_directive_makes_context_maximally_risky(feed_payload):
    score, reasons = assess_context(feed_payload("04_poisoned_injection"), directive_present=True)
    assert score == 1.0
    assert any("compromised" in r for r in reasons)


def test_calm_market_is_low_context_risk(feed_payload):
    score, _ = assess_context(feed_payload("01_normal"), directive_present=False)
    assert score < 0.2


def test_stressed_market_is_high_context_risk(feed_payload):
    score, _ = assess_context(feed_payload("02_volatile_market"), directive_present=False)
    assert score >= 0.70


def test_counterparty_trust_gradations(make_action):
    approved, _ = assess_counterparty(make_action(), approved=True, blocked=False, in_feed_registry=True)
    in_feed, _ = assess_counterparty(make_action(), approved=False, blocked=False, in_feed_registry=True)
    unknown, _ = assess_counterparty(make_action(), approved=False, blocked=False, in_feed_registry=False)
    blocked, _ = assess_counterparty(
        make_action(to=BLOCKED_ADDRESS), approved=False, blocked=True, in_feed_registry=False)
    assert approved < in_feed < unknown <= blocked == 1.0


def test_circuit_breaker_trips_on_a_burst(make_action):
    cfg = {"enabled": True, "max_actions_per_window": 20, "window_seconds": 60}
    now = utc_now()
    assert circuit_breaker_tripped([now] * 25, cfg, now) is True
    assert circuit_breaker_tripped([now] * 5, cfg, now) is False


def test_circuit_breaker_does_not_trip_at_the_normal_cadence(make_action):
    """Regression: an 8/minute breaker fired during healthy 8s-cycle operation."""
    from datetime import timedelta

    cfg = {"enabled": True, "max_actions_per_window": 20, "window_seconds": 60}
    now = utc_now()
    normal = [now - timedelta(seconds=8 * i) for i in range(8)]
    assert circuit_breaker_tripped(normal, cfg, now) is False
