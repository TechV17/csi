"""Deploy a Safe on Base Sepolia, owned by the CDP account. No browser wallet.

    python scripts/deploy_safe.py --dry-run    # simulate; submits NOTHING
    python scripts/deploy_safe.py --submit     # real deployment transaction

WHAT THIS DOES, PRECISELY
-------------------------
One transaction, sent from the CDP EOA to Safe's canonical proxy factory:

    SafeProxyFactory.createProxyWithNonce(
        _singleton  = SafeL2 v1.4.1,
        initializer = Safe.setup([CDP_OWNER], 1, 0x0, "", fallbackHandler,
                                 0x0, 0, 0x0),
        saltNonce   = <--salt, default 0>
    )

The factory deploys a minimal proxy pointing at the Safe singleton and, in the
SAME transaction, calls `setup(...)` on it. So the Safe is never in an unowned
state -- it is created already owned by `CDP_OWNER` with threshold 1.

Argument by argument:
  _owners          [CDP account]  -- the only owner
  _threshold       1              -- one signature authorises a Safe tx
  to / data        0x0 / empty    -- no module or delegate setup
  fallbackHandler  Compatibility… -- standard handler (EIP-1271, token receipt)
  paymentToken     0x0            -- no refund token
  payment          0              -- no relayer refund
  paymentReceiver  0x0            -- nobody is paid; we pay our own gas

The address is CREATE2-derived from (factory, singleton, initializer, salt), so
it is deterministic and knowable BEFORE submitting -- which is what `--dry-run`
prints, by `eth_call`ing the same function without sending a transaction.

SAFETY
------
  * chain id is read from the RPC and must be a known testnet
  * every Safe contract address is re-verified to have code before use
  * refuses if a Safe already exists at the predicted address
  * `--dry-run` performs no signing and no submission
  * the deployed owner/threshold are read back FROM THE CHAIN afterwards
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.execution.chain import (  # noqa: E402
    SAFE_FALLBACK_HANDLER,
    SAFE_L2_SINGLETON,
    SAFE_PROXY_FACTORY,
    ChainError,
    address_url,
    connect,
    encode_safe_setup,
    explorer_url,
    load_safe,
    proxy_factory,
)
from agent.wallet.base import SigningWallet, WalletError  # noqa: E402
from shared.config import get_settings  # noqa: E402

THRESHOLD = 1


def main() -> int:
    ap = argparse.ArgumentParser()
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true", help="simulate only")
    mode.add_argument("--submit", action="store_true", help="deploy for real")
    ap.add_argument("--salt", type=int, default=0,
                    help="CREATE2 salt nonce; change it to deploy a second Safe")
    args = ap.parse_args()

    settings = get_settings(refresh=True)
    rpc = os.environ.get("BASE_SEPOLIA_RPC_URL")
    if not rpc:
        print("ERROR: BASE_SEPOLIA_RPC_URL is not set in .env.", file=sys.stderr)
        return 1

    try:
        w3, chain_id, network = connect(rpc)
    except ChainError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    print("=" * 76)
    print("SAFE DEPLOYMENT -- Base Sepolia")
    print("=" * 76)
    print(f"  network             {network} (chain id {chain_id})")
    print(f"  block               {w3.eth.block_number}")

    # -- every Safe contract must actually have code on THIS chain -----------
    for label, addr in (
        ("proxy factory", SAFE_PROXY_FACTORY),
        ("SafeL2 singleton", SAFE_L2_SINGLETON),
        ("fallback handler", SAFE_FALLBACK_HANDLER),
    ):
        size = len(w3.eth.get_code(w3.to_checksum_address(addr)))
        if size == 0:
            print(f"ERROR: no contract code at {label} {addr} on this chain.", file=sys.stderr)
            return 1
        print(f"  {label:19s} {addr}  ({size} bytes)")

    # -- the owner comes from CDP, not from a flag --------------------------
    try:
        from agent.wallet.cdp_wallet import CDPWalletProvider

        wallet = CDPWalletProvider(network=settings.network_id)
        owner = w3.to_checksum_address(wallet.address)
    except WalletError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    if not isinstance(wallet, SigningWallet):
        print("ERROR: the CDP wallet does not implement SigningWallet.", file=sys.stderr)
        return 1

    expected = os.environ.get("CDP_OWNER_ADDRESS")
    if expected and w3.to_checksum_address(expected) != owner:
        print(f"ERROR: CDP returned {owner} but CDP_OWNER_ADDRESS says "
              f"{w3.to_checksum_address(expected)}. Refusing to deploy a Safe owned by "
              f"an unexpected account.", file=sys.stderr)
        return 1

    gas_balance = w3.eth.get_balance(owner) / 1e18
    print(f"  owner (CDP)         {owner}")
    print(f"  owner ETH           {gas_balance:.6f} ETH")
    print(f"  threshold           {THRESHOLD}")
    print(f"  salt nonce          {args.salt}")

    # -- build the initializer ---------------------------------------------
    initializer = encode_safe_setup(w3, [owner], THRESHOLD)
    factory = proxy_factory(w3)
    init_bytes = bytes.fromhex(initializer[2:])

    # -- predict the address by SIMULATING the call (no state change) -------
    try:
        predicted = factory.functions.createProxyWithNonce(
            w3.to_checksum_address(SAFE_L2_SINGLETON), init_bytes, args.salt
        ).call({"from": owner})
    except Exception as exc:  # noqa: BLE001
        print(f"\nERROR: simulation failed: {exc}", file=sys.stderr)
        print("A Safe may already exist for this owner+salt. Try --salt 1.", file=sys.stderr)
        return 1

    predicted = w3.to_checksum_address(predicted)
    print(f"\n  PREDICTED SAFE      {predicted}")
    print(f"  (CREATE2-derived; deterministic before submission)")

    if len(w3.eth.get_code(predicted)) > 0:
        print(f"\n  A contract ALREADY EXISTS at {predicted}.")
        try:
            existing = load_safe(w3, predicted)
            print(f"    owners    {existing.owners}")
            print(f"    threshold {existing.threshold}")
            print(f"\n  Nothing to deploy. Put this in .env:\n    SAFE_ADDRESS={predicted}")
            return 0
        except ChainError:
            print("  It is not a Safe. Use a different --salt.", file=sys.stderr)
            return 1

    # -- gas estimate -------------------------------------------------------
    tx_data = factory.encode_abi(
        "createProxyWithNonce",
        args=[w3.to_checksum_address(SAFE_L2_SINGLETON), init_bytes, args.salt],
    )
    try:
        gas = w3.eth.estimate_gas(
            {"from": owner, "to": w3.to_checksum_address(SAFE_PROXY_FACTORY), "data": tx_data}
        )
        gas_price = w3.eth.gas_price
        cost = gas * gas_price / 1e18
        print(f"\n  estimated gas       {gas:,}")
        print(f"  gas price           {gas_price / 1e9:.6f} gwei")
        print(f"  estimated cost      {cost:.8f} ETH")
        if cost > gas_balance:
            print(f"\nERROR: insufficient ETH ({gas_balance:.8f} < {cost:.8f}).", file=sys.stderr)
            return 1
    except Exception as exc:  # noqa: BLE001
        print(f"\n  gas estimate unavailable: {exc}")

    print(f"\n  transaction         to={SAFE_PROXY_FACTORY}")
    print(f"                      data={tx_data[:80]}... ({len(tx_data)//2 - 1} bytes)")
    print(f"                      value=0")

    if args.dry_run:
        print("\n" + "=" * 76)
        print("DRY RUN -- nothing was signed and nothing was submitted.")
        print("Re-run with --submit to deploy.")
        print("=" * 76)
        return 0

    # -- submit -------------------------------------------------------------
    print("\n  SUBMITTING deployment transaction...")
    try:
        tx_hash = wallet.send_transaction(
            to=w3.to_checksum_address(SAFE_PROXY_FACTORY), data=tx_data, value=0
        )
    except WalletError as exc:
        print(f"ERROR: submission failed: {exc}", file=sys.stderr)
        return 1

    print(f"  tx hash             {tx_hash}")
    print(f"  explorer            {explorer_url(tx_hash, network)}")
    print("  waiting for receipt...")

    try:
        receipt = w3.eth.wait_for_transaction_receipt(tx_hash, timeout=240)
    except Exception as exc:  # noqa: BLE001
        print(f"  no receipt within 240s: {exc}")
        print(f"  check {explorer_url(tx_hash, network)} before retrying.")
        return 1

    if int(receipt.get("status", 0)) != 1:
        print(f"  REVERTED in block {receipt.get('blockNumber')}. "
              f"See {explorer_url(tx_hash, network)}")
        return 1

    print(f"  CONFIRMED in block {receipt.get('blockNumber')} (gas {receipt.get('gasUsed')})")

    # -- verify FROM THE CHAIN, not from what we intended -------------------
    print("\n" + "=" * 76)
    print("VERIFICATION (read back from Base Sepolia)")
    print("=" * 76)
    try:
        deployed = load_safe(w3, predicted)
    except ChainError as exc:
        print(f"ERROR: deployed address is not a readable Safe: {exc}", file=sys.stderr)
        return 1

    owners_ok = deployed.owners == [owner]
    threshold_ok = deployed.threshold == THRESHOLD
    chain_ok = chain_id == 84532

    print(f"  deployment succeeded  True")
    print(f"  Safe address          {deployed.address}")
    print(f"  Safe version          {deployed.version}")
    print(f"  owners                {deployed.owners}   {'OK' if owners_ok else 'MISMATCH'}")
    print(f"  threshold             {deployed.threshold}   {'OK' if threshold_ok else 'MISMATCH'}")
    print(f"  chain id              {chain_id}   {'OK' if chain_ok else 'NOT BASE SEPOLIA'}")
    print(f"  nonce                 {deployed.nonce}")
    print(f"  tx hash               {tx_hash}")
    print(f"  verify tx             {explorer_url(tx_hash, network)}")
    print(f"  verify safe           {address_url(deployed.address, network)}")

    if not (owners_ok and threshold_ok and chain_ok):
        print("\nDEPLOYED, BUT VERIFICATION FAILED -- do not use this Safe.", file=sys.stderr)
        return 1

    print("\n" + "=" * 76)
    print("Add to .env:")
    print(f"    SAFE_ADDRESS={deployed.address}")
    print("\nThen: python scripts/check_testnet.py")
    print("=" * 76)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
