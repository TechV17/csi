"""Safe smart account executor on Base Sepolia.

    security-approved action -> Safe transaction -> Base Sepolia -> real tx hash

WHERE THIS SITS
---------------
Held ONLY by the security layer, and reached ONLY from `SecurityLayer.execute()`
after `ExecutionGate.redeem()` has validated a single-use, fingerprint-bound,
unexpired, approving record. The agent has no reference to it. Nothing in this
file re-checks approval, because nothing can reach it without one.

WHAT A SAFE IS, AND WHY
-----------------------
A plain EOA has one key: whoever holds it moves everything, instantly. A Safe is
a contract that owns the funds and releases them only when its own rules pass.
Here it is a realistic corporate-treasury vehicle and a future home for an
on-chain Guard, so the policy floor could eventually be enforced by the chain
itself rather than only by this service.

THE FLOW
--------
    1. encode ERC-20 `transfer(recipient, units)`
    2. build the Safe tx and ask the CONTRACT for `getTransactionHash(...)`
    3. sign that hash with the CDP owner EOA (raw ECDSA, v in {27,28})
    4. submit `execTransaction(...)` from the same EOA, which pays gas
    5. wait for the receipt and return the REAL transaction hash

SAFETY RAILS -- all of these refuse rather than degrade:
  * chain id read from the RPC must be a known testnet
  * the signing EOA must be an owner of the Safe
  * Safe threshold must be 1 (there is no second signer in this architecture)
  * amount must be at or below MAX_LIVE_TRANSFER_USD
  * a reverted transaction is reported as failed, with its real hash
  * `dry_run=True` builds and returns everything WITHOUT submitting
"""

from __future__ import annotations

import logging
import os

from agent.execution.base import ExecutionError
from agent.execution.chain import (
    ChainError,
    build_safe_transaction,
    connect,
    encode_erc20_transfer,
    encode_exec_transaction,
    explorer_url,
    load_safe,
    load_token,
    to_units,
    token_balance,
)
from agent.wallet.base import SigningWallet
from shared.config import Settings, get_settings
from shared.contracts.execution import ExecutionResult
from shared.contracts.proposed_action import ProposedAction

log = logging.getLogger(__name__)

RECEIPT_TIMEOUT_SECONDS = 180


class SafeExecutor:
    """Executes security-approved actions through a Safe on Base Sepolia."""

    mock = False
    name = "safe-base-sepolia"

    def __init__(
        self,
        wallet,
        network: str = "base-sepolia",
        settings: Settings | None = None,
        dry_run: bool = False,
    ) -> None:
        self.settings = settings or get_settings()
        self.dry_run = dry_run

        rpc_url = os.environ.get("BASE_SEPOLIA_RPC_URL")
        safe_address = os.environ.get("SAFE_ADDRESS")
        missing = [
            name for name, value in
            (("BASE_SEPOLIA_RPC_URL", rpc_url), ("SAFE_ADDRESS", safe_address))
            if not value
        ]
        if missing:
            raise ExecutionError(
                "EXECUTION_MODE=testnet requires configuration that is not set: "
                + ", ".join(missing)
                + ". Add it to .env (see .env.example), or use EXECUTION_MODE=mock."
            )

        # The wallet must be able to SIGN. A mock wallet does not implement
        # SigningWallet, so this is what stops mock mode reaching a chain.
        if not isinstance(wallet, SigningWallet):
            raise ExecutionError(
                f"{type(wallet).__name__} cannot sign, so it cannot execute on-chain. "
                f"EXECUTION_MODE=testnet requires WALLET_MODE=cdp."
            )

        try:
            self._w3, self.chain_id, self._network = connect(rpc_url)
            self._safe = load_safe(self._w3, safe_address)
            self._token = load_token(self._w3, self.settings.usdc_contract_address)
        except ChainError as exc:
            raise ExecutionError(str(exc)) from exc

        self._wallet = wallet
        owner = self._w3.to_checksum_address(wallet.address)

        if owner not in self._safe.owners:
            raise ExecutionError(
                f"the signing account {owner} is NOT an owner of Safe {self._safe.address}. "
                f"Owners are: {self._safe.owners}. Add it as an owner, or point "
                f"SAFE_ADDRESS at a Safe this account owns."
            )
        if self._safe.threshold != 1:
            raise ExecutionError(
                f"Safe {self._safe.address} has threshold {self._safe.threshold}. "
                f"This architecture has exactly one signer, so a threshold above 1 can "
                f"never be met. Redeploy the Safe with threshold 1."
            )

        log.info(
            "Safe executor ready: safe=%s owner=%s token=%s network=%s dry_run=%s",
            self._safe.address, owner, self._token.symbol, self._network, dry_run,
        )

    # ------------------------------------------------------------ execute --

    def execute(self, action: ProposedAction, amount_usd: float) -> ExecutionResult:
        """Move `amount_usd` of USDC out of the Safe. Returns the REAL tx hash."""
        if not action.to:
            raise ExecutionError(
                f"action {action.action_id} has no destination address; nothing to send to"
            )
        if amount_usd > self.settings.max_live_transfer_usd:
            raise ExecutionError(
                f"REFUSING a live transfer of ${amount_usd:,.2f}: the cap is "
                f"${self.settings.max_live_transfer_usd:,.2f} (MAX_LIVE_TRANSFER_USD). "
                f"The large demo scenarios are simulation figures and must not be "
                f"attempted against a faucet-funded testnet account."
            )

        try:
            return self._execute(action, amount_usd)
        except ExecutionError:
            raise
        except ChainError as exc:
            raise ExecutionError(str(exc)) from exc
        except Exception as exc:  # noqa: BLE001
            raise ExecutionError(f"Safe execution failed: {exc}") from exc

    def _execute(self, action: ProposedAction, amount_usd: float) -> ExecutionResult:
        w3 = self._w3
        recipient = w3.to_checksum_address(action.to)
        units = to_units(amount_usd, self._token.decimals)

        held = token_balance(w3, self._token, self._safe.address)
        if held < amount_usd:
            raise ExecutionError(
                f"Safe {self._safe.address} holds {held} {self._token.symbol}, which is "
                f"less than the ${amount_usd:,.2f} required. Fund the Safe from a testnet "
                f"faucet."
            )

        # 1. what the Safe should do
        transfer_data = encode_erc20_transfer(w3, self._token, recipient, units)
        # 2. the Safe tx, with the hash obtained FROM the contract
        safe_tx = build_safe_transaction(w3, self._safe.address, self._token.address, transfer_data)

        if self.dry_run:
            return ExecutionResult(
                action_id=action.action_id,
                executed=False,
                tx_id=None,
                tx_hash=None,  # nothing was submitted, so there is no hash
                amount_usd=amount_usd,
                network=self._network,
                mock=False,
                detail=(
                    f"DRY RUN - nothing submitted. Would move {amount_usd} "
                    f"{self._token.symbol} ({units} units) from Safe {self._safe.address} "
                    f"to {recipient}. safeTxHash={safe_tx.safe_tx_hash} nonce={safe_tx.nonce}. "
                    f"No signature was requested and no transaction was broadcast."
                ),
            )

        # 3. sign the contract-provided hash with the owner EOA
        signature = self._wallet.sign_hash(safe_tx.safe_tx_hash)
        # 4. submit execTransaction from that same EOA (it pays the gas)
        exec_data = encode_exec_transaction(w3, self._safe.address, safe_tx, signature)
        tx_hash = self._wallet.send_transaction(to=self._safe.address, data=exec_data, value=0)

        # 5. wait for the receipt -- a submitted transaction is not a settled one
        try:
            receipt = w3.eth.wait_for_transaction_receipt(tx_hash, timeout=RECEIPT_TIMEOUT_SECONDS)
        except Exception as exc:  # noqa: BLE001
            return ExecutionResult(
                action_id=action.action_id, executed=False, tx_id=tx_hash, tx_hash=tx_hash,
                amount_usd=amount_usd, network=self._network, mock=False,
                detail=(
                    f"SUBMITTED but no receipt within {RECEIPT_TIMEOUT_SECONDS}s: {exc}. "
                    f"The transaction may still confirm. Check {explorer_url(tx_hash, self._network)} "
                    f"before retrying -- retrying could double-spend."
                ),
            )

        succeeded = int(receipt.get("status", 0)) == 1
        url = explorer_url(tx_hash, self._network)
        if not succeeded:
            # A revert still produced a real, verifiable transaction. Report the
            # hash rather than hiding it.
            return ExecutionResult(
                action_id=action.action_id, executed=False, tx_id=tx_hash, tx_hash=tx_hash,
                amount_usd=amount_usd, network=self._network, mock=False,
                detail=(
                    f"REVERTED on-chain in block {receipt.get('blockNumber')}. "
                    f"The transaction is real and verifiable: {url}"
                ),
            )

        log.info("Safe execution confirmed: %s", url)
        return ExecutionResult(
            action_id=action.action_id,
            executed=True,
            tx_id=tx_hash,
            tx_hash=tx_hash,
            amount_usd=amount_usd,
            network=self._network,
            mock=False,
            detail=(
                f"LIVE TESTNET EXECUTION CONFIRMED. Moved {amount_usd} {self._token.symbol} "
                f"from Safe {self._safe.address} to {recipient} in block "
                f"{receipt.get('blockNumber')} (gas {receipt.get('gasUsed')}). "
                f"Verify: {url}"
            ),
        )

    # -------------------------------------------------------------- info --

    def describe(self) -> dict:
        return {
            "safe": self._safe.address,
            "owners": self._safe.owners,
            "threshold": self._safe.threshold,
            "nonce": self._safe.nonce,
            "safe_version": self._safe.version,
            "token": self._token.symbol,
            "token_address": self._token.address,
            "decimals": self._token.decimals,
            "network": self._network,
            "chain_id": self.chain_id,
            "signer": self._wallet.address,
            "dry_run": self.dry_run,
        }
