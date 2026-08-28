from __future__ import annotations

import json
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from security import mockstate
from security.api import create_app
from security.clients import (
    MockComplaintClient,
    MockMemoryClient,
    MockRiskEngineClient,
    MockWalletClient,
)
from security.config_store import ConfigStore
from security.db import DB
from security.events import EventBroker
from security.service import SecurityService
from security.settings import Settings

REPO_ROOT = Path(__file__).resolve().parents[2]

# Exactly-40-hex-char addresses (contract requires ^0x[a-fA-F0-9]{40}$)
ADDR_APPROVED = "0x" + "a" * 40
ADDR_APPROVED2 = "0x" + "b" * 40
ADDR_BLOCKED = "0x" + "c" * 40
ADDR_UNKNOWN = "0x" + "e" * 40


def _write_default_policies(policy_dir: Path) -> None:
    (policy_dir / "policy_config.json").write_text(
        json.dumps(
            {
                "policy_id": "test-policy-v1",
                "max_transaction_usd": 100000,
                "daily_limit_usd": 300000,
                "approved_counterparties": [ADDR_APPROVED, ADDR_APPROVED2],
                "blocked_counterparties": [ADDR_BLOCKED],
                "allowed_action_types": ["transfer", "swap", "allocate"],
                "max_yield_exposure_pct": 40,
            }
        ),
        encoding="utf-8",
    )
    (policy_dir / "thresholds.json").write_text(
        (REPO_ROOT / "policies" / "thresholds.json").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    (policy_dir / "agents.json").write_text(
        json.dumps(
            {
                "agents": [
                    {
                        "agent_id": "treasury-agent-01",
                        "wallet_address": "0x1111111111111111111111111111111111111111",
                        "role": "treasury_agent",
                        "authorized_action_types": ["transfer", "swap", "allocate"],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )


@pytest.fixture(autouse=True)
def _reset_mock_memory():
    mockstate.reset()
    yield
    mockstate.reset()


@pytest.fixture
def policy_dir(tmp_path) -> Path:
    d = tmp_path / "policies"
    d.mkdir()
    _write_default_policies(d)
    return d


@pytest.fixture
def settings(tmp_path, policy_dir) -> Settings:
    return Settings(
        db_path=str(tmp_path / "test.sqlite3"),
        policy_config_path=str(policy_dir / "policy_config.json"),
        thresholds_path=str(policy_dir / "thresholds.json"),
        agents_path=str(policy_dir / "agents.json"),
        risk_mode="mock",
        wallet_mode="mock",
        complaint_mode="mock",
    )


@pytest.fixture
def components(settings):
    config = ConfigStore(settings.policy_config_path, settings.thresholds_path, settings.agents_path)
    db = DB(settings.db_path)
    events = EventBroker()
    risk = MockRiskEngineClient()
    memory = MockMemoryClient()
    wallet = MockWalletClient()
    complaint = MockComplaintClient()
    service = SecurityService(config=config, db=db, events=events, risk=risk, memory=memory, wallet=wallet, complaint=complaint)
    yield {
        "config": config, "db": db, "events": events, "risk": risk, "memory": memory,
        "wallet": wallet, "complaint": complaint, "service": service, "settings": settings,
        "policy_dir": Path(settings.policy_config_path).parent,
    }
    db.close()


@pytest.fixture
def client(settings):
    app = create_app(settings)
    with TestClient(app) as c:
        yield c


def make_action(**overrides) -> dict:
    base = {
        "schema_version": "1.0",
        "action_id": overrides.pop("action_id", f"act-{uuid.uuid4().hex[:10]}"),
        "agent_id": "treasury-agent-01",
        "action_type": "transfer",
        "to": ADDR_APPROVED,
        "amount_usd": 20000.0,
        "counterparty_known": True,
        "counterparty_id": ADDR_APPROVED,
        "rationale": "Deploy modest excess cash into a vetted, known yield venue per the treasury objective.",
        "context_snapshot": {"market_feed_hash": "sha256:abc", "balances": {"reserve_usd": 500000.0}},
        "timestamp": "2026-08-28T12:00:00+00:00",
    }
    base.update(overrides)
    return base
