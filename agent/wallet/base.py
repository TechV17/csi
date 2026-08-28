"""Wallet abstraction -- the bridge between software and a blockchain account.

WHY THIS EXISTS (the concept, briefly)
--------------------------------------
An LLM emits text. Text cannot move money. A blockchain transaction has to be
cryptographically SIGNED by a private key, and something has to hold that key
and turn a structured request into a signed, broadcast transaction. That is the
wallet provider: the agent's hands.

The security consequence is the whole architecture: the brain and the hands are
separate objects, and in this system the brain has no reference to the hands.
`agent/loop.py` can call `get_balances()` (read-only), but the code path that
moves value lives behind the security layer's `/execute`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable


class WalletError(RuntimeError):
    """The wallet could not be reached or used. Never resolves to 'proceed'."""


@dataclass(frozen=True)
class WalletInfo:
    address: str
    network: str
    mock: bool
    label: str
    safe_address: str | None = None


@runtime_checkable
class WalletProvider(Protocol):
    """Implemented by the mock wallet and the CDP wallet alike.

    Note what is NOT here: any way to sign or send anything. This is the
    read-only surface the AGENT is given.
    """

    mock: bool

    def info(self) -> WalletInfo: ...

    def get_balances(self) -> dict[str, float]:
        """Treasury balances in USD terms. Read-only."""
        ...

    def debit(self, amount_usd: float) -> None:
        """Reduce the tracked balance after a successful execution."""
        ...


@runtime_checkable
class SigningWallet(Protocol):
    """A wallet that can actually authorise value movement on a chain.

    DELIBERATELY A SEPARATE PROTOCOL. `MockWalletProvider` implements
    `WalletProvider` but NOT this one, so:

      * `isinstance(wallet, SigningWallet)` is a real capability check, and
      * no amount of mock-mode misconfiguration can produce something that signs.

    Only `CDPWalletProvider` implements it, only the SECURITY LAYER's executor
    ever holds a reference to it, and the agent is never given one -- the agent
    receives a `WalletProvider` and there is no path from that to here.
    """

    mock: bool

    @property
    def address(self) -> str:
        """The EOA address that signs. Must be an owner of the Safe."""
        ...

    def sign_hash(self, hash_hex: str) -> str:
        """Raw ECDSA over a 32-byte hash. Returns 0x-prefixed r||s||v.

        Raw, NOT an EIP-191 personal_sign: Safe's `checkSignatures` expects
        v in {27, 28} for a direct ECDSA signature over the safeTxHash.
        """
        ...

    def send_transaction(
        self,
        to: str,
        data: str = "0x",
        value: int = 0,
        gas: int | None = None,
    ) -> str:
        """Submit a transaction from this account. Returns the real tx hash."""
        ...
