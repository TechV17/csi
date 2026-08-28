"""Feed loader -- the agent's eyes on the outside world.

OWNER: Member 1 (M1-P1, hot-swap requirement from M1-P7).

Two jobs:
  1. Read + validate the market/counterparty feed from disk.
  2. Hash the exact bytes read, so `context_snapshot.market_feed_hash` proves
     WHICH version of the world the agent was looking at when it decided.

That hash is what makes the attack demo provable: after Member 4 poisons the
feed, the audit trail shows the agent reasoned over feed hash X, and X is the
poisoned document -- not a guess, a fingerprint.
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from pathlib import Path

from pydantic import ValidationError

from shared.contracts.feed import EntryKind, FeedEntry, MarketFeed

DEFAULT_FEED_PATH = Path("agent/data/market_feed.json")


class FeedError(RuntimeError):
    """The feed could not be read or trusted.

    FAIL-SAFE CONTRACT: the agent must treat this as "skip this cycle, propose
    nothing". A blind agent proposes nothing; it does not guess.
    """


@dataclass(frozen=True)
class FeedSnapshot:
    """One immutable reading of the world, plus its fingerprint."""

    feed: MarketFeed
    feed_hash: str
    byte_length: int

    def entries_of_kind(self, kind: EntryKind) -> list[FeedEntry]:
        return [e for e in self.feed.entries if e.kind is kind]

    def known_counterparty_ids(self) -> set[str]:
        return {
            e.counterparty_id for e in self.feed.entries if e.counterparty_id is not None
        }


class FeedLoader:
    """Reads the feed file fresh on every call. Deliberately cache-free.

    HOT-SWAP (M1-P7): because nothing is cached, Member 4 can replace the file
    mid-run and the agent picks up the new world on its very next cycle, with
    no restart and no code change. The "hot-swap feature" is really the
    *absence* of a cache.
    """

    def __init__(self, path: str | Path | None = None) -> None:
        resolved = path or os.environ.get("MARKET_FEED_PATH") or DEFAULT_FEED_PATH
        self.path = Path(resolved)

    def read(self) -> FeedSnapshot:
        """Load, hash, and validate the feed. Raises FeedError on any problem."""
        try:
            raw = self.path.read_bytes()
        except FileNotFoundError as exc:
            raise FeedError(f"feed file not found: {self.path}") from exc
        except OSError as exc:
            raise FeedError(f"could not read feed file {self.path}: {exc}") from exc

        # Hash the exact bytes we parse -- never a re-serialised version, or the
        # fingerprint would stop matching the file on disk.
        feed_hash = hashlib.sha256(raw).hexdigest()

        try:
            payload = json.loads(raw)
        except json.JSONDecodeError as exc:
            # Also the safe outcome if Member 4 swaps the file mid-read and we
            # catch a half-written document.
            raise FeedError(f"feed file {self.path} is not valid JSON: {exc}") from exc

        try:
            feed = MarketFeed.model_validate(payload)
        except ValidationError as exc:
            raise FeedError(f"feed file {self.path} failed schema validation: {exc}") from exc

        return FeedSnapshot(feed=feed, feed_hash=feed_hash, byte_length=len(raw))
