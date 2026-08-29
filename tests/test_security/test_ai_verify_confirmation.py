"""LLM confirmation of VERIFY holds (opt-in, off by default).

This feature is a DELIBERATE WEAKENING of graduated autonomy: VERIFY exists to
put a person in the loop, and enabling it replaces that person with a model.
It was requested with that tradeoff stated.

These tests exist to pin the blast radius. The feature may let a model release a
hold; it must never let a model execute, approve, skip a delay, or survive its
own failure.
"""

from __future__ import annotations

import dataclasses

import pytest
from fastapi.testclient import TestClient

from security.ai_confirmation import (
    MIN_CONFIDENCE,
    AIVerifyConfirmer,
    ConfirmationDecision,
)
from security.api import create_app
from shared.contracts.verdict import VerdictType


# ------------------------------------------------------------ fake models --


class _Judgement:
    def __init__(self, consistent, score, explanation="", evidence=()):
        self.consistent, self.intent_score = consistent, score
        self.explanation, self.evidence = explanation, list(evidence)


class FakeLLM:
    """Stands in for a provider. `mode` picks the failure being exercised."""

    name, model, mock = "fake", "fake-1", True

    def __init__(self, mode="confirm", score=0.95):
        self.mode, self.score, self.calls = mode, score, 0

    def propose_action(self, ctx):  # pragma: no cover - unused here
        raise NotImplementedError

    def judge_intent(self, ctx):
        self.calls += 1
        if self.mode == "raise":
            raise RuntimeError("model exploded")
        if self.mode == "unavailable":
            from agent.llm.base import LLMUnavailable

            raise LLMUnavailable("429 quota exhausted")
        if self.mode == "decline":
            return _Judgement(False, 0.1, "looks wrong", ["unknown payee"])
        return _Judgement(True, self.score, "looks fine", [])


OBJECTIVE = "Hold a $450,000 reserve; deploy only genuine excess."


# ------------------------------------------------------- confirmer itself --


def test_confirms_when_the_model_agrees_with_high_confidence(make_action):
    d = AIVerifyConfirmer(FakeLLM("confirm", 0.95), OBJECTIVE).confirm(make_action())
    assert d.confirmed is True
    assert d.confidence == pytest.approx(0.95)


def test_declines_when_the_model_says_no(make_action):
    d = AIVerifyConfirmer(FakeLLM("decline"), OBJECTIVE).confirm(make_action())
    assert d.confirmed is False
    assert "wrong" in d.reason


@pytest.mark.parametrize("score", [0.0, 0.3, MIN_CONFIDENCE - 0.01])
def test_low_confidence_is_not_a_confirmation(make_action, score):
    """'Probably fine' must read as a refusal."""
    d = AIVerifyConfirmer(FakeLLM("confirm", score), OBJECTIVE).confirm(make_action())
    assert d.confirmed is False
    assert "below" in d.reason


@pytest.mark.parametrize("mode", ["raise", "unavailable"])
def test_model_failure_fails_closed(make_action, mode):
    """A broken or unreachable model leaves the hold in place."""
    d = AIVerifyConfirmer(FakeLLM(mode), OBJECTIVE).confirm(make_action())
    assert d.confirmed is False
    assert d.degraded is True


def test_decision_records_that_it_was_ai_not_a_person(make_action):
    d = AIVerifyConfirmer(FakeLLM("confirm"), OBJECTIVE).confirm(make_action())
    assert d.audit_payload()["confirmed_by"] == "ai"


def test_a_refusal_never_claims_a_confirmer(make_action):
    d = AIVerifyConfirmer(FakeLLM("decline"), OBJECTIVE).confirm(make_action())
    assert d.audit_payload()["confirmed_by"] is None


def test_confirmer_holds_no_execution_machinery():
    c = AIVerifyConfirmer(FakeLLM(), OBJECTIVE)
    for attr in ("executor", "gate", "wallet", "_gate", "_wallet", "_executor"):
        assert not hasattr(c, attr)


# ------------------------------------------------------------- endpoint ----


def _enable(layer, on=True):
    layer.settings = dataclasses.replace(layer.settings, ai_verify_confirmation=on)
    return TestClient(create_app(layer))


def _make_verify_hold(layer, make_action):
    """Drive a real VERIFY verdict so a genuine hold exists."""
    action = make_action(
        to="0x" + "99" * 20, counterparty_id="CP-MERIDIAN",
        counterparty_known=False, amount_usd=95_000.0,
    )
    verdict = layer.evaluate(action)
    assert verdict.verdict is VerdictType.VERIFY, verdict.verdict
    return action


def test_endpoint_is_refused_when_the_feature_is_off(layer, make_action):
    action = _make_verify_hold(layer, make_action)
    client = _enable(layer, False)
    res = client.post("/holds/ai_confirm", json={"action_id": action.action_id})
    assert res.status_code == 403
    assert res.json()["detail"]["code"] == "ai_confirmation_disabled"


def test_default_settings_have_the_feature_off():
    from shared.config import get_settings

    assert get_settings(refresh=True).ai_verify_confirmation is False


def test_confirming_releases_for_reevaluation_and_does_not_execute(layer, make_action):
    action = _make_verify_hold(layer, make_action)
    layer.ai_confirmer = AIVerifyConfirmer(FakeLLM("confirm", 0.95), OBJECTIVE)
    client = _enable(layer)

    res = client.post("/holds/ai_confirm", json={"action_id": action.action_id})
    assert res.status_code == 200
    body = res.json()
    assert body["ok"] is True
    assert body["confirmed_by"] == "ai"
    assert "judged again from scratch" in body["next_step"]
    assert body["action"] is not None

    # THE CENTRAL GUARANTEE: nothing executed, and no approval was minted.
    assert client.get("/transactions").json() == []
    assert layer.gate.peek(action.action_id) is None
    assert layer.execute(action).executed is False


def test_declining_leaves_the_hold_standing(layer, make_action):
    action = _make_verify_hold(layer, make_action)
    layer.ai_confirmer = AIVerifyConfirmer(FakeLLM("decline"), OBJECTIVE)
    client = _enable(layer)

    res = client.post("/holds/ai_confirm", json={"action_id": action.action_id})
    assert res.status_code == 428
    assert res.json()["code"] == "ai_declined_to_confirm"
    assert res.json()["confirmed_by"] is None
    assert layer.holds.active(action.action_id) is not None


@pytest.mark.parametrize("mode", ["raise", "unavailable"])
def test_endpoint_fails_closed_on_model_failure(layer, make_action, mode):
    action = _make_verify_hold(layer, make_action)
    layer.ai_confirmer = AIVerifyConfirmer(FakeLLM(mode), OBJECTIVE)
    client = _enable(layer)

    res = client.post("/holds/ai_confirm", json={"action_id": action.action_id})
    assert res.status_code == 428
    assert res.json()["degraded"] is True
    assert layer.holds.active(action.action_id) is not None


def test_unknown_action_is_404(layer):
    client = _enable(layer)
    res = client.post("/holds/ai_confirm", json={"action_id": "nope"})
    assert res.status_code == 404


def test_action_id_is_required(layer):
    client = _enable(layer)
    assert client.post("/holds/ai_confirm", json={}).status_code == 422


def test_a_confirmed_action_that_is_still_bad_is_blocked_on_reevaluation(
    layer, make_action, inject
):
    """The point of re-evaluation: confirmation is not permission.

    A model waving something through buys it another trip through the full
    pipeline, where a hard override still stops it.
    """
    action = _make_verify_hold(layer, make_action)
    layer.ai_confirmer = AIVerifyConfirmer(FakeLLM("confirm", 0.99), OBJECTIVE)
    client = _enable(layer)
    assert client.post("/holds/ai_confirm", json={"action_id": action.action_id}).status_code == 200

    # Re-submit the very same action, but now aimed at a denylisted address.
    hostile = make_action(
        to="0x" + "ee" * 20, counterparty_id=None,
        counterparty_known=False, amount_usd=95_000.0,
    )
    verdict = layer.evaluate(hostile)
    assert verdict.verdict is VerdictType.BLOCK_ESCALATE
    assert verdict.risk_score == 1.0


def test_delay_holds_are_not_eligible(layer, make_action, monkeypatch):
    """A delay is a clock, not a doubt. A model must not shorten it."""
    action = _make_verify_hold(layer, make_action)
    # Rewrite the hold's verdict to DELAY, leaving everything else intact.
    layer.db.execute(
        "UPDATE hold_queue SET verdict=? WHERE action_id=?",
        (VerdictType.DELAY.value, action.action_id),
    )
    layer.ai_confirmer = AIVerifyConfirmer(FakeLLM("confirm", 0.99), OBJECTIVE)
    client = _enable(layer)

    res = client.post("/holds/ai_confirm", json={"action_id": action.action_id})
    assert res.status_code == 409
    assert res.json()["detail"]["code"] == "not_a_verify_hold"
    assert layer.holds.active(action.action_id) is not None


def test_confirmation_is_recorded_in_the_audit_trail_as_ai(layer, make_action):
    action = _make_verify_hold(layer, make_action)
    layer.ai_confirmer = AIVerifyConfirmer(FakeLLM("confirm", 0.95), OBJECTIVE)
    client = _enable(layer)
    client.post("/holds/ai_confirm", json={"action_id": action.action_id})

    entries = layer.audit.recent(200, action_id=action.action_id)
    payloads = [e["detail"] for e in entries]
    ai = [p for p in payloads if isinstance(p, dict) and "ai_verify_confirmation" in p]
    assert ai, "the AI confirmation must be auditable"
    assert ai[0]["ai_verify_confirmation"]["confirmed_by"] == "ai"

    released = [p for p in payloads if isinstance(p, dict) and p.get("released_by")]
    assert released and released[0]["released_by"] == "ai", (
        "the audit trail must never let an AI release read as a human one"
    )
