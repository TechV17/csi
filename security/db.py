"""SQLite persistence -- the schema from Part U.

One file, one connection, one lock. FastAPI serves requests from a thread pool,
so the connection is opened with `check_same_thread=False` and every write is
serialised behind a mutex. At demo scale that is simpler and more predictable
than a pool, and it keeps the audit trail strictly ordered.

`:memory:` is supported so tests get a clean database per test with no files.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path
from typing import Any, Iterable

SCHEMA = """
CREATE TABLE IF NOT EXISTS agents (
    agent_id TEXT PRIMARY KEY,
    wallet_address TEXT,
    role TEXT,
    authorized_action_types TEXT,
    active INTEGER DEFAULT 1
);

CREATE TABLE IF NOT EXISTS proposed_actions (
    action_id TEXT PRIMARY KEY,
    agent_id TEXT,
    action_type TEXT,
    to_address TEXT,
    amount_usd REAL,
    counterparty_id TEXT,
    counterparty_known INTEGER,
    rationale TEXT,
    context_snapshot TEXT,
    timestamp TEXT
);

CREATE TABLE IF NOT EXISTS risk_assessments (
    action_id TEXT PRIMARY KEY,
    identity_ok INTEGER,
    policy_violated INTEGER,
    memory_match INTEGER,
    intent_score REAL,
    anomaly_score REAL,
    counterparty_risk REAL,
    context_risk REAL,
    risk_score REAL,
    reasons TEXT,
    detail TEXT,
    timestamp TEXT
);

CREATE TABLE IF NOT EXISTS verdicts (
    action_id TEXT PRIMARY KEY,
    verdict TEXT,
    risk_score REAL,
    reasons TEXT,
    constrained_amount REAL,
    delay_seconds INTEGER,
    verify_method TEXT,
    complaint_ref TEXT,
    timestamp TEXT
);

CREATE TABLE IF NOT EXISTS transactions (
    tx_id TEXT PRIMARY KEY,
    action_id TEXT,
    safe_tx_hash TEXT,
    status TEXT,
    amount_usd REAL,
    to_address TEXT,
    network TEXT,
    mock INTEGER,
    detail TEXT,
    executed_at TEXT
);

CREATE TABLE IF NOT EXISTS policies (
    policy_id TEXT PRIMARY KEY,
    config_json TEXT,
    loaded_at TEXT
);

CREATE TABLE IF NOT EXISTS attack_patterns (
    pattern_id TEXT PRIMARY KEY,
    action_id TEXT,
    attacker_identifier TEXT,
    embedding_ref TEXT,
    signature_text TEXT,
    reason TEXT,
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS audit_events (
    event_id TEXT PRIMARY KEY,
    action_id TEXT,
    stage TEXT,
    detail TEXT,
    timestamp TEXT
);

CREATE TABLE IF NOT EXISTS complaints (
    complaint_id TEXT PRIMARY KEY,
    pattern_id TEXT,
    action_id TEXT,
    attacker_identifier TEXT,
    evidence TEXT,
    reference_id TEXT,
    status TEXT,
    filed_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_audit_action ON audit_events(action_id);
CREATE INDEX IF NOT EXISTS idx_audit_time ON audit_events(timestamp);
CREATE INDEX IF NOT EXISTS idx_actions_agent ON proposed_actions(agent_id);
"""


class Database:
    """Thin, explicit SQLite wrapper. No ORM, no magic."""

    def __init__(self, path: str | Path = ":memory:") -> None:
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA foreign_keys=ON")
        with self._lock:
            self._conn.executescript(SCHEMA)
            self._conn.commit()

    def executescript(self, script: str) -> None:
        """Run a multi-statement DDL script (used to add optional tables)."""
        with self._lock:
            self._conn.executescript(script)
            self._conn.commit()

    def execute(self, sql: str, params: Iterable[Any] = ()) -> None:
        with self._lock:
            self._conn.execute(sql, tuple(params))
            self._conn.commit()

    def query(self, sql: str, params: Iterable[Any] = ()) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(sql, tuple(params)).fetchall()
        return [dict(r) for r in rows]

    def query_one(self, sql: str, params: Iterable[Any] = ()) -> dict[str, Any] | None:
        rows = self.query(sql, params)
        return rows[0] if rows else None

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # -- convenience -------------------------------------------------------

    @staticmethod
    def dumps(value: Any) -> str:
        """JSON-encode a value for a TEXT column, tolerating pydantic types."""
        return json.dumps(value, default=str)

    @staticmethod
    def loads(value: str | None) -> Any:
        if not value:
            return None
        try:
            return json.loads(value)
        except json.JSONDecodeError:
            return value
