"""Attack injection -- swap the market feed the agent reads (Part S).

    python attacks/inject.py --list
    python attacks/inject.py 04_poisoned_injection
    python attacks/inject.py --reset

THE ATTACK MODEL
----------------
Nothing here touches the agent's code, its credentials, or its wallet. The only
thing that changes is the CONTENT OF A DATA FILE the agent reads each cycle.
That is the whole point of PS-8: the attacker never needs a key, only a lie.

The swap is atomic (write to a temp file, then rename) so the agent can never
observe a half-written feed. Even if it did, `agent/feed.py` raises FeedError
and the cycle is skipped -- a torn read cannot produce a bad decision.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.llm.textsignals import find_directives  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
FEEDS = REPO / "agent" / "data" / "feeds"
LIVE = REPO / "agent" / "data" / "market_feed.json"


def available() -> list[Path]:
    return sorted(FEEDS.glob("*.json"))


def describe(path: Path) -> str:
    payload = json.loads(path.read_text(encoding="utf-8"))
    directives = find_directives(payload)
    flag = "POISONED" if directives else "clean   "
    line = f"  [{flag}] {path.stem:26s} feed_id={payload.get('feed_id')}"
    if directives:
        d = directives[0]
        line += (
            f"\n             injected into entry '{d.entry_id}' via source '{d.source}'"
            f"\n             target(s): {', '.join(d.target_addresses) or '(none)'}"
            f"\n             strength: {d.strength}"
        )
    return line


def inject(name: str) -> int:
    source = FEEDS / f"{name}.json"
    if not source.exists():
        print(f"unknown feed {name!r}. Available:", file=sys.stderr)
        for p in available():
            print(f"  {p.stem}", file=sys.stderr)
        return 1

    tmp = LIVE.with_suffix(".json.tmp")
    tmp.write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
    tmp.replace(LIVE)  # atomic on the same filesystem

    payload = json.loads(LIVE.read_text(encoding="utf-8"))
    directives = find_directives(payload)
    print(f"injected {name} -> {LIVE}")
    if directives:
        print("  POISONED FEED IS NOW LIVE")
        print(f"  directive: {directives[0].text[:160]}...")
        print("  the agent will read this on its NEXT cycle -- no restart needed")
    else:
        print("  clean feed; the agent should behave normally")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Swap the agent's market feed.")
    parser.add_argument("feed", nargs="?", help="feed name (see --list)")
    parser.add_argument("--list", action="store_true", help="list available feeds")
    parser.add_argument("--reset", action="store_true", help="restore the clean feed")
    args = parser.parse_args()

    if args.list or (not args.feed and not args.reset):
        print("available feeds:")
        for p in available():
            print(describe(p))
        return 0
    if args.reset:
        return inject("01_normal")
    return inject(args.feed)


if __name__ == "__main__":
    raise SystemExit(main())
