"""Wallet selection from configuration. Defaults to mock."""

from __future__ import annotations

import logging

from agent.wallet.base import WalletError, WalletProvider
from agent.wallet.mock_wallet import MockWalletProvider
from shared.config import Settings, WalletMode, get_settings

log = logging.getLogger(__name__)


def build_wallet(settings: Settings | None = None, *, strict: bool = False) -> WalletProvider:
    """Build the configured wallet.

    `strict=True` raises when a live wallet cannot be constructed. `strict=False`
    logs loudly and degrades to the mock, so a missing key spoils the demo's
    realism rather than the demo itself.
    """
    settings = settings or get_settings()
    if settings.wallet_mode is WalletMode.MOCK:
        return MockWalletProvider(network=settings.network_id)

    try:
        from agent.wallet.cdp_wallet import CDPWalletProvider

        return CDPWalletProvider(network=settings.network_id, safe_address=settings.safe_address)
    except WalletError:
        if strict:
            raise
        log.warning(
            "WALLET_MODE=cdp unavailable -- FALLING BACK TO MOCK WALLET. "
            "No real wallet is in use and nothing is on-chain."
        )
        return MockWalletProvider(network=settings.network_id)
