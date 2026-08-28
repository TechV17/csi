"""Part Y failure-handling: no path returns EXECUTE when a safety dependency fails."""
from __future__ import annotations

from pathlib import Path

from security.clients import RiskEngineClient
from shared.contracts import ProposedAction, RiskSignals, Verdict

from .conftest import make_action


def _ev(components, **overrides):
    return components["service"].evaluate(ProposedAction.model_validate(make_action(**overrides)))


class _DownRiskEngine(RiskEngineClient):
    def assess(self, action, objective=""):
        return RiskSignals(action_id=action.action_id, available=False, degraded_reason="connection refused")


class _RaisingRiskEngine(RiskEngineClient):
    def assess(self, action, objective=""):
        raise RuntimeError("boom")


def test_risk_engine_down_never_executes(components):
    components["service"].risk = _DownRiskEngine()
    v = _ev(components, amount_usd=10000)
    assert v.verdict in (Verdict.verify, Verdict.delay, Verdict.block_escalate)
    assert v.verdict != Verdict.execute
    assert any("risk engine unavailable" in r for r in v.reasons)


def test_risk_client_raising_is_caught_and_fails_safe(components):
    components["service"].risk = _RaisingRiskEngine()
    v = _ev(components, amount_usd=10000)
    assert v.verdict != Verdict.execute


def test_risk_engine_down_but_policy_violation_still_hard_blocks(components):
    components["service"].risk = _DownRiskEngine()
    v = _ev(components, amount_usd=500000)  # over max_transaction_usd
    assert v.verdict == Verdict.block_escalate


def test_policy_config_corrupted_fails_closed(components):
    pdir: Path = components["policy_dir"]
    (pdir / "policy_config.json").write_text("{ this is not valid json", encoding="utf-8")
    components["config"].reload()
    v = _ev(components, amount_usd=1000)
    assert v.verdict == Verdict.block_escalate
    assert any("config unavailable" in r for r in v.reasons)


def test_identity_registry_corrupted_fails_closed(components):
    pdir: Path = components["policy_dir"]
    (pdir / "agents.json").write_text("nonsense", encoding="utf-8")
    components["config"].reload()
    v = _ev(components, amount_usd=1000)
    assert v.verdict == Verdict.block_escalate


def test_db_unavailable_holds_and_does_not_execute(components):
    components["db"].fail_writes = True
    v = _ev(components, amount_usd=10000)
    assert v.verdict == Verdict.delay
    assert any("audit/persistence store unavailable" in r for r in v.reasons)
    # wallet must not have been called
    assert components["wallet"].calls == []


def test_wallet_rpc_failure_marks_transaction_failed_no_retry(components):
    components["wallet"].fail = True
    v = _ev(components, amount_usd=20000)
    assert v.verdict == Verdict.execute  # verdict stands
    txs = components["db"]._query("SELECT status FROM transactions WHERE action_id=?", (v.action_id,))
    assert txs and txs[0]["status"] == "failed"
    assert len(components["wallet"].calls) == 1  # no silent retry


def test_intent_judge_soft_failure_uses_cautious_fallback(components):
    class _NoIntent(RiskEngineClient):
        def assess(self, action, objective=""):
            return RiskSignals(action_id=action.action_id, available=True, memory_match=False,
                               intent_score=None, anomaly_score=0.0)

    components["service"].risk = _NoIntent()
    v = _ev(components, amount_usd=10000)
    # fallback intent 0.5 -> intent_risk 0.5 -> 0.6*0.5 = 0.30 -> constrain (not execute)
    assert v.verdict != Verdict.execute
