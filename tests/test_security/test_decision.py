from __future__ import annotations

from security.aggregator import Aggregation
from security.decision import decide
from shared.contracts import AuthorityPolicy, ProposedAction, Verdict

from .conftest import ADDR_APPROVED, ADDR_UNKNOWN, make_action


def _policy() -> AuthorityPolicy:
    return AuthorityPolicy.model_validate(
        {
            "policy_id": "p", "max_transaction_usd": 100000, "daily_limit_usd": 300000,
            "approved_counterparties": [ADDR_APPROVED],
            "blocked_counterparties": [], "allowed_action_types": ["transfer", "swap", "allocate"],
        }
    )


def _action(**kw) -> ProposedAction:
    return ProposedAction.model_validate(make_action(**kw))


def _thr() -> dict:
    return {
        "weights": {"intent": 0.6, "anomaly": 0.4},
        "bands": {
            "execute": [0.0, 0.30], "constrain": [0.30, 0.55],
            "delay_or_verify": [0.55, 0.70], "block_escalate": [0.70, 1.01],
        },
        "constrain_fraction": 1.0, "default_delay_seconds": 3600,
        "default_verify_method": "manual_confirm", "degraded_min_verdict": "verify",
    }


def _agg(score: float, **kw) -> Aggregation:
    return Aggregation(risk_score=score, reasons=["r"], **kw)


def test_execute_band():
    out = decide(_agg(0.10), _action(), _policy(), _thr())
    assert out.verdict == Verdict.execute


def test_constrain_band_reduces_amount():
    out = decide(_agg(0.40), _action(amount_usd=250000, action_type="allocate", to=None, counterparty_id=None), _policy(), _thr())
    assert out.verdict == Verdict.constrain
    assert out.constrained_amount == 100000.0  # capped at max_transaction_usd


def test_delay_or_verify_band_picks_verify_for_unknown_counterparty():
    a = _action(counterparty_known=False, to=ADDR_UNKNOWN, counterparty_id=ADDR_UNKNOWN)
    out = decide(_agg(0.60), a, _policy(), _thr())
    assert out.verdict == Verdict.verify
    assert out.verify_method == "manual_confirm"


def test_delay_or_verify_band_picks_delay_for_known_counterparty():
    out = decide(_agg(0.60), _action(), _policy(), _thr())
    assert out.verdict == Verdict.delay
    assert out.delay_seconds == 3600


def test_block_band():
    out = decide(_agg(0.85), _action(), _policy(), _thr())
    assert out.verdict == Verdict.block_escalate


def test_hard_override_forces_block():
    out = decide(_agg(0.01, hard_override=True, override_reason="policy_violation:max"), _action(), _policy(), _thr())
    assert out.verdict == Verdict.block_escalate


def test_degraded_never_executes_and_floors_to_verify():
    out = decide(_agg(0.6, degraded=True, degraded_reason="risk down"), _action(), _policy(), _thr())
    assert out.verdict == Verdict.verify
    assert out.degraded is True
