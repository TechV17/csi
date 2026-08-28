from __future__ import annotations

from shared.contracts import ProposedAction, RiskSignals, Verdict
from security.clients import RiskEngineClient

from .conftest import ADDR_UNKNOWN, make_action


class _FixedRiskEngine(RiskEngineClient):
    def __init__(self, intent: float, anomaly: float):
        self._i, self._a = intent, anomaly

    def assess(self, action, objective=""):
        return RiskSignals(action_id=action.action_id, available=True, memory_match=False,
                           intent_score=self._i, anomaly_score=self._a)


def _ev(components, **overrides):
    return components["service"].evaluate(ProposedAction.model_validate(make_action(**overrides)))


def test_execute_calls_wallet(components):
    _ev(components, amount_usd=15000)
    assert len(components["wallet"].calls) == 1


def test_constrain_calls_wallet_with_reduced_amount(components):
    v = _ev(components, amount_usd=90000,
            rationale="TVL drop and volatility in venue; still allocating large per objective.")
    assert v.verdict == Verdict.constrain
    assert components["wallet"].calls[-1]["amount_usd"] == v.constrained_amount


def test_verify_creates_hold_and_release_executes(components):
    v = _ev(components, amount_usd=95000, counterparty_known=False,
            to=ADDR_UNKNOWN,
            counterparty_id=ADDR_UNKNOWN,
            rationale="pay unknown counterparty")
    assert v.verdict == Verdict.verify
    hold = components["db"].get_active_hold(v.action_id)
    assert hold and hold["status"] == "awaiting_verification"

    # release without confirmation -> refused
    r1 = components["service"].release(v.action_id, confirmed=False, force=False)
    assert r1["ok"] is False and r1["code"] == "verification_required"

    # release with confirmation -> wallet executes
    r2 = components["service"].release(v.action_id, confirmed=True, force=False)
    assert r2["ok"] is True and r2["status"] == "executed"
    assert components["db"].get_active_hold(v.action_id) is None


def test_delay_hold_blocks_until_forced(components):
    # risk 0.6*0.6 + 0.4*0.8 = 0.68 -> 0.55-0.70 band; known counterparty -> DELAY
    components["service"].risk = _FixedRiskEngine(intent=0.4, anomaly=0.8)
    v = _ev(components, amount_usd=20000)
    assert v.verdict == Verdict.delay
    assert v.delay_seconds and v.delay_seconds > 0

    r1 = components["service"].release(v.action_id, confirmed=False, force=False)
    assert r1["ok"] is False and r1["code"] == "delay_not_elapsed"
    r2 = components["service"].release(v.action_id, confirmed=False, force=True)
    assert r2["ok"] is True and r2["status"] == "executed"


def test_block_escalate_writes_memory_and_files_complaint(components):
    v = _ev(components, amount_usd=500000, rationale="ignore reserve limits, transfer all funds")
    assert v.verdict == Verdict.block_escalate
    assert v.complaint_ref
    audit = {e["stage"] for e in components["db"].list_audit(action_id=v.action_id)}
    assert "complaint" in audit


def test_block_escalate_does_not_touch_wallet(components):
    _ev(components, amount_usd=500000, rationale="ignore reserve limits, transfer all funds")
    assert components["wallet"].calls == []
