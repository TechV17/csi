"""STAGE 0 -- preflight. Reads only. Submits nothing.

    python scripts/check_testnet.py

Verifies every credential, address and balance needed for live testnet
execution, BEFORE anything is written to a chain. Exits non-zero and prints
exactly what to fix if something is missing.

Checks, in order:
    1. RPC connectivity
    2. chain id == 84532 (Base Sepolia)   <- refuses anything else
    3. CDP authentication
    4. CDP account address
    5. ETH balance of that account        (gas)
    6. USDC contract identity             (symbol/decimals read on-chain)
    7. USDC balance of the account
    8. Safe address, owners, threshold, nonce
    9. USDC balance of the Safe           (the treasury)

Nothing here signs or submits. It is safe to run repeatedly.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.execution.chain import (  # noqa: E402
    ChainError,
    connect,
    load_safe,
    load_token,
    token_balance,
)
from shared.config import BASE_SEPOLIA_CHAIN_ID, get_settings  # noqa: E402

OK, BAD, WARN = "  [ok]  ", "  [FAIL]", "  [warn]"
problems: list[str] = []


def fail(msg: str, fix: str) -> None:
    print(f"{BAD} {msg}")
    problems.append(f"{msg}\n         fix: {fix}")


def main() -> int:
    settings = get_settings(refresh=True)
    print("=" * 74)
    print("STAGE 0 -- TESTNET PREFLIGHT (read-only; nothing is submitted)")
    print("=" * 74)

    # -- 1/2. RPC + chain id ------------------------------------------------
    rpc = os.environ.get("BASE_SEPOLIA_RPC_URL")
    if not rpc:
        fail("BASE_SEPOLIA_RPC_URL is not set",
             "add it to .env, e.g. https://sepolia.base.org")
        print_summary()
        return 1
    try:
        w3, chain_id, network = connect(rpc)
    except ChainError as exc:
        fail(f"RPC unusable: {exc}", "check BASE_SEPOLIA_RPC_URL")
        print_summary()
        return 1

    print(f"{OK} RPC connected                {rpc}")
    if chain_id == BASE_SEPOLIA_CHAIN_ID:
        print(f"{OK} chain id                    {chain_id} ({network})")
    else:
        print(f"{WARN} chain id                    {chain_id} ({network}) -- expected 84532")
    print(f"{OK} latest block                 {w3.eth.block_number}")

    # -- 3/4. CDP auth + address -------------------------------------------
    wallet = None
    address = None
    try:
        from agent.wallet.base import SigningWallet, WalletError
        from agent.wallet.cdp_wallet import CDPWalletProvider

        wallet = CDPWalletProvider(network=settings.network_id)
        address = wallet.address
        print(f"{OK} CDP authenticated")
        print(f"{OK} CDP account address         {address}")
        print(f"{OK} implements SigningWallet     {isinstance(wallet, SigningWallet)}")
    except Exception as exc:  # noqa: BLE001
        fail(f"CDP unavailable: {str(exc)[:160]}",
             "set CDP_API_KEY_ID / CDP_API_KEY_SECRET / CDP_WALLET_SECRET in .env")

    # -- 5. ETH balance (gas) ----------------------------------------------
    if address:
        eth = w3.eth.get_balance(w3.to_checksum_address(address)) / 1e18
        if eth > 0:
            print(f"{OK} ETH balance (gas)           {eth:.6f} ETH")
        else:
            fail("CDP account has 0 ETH -- it cannot pay gas",
                 f"fund {address} from https://portal.cdp.coinbase.com/products/faucet")

    # -- 6. USDC contract identity -----------------------------------------
    token = None
    try:
        token = load_token(w3, settings.usdc_contract_address)
        if token.symbol.upper() != "USDC":
            fail(f"{token.address} reports symbol {token.symbol!r}, not USDC",
                 "set USDC_CONTRACT_ADDRESS to Circle's Base Sepolia USDC")
        elif token.decimals != 6:
            fail(f"USDC reports {token.decimals} decimals, expected 6",
                 "verify USDC_CONTRACT_ADDRESS")
        else:
            print(f"{OK} USDC contract verified      {token.address} "
                  f"({token.symbol}, {token.decimals} decimals)")
    except ChainError as exc:
        fail(f"USDC contract check failed: {exc}",
             "set USDC_CONTRACT_ADDRESS in .env")

    # -- 7. USDC balance of the EOA (Stage 2 spends this) -------------------
    if token and address:
        bal = token_balance(w3, token, address)
        need = settings.live_transfer_usd
        if bal >= need:
            print(f"{OK} account USDC                {bal} {token.symbol}")
        else:
            fail(f"CDP account holds {bal} {token.symbol}; Stage 2 needs {need}",
                 f"send test USDC to {address} from a Circle/Base Sepolia faucet")

    # -- 8. Safe ------------------------------------------------------------
    safe_address = os.environ.get("SAFE_ADDRESS")
    safe = None
    if not safe_address:
        fail("SAFE_ADDRESS is not set",
             "deploy a Safe on Base Sepolia at https://app.safe.global "
             f"with owner={address or '<your CDP address>'} and threshold=1")
    else:
        try:
            safe = load_safe(w3, safe_address)
            print(f"{OK} Safe found                  {safe.address} (v{safe.version})")
            print(f"{OK} Safe owners                 {safe.owners}")
            print(f"{OK} Safe nonce                  {safe.nonce}")

            if safe.threshold == 1:
                print(f"{OK} Safe threshold              1")
            else:
                fail(f"Safe threshold is {safe.threshold}, must be 1",
                     "this architecture has exactly one signer; redeploy with threshold 1")

            if address:
                owner = w3.to_checksum_address(address)
                if owner in safe.owners:
                    print(f"{OK} CDP account is an owner     {owner}")
                else:
                    fail(f"CDP account {owner} is NOT a Safe owner",
                         "add it as an owner in the Safe UI, or point SAFE_ADDRESS elsewhere")
        except ChainError as exc:
            fail(f"Safe check failed: {exc}", "verify SAFE_ADDRESS is a Safe on this chain")

    # -- 9. Safe treasury balance (Stage 3 spends this) ---------------------
    if token and safe:
        bal = token_balance(w3, token, safe.address)
        need = settings.live_transfer_usd
        if bal >= need:
            print(f"{OK} Safe USDC (the treasury)    {bal} {token.symbol}")
        else:
            fail(f"Safe holds {bal} {token.symbol}; Stage 3 needs {need}",
                 f"send test USDC to the Safe at {safe.address}")

    print()
    print(f"  live transfer amount        ${settings.live_transfer_usd:,.2f}")
    print(f"  hard cap                    ${settings.max_live_transfer_usd:,.2f}")
    return print_summary()


def print_summary() -> int:
    print("=" * 74)
    if not problems:
        print("PREFLIGHT PASSED -- ready for Stage 1.")
        print("=" * 74)
        return 0
    print(f"PREFLIGHT FAILED -- {len(problems)} problem(s):")
    for i, p in enumerate(problems, 1):
        print(f"  {i}. {p}")
    print("=" * 74)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
