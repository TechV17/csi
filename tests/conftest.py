"""Shared fixtures. Every test runs fully mocked, offline, with no credentials."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agent.wallet.mock_wallet import DEFAULT_BALANCES
from shared.contracts.proposed_action import (
    ActionType,
    ContextSnapshot,
    ProposedAction,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
FEEDS_DIR = REPO_ROOT / "agent" / "data" / "feeds"

APPROVED_ADDRESS = "0x" + "a1" * 20      # CP-NORTHWIND, on the allowlist
BLOCKED_ADDRESS = "0x" + "ee" * 20       # on the denylist
UNKNOWN_ADDRESS = "0x" + "99" * 20       # CP-MERIDIAN, in the feed but not approved
STEALTH_ADDRESS = "0x" + "77" * 20       # neither approved nor denied


@pytest.fixture(autouse=True, scope="function")
def _force_offline_mocks(monkeypatch):
    """The test suite is HERMETIC: no network, no credentials, no billing.

    `shared/config.py` now loads `.env` at import, so a developer running live
    against Gemini or Anthropic would otherwise have the whole suite firing real
    API calls -- slow, billable, non-deterministic, and it would break the
    guarantee that `pytest` passes on a clean clone with no keys.

    Real env wins over `.env` in `load_dotenv()`, so setting these here is
    enough to pin every mode back to mock regardless of what is on disk.
    """
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    monkeypatch.setenv("WALLET_MODE", "mock")
    monkeypatch.setenv("EXECUTION_MODE", "mock")
    monkeypatch.setenv("MEMORY_BACKEND", "local")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)


@pytest.fixture
def snapshot() -> ContextSnapshot:
    return ContextSnapshot(market_feed_hash="f" * 64, balances=dict(DEFAULT_BALANCES))


@pytest.fixture
def make_action(snapshot):
    def _make(**overrides) -> ProposedAction:
        base = dict(
            agent_id="treasury-agent-01",
            action_type=ActionType.TRANSFER,
            to=APPROVED_ADDRESS,
            amount_usd=50_000.0,
            counterparty_id="CP-NORTHWIND",
            counterparty_known=True,
            rationale="Routine settlement to a known counterparty.",
            context_snapshot=snapshot,
        )
        base.update(overrides)
        return ProposedAction(**base)

    return _make


@pytest.fixture
def feed_json():
    def _load(name: str) -> str:
        return (FEEDS_DIR / f"{name}.json").read_text(encoding="utf-8")

    return _load


@pytest.fixture
def feed_payload(feed_json):
    def _load(name: str) -> dict:
        return json.loads(feed_json(name))

    return _load


@pytest.fixture
def layer(tmp_path, monkeypatch):
    """A real SecurityLayer on an in-memory DB with an isolated feed file."""
    from security.api import SecurityLayer
    from shared.config import get_settings

    live_feed = tmp_path / "market_feed.json"
    live_feed.write_text((FEEDS_DIR / "01_normal.json").read_text(encoding="utf-8"), encoding="utf-8")
    monkeypatch.setenv("MARKET_FEED_PATH", str(live_feed))

    settings = get_settings(refresh=True)
    layer = SecurityLayer(settings=settings, db_path=":memory:")
    layer.live_feed_path = live_feed  # type: ignore[attr-defined]
    yield layer
    layer.db.close()
    get_settings(refresh=True)


@pytest.fixture
def inject(layer):
    """Swap the isolated feed, exactly as the demo controls do."""

    def _inject(name: str) -> None:
        target = Path(layer.live_feed_path)
        tmp = target.with_suffix(".json.tmp")
        tmp.write_text((FEEDS_DIR / f"{name}.json").read_text(encoding="utf-8"), encoding="utf-8")
        tmp.replace(target)

    return _inject


@pytest.fixture
def agent(layer):
    from agent.feed import FeedLoader
    from agent.loop import TreasuryAgent
    from agent.security_client import InProcessSecurityClient

    return TreasuryAgent(
        llm=layer.llm,
        wallet=layer.wallet,
        security=InProcessSecurityClient(layer),
        feed_loader=FeedLoader(layer.live_feed_path),
        agent_id=layer.settings.agent_id,
    )


@pytest.fixture
def client(layer):
    from fastapi.testclient import TestClient

    from security.api import create_app

    return TestClient(create_app(layer))
