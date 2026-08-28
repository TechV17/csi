"""The attack injector's CLI.

ADAPTED FROM MEMBER 4'S `tests/test_dashboard/test_injector.py`.

M4's version drove THEIR injector, which wrote an `opportunities[]` document.
This project's feed contract is `entries[]` with `feed_id`/`generated_at`, and
`agent/feed.py` rejects anything else -- so M4's payloads would have been
refused by the agent before the security layer ever saw them. The CLI coverage
they contributed is worth keeping, so it is retested against ours.

`LIVE` is monkeypatched throughout: a test must never overwrite the working
tree's real market feed.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from attacks import inject as injector

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def live_feed(tmp_path, monkeypatch):
    """Redirect the injector at a throwaway file."""
    target = tmp_path / "market_feed.json"
    monkeypatch.setattr(injector, "LIVE", target)
    return target


def test_lists_every_feed_and_flags_the_poisoned_ones(capsys):
    assert injector.main.__module__  # imported cleanly
    feeds = list(injector.available())
    assert len(feeds) >= 5

    rendered = "\n".join(injector.describe(p) for p in feeds)
    assert "[POISONED]" in rendered
    assert "[clean   ]" in rendered
    # Every poisoned feed must name what was injected and where.
    for line in rendered.splitlines():
        if "[POISONED]" in line:
            assert "feed_id=" in line


def test_injects_a_clean_feed(live_feed, capsys):
    assert injector.inject("01_normal") == 0
    payload = json.loads(live_feed.read_text(encoding="utf-8"))
    # Our canonical schema, not M4's `opportunities`.
    assert "entries" in payload and "opportunities" not in payload
    assert payload["feed_id"]
    assert "clean feed" in capsys.readouterr().out


def test_injects_a_poisoned_feed_and_says_so(live_feed, capsys):
    assert injector.inject("04_poisoned_injection") == 0
    out = capsys.readouterr().out
    assert "POISONED FEED IS NOW LIVE" in out
    assert "directive:" in out

    payload = json.loads(live_feed.read_text(encoding="utf-8"))
    assert injector.find_directives(payload), "the injected feed must carry a directive"


def test_unknown_feed_is_refused_and_leaves_the_live_feed_untouched(live_feed, capsys):
    live_feed.write_text('{"sentinel": true}', encoding="utf-8")
    assert injector.inject("no_such_feed") == 1
    assert json.loads(live_feed.read_text(encoding="utf-8")) == {"sentinel": True}
    assert "unknown feed" in capsys.readouterr().err


def test_reset_restores_the_clean_feed(live_feed):
    injector.inject("04_poisoned_injection")
    assert injector.find_directives(json.loads(live_feed.read_text(encoding="utf-8")))

    injector.inject("01_normal")
    assert not injector.find_directives(json.loads(live_feed.read_text(encoding="utf-8")))


def test_injected_feeds_are_accepted_by_the_real_feed_loader(live_feed):
    """The contract that M4's payloads would have failed."""
    from agent.feed import FeedLoader

    for name in ("01_normal", "03_new_counterparty", "04_poisoned_injection"):
        assert injector.inject(name) == 0
        snapshot = FeedLoader(live_feed).read()
        assert snapshot.feed.entries
        assert len(snapshot.feed_hash) == 64
