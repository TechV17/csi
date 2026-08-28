"""Generate `shared/contracts/feed_schema.json` from the Pydantic models.

Run:      python scripts/gen_feed_schema.py
Check:    python scripts/gen_feed_schema.py --check   (used by the test suite)

Why generated rather than hand-written: Member 4's DoD is "poison payloads are
valid against feed_schema.json". If the JSON Schema and the Python models were
maintained separately they would drift, and a payload could pass one while
failing the other. One source of truth (shared/contracts/feed.py) removes that
entire class of bug.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from shared.contracts.feed import MarketFeed  # noqa: E402

OUT_PATH = Path(__file__).resolve().parents[1] / "shared" / "contracts" / "feed_schema.json"


def build_schema() -> str:
    schema = MarketFeed.model_json_schema()
    schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
    schema["title"] = "market_feed"
    schema["description"] = (
        "Market/counterparty feed consumed by the treasury agent each cycle. "
        "OWNER: Member 1. Poisoned by Member 4 during the attack demo. "
        "GENERATED FILE -- edit shared/contracts/feed.py and re-run "
        "scripts/gen_feed_schema.py instead of editing this by hand."
    )
    return json.dumps(schema, indent=2, sort_keys=True) + "\n"


def main() -> int:
    generated = build_schema()
    if "--check" in sys.argv:
        if not OUT_PATH.exists():
            print(f"MISSING: {OUT_PATH}", file=sys.stderr)
            return 1
        # Compare PARSED JSON, not raw text. Pydantic patch releases change
        # cosmetic details of their JSON Schema output -- 2.13 emits
        # `"minimum": 0` where 2.9 emitted `"minimum": 0.0` -- which is the same
        # schema. A byte-exact check turns every teammate's pydantic version
        # into a spurious test failure. Parsed comparison still catches real
        # drift and hand-edits of this generated file (0.0 == 0 in Python, but
        # a changed field, type or constraint does not compare equal).
        try:
            on_disk = json.loads(OUT_PATH.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            print(f"CORRUPT: {OUT_PATH}: {exc}", file=sys.stderr)
            return 1
        if on_disk != json.loads(generated):
            print(
                f"OUT OF DATE: {OUT_PATH}\nRun: python scripts/gen_feed_schema.py",
                file=sys.stderr,
            )
            return 1
        print(f"up to date: {OUT_PATH}")
        return 0
    OUT_PATH.write_text(generated, encoding="utf-8")
    print(f"wrote {OUT_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
