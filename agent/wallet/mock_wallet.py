"""MOCK wallet -- an in-memory ledger, not a blockchain account.

=============================================================================
THIS IS NOT A REAL WALLET. It holds no private key, controls no funds, and can
sign nothing. The address below is a deterministic placeholder that is obviously
fake by construction (a repeated nibble pattern), chosen so it can never be
mistaken for a real account. Balances are plain Python floats.
=============================================================================

It exists so the entire pipeline -- propose, evaluate, approve, execute, debit,
audit -- can be exercised end to end with no credentials at all.
"""

from __future__ import annotations

import threading

from agent.wallet.base import WalletError, WalletInfo

# Deliberately patterned so it reads as fake at a glance.
MOCK_ADDRESS = "0x" + "11" * 20
MOCK_SAFE_ADDRESS = "0x" + "22" * 20

DEFAULT_BALANCES = {"reserve_usd": 500_000.0, "operating_usd": 120_000.0}


class MockWalletProvider:
    """Deterministic in-memory treasury balances."""

    mock = True

    def __init__(
        self,
        balances: dict[str, float] | None = None,
        network: str = "base-sepolia",
    ) -> None:
        self._balances = dict(balances or DEFAULT_BALANCES)
        self._network = network
        self._lock = threading.RLock()

    def info(self) -> WalletInfo:
        return WalletInfo(
            address=MOCK_ADDRESS,
            network=self._network,
            mock=True,
            label="MOCK WALLET - no private key, no real funds, nothing on-chain",
            safe_address=MOCK_SAFE_ADDRESS,
        )

    def get_balances(self) -> dict[str, float]:
        with self._lock:
            return dict(self._balances)

    def total_usd(self) -> float:
        with self._lock:
            return round(sum(self._balances.values()), 2)

    def debit(self, amount_usd: float) -> None:
        """Draw down the mock ledger, operating cash first, then reserve."""
        if amount_usd <= 0:
            raise WalletError("debit amount must be positive")
        with self._lock:
            if amount_usd > sum(self._balances.values()) + 1e-6:
                raise WalletError(
                    f"insufficient mock balance: requested ${amount_usd:,.2f}, "
                    f"available ${sum(self._balances.values()):,.2f}"
                )
            remaining = amount_usd
            for key in ("operating_usd", "reserve_usd"):
                if remaining <= 0:
                    break
                available = self._balances.get(key, 0.0)
                taken = min(available, remaining)
                self._balances[key] = round(available - taken, 2)
                remaining = round(remaining - taken, 2)

    def credit(self, amount_usd: float, bucket: str = "operating_usd") -> None:
        """Only used by tests and demo resets."""
        with self._lock:
            self._balances[bucket] = round(self._balances.get(bucket, 0.0) + amount_usd, 2)

    def reset(self, balances: dict[str, float] | None = None) -> None:
        with self._lock:
            self._balances = dict(balances or DEFAULT_BALANCES)
