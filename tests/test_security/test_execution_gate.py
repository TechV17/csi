"""The evaluate -> execute binding.

Every test here is an attempt to move money without a valid, matching,
single-use, unexpired approval. All of them must fail.
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from security.execution_gate import ExecutionGate
from shared.contracts.execution import ExecutionRefusalReason, action_fingerprint
from shared.contracts.proposed_action import utc_now
from shared.contracts.verdict import Verdict, VerdictType
from tests.conftest import BLOCKED_ADDRESS


def approve(action, verdict_type=VerdictType.EXECUTE, **kw) -> Verdict:
    return Verdict(action_id=action.action_id, verdict=verdict_type, risk_score=0.1, **kw)


@pytest.fixture
def gate() -> ExecutionGate:
    return ExecutionGate(ttl_seconds=300)


# ------------------------------------------------------------- the basics --


def test_an_approved_action_can_execute_exactly_once(gate, make_action):
    action = make_action()
    gate.issue(action, approve(action))

    record, refusal = gate.redeem(action)
    assert refusal is None and record is not None

    _, refusal2 = gate.redeem(action)
    assert refusal2 is ExecutionRefusalReason.ALREADY_CONSUMED


def test_an_action_that_never_reached_evaluate_cannot_execute(gate, make_action):
    """THE bypass attempt: hand /execute a handcrafted action."""
    _, refusal = gate.redeem(make_action())
    assert refusal is ExecutionRefusalReason.NO_APPROVAL


@pytest.mark.parametrize(
    "mutation",
    [
        {"amount_usd": 500_000.0},
        {"to": BLOCKED_ADDRESS},
        {"agent_id": "someone-else"},
        {"counterparty_id": "CP-SOMEWHERE-ELSE"},
    ],
    ids=["amount", "destination", "agent", "counterparty"],
)
def test_altering_the_action_after_approval_invalidates_it(gate, make_action, mutation):
    """Approve a small payment, then try to execute a different one."""
    original = make_action(amount_usd=1_000.0)
    gate.issue(original, approve(original))

    tampered = original.model_copy(update=mutation)
    _, refusal = gate.redeem(tampered)
    assert refusal is ExecutionRefusalReason.FINGERPRINT_MISMATCH


def test_rewording_the_rationale_does_not_invalidate_an_approval(gate, make_action):
    """Rationale is judged and audited, but it does not determine WHICH money moves."""
    action = make_action()
    gate.issue(action, approve(action))
    reworded = action.model_copy(update={"rationale": "same payment, different words"})
    _, refusal = gate.redeem(reworded)
    assert refusal is None


def test_expired_approvals_are_refused(make_action):
    gate = ExecutionGate(ttl_seconds=300)
    action = make_action()
    record = gate.issue(action, approve(action))
    assert record is not None
    record.expires_at = utc_now() - timedelta(seconds=1)

    _, refusal = gate.redeem(action)
    assert refusal is ExecutionRefusalReason.EXPIRED


# --------------------------------------------------- non-approving verdicts --


@pytest.mark.parametrize(
    "verdict_type, extra",
    [
        (VerdictType.BLOCK_ESCALATE, {}),
        (VerdictType.VERIFY, {"verify_method": "manual_confirm"}),
        (VerdictType.DELAY, {"delay_seconds": 300}),
    ],
)
def test_non_approving_verdicts_never_mint_an_approval(gate, make_action, verdict_type, extra):
    action = make_action()
    assert gate.issue(action, approve(action, verdict_type, **extra)) is None
    _, refusal = gate.redeem(action)
    assert refusal is ExecutionRefusalReason.NO_APPROVAL


def test_constrain_approves_only_the_reduced_amount(gate, make_action):
    action = make_action(amount_usd=80_000.0)
    gate.issue(action, approve(action, VerdictType.CONSTRAIN, constrained_amount=20_000.0))

    record, refusal = gate.redeem(action)
    assert refusal is None
    assert record.approved_amount_usd == 20_000.0, "the executor must move the reduced figure"


def test_inflating_the_amount_after_a_constrain_is_refused(gate, make_action):
    """Approve $20k under CONSTRAIN, then try to execute a bigger action.

    The fingerprint catches this: changing the amount changes the hash.
    """
    action = make_action(amount_usd=20_000.0)
    gate.issue(action, approve(action, VerdictType.CONSTRAIN, constrained_amount=20_000.0))

    bigger = action.model_copy(update={"amount_usd": 80_000.0})
    _, refusal = gate.redeem(bigger)
    assert refusal is ExecutionRefusalReason.FINGERPRINT_MISMATCH


# ------------------------------------------------------------ fingerprint --


def test_fingerprint_ignores_timestamp_and_rationale(make_action):
    action = make_action()
    same = action.model_copy(update={"rationale": "different", "timestamp": utc_now()})
    assert action_fingerprint(action) == action_fingerprint(same)


def test_fingerprint_covers_every_value_moving_field(make_action):
    action = make_action()
    for mutation in ({"amount_usd": 1.0}, {"to": BLOCKED_ADDRESS}, {"agent_id": "x"}):
        assert action_fingerprint(action) != action_fingerprint(action.model_copy(update=mutation))
