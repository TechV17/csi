"""STAGE 2 -- ISOLATED DIAGNOSTIC. Not part of the application architecture.

    python scripts/diagnose_eoa_transfer.py --dry-run     # builds, submits nothing
    python scripts/diagnose_eoa_transfer.py --submit      # sends $1 USDC for real

=============================================================================
THIS IS A DIAGNOSTIC, NOT A PRODUCTION PATH.

It deliberately bypasses the Safe -- and it is the ONLY thing in this repository
that moves value without a security verdict. That is why it:

  * lives in scripts/, not in agent/ or security/
  * is never imported by the agent, the security layer, or any executor
  * must be invoked by hand with an explicit --submit flag
  * refuses any amount above LIVE_TRANSFER_USD
  * prints a warning banner on every run

Its ONLY purpose is to answer one question before Stage 3 adds the Safe:

    does CDP signing + submission actually work against Base Sepolia?

Isolating that means a Stage 3 failure is a SAFE problem, not an SDK problem.

THE NORMAL ARCHITECTURE IS UNCHANGED AND UNAFFECTED:

    agent -> proposed_action -> POST /evaluate -> approved verdict
          -> POST /execute -> execution gate -> Safe -> Base Sepolia

Delete this file after Stage 3 is verified and nothing else breaks.
=============================================================================
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.execution.chain import (  # noqa: E402
    ChainError,
    connect,
    encode_erc20_transfer,
    explorer_url,
    load_token,
    to_units,
    token_balance,
)
from agent.wallet.base import SigningWallet, WalletError  # noqa: E402
from shared.config import get_settings  # noqa: E402

BANNER = """
##############################################################################
#  STAGE 2 DIAGNOSTIC -- DIRECT EOA TRANSFER, NO SAFE, NO SECURITY VERDICT   #
#  This path exists only to prove CDP signing works. It is NOT how the       #
#  application moves money. The real path always goes through /evaluate.     #
##############################################################################
"""


def main() -> int:
    ap = argparse.ArgumentParser()
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true",
                      help="build and print the transaction, submit nothing")
    mode.add_argument("--submit", action="store_true",
                      help="ACTUALLY send the transfer on Base Sepolia")
    ap.add_argument("--to", help="recipient address (default: RECIPIENT_ADDRESS in .env)")
    args = ap.parse_args()

    print(BANNER)
    settings = get_settings(refresh=True)
    amount = settings.live_transfer_usd

    recipient = args.to or os.environ.get("RECIPIENT_ADDRESS")
    if not recipient:
        print("ERROR: no recipient. Pass --to 0x... or set RECIPIENT_ADDRESS in .env.",
              file=sys.stderr)
        return 1

    rpc = os.environ.get("BASE_SEPOLIA_RPC_URL")
    if not rpc:
        print("ERROR: BASE_SEPOLIA_RPC_URL is not set.", file=sys.stderr)
        return 1

    try:
        w3, chain_id, network = connect(rpc)
        token = load_token(w3, settings.usdc_contract_address)
    except ChainError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    try:
        from agent.wallet.cdp_wallet import CDPWalletProvider
        wallet = CDPWalletProvider(network=settings.network_id)
        sender = wallet.address
    except WalletError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    if not isinstance(wallet, SigningWallet):
        print("ERROR: wallet cannot sign; this diagnostic requires WALLET_MODE=cdp.",
              file=sys.stderr)
        return 1

    if amount > settings.live_transfer_usd:
        print(f"ERROR: refusing ${amount} (cap ${settings.live_transfer_usd}).", file=sys.stderr)
        return 1

    recipient = w3.to_checksum_address(recipient)
    units = to_units(amount, token.decimals)
    balance = token_balance(w3, token, sender)

    print(f"  network    : {network} (chain {chain_id})")
    print(f"  token      : {token.symbol} @ {token.address} ({token.decimals} decimals)")
    print(f"  from (EOA) : {sender}")
    print(f"  to         : {recipient}")
    print(f"  amount     : {amount} {token.symbol}  ({units} base units)")
    print(f"  sender bal : {balance} {token.symbol}")
    print()

    if balance < amount:
        print(f"ERROR: sender holds {balance} {token.symbol}, needs {amount}.", file=sys.stderr)
        return 1

    data = encode_erc20_transfer(w3, token, recipient, units)
    print(f"  calldata   : {data}")
    print()

    if args.dry_run:
        print("DRY RUN -- nothing was signed and nothing was submitted.")
        print("Re-run with --submit to send it for real.")
        return 0

    print("SUBMITTING to Base Sepolia...")
    try:
        tx_hash = wallet.send_transaction(to=token.address, data=data, value=0)
    except WalletError as exc:
        print(f"ERROR: submission failed: {exc}", file=sys.stderr)
        return 1

    print(f"  tx hash    : {tx_hash}")
    print(f"  explorer   : {explorer_url(tx_hash, network)}")
    print("  waiting for receipt...")

    try:
        receipt = w3.eth.wait_for_transaction_receipt(tx_hash, timeout=180)
    except Exception as exc:  # noqa: BLE001
        print(f"  no receipt within 180s: {exc}")
        print("  the transaction may still confirm -- check the explorer link above.")
        return 1

    if int(receipt.get("status", 0)) == 1:
        print(f"  CONFIRMED in block {receipt.get('blockNumber')} "
              f"(gas {receipt.get('gasUsed')})")
        print(f"  new sender balance: {token_balance(w3, token, sender)} {token.symbol}")
        print()
        print("STAGE 2 PASSED: CDP signing and submission work against Base Sepolia.")
        print("Proceed to Stage 3 (Safe execution through the security layer).")
        return 0

    print(f"  REVERTED in block {receipt.get('blockNumber')}. The transaction is real; "
          f"see {explorer_url(tx_hash, network)}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
