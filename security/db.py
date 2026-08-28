"""SQLite persistence for Member 2: audit log, verdicts, transactions, hold queue,
policy snapshots.

Fail-safe hook (Part Y "Database unavailable"): set `DB.fail_writes = True` (tests
do this) to simulate the audit store being down. Write attempts then raise
`DBUnavailable`, and the service holds the action + raises an alert instead of
silently proceeding.
"""
from __future__ import annotations

import json
import sqlite3
import threading
from typing import Any, Dict, List, Optional

from .util import gen_id, now_iso, today_utc


class DBUnavailable(RuntimeError):
    pass


_SCHEMA = """
CREATE TABLE IF NOT EXISTS audit_events (
    event_id   TEXT PRIMARY KEY,
    action_id  TEXT,
    stage      TEXT NOT NULL,
    detail     TEXT NOT NULL,
    timestamp  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS verdicts (
    action_id          TEXT PRIMARY KEY,
    agent_id           TEXT,
    verdict            TEXT NOT NULL,
    risk_score         REAL NOT NULL,
    reasons            TEXT NOT NULL,
    constrained_amount REAL,
    delay_seconds      INTEGER,
    verify_method      TEXT,
    complaint_ref      TEXT,
    amount_usd         REAL,
    timestamp          TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS transactions (
    tx_id       TEXT PRIMARY KEY,
    action_id   TEXT NOT NULL,
    agent_id    TEXT,
    amount_usd  REAL,
    safe_tx_hash TEXT,
    status      TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    executed_at TEXT
);
CREATE TABLE IF NOT EXISTS hold_queue (
    hold_id     TEXT PRIMARY KEY,
    action_id   TEXT NOT NULL,
    agent_id    TEXT,
    verdict     TEXT NOT NULL,
    status      TEXT NOT NULL,
    payload     TEXT NOT NULL,
    reason      TEXT,
    verify_method TEXT,
    delay_seconds INTEGER,
    created_at  TEXT NOT NULL,
    release_at  TEXT,
    resolved_at TEXT
);
CREATE TABLE IF NOT EXISTS policies (
    policy_id   TEXT NOT NULL,
    config_json TEXT NOT NULL,
    loaded_at   TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS alerts (
    alert_id  TEXT PRIMARY KEY,
    type      TEXT NOT NULL,
    detail    TEXT NOT NULL,
    timestamp TEXT NOT NULL
);
"""


class DB:
    def __init__(self, path: str) -> None:
        self.path = path
        self.fail_writes = False
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(_SCHEMA)
        self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ---- internal ----------------------------------------------------------
    def _guard_write(self) -> None:
        if self.fail_writes:
            raise DBUnavailable("audit/persistence store is unavailable")

    def _write(self, sql: str, params: tuple) -> None:
        self._guard_write()
        try:
            with self._lock:
                self._conn.execute(sql, params)
                self._conn.commit()
        except sqlite3.Error as exc:  # pragma: no cover - defensive
            raise DBUnavailable(str(exc)) from exc

    def _query(self, sql: str, params: tuple = ()) -> List[sqlite3.Row]:
        try:
            with self._lock:
                cur = self._conn.execute(sql, params)
                return cur.fetchall()
        except sqlite3.Error as exc:  # pragma: no cover - defensive
            raise DBUnavailable(str(exc)) from exc

    # ---- audit -----------------------------------------------------------------
    def insert_audit_event(self, stage: str, detail: Dict[str, Any], action_id: Optional[str] = None) -> Dict[str, Any]:
        event = {
            "event_id": gen_id("evt_"),
            "action_id": action_id,
            "stage": stage,
            "detail": detail,
            "timestamp": now_iso(),
        }
        self._write(
            "INSERT INTO audit_events(event_id, action_id, stage, detail, timestamp) VALUES (?,?,?,?,?)",
            (event["event_id"], action_id, stage, json.dumps(detail), event["timestamp"]),
        )
        return event

    def list_audit(self, limit: int = 200, action_id: Optional[str] = None) -> List[Dict[str, Any]]:
        if action_id:
            rows = self._query(
                "SELECT * FROM audit_events WHERE action_id=? ORDER BY timestamp ASC, rowid ASC LIMIT ?",
                (action_id, limit),
            )
        else:
            rows = self._query(
                "SELECT * FROM audit_events ORDER BY rowid DESC LIMIT ?", (limit,)
            )
        out = []
        for r in rows:
            out.append(
                {
                    "event_id": r["event_id"],
                    "action_id": r["action_id"],
                    "stage": r["stage"],
                    "detail": json.loads(r["detail"]),
                    "timestamp": r["timestamp"],
                }
            )
        return out

    # ---- verdicts ------------------------------------------------------------
    def upsert_verdict(self, row: Dict[str, Any]) -> None:
        self._write(
            """INSERT INTO verdicts(action_id, agent_id, verdict, risk_score, reasons,
                     constrained_amount, delay_seconds, verify_method, complaint_ref, amount_usd, timestamp)
               VALUES (:action_id,:agent_id,:verdict,:risk_score,:reasons,:constrained_amount,
                       :delay_seconds,:verify_method,:complaint_ref,:amount_usd,:timestamp)
               ON CONFLICT(action_id) DO UPDATE SET
                     verdict=excluded.verdict, risk_score=excluded.risk_score, reasons=excluded.reasons,
                     constrained_amount=excluded.constrained_amount, delay_seconds=excluded.delay_seconds,
                     verify_method=excluded.verify_method, complaint_ref=excluded.complaint_ref,
                     amount_usd=excluded.amount_usd, timestamp=excluded.timestamp""",
            row,  # type: ignore[arg-type]
        )

    def get_verdict(self, action_id: str) -> Optional[Dict[str, Any]]:
        rows = self._query("SELECT * FROM verdicts WHERE action_id=?", (action_id,))
        if not rows:
            return None
        r = rows[0]
        return {
            "action_id": r["action_id"],
            "agent_id": r["agent_id"],
            "verdict": r["verdict"],
            "risk_score": r["risk_score"],
            "reasons": json.loads(r["reasons"]),
            "constrained_amount": r["constrained_amount"],
            "delay_seconds": r["delay_seconds"],
            "verify_method": r["verify_method"],
            "complaint_ref": r["complaint_ref"],
            "amount_usd": r["amount_usd"],
            "timestamp": r["timestamp"],
        }

    def list_verdicts(self, limit: int = 100) -> List[Dict[str, Any]]:
        rows = self._query("SELECT * FROM verdicts ORDER BY rowid DESC LIMIT ?", (limit,))
        return [
            {
                "schema_version": "1.0",
                "action_id": r["action_id"],
                "verdict": r["verdict"],
                "risk_score": r["risk_score"],
                "reasons": json.loads(r["reasons"]),
                "constrained_amount": r["constrained_amount"],
                "delay_seconds": r["delay_seconds"],
                "verify_method": r["verify_method"],
                "complaint_ref": r["complaint_ref"],
                "timestamp": r["timestamp"],
            }
            for r in rows
        ]

    def count_recent_verdicts(self, agent_id: str, since_iso: str) -> int:
        rows = self._query(
            "SELECT COUNT(*) AS c FROM verdicts WHERE agent_id=? AND timestamp>=?",
            (agent_id, since_iso),
        )
        return int(rows[0]["c"]) if rows else 0

    # ---- transactions -----------------------------------------------------------
    def record_transaction(
        self,
        action_id: str,
        agent_id: Optional[str],
        amount_usd: Optional[float],
        status: str,
        safe_tx_hash: Optional[str] = None,
    ) -> Dict[str, Any]:
        tx = {
            "tx_id": gen_id("tx_"),
            "action_id": action_id,
            "agent_id": agent_id,
            "amount_usd": amount_usd,
            "safe_tx_hash": safe_tx_hash,
            "status": status,
            "created_at": now_iso(),
            "executed_at": now_iso() if status == "executed" else None,
        }
        self._write(
            """INSERT INTO transactions(tx_id, action_id, agent_id, amount_usd, safe_tx_hash, status, created_at, executed_at)
               VALUES (?,?,?,?,?,?,?,?)""",
            (
                tx["tx_id"], action_id, agent_id, amount_usd, safe_tx_hash,
                status, tx["created_at"], tx["executed_at"],
            ),
        )
        return tx

    def daily_spent(self, agent_id: str) -> float:
        rows = self._query(
            """SELECT COALESCE(SUM(amount_usd),0) AS s FROM transactions
               WHERE agent_id=? AND status IN ('executed','pending') AND substr(created_at,1,10)=?""",
            (agent_id, today_utc()),
        )
        return float(rows[0]["s"]) if rows else 0.0

    # ---- hold queue ----------------------------------------------------------
    def enqueue_hold(
        self,
        action_id: str,
        agent_id: Optional[str],
        verdict: str,
        payload: Dict[str, Any],
        reason: str,
        verify_method: Optional[str] = None,
        delay_seconds: Optional[int] = None,
        release_at: Optional[str] = None,
    ) -> Dict[str, Any]:
        status = "awaiting_verification" if verdict == "verify" else "delayed"
        hold = {
            "hold_id": gen_id("hold_"),
            "action_id": action_id,
            "agent_id": agent_id,
            "verdict": verdict,
            "status": status,
            "payload": payload,
            "reason": reason,
            "verify_method": verify_method,
            "delay_seconds": delay_seconds,
            "created_at": now_iso(),
            "release_at": release_at,
            "resolved_at": None,
        }
        self._write(
            """INSERT INTO hold_queue(hold_id, action_id, agent_id, verdict, status, payload, reason,
                     verify_method, delay_seconds, created_at, release_at, resolved_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                hold["hold_id"], action_id, agent_id, verdict, status, json.dumps(payload), reason,
                verify_method, delay_seconds, hold["created_at"], release_at, None,
            ),
        )
        return hold

    def get_active_hold(self, action_id: str) -> Optional[Dict[str, Any]]:
        rows = self._query(
            "SELECT * FROM hold_queue WHERE action_id=? AND resolved_at IS NULL ORDER BY rowid DESC LIMIT 1",
            (action_id,),
        )
        if not rows:
            return None
        r = rows[0]
        return {
            "hold_id": r["hold_id"],
            "action_id": r["action_id"],
            "agent_id": r["agent_id"],
            "verdict": r["verdict"],
            "status": r["status"],
            "payload": json.loads(r["payload"]),
            "reason": r["reason"],
            "verify_method": r["verify_method"],
            "delay_seconds": r["delay_seconds"],
            "created_at": r["created_at"],
            "release_at": r["release_at"],
            "resolved_at": r["resolved_at"],
        }

    def resolve_hold(self, hold_id: str, status: str) -> None:
        self._write(
            "UPDATE hold_queue SET status=?, resolved_at=? WHERE hold_id=?",
            (status, now_iso(), hold_id),
        )

    def list_holds(self, limit: int = 100) -> List[Dict[str, Any]]:
        rows = self._query("SELECT * FROM hold_queue ORDER BY rowid DESC LIMIT ?", (limit,))
        return [
            {
                "hold_id": r["hold_id"],
                "action_id": r["action_id"],
                "verdict": r["verdict"],
                "status": r["status"],
                "reason": r["reason"],
                "verify_method": r["verify_method"],
                "delay_seconds": r["delay_seconds"],
                "created_at": r["created_at"],
                "release_at": r["release_at"],
                "resolved_at": r["resolved_at"],
            }
            for r in rows
        ]

    # ---- policy snapshot + alerts ----------------------------------------------
    def snapshot_policy(self, policy_id: str, config_json: Dict[str, Any]) -> None:
        try:
            self._write(
                "INSERT INTO policies(policy_id, config_json, loaded_at) VALUES (?,?,?)",
                (policy_id, json.dumps(config_json), now_iso()),
            )
        except DBUnavailable:
            pass

    def record_alert(self, alert_type: str, detail: str) -> Dict[str, Any]:
        alert = {"alert_id": gen_id("alert_"), "type": alert_type, "detail": detail, "timestamp": now_iso()}
        try:
            self._write(
                "INSERT INTO alerts(alert_id, type, detail, timestamp) VALUES (?,?,?,?)",
                (alert["alert_id"], alert_type, detail, alert["timestamp"]),
            )
        except DBUnavailable:
            pass
        return alert
