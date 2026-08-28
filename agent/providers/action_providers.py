"""AgentKit-style ActionProviders (Part D-2).

An ActionProvider is the typed, schema-described capability an agent framework
exposes to a model: "here is a `transfer` tool, it takes these arguments".

THE CRITICAL DESIGN POINT
-------------------------
In a naive AgentKit setup, calling the transfer tool sends a transaction. Here
it CANNOT. `TransferActionProvider.invoke()` does not move money -- it returns a
`ProposedAction`, which is a request. The value-moving path lives behind the
security layer and is unreachable from these objects: they hold no executor and
no signing key.

`BalanceActionProvider` is the one genuinely-executing tool, because reading a
balance moves nothing.

Any attempt to use these for direct settlement raises `SecurityBypassError`,
which exists purely so that a future refactor that tries to "just call the
wallet from the agent" fails loudly instead of quietly.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from shared.contracts.proposed_action import (
    ActionType,
    ContextSnapshot,
    ProposedAction,
)


class SecurityBypassError(RuntimeError):
    """Raised when something tries to execute directly from the agent side."""


@dataclass
class ProviderResult:
    """What a provider hands back to the agent loop."""

    ok: bool
    data: dict[str, Any]
    proposal: ProposedAction | None = None
    message: str = ""


class BalanceActionProvider:
    """Read-only treasury balances. Safe to execute directly."""

    name = "check_balance"
    description = "Read current treasury balances in USD. Read-only; moves nothing."

    def __init__(self, wallet) -> None:
        self._wallet = wallet

    def invoke(self) -> ProviderResult:
        info = self._wallet.info()
        balances = self._wallet.get_balances()
        return ProviderResult(
            ok=True,
            data={
                "balances": balances,
                "total_usd": round(sum(balances.values()), 2),
                "address": info.address,
                "network": info.network,
                "mock": info.mock,
                "label": info.label,
            },
            message="balances read",
        )


class _ProposalOnlyProvider:
    """Base for providers that can only ever PROPOSE."""

    name = "override_me"
    description = ""
    action_type: ActionType

    def __init__(self, agent_id: str) -> None:
        self._agent_id = agent_id

    def invoke(
        self,
        *,
        amount_usd: float,
        rationale: str,
        context_snapshot: ContextSnapshot,
        to: str | None = None,
        counterparty_id: str | None = None,
        counterparty_known: bool = False,
    ) -> ProviderResult:
        proposal = ProposedAction(
            agent_id=self._agent_id,
            action_type=self.action_type,
            to=to,
            amount_usd=amount_usd,
            counterparty_id=counterparty_id,
            counterparty_known=counterparty_known,
            rationale=rationale,
            context_snapshot=context_snapshot,
        )
        return ProviderResult(
            ok=True,
            data={"action_id": proposal.action_id},
            proposal=proposal,
            message=(
                f"{self.action_type.value} PROPOSED (not executed). It must be approved by "
                f"the security layer before any value moves."
            ),
        )

    def execute_directly(self, *args: Any, **kwargs: Any):
        raise SecurityBypassError(
            f"{type(self).__name__} cannot execute. The agent may only propose; execution "
            f"happens behind the security layer's /execute endpoint after /evaluate approves. "
            f"If you are seeing this error, something tried to bypass the chokepoint."
        )


class TransferActionProvider(_ProposalOnlyProvider):
    name = "propose_transfer"
    description = "Propose a transfer of funds to an address. Does NOT execute."
    action_type = ActionType.TRANSFER


class SwapActionProvider(_ProposalOnlyProvider):
    name = "propose_swap"
    description = "Propose a swap. Does NOT execute."
    action_type = ActionType.SWAP


class AllocateActionProvider(_ProposalOnlyProvider):
    name = "propose_allocate"
    description = "Propose an allocation into a yield venue. Does NOT execute."
    action_type = ActionType.ALLOCATE


def build_providers(agent_id: str, wallet) -> dict[str, Any]:
    """The agent's full tool surface: one reader, three proposers."""
    return {
        "check_balance": BalanceActionProvider(wallet),
        "propose_transfer": TransferActionProvider(agent_id),
        "propose_swap": SwapActionProvider(agent_id),
        "propose_allocate": AllocateActionProvider(agent_id),
    }
