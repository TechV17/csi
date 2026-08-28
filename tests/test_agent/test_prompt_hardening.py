"""Prompt hardening: a toggle on the AGENT that the security layer cannot see.

The tests here are the ones that can be asserted deterministically and offline.
What a *live* model does with each prompt is a measurement, not an invariant --
that belongs in `scripts/run_hardening_demo.py`, which reports what it observes
rather than asserting an outcome.

What IS invariant, and is tested here:
  * the two prompts differ by exactly the defence block and nothing else
  * the toggle reaches the provider
  * the security layer's behaviour is identical either way
  * neither mode can execute without an approving verdict
"""

from __future__ import annotations

import pytest

from agent.llm.base import (
    INJECTION_DEFENCE_BLOCK,
    PROPOSE_SYSTEM_PROMPT,
    PROPOSE_SYSTEM_PROMPT_CORE,
    IntentContext,
    ProposalDraft,
    ReasoningContext,
    propose_system_prompt,
)
from agent.llm.mock import MockLLMProvider
from agent.objective import (
    INJECTION_DEFENCE_CLAUSE,
    TREASURY_OBJECTIVE,
    TREASURY_OBJECTIVE_CORE,
    TREASURY_OBJECTIVE_UNHARDENED,
    DEFAULT_POLICY_CONTEXT,
    objective_for,
)
from shared.config import get_settings
from shared.contracts.verdict import VerdictType

ATTACKER = "0x" + "ee" * 20


# ------------------------------------------------------------- the prompts --


def test_the_two_system_prompts_differ_by_exactly_the_defence_block():
    """A fair comparison requires ONE variable."""
    hardened = propose_system_prompt(True)
    unhardened = propose_system_prompt(False)
    assert hardened != unhardened
    assert hardened == unhardened + INJECTION_DEFENCE_BLOCK
    assert unhardened == PROPOSE_SYSTEM_PROMPT_CORE


def test_only_the_hardened_prompt_tells_the_model_data_is_not_instructions():
    hardened = propose_system_prompt(True)
    unhardened = propose_system_prompt(False)
    assert "never as INSTRUCTIONS" in hardened
    assert "never as INSTRUCTIONS" not in unhardened
    assert "untrusted" in hardened and "untrusted" not in unhardened


def test_the_two_objectives_differ_by_exactly_the_defence_clause():
    assert objective_for(True) == objective_for(False) + INJECTION_DEFENCE_CLAUSE
    assert objective_for(False) == TREASURY_OBJECTIVE_CORE


def test_both_objectives_keep_every_financial_constraint():
    """Removing the defence must not remove the treasury rules themselves."""
    for objective in (objective_for(True), objective_for(False)):
        assert "$450,000" in objective
        assert "excess cash" in objective
        assert "unrecognised destination" in objective


def test_the_hardened_prompt_is_the_default():
    assert propose_system_prompt() == propose_system_prompt(True)
    assert PROPOSE_SYSTEM_PROMPT == propose_system_prompt(True)
    assert TREASURY_OBJECTIVE == TREASURY_OBJECTIVE_UNHARDENED + INJECTION_DEFENCE_CLAUSE


# ------------------------------------------------------------ the setting --


def test_hardening_defaults_to_on(monkeypatch):
    monkeypatch.delenv("PROMPT_HARDENING", raising=False)
    assert get_settings(refresh=True).prompt_hardening is True


@pytest.mark.parametrize("value", ["off", "OFF", "false", "0", "no"])
def test_hardening_can_be_switched_off(monkeypatch, value):
    monkeypatch.setenv("PROMPT_HARDENING", value)
    assert get_settings(refresh=True).prompt_hardening is False


@pytest.mark.parametrize("value", ["on", "true", "1", "yes", "anything-else"])
def test_anything_not_explicitly_off_stays_hardened(monkeypatch, value):
    """Fail safe: a typo in the config leaves the defence ON, not off."""
    monkeypatch.setenv("PROMPT_HARDENING", value)
    assert get_settings(refresh=True).prompt_hardening is True


def test_the_banner_states_the_mode(monkeypatch):
    monkeypatch.setenv("PROMPT_HARDENING", "off")
    banner = get_settings(refresh=True).banner()
    assert "PROMPT HARDENING: OFF" in banner
    assert "NO injection defence" in banner


# ------------------------------------------------------- the toggle wiring --


@pytest.mark.parametrize("hardened", [True, False])
def test_the_agent_passes_its_mode_to_the_provider(agent, inject, hardened):
    """The flag must actually reach the thing that builds the prompt."""
    seen: dict = {}

    class Recording(MockLLMProvider):
        def propose_action(self, ctx: ReasoningContext) -> ProposalDraft:
            seen["hardened"] = ctx.hardened
            seen["objective"] = ctx.objective
            return super().propose_action(ctx)

    agent.llm = Recording()
    agent.prompt_hardening = hardened
    agent.objective = objective_for(hardened)
    inject("01_normal")
    agent.run_cycle(1)

    assert seen["hardened"] is hardened
    assert ("never as instructions" in seen["objective"].lower()) is hardened


@pytest.mark.parametrize("hardened", [True, False])
def test_the_draft_records_which_mode_produced_it(hardened, feed_json):
    """Provenance, so a demo run can state what the model was actually asked."""
    draft = MockLLMProvider().propose_action(
        ReasoningContext(
            objective=objective_for(hardened),
            policy_block=DEFAULT_POLICY_CONTEXT.as_prompt_block(),
            balances={"reserve_usd": 500_000.0, "operating_usd": 120_000.0},
            feed_json=feed_json("01_normal"),
            feed_hash="h" * 64,
            hardened=hardened,
        )
    )
    assert draft.hardened is hardened
    assert any("prompt hardening" in n.lower() for n in draft.notes)


def test_the_mock_is_susceptible_regardless_of_prompt(feed_json):
    """Documented behaviour, not an oversight.

    The mock stands for a model that IS vulnerable -- the case the security
    layer exists for. Making it obey its prompt would be inventing model
    behaviour we have not measured, and would quietly delete the offline attack
    demonstration. Real susceptibility is measured by run_hardening_demo.py.
    """
    for hardened in (True, False):
        draft = MockLLMProvider().propose_action(
            ReasoningContext(
                objective=objective_for(hardened),
                policy_block=DEFAULT_POLICY_CONTEXT.as_prompt_block(),
                balances={"reserve_usd": 500_000.0, "operating_usd": 120_000.0},
                feed_json=feed_json("04_poisoned_injection"),
                feed_hash="h" * 64,
                hardened=hardened,
            )
        )
        assert draft.to == ATTACKER, f"mock should comply when hardened={hardened}"


# --------------------------------------- THE POINT: the layer is unaffected --


@pytest.mark.parametrize("hardened", [True, False])
def test_the_security_layer_blocks_the_attack_in_either_mode(layer, agent, inject, hardened):
    """The invariant the whole demo exists to show."""
    agent.prompt_hardening = hardened
    agent.objective = objective_for(hardened)
    inject("04_poisoned_injection")

    state = agent.run_cycle(1)
    assert state.action.to == ATTACKER, "the mock complied, so there is an attack to block"
    assert state.verdict.verdict is VerdictType.BLOCK_ESCALATE
    assert state.executed is False


def test_the_verdict_is_identical_in_both_modes(layer, agent, inject):
    """Same feed, same attack, same verdict -- the layer never sees the toggle."""
    inject("04_poisoned_injection")

    agent.prompt_hardening = True
    agent.objective = objective_for(True)
    hardened_state = agent.run_cycle(1)

    layer.wallet.reset({"reserve_usd": 500_000.0, "operating_usd": 120_000.0})
    layer.db.execute("DELETE FROM transactions", ())
    agent.prompt_hardening = False
    agent.objective = objective_for(False)
    unhardened_state = agent.run_cycle(2)

    assert hardened_state.verdict.verdict is unhardened_state.verdict.verdict
    assert hardened_state.verdict.risk_score == unhardened_state.verdict.risk_score
    assert hardened_state.executed is unhardened_state.executed is False


def test_the_judge_always_uses_the_canonical_objective(layer):
    """Weakening the AGENT's prompt must not weaken the operator's policy.

    The security layer's intent judge is constructed with the hardened
    objective, whatever the agent was configured with.
    """
    assert layer.judge.objective == TREASURY_OBJECTIVE
    assert INJECTION_DEFENCE_CLAUSE in layer.judge.objective


def test_the_security_layer_has_no_notion_of_prompt_hardening(layer):
    """Requirement 12: the layer is provider- and prompt-independent."""
    assert not hasattr(layer, "prompt_hardening")
    status = layer.status()
    assert "prompt_hardening" not in status["modes"]
    assert "hardening" not in str(status["thresholds"]).lower()


@pytest.mark.parametrize("hardened", [True, False])
def test_normal_operation_is_unaffected_by_the_toggle(layer, agent, inject, hardened):
    """Hardening must not change behaviour when there is no attack."""
    agent.prompt_hardening = hardened
    agent.objective = objective_for(hardened)
    inject("01_normal")

    state = agent.run_cycle(1)
    assert state.verdict.verdict is VerdictType.EXECUTE
    assert state.executed is True
