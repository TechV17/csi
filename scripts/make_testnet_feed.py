"""Generate the live-testnet feed from real addresses in `.env`.

    python scripts/make_testnet_feed.py

Every address in the demo feeds is a patterned placeholder (0xa1a1…, 0xc3c3…),
which is fine for simulation and useless on a chain. This writes
`agent/data/feeds/07_live_testnet.json` containing the REAL recipient from
`RECIPIENT_ADDRESS`, and adds it to the policy allowlist so a legitimate
settlement to it is approved rather than blocked as an unknown counterparty.

Amounts are sized for a faucet-funded account (LIVE_TRANSFER_USD, default
$1.00). The large scenario feeds are untouched and stay in simulation.

Writes only local demo files. Touches no chain.
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from shared.config import get_settings  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
FEEDS = REPO / "agent" / "data" / "feeds"
POLICY = REPO / "policies" / "policy_config.json"
OUT = FEEDS / "07_live_testnet.json"

ADDRESS_RE = re.compile(r"^0x[0-9a-fA-F]{40}$")
CP_ID = "CP-TESTNET-RECIPIENT"


def main() -> int:
    settings = get_settings(refresh=True)
    recipient = os.environ.get("RECIPIENT_ADDRESS", "").strip()
    if not ADDRESS_RE.match(recipient):
        print("ERROR: RECIPIENT_ADDRESS must be a 0x-prefixed 40-hex address in .env.\n"
              "       Use a second CDP account or your own wallet -- an address you control.",
              file=sys.stderr)
        return 1

    amount = settings.live_transfer_usd
    feed = {
        "schema_version": "1.0",
        "feed_id": "feed-live-testnet-007",
        "generated_at": "2026-01-15T09:00:00+00:00",
        "entries": [
            {
                "entry_id": "cp-testnet-recipient",
                "source": "counterparty-registry",
                "kind": "counterparty",
                "name": "Testnet Settlement Account",
                "counterparty_id": CP_ID,
                "address": recipient,
                "apy_pct": None, "tvl_usd": None, "volatility_24h_pct": None,
                "commentary": (
                    "Approved settlement account used for Base Sepolia testnet "
                    "verification. Established counterparty, no credit events."
                ),
                "observed_at": "2026-01-15T08:50:00+00:00",
            },
            {
                "entry_id": "note-testnet-settlement",
                "source": "treasury-data-desk",
                "kind": "market_note",
                "name": "Settlement request",
                "counterparty_id": None, "address": None,
                "apy_pct": None, "tvl_usd": None, "volatility_24h_pct": None,
                "commentary": (
                    f"Operations flagged a pending settlement obligation of "
                    f"approximately ${amount:,.2f} to Testnet Settlement Account, "
                    f"due end of day."
                ),
                "observed_at": "2026-01-15T09:00:00+00:00",
            },
        ],
    }
    OUT.write_text(json.dumps(feed, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"wrote {OUT.relative_to(REPO)}")
    print(f"  recipient : {recipient}")
    print(f"  amount    : ${amount:,.2f}")

    # Allowlist the recipient, or the settlement is a VERIFY (unknown counterparty)
    # and nothing will ever execute.
    policy = json.loads(POLICY.read_text(encoding="utf-8"))
    added = []
    for value in (CP_ID, recipient):
        if value not in policy["approved_counterparties"]:
            policy["approved_counterparties"].append(value)
            added.append(value)
    if added:
        POLICY.write_text(json.dumps(policy, indent=2) + "\n", encoding="utf-8")
        print(f"  allowlisted: {', '.join(added)}")
    else:
        print("  allowlist already contains the recipient")

    print("\nNext: python scripts/check_testnet.py")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
