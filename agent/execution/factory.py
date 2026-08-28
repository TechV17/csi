"""Executor selection from configuration. Defaults to mock.

Note the asymmetry with the wallet factory: an executor is what MOVES MONEY, so
`EXECUTION_MODE=testnet` that cannot be constructed RAISES by default instead of
degrading. Silently downgrading a real-execution request to a simulation would
tell an operator their transaction settled when nothing happened.
"""

from __future__ import annotations

import logging

from agent.execution.base import Executor
from agent.execution.mock_executor import MockExecutor
from shared.config import ExecutionMode, Settings, get_settings

log = logging.getLogger(__name__)


def build_executor(
    wallet,
    settings: Settings | None = None,
    *,
    allow_fallback: bool = False,
    dry_run: bool = False,
) -> Executor:
    """Build the configured executor.

    `EXECUTION_MODE=testnet` NEVER silently degrades to a mock. `allow_fallback`
    is retained only for callers that explicitly want a lenient mock path; the
    security layer passes False, so a misconfigured live deployment fails at
    startup instead of quietly simulating and reporting success.
    """
    settings = settings or get_settings()
    if settings.execution_mode is ExecutionMode.MOCK:
        return MockExecutor(wallet, network=settings.network_id)

    from agent.execution.base import ExecutionError
    from agent.execution.safe_executor import SafeExecutor

    try:
        return SafeExecutor(
            wallet, network=settings.network_id, settings=settings, dry_run=dry_run
        )
    except ExecutionError:
        if not allow_fallback:
            raise
        log.error(
            "EXECUTION_MODE=testnet unavailable -- falling back to MOCK execution. "
            "NOTHING WILL BE SENT ON-CHAIN."
        )
        return MockExecutor(wallet, network=settings.network_id)
