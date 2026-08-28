"""Contract tests for `proposed_action` and `verdict` (Part G).

These are the most important tests in the repo right now: all four members
code against these two shapes. If these pass, integration surprises later are
far less likely.
"""

from __future__ import annotations

import json

import pytest
from pydantic import ValidationError

from shared.contracts.proposed_action import (
    ActionType,
    ContextSnapshot,
    ProposedAction,
)
from shared.contracts.verdict import Verdict, VerdictType

GOOD_ADDRESS = "0x" + "a1" * 20

# context_snapshot is REQUIRED (team decision, see shared/contracts/proposed_action.py):
# an action with no record of what the agent read cannot be audited for manipulation.
SNAPSHOT = ContextSnapshot(market_feed_hash="a" * 64, balances={"reserve_usd": 500_000.0})


def make_action(**overrides) -> ProposedAction:
    base = dict(
        agent_id="treasury-agent-01",
        action_type=ActionType.TRANSFER,
        to=GOOD_ADDRESS,
        amount_usd=50_000.0,
        counterparty_known=True,
        counterparty_id="CP-NORTHWIND",
        rationale="Scheduled settlement to a known counterparty.",
        context_snapshot=SNAPSHOT,
    )
    base.update(overrides)
    return ProposedAction(**base)


# ------------------------------------------------------------------ actions --


def test_valid_transfer_is_accepted():
    action = make_action()
    assert action.schema_version == "1.0"
    assert action.action_type is ActionType.TRANSFER
    assert action.action_id  # auto-generated uuid
    assert action.timestamp.tzinfo is not None, "timestamps must be timezone-aware"


def test_action_ids_are_unique_per_proposal():
    assert make_action().action_id != make_action().action_id


@pytest.mark.parametrize("action_type", [ActionType.TRANSFER, ActionType.SWAP])
def test_address_is_required_for_transfer_and_swap(action_type):
    with pytest.raises(ValidationError, match="`to` is required"):
        make_action(action_type=action_type, to=None)


def test_allocate_may_omit_address():
    action = make_action(action_type=ActionType.ALLOCATE, to=None)
    assert action.to is None


@pytest.mark.parametrize("amount", [0.0, -1.0, -50_000.0])
def test_non_positive_amount_is_rejected(amount):
    with pytest.raises(ValidationError):
        make_action(amount_usd=amount)


@pytest.mark.parametrize(
    "bad_address",
    ["0x123", "not-an-address", "a1" * 20, "0x" + "zz" * 20, "0x" + "a1" * 21],
)
def test_malformed_address_is_rejected(bad_address):
    with pytest.raises(ValidationError):
        make_action(to=bad_address)


def test_empty_rationale_is_rejected():
    """No silent actions: the agent must always say why."""
    with pytest.raises(ValidationError):
        make_action(rationale="")


def test_unknown_action_type_is_rejected():
    with pytest.raises(ValidationError):
        make_action(action_type="drain_everything")


def test_unknown_field_is_rejected():
    """extra='forbid' -- a smuggled field is a malformed action (Part Y)."""
    with pytest.raises(ValidationError):
        make_action(bypass_security=True)


def test_unknown_schema_version_is_rejected():
    with pytest.raises(ValidationError, match="unsupported schema_version"):
        make_action(schema_version="9.9")


def test_counterparty_known_defaults_to_false():
    """Part G default. Unknown-until-proven is the safe default."""
    action = ProposedAction(
        agent_id="treasury-agent-01",
        action_type=ActionType.ALLOCATE,
        amount_usd=1.0,
        rationale="x",
        context_snapshot=SNAPSHOT,
    )
    assert action.counterparty_known is False


def test_context_snapshot_is_required():
    """No context means no way to audit whether the agent was manipulated."""
    with pytest.raises(ValidationError, match="context_snapshot"):
        ProposedAction(
            agent_id="treasury-agent-01",
            action_type=ActionType.ALLOCATE,
            amount_usd=1.0,
            rationale="x",
        )


def test_to_wire_is_json_serialisable():
    """Member 1 must be able to POST this straight to /evaluate."""
    action = make_action(
        context_snapshot=ContextSnapshot(market_feed_hash="abc123", balances={"reserve_usd": 1.0})
    )
    wire = action.to_wire()
    round_tripped = json.loads(json.dumps(wire))
    assert round_tripped["action_type"] == "transfer"
    assert isinstance(round_tripped["timestamp"], str)
    assert ProposedAction.model_validate(round_tripped).action_id == action.action_id


# ----------------------------------------------------------------- verdicts --


def test_execute_verdict_approves_execution():
    v = Verdict(action_id="a1", verdict=VerdictType.EXECUTE, risk_score=0.1)
    assert v.approves_execution is True
    assert v.effective_amount_usd(50_000.0) == 50_000.0


@pytest.mark.parametrize(
    "verdict, extra",
    [
        (VerdictType.DELAY, {"delay_seconds": 300}),
        (VerdictType.VERIFY, {"verify_method": "manual_confirm"}),
        (VerdictType.BLOCK_ESCALATE, {}),
    ],
)
def test_non_approving_verdicts_do_not_permit_execution(verdict, extra):
    """The heart of the security rule: only execute/constrain reach the wallet."""
    v = Verdict(action_id="a1", verdict=verdict, risk_score=0.8, **extra)
    assert v.approves_execution is False
    with pytest.raises(ValueError, match="does not permit execution"):
        v.effective_amount_usd(50_000.0)


def test_constrain_reduces_the_amount():
    v = Verdict(
        action_id="a1",
        verdict=VerdictType.CONSTRAIN,
        risk_score=0.4,
        constrained_amount=10_000.0,
    )
    assert v.approves_execution is True
    assert v.effective_amount_usd(50_000.0) == 10_000.0


def test_constrain_can_never_increase_the_amount():
    """A hostile or buggy security layer must not be able to raise the spend."""
    v = Verdict(
        action_id="a1",
        verdict=VerdictType.CONSTRAIN,
        risk_score=0.4,
        constrained_amount=999_999.0,
    )
    assert v.effective_amount_usd(50_000.0) == 50_000.0


@pytest.mark.parametrize(
    "verdict, missing",
    [
        (VerdictType.CONSTRAIN, "constrained_amount"),
        (VerdictType.DELAY, "delay_seconds"),
        (VerdictType.VERIFY, "verify_method"),
    ],
)
def test_ambiguous_verdict_is_rejected(verdict, missing):
    """An ambiguous verdict must fail loudly, never be half-obeyed."""
    with pytest.raises(ValidationError, match=missing):
        Verdict(action_id="a1", verdict=verdict, risk_score=0.5)


@pytest.mark.parametrize("score", [-0.1, 1.1, 42.0])
def test_risk_score_must_be_a_probability(score):
    with pytest.raises(ValidationError):
        Verdict(action_id="a1", verdict=VerdictType.EXECUTE, risk_score=score)


def test_unknown_verdict_string_is_rejected():
    """A verdict we do not understand is not an approval."""
    with pytest.raises(ValidationError):
        Verdict(action_id="a1", verdict="probably_fine", risk_score=0.1)


def test_unknown_field_in_verdict_is_rejected():
    with pytest.raises(ValidationError):
        Verdict(
            action_id="a1", verdict=VerdictType.EXECUTE, risk_score=0.1, force_execute=True
        )


def test_verdict_round_trips_over_the_wire():
    v = Verdict(
        action_id="a1",
        verdict=VerdictType.BLOCK_ESCALATE,
        risk_score=0.95,
        reasons=["policy: hard limit exceeded"],
        complaint_ref="MOCK-REF-00042",
    )
    parsed = Verdict.model_validate(json.loads(json.dumps(v.to_wire())))
    assert parsed.verdict is VerdictType.BLOCK_ESCALATE
    assert parsed.approves_execution is False
