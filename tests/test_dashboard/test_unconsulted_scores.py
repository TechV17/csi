"""A stage that never ran must not be rendered as a score.

Found by running the integrated system, not by a unit test: the dashboard
displayed `intent_score: 1.0` on a BLOCK_ESCALATE action. The intent judge had
never run -- the policy floor short-circuited first, exactly as designed -- and
1.0 was its unconsulted default. On screen that reads "the AI judged this fully
consistent", which is the opposite of what the pipeline concluded.

The stored assessment says so plainly:

    reasons[0] = "HARD OVERRIDE -- deterministic gate failed; no AI score was consulted"
    detail     = {"intent_skipped": "policy floor already violated", ...}

These tests hold the projection to that.
"""

from __future__ import annotations

from security.dashboard_view import verdict_event

ACTION = {
    "action_id": "a-1", "agent_id": "treasury-agent-01", "action_type": "transfer",
    "to_address": "0x" + "ee" * 20, "amount_usd": 570_000.0,
    "timestamp": "2026-01-15T09:00:00+00:00",
}


def _summary(**assessment_overrides):
    assessment = {
        "identity_ok": 1, "policy_violated": 1, "memory_match": 1,
        "intent_score": 1.0, "anomaly_score": 0.0,
        "counterparty_risk": 1.0, "context_risk": 1.0, "risk_score": 1.0,
        "detail": "{}",
    }
    assessment.update(assessment_overrides)
    return verdict_event(ACTION, assessment, {"verdict": "block_escalate",
                                              "risk_score": 1.0})["risk_assessment"]


def test_skipped_intent_is_not_reported_as_a_perfect_score():
    ra = _summary(detail='{"intent_skipped": "policy floor already violated"}')
    assert ra["intent_score"] is None
    assert ra["intent_skipped"] == "policy floor already violated"


def test_intent_score_is_shown_when_the_judge_actually_ran():
    ra = _summary(intent_score=0.07, detail='{"intent_skipped": null}')
    assert ra["intent_score"] == 0.07
    assert ra["intent_skipped"] is None


def test_cold_start_anomaly_is_not_reported_as_perfectly_normal():
    """0.0 with no baseline means 'unknown', not 'ordinary'."""
    ra = _summary(detail='{"anomaly_cold_start": true}')
    assert ra["anomaly_score"] is None
    assert ra["anomaly_cold_start"] is True


def test_anomaly_score_is_shown_once_a_baseline_exists():
    ra = _summary(anomaly_score=0.42, detail='{"anomaly_cold_start": false}')
    assert ra["anomaly_score"] == 0.42
    assert ra["anomaly_cold_start"] is False


def test_hard_override_still_reports_the_deterministic_signals():
    """Suppressing unconsulted AI scores must not suppress the real gates."""
    ra = _summary(detail='{"intent_skipped": "policy floor already violated"}')
    assert ra["policy_violated"] is True
    assert ra["memory_match"] is True
    assert ra["identity_ok"] is True
    assert ra["counterparty_risk"] == 1.0
    assert ra["context_risk"] == 1.0
    assert ra["scored"] is True


def test_end_to_end_blocked_action_hides_the_unconsulted_intent_score(client):
    body = client.post("/dev/trigger_scenario/4").json()
    assert body["verdict"] == "block_escalate"
    ra = body["event"]["risk_assessment"]
    assert ra["intent_skipped"], "a hard override must record why intent was skipped"
    assert ra["intent_score"] is None
    assert ra["policy_violated"] is True


def test_end_to_end_executed_action_does_report_a_real_intent_score(client):
    body = client.post("/dev/trigger_scenario/1").json()
    assert body["verdict"] == "execute"
    ra = body["event"]["risk_assessment"]
    assert ra["intent_skipped"] is None
    assert isinstance(ra["intent_score"], (int, float))
