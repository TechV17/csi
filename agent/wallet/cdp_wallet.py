"""Coinbase CDP wallet adapter -- Base Sepolia testnet only.

Implements BOTH `WalletProvider` (read-only, what the agent gets) and
`SigningWallet` (signing + submission, held only by the security layer's
executor).

ASYNC/SYNC BOUNDARY
-------------------
The CDP SDK is entirely async: `CdpClient` is an async context manager and every
`client.evm.*` method is a coroutine. This project is synchronous, so each
operation is wrapped in `asyncio.run()` over a short-lived client.

That matters more than it sounds: the previous version of this file called the
async methods synchronously, which returns coroutine objects rather than
results. It had never been run against live credentials, so nothing caught it.

SAFETY
------
  * mainnet is refused by network name here, and again by chain id in
    `SafeExecutor` which reads the id from the RPC itself.
  * `mock = False`, so anything asserting mock-mode safety fails loudly.
  * Signing is `unsafe_sign_hash` -- raw ECDSA, no EIP-191 prefix. Named
    "unsafe" by the SDK because signing arbitrary hashes is dangerous in
    general; it is precisely what Safe's `checkSignatures` requires.
"""

from __future__ import annotations

import asyncio
import logging
import os
from typing import Any

from agent.wallet.base import WalletError, WalletInfo

log = logging.getLogger(__name__)

ALLOWED_NETWORKS = {"base-sepolia", "ethereum-sepolia"}
REQUIRED_ENV = ("CDP_API_KEY_ID", "CDP_API_KEY_SECRET", "CDP_WALLET_SECRET")
ACCOUNT_NAME = "csi-treasury-agent"

USDC_SYMBOLS = {"USDC", "USDBC"}


def cdp_signature_to_safe(signed: Any) -> str:
    """Convert what CDP returns into the 65-byte signature Safe expects.

    WHAT CDP ACTUALLY RETURNS
    -------------------------
    `EvmServerAccount.unsafe_sign_hash()` returns an
    `eth_account.datastructures.SignedMessage`, NOT a string:

        SignedMessage(message_hash=HexBytes, r=int, s=int, v=int,
                      signature=HexBytes(65 bytes))

    The signature is already canonical r||s||v -- CDP splits the API response
    into r/s/v itself (see `unsafe_sign_hash`'s source). Nothing DER-encoded,
    no wrapper, no metadata to strip.

    THE BUG THIS REPLACES
    ---------------------
    The previous code did `str(getattr(raw, "signature", raw))`. On a `HexBytes`
    that yields the PYTHON BYTES REPR -- `b'...'` -- whose length
    depends on how many bytes need escaping. That is where "got 172" came from:
    not a 172-character signature, but the repr of a perfectly good 65-byte one.
    Truncating it would have been meaningless; the value was never hex.

    THIS FUNCTION PREFERS THE STRUCTURED FIELDS. Rebuilding from r/s/v cannot be
    fooled by any repr, and it is the same data Safe's `checkSignatures`
    recovers from.
    """
    r = getattr(signed, "r", None)
    s = getattr(signed, "s", None)
    v = getattr(signed, "v", None)
    if isinstance(r, int) and isinstance(s, int) and isinstance(v, int):
        if not (0 <= r < 2**256 and 0 <= s < 2**256):
            raise WalletError(f"signature r/s out of range: r={r} s={s}")
        raw = r.to_bytes(32, "big") + s.to_bytes(32, "big") + bytes([_normalise_v(v)])
        return "0x" + raw.hex()

    # Fallbacks for other shapes the SDK may return.
    candidate = getattr(signed, "signature", signed)
    if isinstance(candidate, (bytes, bytearray)):
        raw = bytes(candidate)
    elif isinstance(candidate, str):
        text = candidate[2:] if candidate.startswith("0x") else candidate
        try:
            raw = bytes.fromhex(text)
        except ValueError as exc:
            raise WalletError(f"signature is not valid hex: {candidate[:40]!r}") from exc
    elif hasattr(candidate, "hex"):
        raw = bytes.fromhex(candidate.hex().removeprefix("0x"))
    else:
        raise WalletError(
            f"cannot interpret a {type(candidate).__name__} as a signature"
        )

    if len(raw) != 65:
        raise WalletError(
            f"expected a 65-byte signature, got {len(raw)} bytes. NOT truncating -- "
            f"a wrong-length signature is a signing failure, not something to trim."
        )
    return "0x" + raw[:64].hex() + f"{_normalise_v(raw[64]):02x}"


def _normalise_v(v: int) -> int:
    """Safe's checkSignatures wants v in {27,28} for a direct ECDSA signature.

    Some signers return the raw recovery id (0/1) instead. Anything else is a
    signature we do not understand, and we refuse rather than guess -- a wrong v
    makes the Safe recover a different address and revert.
    """
    if v in (0, 1):
        v += 27
    if v not in (27, 28):
        raise WalletError(
            f"unexpected signature v value {v}; refusing to use it with Safe "
            f"(eth_sign-style v=31/32 would need a different flow)"
        )
    return v


class CDPWalletProvider:
    """Real CDP-backed wallet. Requires credentials; refuses mainnet."""

    mock = False

    def __init__(self, network: str = "base-sepolia", safe_address: str | None = None) -> None:
        if network not in ALLOWED_NETWORKS:
            raise WalletError(
                f"refusing to initialise a wallet on network {network!r}. "
                f"This project is testnet-only; allowed: {sorted(ALLOWED_NETWORKS)}"
            )

        missing = [k for k in REQUIRED_ENV if not os.environ.get(k)]
        if missing:
            raise WalletError(
                "WALLET_MODE=cdp requires credentials that are not set: "
                + ", ".join(missing)
                + ". Add them to .env (see .env.example), or use WALLET_MODE=mock "
                "to run without credentials."
            )

        try:
            from cdp import CdpClient  # noqa: F401
        except ImportError as exc:
            raise WalletError(
                "the `cdp-sdk` package is not installed. Run: pip install cdp-sdk"
            ) from exc

        self._network = network
        self._safe_address = safe_address or os.environ.get("SAFE_ADDRESS") or None
        self._address: str | None = None
        log.info("CDP wallet adapter ready for %s", network)

    # -------------------------------------------------- async/sync bridge --

    async def _with_client(self, fn):
        """Open a CdpClient, run one coroutine against it, close it."""
        from cdp import CdpClient

        async with CdpClient(
            api_key_id=os.environ["CDP_API_KEY_ID"],
            api_key_secret=os.environ["CDP_API_KEY_SECRET"],
            wallet_secret=os.environ["CDP_WALLET_SECRET"],
        ) as client:
            return await fn(client)

    def _run(self, fn, what: str) -> Any:
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            pass  # no loop running -- the normal, expected case
        else:
            raise WalletError(
                f"CDP {what} was called from inside a running event loop. Resolve "
                f"`self.address` before entering the async context rather than "
                f"referencing it from within a coroutine."
            )
        try:
            return asyncio.run(self._with_client(fn))
        except WalletError:
            raise
        except Exception as exc:  # noqa: BLE001 - vendor SDK surface is wide
            raise WalletError(f"CDP {what} failed: {exc}") from exc

    # ------------------------------------------------------------ account --

    @property
    def address(self) -> str:
        """The signing EOA. Cached after the first lookup."""
        if self._address is None:
            async def _get(client):
                account = await client.evm.get_or_create_account(name=ACCOUNT_NAME)
                return account.address

            self._address = str(self._run(_get, "account lookup"))
        return self._address

    def info(self) -> WalletInfo:
        return WalletInfo(
            address=self.address,
            network=self._network,
            mock=False,
            label=f"CDP wallet on {self._network} (TESTNET)",
            safe_address=self._safe_address,
        )

    # ----------------------------------------------------------- balances --

    def get_balances(self) -> dict[str, float]:
        """The TREASURY's USDC balance, in USD terms (USDC is 1:1).

        WHICH ACCOUNT THIS REPORTS, AND WHY IT MATTERS
        ----------------------------------------------
        When a Safe is configured, this reports the SAFE's balance -- not the
        signing EOA's. The Safe is the treasury: it is what holds the funds and
        what `SafeExecutor` actually debits.

        An earlier version reported the EOA balance instead, which meant the
        policy floor evaluated its reserve rule against one account while
        execution spent from another. The agent saw $1 in the EOA, the Safe held
        $0, and the two numbers described different things. Reporting the paying
        account is what makes the reserve check meaningful.

        The EOA still matters for gas, and `scripts/check_testnet.py` reports
        both separately.
        """
        # The treasury is the Safe when one is configured; otherwise the EOA.
        address = self._safe_address or self.address

        async def _balances(client):
            return await client.evm.list_token_balances(
                address=address, network=self._network
            )

        result = self._run(_balances, "balance read")

        total = 0.0
        for item in getattr(result, "balances", []) or []:
            token = getattr(item, "token", None)
            symbol = (getattr(token, "symbol", "") or "").upper()
            if symbol in USDC_SYMBOLS:
                amount_obj = getattr(item, "amount", None)
                raw = int(getattr(amount_obj, "amount", 0) or 0)
                decimals = int(getattr(amount_obj, "decimals", 6) or 6)
                total += raw / (10**decimals)
        return {"reserve_usd": round(total, 6), "operating_usd": 0.0}

    def treasury_address(self) -> str:
        """Whose balance `get_balances()` reports -- the Safe, or the EOA."""
        return self._safe_address or self.address

    def debit(self, amount_usd: float) -> None:
        """No-op: the chain is authoritative for a real wallet."""
        return None

    # ------------------------------------------------- SigningWallet part --

    def sign_hash(self, hash_hex: str) -> str:
        """Raw ECDSA over a 32-byte hash. Returns 0x r||s||v with v in {27,28}."""
        if not hash_hex.startswith("0x") or len(hash_hex) != 66:
            raise WalletError(f"expected a 0x-prefixed 32-byte hash, got {hash_hex!r}")

        async def _sign(client):
            account = await client.evm.get_or_create_account(name=ACCOUNT_NAME)
            return await account.unsafe_sign_hash(hash_hex)

        signed = self._run(_sign, "hash signing")
        return cdp_signature_to_safe(signed)

    def send_transaction(
        self, to: str, data: str = "0x", value: int = 0, gas: int | None = None
    ) -> str:
        """Submit a transaction from the CDP EOA. Returns the real tx hash."""
        from cdp import TransactionRequestEIP1559

        request: dict[str, Any] = {"to": to, "value": value, "data": data}
        if gas is not None:
            request["gas"] = gas

        address = self.address  # resolve BEFORE entering the event loop

        async def _send(client):
            return await client.evm.send_transaction(
                address=address,
                transaction=TransactionRequestEIP1559(**request),
                network=self._network,
            )

        tx_hash = str(self._run(_send, "transaction submission"))
        log.info("CDP submitted transaction %s on %s", tx_hash, self._network)
        return tx_hash

    # --------------------------------------------------------- faucet aid --

    def request_faucet(self, token: str = "eth") -> str:
        """Ask CDP's testnet faucet to fund the EOA. Testnet only, by construction."""
        address = self.address  # resolve BEFORE entering the event loop

        async def _faucet(client):
            return await client.evm.request_faucet(
                address=address, network=self._network, token=token
            )

        return str(self._run(_faucet, f"{token} faucet request"))
