"""Audit trail + live event broker.

Two responsibilities that belong together because they share one call site:
every stage of the pipeline records what it decided (durable, SQLite) and
publishes it to any connected dashboard (ephemeral, SSE).

WHY THE DASHBOARD CANNOT BREAK THE SECURITY LAYER (Part Y): publishing is
best-effort into bounded per-subscriber queues. A slow or dead dashboard drops
events rather than blocking an evaluation. The dashboard is a read-only view; it
is never in the decision path.
"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
from collections import deque
from typing import Any

from security.db import Database
from shared.contracts.audit import AuditEvent, AuditStage

log = logging.getLogger(__name__)

MAX_QUEUE = 256
REPLAY_BUFFER = 100


class EventBroker:
    """Fan-out of audit events to SSE subscribers."""

    def __init__(self) -> None:
        self._subscribers: list[asyncio.Queue[str]] = []
        self._recent: deque[str] = deque(maxlen=REPLAY_BUFFER)
        self._lock = threading.RLock()

    def subscribe(self) -> asyncio.Queue[str]:
        q: asyncio.Queue[str] = asyncio.Queue(maxsize=MAX_QUEUE)
        with self._lock:
            self._subscribers.append(q)
            # Replay recent history so a dashboard opened mid-demo is not blank.
            for item in self._recent:
                try:
                    q.put_nowait(item)
                except asyncio.QueueFull:
                    break
        return q

    def unsubscribe(self, q: asyncio.Queue[str]) -> None:
        with self._lock:
            if q in self._subscribers:
                self._subscribers.remove(q)

    def publish(self, event_type: str, payload: dict[str, Any]) -> None:
        message = json.dumps({"type": event_type, "payload": payload}, default=str)
        with self._lock:
            self._recent.append(message)
            subscribers = list(self._subscribers)
        for q in subscribers:
            try:
                q.put_nowait(message)
            except asyncio.QueueFull:
                # A stalled dashboard must never stall an evaluation.
                log.debug("dropping event for a slow SSE subscriber")

    @property
    def subscriber_count(self) -> int:
        with self._lock:
            return len(self._subscribers)


class AuditLog:
    """Append-only record of everything the security layer did."""

    def __init__(self, db: Database, broker: EventBroker | None = None) -> None:
        self._db = db
        self._broker = broker or EventBroker()

    @property
    def broker(self) -> EventBroker:
        return self._broker

    def record(
        self,
        stage: AuditStage,
        detail: dict[str, Any],
        action_id: str | None = None,
        *,
        publish_as: str | None = None,
    ) -> AuditEvent:
        event = AuditEvent(action_id=action_id, stage=stage, detail=detail)
        self._db.execute(
            "INSERT INTO audit_events (event_id, action_id, stage, detail, timestamp) "
            "VALUES (?,?,?,?,?)",
            (
                event.event_id,
                event.action_id,
                event.stage.value,
                Database.dumps(event.detail),
                event.timestamp.isoformat(),
            ),
        )
        self._broker.publish(
            publish_as or "audit_event",
            {
                "event_id": event.event_id,
                "action_id": event.action_id,
                "stage": event.stage.value,
                "detail": event.detail,
                "timestamp": event.timestamp.isoformat(),
            },
        )
        return event

    def raise_alert(self, alert_type, detail: str) -> dict[str, Any]:
        """Persist an operational alert (Part G `alert`, Part U `alerts`).

        Adopted from Member 2: we had the `Alert` contract but nowhere to put
        one, so degraded components were logged and then forgotten. Alerts are
        operational signals -- a corrupted policy file, a degraded dependency --
        and are deliberately NOT part of any verdict.
        """
        from shared.contracts.audit import Alert

        alert = Alert(type=alert_type, detail=detail)
        self._db.execute(
            "INSERT INTO alerts (alert_id, type, detail, timestamp) VALUES (?,?,?,?)",
            (alert.alert_id, alert.type.value, alert.detail, alert.timestamp.isoformat()),
        )
        self._broker.publish("alert", {
            "alert_id": alert.alert_id, "type": alert.type.value,
            "detail": alert.detail, "timestamp": alert.timestamp.isoformat(),
        })
        log.warning("ALERT [%s] %s", alert.type.value, detail)
        return alert.model_dump(mode="json")

    def alerts(self, limit: int = 50) -> list[dict[str, Any]]:
        return self._db.query(
            "SELECT * FROM alerts ORDER BY timestamp DESC LIMIT ?", (limit,)
        )

    def recent(self, limit: int = 100, action_id: str | None = None) -> list[dict[str, Any]]:
        if action_id:
            rows = self._db.query(
                "SELECT * FROM audit_events WHERE action_id=? ORDER BY timestamp DESC LIMIT ?",
                (action_id, limit),
            )
        else:
            rows = self._db.query(
                "SELECT * FROM audit_events ORDER BY timestamp DESC LIMIT ?", (limit,)
            )
        for r in rows:
            r["detail"] = Database.loads(r.get("detail"))
        return rows
