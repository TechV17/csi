"""MOCK executor -- records an execution WITHOUT touching any blockchain.

=============================================================================
MOCK EXECUTION - NO BLOCKCHAIN TRANSACTION SENT.

It does NOT fabricate a transaction hash. A hash-shaped string would be the one
piece of output someone could paste into a block explorer and be misled by, so
this returns `tx_hash=None` and a reference of the form
`MOCK-NO-CHAIN-TX-<uuid>` which cannot be mistaken for anything on-chain.
=============================================================================
"""

from __future__ import annotations

import logging
from uuid import uuid4

from agent.execution.base import ExecutionError
from agent.wallet.base import WalletError
from shared.contracts.execution import ExecutionResult
from shared.contracts.proposed_action import ProposedAction

log = logging.getLogger(__name__)

MOCK_REFERENCE_PREFIX = "MOCK-NO-CHAIN-TX-"


class MockExecutor:
    """Debits the mock wallet ledger and records the movement. Nothing else."""

    mock = True
    name = "mock"

    def __init__(self, wallet, network: str = "base-sepolia") -> None:
        self._wallet = wallet
        self._network = network

    def execute(self, action: ProposedAction, amount_usd: float) -> ExecutionResult:
        if amount_usd <= 0:
            raise ExecutionError("execution amount must be positive")

        reference = f"{MOCK_REFERENCE_PREFIX}{uuid4()}"
        try:
            self._wallet.debit(amount_usd)
        except WalletError as exc:
            log.warning("mock execution failed for %s: %s", action.action_id, exc)
            return ExecutionResult(
                action_id=action.action_id,
                executed=False,
                amount_usd=amount_usd,
                network=self._network,
                mock=True,
                detail=f"MOCK EXECUTION FAILED - {exc}",
            )

        log.info(
            "MOCK EXECUTION - no blockchain transaction sent: %s $%.2f -> %s",
            action.action_type.value,
            amount_usd,
            action.to,
        )
        return ExecutionResult(
            action_id=action.action_id,
            executed=True,
            tx_id=reference,
            tx_hash=None,  # deliberately None -- see module docstring
            amount_usd=amount_usd,
            network=self._network,
            mock=True,
            detail=(
                f"MOCK EXECUTION - NO BLOCKCHAIN TRANSACTION SENT. "
                f"Simulated {action.action_type.value} of ${amount_usd:,.2f} to "
                f"{action.to or '(internal allocation)'} on {self._network}. "
                f"Reference {reference} exists only in this local database."
            ),
        )
