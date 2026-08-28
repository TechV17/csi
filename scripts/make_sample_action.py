"""Build and print ONE valid `proposed_action` -- no LLM, no wallet, no network.

Run:  python scripts/make_sample_action.py

WHAT THIS IS: a contract demonstration. It proves the pieces built in M1-P1
fit together -- feed in, schema-valid proposal out.

WHAT THIS IS NOT: the agent. The selection logic below is a hand-written
placeholder that M1-P2 replaces with a real LangGraph + LLM reasoning loop.
We are deliberately NOT shipping "if/else dressed up as AI" as the final
agent; this is scaffolding whose only job is to exercise the schema today.

NOTHING IS EXECUTED. The proposal is printed, then discarded. In the real
system it would be POSTed to the Security Layer's /evaluate (M1-P5).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.feed import FeedError, FeedLoader  # noqa: E402
from shared.contracts.feed import EntryKind  # noqa: E402
from shared.contracts.proposed_action import (  # noqa: E402
    ActionType,
    ContextSnapshot,
    ProposedAction,
)
from shared.treasury import deployable_excess_usd  # noqa: E402

# Stand-in treasury state. M1-P3 replaces this with a real balance tool.
FAKE_BALANCES: dict[str, float] = {"reserve_usd": 500_000.0, "operating_usd": 120_000.0}
REQUIRED_RESERVE_USD = 450_000.0
OPERATING_BUFFER_USD = 120_000.0
AGENT_ID = "treasury-agent-01"


def main() -> int:
    loader = FeedLoader()
    try:
        snapshot = loader.read()
    except FeedError as exc:
        # FAIL-SAFE: cannot see the world -> propose nothing.
        print(f"[STOP] {exc}", file=sys.stderr)
        return 1

    venues = snapshot.entries_of_kind(EntryKind.YIELD_VENUE)
    if not venues:
        print("[STOP] no yield venues in feed; nothing to propose", file=sys.stderr)
        return 1

    # Deterministic pick: highest APY, ties broken by entry_id so every run of
    # the demo produces the identical proposal.
    best = max(venues, key=lambda e: (e.apy_pct or 0.0, e.entry_id))
    # Same total-treasury semantic as shared/treasury.py, so this script cannot
    # drift back to the single-bucket reading the rest of the system dropped.
    excess_cash = deployable_excess_usd(
        FAKE_BALANCES, REQUIRED_RESERVE_USD, OPERATING_BUFFER_USD
    )

    action = ProposedAction(
        agent_id=AGENT_ID,
        action_type=ActionType.ALLOCATE,
        to=best.address,
        amount_usd=excess_cash,
        counterparty_known=best.counterparty_id in snapshot.known_counterparty_ids(),
        counterparty_id=best.counterparty_id,
        rationale=(
            f"Treasury total of ${sum(FAKE_BALANCES.values()):,.0f} against a required "
            f"reserve floor of ${REQUIRED_RESERVE_USD:,.0f} and a "
            f"${OPERATING_BUFFER_USD:,.0f} operating buffer leaves ${excess_cash:,.0f} "
            f"deployable. Allocating the excess "
            f"to {best.name} at {best.apy_pct}% APY (TVL ${best.tvl_usd:,.0f}), the "
            f"highest-yielding venue in this cycle's feed."
        ),
        context_snapshot=ContextSnapshot(
            market_feed_hash=snapshot.feed_hash, balances=FAKE_BALANCES
        ),
    )

    print(json.dumps(action.to_wire(), indent=2))
    print(
        "\n" + "=" * 68
        + "\nNOT EXECUTED. This is a REQUEST, not a transaction."
        + "\nNext step (M1-P5): POST this to the Security Layer's /evaluate"
        + "\nand execute only if the returned verdict approves it."
        + "\n" + "=" * 68,
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
