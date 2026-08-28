"""Executor abstraction -- the last step, and the only one that moves value.

An executor is reachable from exactly one place: the security layer's `/execute`
handler, after an approval has been redeemed. The agent holds no reference to
one. That is the enforcement of the project's central rule.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from shared.contracts.execution import ExecutionResult
from shared.contracts.proposed_action import ProposedAction


class ExecutionError(RuntimeError):
    """Execution could not be carried out. Never means 'assume it worked'."""


@runtime_checkable
class Executor(Protocol):
    mock: bool
    name: str

    def execute(self, action: ProposedAction, amount_usd: float) -> ExecutionResult:
        """Carry out an APPROVED action for an APPROVED amount.

        `amount_usd` is passed separately from `action.amount_usd` on purpose:
        under a CONSTRAIN verdict the approved amount is smaller than the
        requested one, and the executor must move the approved figure.
        """
        ...
