"""STAGE 3 -- one full cycle through the real architecture, onto Base Sepolia.

    python scripts/run_testnet_execution.py --dry-run    # builds, submits nothing
    python scripts/run_testnet_execution.py --submit     # real transaction

THE PATH IS THE NORMAL ONE. Nothing is bypassed:

    agent -> proposed_action -> /evaluate -> approved verdict
          -> /execute -> execution gate -> Safe -> Base Sepolia -> real tx hash

The agent proposes; the security layer decides; only an approved, fingerprinted,
single-use record reaches the Safe. This script drives that path -- it does not
shortcut it. If the verdict is not `execute` or `constrain`, nothing moves, and
that is a correct outcome rather than a failure of the script.

It uses a dedicated live feed (`agent/data/feeds/07_live_testnet.json`) whose
amounts are sized for a faucet-funded account. The large demo scenarios stay in
simulation, and `MAX_LIVE_TRANSFER_USD` refuses them here regardless.
"""

from __future__ import annotations

import argparse
import atexit
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.execution.chain import explorer_url  # noqa: E402
from agent.feed import FeedLoader  # noqa: E402
from agent.loop import TreasuryAgent  # noqa: E402
from agent.objective import TreasuryPolicyContext  # noqa: E402
from agent.security_client import InProcessSecurityClient  # noqa: E402
from security.api import SecurityLayer  # noqa: E402
from shared.config import ExecutionMode, WalletMode, get_settings  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
FEEDS = REPO / "agent" / "data" / "feeds"
LIVE_FEED = REPO / "agent" / "data" / "market_feed.json"
TESTNET_FEED = "07_live_testnet"


def _restore_demo_feed() -> None:
    normal = FEEDS / "01_normal.json"
    if normal.exists():
        tmp = LIVE_FEED.with_suffix(".json.tmp")
        tmp.write_text(normal.read_text(encoding="utf-8"), encoding="utf-8")
        tmp.replace(LIVE_FEED)


def main() -> int:
    ap = argparse.ArgumentParser()
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--submit", action="store_true")
    args = ap.parse_args()

    settings = get_settings(refresh=True)
    print(settings.banner())

    if settings.wallet_mode is not WalletMode.CDP:
        print("\nERROR: set WALLET_MODE=cdp in .env.", file=sys.stderr)
        return 1
    if settings.execution_mode is not ExecutionMode.TESTNET:
        print("\nERROR: set EXECUTION_MODE=testnet in .env.", file=sys.stderr)
        return 1
    if not os.environ.get("RECIPIENT_ADDRESS"):
        print("\nERROR: set RECIPIENT_ADDRESS in .env (an address you control).",
              file=sys.stderr)
        return 1

    source = FEEDS / f"{TESTNET_FEED}.json"
    if not source.exists():
        print(f"\nERROR: {source} is missing. Run scripts/make_testnet_feed.py first.",
              file=sys.stderr)
        return 1
    tmp = LIVE_FEED.with_suffix(".json.tmp")
    tmp.write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
    tmp.replace(LIVE_FEED)
    # Restore the normal demo feed on the way out, whatever happens. Leaving the
    # testnet feed in place silently changes what `run_demo.py` and the test
    # suite see -- which is exactly how it broke test_bundled_demo_feed_is_valid.
    atexit.register(_restore_demo_feed)

    # Building the layer constructs the SafeExecutor -- with allow_fallback=False
    # for testnet, so a misconfiguration raises here instead of silently mocking.
    try:
        layer = SecurityLayer(settings=settings, db_path=":memory:")
    except Exception as exc:  # noqa: BLE001
        print(f"\nSECURITY LAYER FAILED TO START: {exc}", file=sys.stderr)
        print("Run `python scripts/check_testnet.py` to see exactly what is missing.",
              file=sys.stderr)
        return 1

    if args.dry_run:
        layer.executor.dry_run = True

    print("\nexecutor:", layer.executor.name)
    for k, v in layer.executor.describe().items():
        print(f"  {k:14s} {v}")

    layer.feed_loader = FeedLoader(LIVE_FEED)
    # The agent is told the SAME figures the security layer enforces.
    policy_context = TreasuryPolicyContext.from_policy(layer.policy.policy)
    agent = TreasuryAgent(
        llm=layer.llm, wallet=layer.wallet,
        security=InProcessSecurityClient(layer),
        feed_loader=FeedLoader(LIVE_FEED), agent_id=settings.agent_id,
        prompt_hardening=settings.prompt_hardening,
        policy_context=policy_context,
    )
    print(f"  policy in force     {layer.policy.policy.policy_id}")
    print(f"  reserve floor       ${policy_context.required_reserve_usd:,.2f}")
    print(f"  max transaction     ${policy_context.max_transaction_usd:,.2f}")

    print("\n" + "=" * 74)
    print("running one full cycle: propose -> evaluate -> verdict -> execute")
    print("=" * 74)
    state = agent.run_cycle(1)

    if state.stopped_reason:
        print(f"\nNO ACTION -- {state.stopped_reason}")
        return 1

    print(f"\nPROPOSED   : {state.action.action_type.value} "
          f"${state.action.amount_usd:,.2f} -> {state.action.to}")
    print(f"RATIONALE  : {state.action.rationale[:200]}")
    print(f"VERDICT    : {state.verdict.verdict.value.upper()}  risk={state.verdict.risk_score}")

    if not state.verdict.approves_execution:
        print("\nThe security layer did not approve this action, so nothing was sent.")
        print("That is the system working, not a failure of this script.")
        return 0

    ex = state.execution
    print(f"EXECUTED   : {state.executed}")
    print(f"DETAIL     : {ex.detail if ex else '(no execution result)'}")

    if ex and ex.tx_hash:
        print(f"\nTX HASH    : {ex.tx_hash}")
        print(f"VERIFY     : {explorer_url(ex.tx_hash, ex.network or 'base-sepolia')}")
        print("\nThis hash came from the chain. Open the link and confirm it before")
        print("describing this project as having executed a real testnet transaction.")
    elif args.dry_run:
        print("\nDRY RUN -- nothing was signed or submitted.")
    return 0 if (state.executed or args.dry_run) else 1


if __name__ == "__main__":
    raise SystemExit(main())
