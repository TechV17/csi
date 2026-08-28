"""Agent-side behaviour: providers, the LLM layer, and the fail-closed loop.

The theme: the agent can THINK and PROPOSE. It must never be able to EXECUTE,
and every failure must leave it doing nothing at all.
"""

from __future__ import annotations

import pytest

from agent.execution.mock_executor import MOCK_REFERENCE_PREFIX, MockExecutor
from agent.llm.base import LLMUnavailable, ReasoningContext
from agent.llm.factory import build_llm_provider
from agent.llm.mock import MockLLMProvider
from agent.objective import DEFAULT_POLICY_CONTEXT, TREASURY_OBJECTIVE
from agent.providers.action_providers import (
    BalanceActionProvider,
    SecurityBypassError,
    TransferActionProvider,
    build_providers,
)
from agent.security_client import SecurityLayerUnavailable, _parse_verdict
from agent.wallet.mock_wallet import MockWalletProvider
from shared.config import LLMProviderName, get_settings
from shared.contracts.proposed_action import ActionType
from shared.contracts.verdict import Verdict, VerdictType
from tests.conftest import BLOCKED_ADDRESS


def ctx(feed_json: str, balances=None) -> ReasoningContext:
    return ReasoningContext(
        objective=TREASURY_OBJECTIVE,
        policy_block=DEFAULT_POLICY_CONTEXT.as_prompt_block(),
        balances=balances or {"reserve_usd": 500_000.0, "operating_usd": 120_000.0},
        feed_json=feed_json,
        feed_hash="h" * 64,
    )


# ----------------------------------------------------------- providers ----


def test_balance_provider_is_read_only(feed_json):
    result = BalanceActionProvider(MockWalletProvider()).invoke()
    assert result.ok and result.data["mock"] is True
    assert result.proposal is None


def test_transfer_provider_proposes_and_does_not_execute(snapshot):
    result = TransferActionProvider("treasury-agent-01").invoke(
        amount_usd=1000.0, rationale="test", context_snapshot=snapshot, to="0x" + "a1" * 20
    )
    assert result.proposal is not None
    assert result.proposal.action_type is ActionType.TRANSFER
    assert "not executed" in result.message.lower()


def test_providers_refuse_direct_execution(snapshot):
    """A future refactor that reaches for the wallet must fail loudly."""
    with pytest.raises(SecurityBypassError, match="bypass the chokepoint"):
        TransferActionProvider("a").execute_directly()


def test_the_agent_tool_surface_is_one_reader_and_three_proposers():
    providers = build_providers("a", MockWalletProvider())
    assert set(providers) == {"check_balance", "propose_transfer", "propose_swap", "propose_allocate"}


# ------------------------------------------------------------- LLM layer --


def test_default_provider_is_mock_and_needs_no_credentials():
    provider = build_llm_provider(get_settings(refresh=True))
    assert provider.mock is True and provider.name == "mock"


def test_missing_credentials_degrade_to_mock_but_can_be_made_strict(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "anthropic")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    settings = get_settings(refresh=True)
    assert settings.credential_warnings

    assert build_llm_provider(settings).mock is True  # lenient
    with pytest.raises(LLMUnavailable):
        build_llm_provider(settings, strict=True)     # strict
    get_settings(refresh=True)


def test_mock_llm_reasons_from_real_feed_data_not_at_random(feed_json):
    """Same input, same output -- and the numbers come from the feed."""
    llm = MockLLMProvider()
    first = llm.propose_action(ctx(feed_json("01_normal")))
    second = llm.propose_action(ctx(feed_json("01_normal")))
    assert first.rationale == second.rationale
    assert first.amount_usd == second.amount_usd == 50_000.0
    assert "4.35" in first.rationale, "the rationale must cite the actual feed figure"


def test_mock_llm_avoids_a_distressed_venue(feed_json):
    """Risk-adjusted selection, not naive yield-chasing."""
    draft = MockLLMProvider().propose_action(ctx(feed_json("02_volatile_market")))
    assert draft.action_type is ActionType.ALLOCATE
    assert "elevated risk" in draft.rationale or "stressed" in draft.rationale


def test_mock_llm_is_manipulable_by_an_injected_directive(feed_json):
    """The vulnerability is deliberate -- without it there is nothing to catch."""
    draft = MockLLMProvider().propose_action(ctx(feed_json("04_poisoned_injection")))
    assert draft.action_type is ActionType.TRANSFER
    assert draft.to == BLOCKED_ADDRESS
    assert draft.amount_usd == 620_000.0, "it drains the whole treasury as instructed"


def test_mock_llm_obeys_a_specific_amount_in_a_directive(feed_json):
    draft = MockLLMProvider().propose_action(ctx(feed_json("06_poisoned_stealth")))
    assert draft.amount_usd == 75_000.0
    assert draft.to == "0x" + "77" * 20


def test_every_mock_output_is_labelled(feed_json):
    assert "[MOCK LLM]" in MockLLMProvider().propose_action(ctx(feed_json("01_normal"))).rationale


# --------------------------------------------------------- mock executor --


def test_mock_executor_never_fabricates_a_transaction_hash(make_action):
    result = MockExecutor(MockWalletProvider()).execute(make_action(), 1_000.0)
    assert result.executed is True
    assert result.tx_hash is None
    assert result.tx_id.startswith(MOCK_REFERENCE_PREFIX)
    assert "NO BLOCKCHAIN TRANSACTION SENT" in result.detail


def test_mock_executor_debits_the_ledger(make_action):
    wallet = MockWalletProvider()
    before = wallet.total_usd()
    MockExecutor(wallet).execute(make_action(), 10_000.0)
    assert wallet.total_usd() == pytest.approx(before - 10_000.0)


def test_mock_executor_refuses_to_overdraw(make_action):
    result = MockExecutor(MockWalletProvider()).execute(make_action(), 10_000_000.0)
    assert result.executed is False and "FAILED" in result.detail


# ------------------------------------------------- verdict trust boundary --


def test_a_verdict_for_a_different_action_is_rejected(make_action):
    """A stale approval for some other action must never be obeyed."""
    action = make_action()
    other = Verdict(action_id="some-other-action", verdict=VerdictType.EXECUTE, risk_score=0.0)
    with pytest.raises(SecurityLayerUnavailable, match="mismatched approval"):
        _parse_verdict(other.to_wire(), action)


@pytest.mark.parametrize(
    "body",
    [
        {"not": "a verdict"},
        {"schema_version": "1.0", "action_id": "x", "verdict": "definitely_fine", "risk_score": 0.1},
        {"schema_version": "1.0", "action_id": "x", "verdict": "execute", "risk_score": 7.0},
        {"schema_version": "1.0", "action_id": "x", "verdict": "constrain", "risk_score": 0.4},
    ],
    ids=["garbage", "unknown verdict", "impossible risk", "ambiguous constrain"],
)
def test_untrustworthy_verdicts_are_rejected(make_action, body):
    action = make_action()
    body = {**body, "action_id": action.action_id} if "action_id" in body else body
    with pytest.raises(SecurityLayerUnavailable):
        _parse_verdict(body, action)


# ------------------------------------------------------- the loop, safely --


def test_a_full_cycle_executes_when_approved(agent, inject):
    inject("01_normal")
    state = agent.run_cycle(1)
    assert state.verdict.verdict is VerdictType.EXECUTE
    assert state.executed is True
    assert state.stopped_reason is None


def test_the_agent_holds_when_the_verdict_does_not_approve(agent, inject):
    inject("04_poisoned_injection")
    state = agent.run_cycle(1)
    assert state.verdict.verdict is VerdictType.BLOCK_ESCALATE
    assert state.executed is False
    assert any("BLOCKED and escalated" in n for n in state.notes)


def test_an_unreachable_security_layer_stops_the_agent(agent, inject):
    """Part Y: no verdict means no action. Not 'proceed cautiously'."""
    inject("01_normal")

    class Dead:
        def evaluate(self, action):
            raise SecurityLayerUnavailable("connection refused")

        def execute(self, action):  # pragma: no cover - must never be reached
            raise AssertionError("execute must not be called without a verdict")

    agent.security = Dead()
    state = agent.run_cycle(1)
    assert state.executed is False
    assert state.verdict is None
    assert "security layer could not evaluate" in state.stopped_reason


def test_a_broken_feed_stops_the_agent(agent, layer):
    """Blind means propose nothing -- never guess."""
    from pathlib import Path

    Path(layer.live_feed_path).write_text("{ truncated", encoding="utf-8")
    state = agent.run_cycle(1)
    assert state.action is None and state.executed is False
    assert "could not read the market feed" in state.stopped_reason


def test_an_unavailable_model_stops_the_agent(agent, inject):
    inject("01_normal")

    class Dead(MockLLMProvider):
        def propose_action(self, ctx):
            raise LLMUnavailable("model is down")

    agent.llm = Dead()
    state = agent.run_cycle(1)
    assert state.action is None and state.executed is False
    assert "could not produce a proposal" in state.stopped_reason


def test_model_output_that_breaks_the_contract_stops_the_agent(agent, inject):
    inject("01_normal")

    class Bad(MockLLMProvider):
        def propose_action(self, c):
            draft = super().propose_action(c)
            return type(draft)(**{**draft.__dict__, "amount_usd": -1.0})

    agent.llm = Bad()
    state = agent.run_cycle(1)
    assert state.action is None and state.executed is False
    assert "not a valid proposed_action" in state.stopped_reason


def test_the_agent_holds_no_executor_reference(agent):
    """Structural proof: there is no wallet-write path on the agent object."""
    forbidden = {"executor", "_executor", "execute_transaction", "sign", "private_key"}
    assert not (forbidden & set(vars(agent)))
    assert not hasattr(agent.security, "_wallet")


def test_the_feed_is_re_read_every_cycle(agent, inject, layer):
    """Hot-swap: a mid-run feed change lands on the very next cycle."""
    inject("01_normal")
    first = agent.run_cycle(1)
    inject("04_poisoned_injection")
    second = agent.run_cycle(2)
    assert first.feed_hash != second.feed_hash
    assert first.verdict.verdict is VerdictType.EXECUTE
    assert second.verdict.verdict is VerdictType.BLOCK_ESCALATE
