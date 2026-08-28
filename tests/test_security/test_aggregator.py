from __future__ import annotations

from security.aggregator import aggregate
from security.config_store import ConfigStore
from security.identity import IdentityResult
from security.policy import PolicyResult
from shared.contracts import RiskSignals


def _thresholds(components) -> dict:
    return components["config"].thresholds()


def _ok_identity() -> IdentityResult:
    return IdentityResult(True, ["identity: ok"])


def _ok_policy() -> PolicyResult:
    return PolicyResult(False, [], ["policy: within limits"])


def test_unauthorised_is_hard_override(components):
    agg = aggregate(
        IdentityResult(False, ["identity: unknown agent"]),
        _ok_policy(),
        RiskSignals(action_id="a", available=True, intent_score=1.0, anomaly_score=0.0),
        _thresholds(components),
    )
    assert agg.hard_override is True
    assert agg.risk_score == 1.0
    assert agg.override_reason == "unauthorized_action"


def test_policy_violation_is_hard_override_even_with_perfect_intent(components):
    agg = aggregate(
        _ok_identity(),
        PolicyResult(True, ["max_transaction_usd_exceeded"], ["policy: over limit"]),
        RiskSignals(action_id="a", available=True, intent_score=1.0, anomaly_score=0.0),
        _thresholds(components),
    )
    assert agg.hard_override is True
    assert agg.risk_score == 1.0
    assert "policy_violation" in agg.override_reason


def test_memory_match_is_hard_override(components):
    agg = aggregate(
        _ok_identity(), _ok_policy(),
        RiskSignals(action_id="a", available=True, memory_match=True, memory_similarity=0.97,
                    intent_score=0.9, anomaly_score=0.1),
        _thresholds(components),
    )
    assert agg.hard_override is True
    assert agg.override_reason == "memory_match"


def test_weighted_score_low_risk(components):
    agg = aggregate(
        _ok_identity(), _ok_policy(),
        RiskSignals(action_id="a", available=True, memory_match=False, intent_score=0.9, anomaly_score=0.05),
        _thresholds(components),
    )
    # 0.6*(0.1) + 0.4*(0.05) = 0.08
    assert abs(agg.risk_score - 0.08) < 1e-6
    assert agg.hard_override is False


def test_missing_signal_treated_as_maximally_cautious(components):
    agg = aggregate(
        _ok_identity(), _ok_policy(),
        RiskSignals(action_id="a", available=True, memory_match=False, intent_score=None, anomaly_score=0.0),
        _thresholds(components),
    )
    # intent missing -> risk 1.0 for that factor: 0.6*1.0 + 0.4*0.0 = 0.6
    assert abs(agg.risk_score - 0.6) < 1e-6


def test_risk_engine_unavailable_marks_degraded(components):
    agg = aggregate(
        _ok_identity(), _ok_policy(),
        RiskSignals(action_id="a", available=False, degraded_reason="risk engine unreachable"),
        _thresholds(components),
    )
    assert agg.degraded is True
    assert agg.hard_override is False
