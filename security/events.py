"""SSE event broker for GET /events (Part H). One-directional server -> Member 4.

Event kinds published:
  * verdict_issued  - the full verdict + linked risk_assessment for an action
  * execution       - wallet execute result (executed / failed)
  * hold            - an action entered the delay/verify hold queue
  * escalation      - BLOCK+ESCALATE memory write + complaint
  * alert           - dependency failure / circuit breaker / policy config error

THREAD SAFETY: `/evaluate` runs in FastAPI's threadpool (its dependencies — SQLite,
and httpx calls to Members 1/3/4 — are blocking), so `publish_nowait` is called
from a worker thread while subscribers await on the event loop thread.
`asyncio.Queue.put_nowait` is NOT thread-safe, so cross-thread publishes are
marshalled onto each subscriber's loop via `call_soon_threadsafe`.
"""
from __future__ import annotations

import asyncio
import json
import threading
from typing import Any, Dict, List, Optional, Set, Tuple

from .util import now_iso


class EventBroker:
    def __init__(self, history_size: int = 200) -> None:
        # (queue, owning event loop) — the loop is needed to publish across threads
        self._subscribers: Set[Tuple[asyncio.Queue, asyncio.AbstractEventLoop]] = set()
        self._history: List[Dict[str, Any]] = []
        self._history_size = history_size
        self._lock = threading.Lock()  # guards _subscribers and _history

    # ------------------------------------------------------------------
    async def subscribe(self) -> Tuple[asyncio.Queue, asyncio.AbstractEventLoop]:
        q: asyncio.Queue = asyncio.Queue(maxsize=1000)
        loop = asyncio.get_running_loop()
        entry = (q, loop)
        with self._lock:
            self._subscribers.add(entry)
        return entry

    async def unsubscribe(self, entry: Tuple[asyncio.Queue, asyncio.AbstractEventLoop]) -> None:
        with self._lock:
            self._subscribers.discard(entry)

    # ------------------------------------------------------------------
    def publish_nowait(self, kind: str, data: Dict[str, Any]) -> Dict[str, Any]:
        """Publish an event. Safe to call from ANY thread."""
        event = {"event": kind, "data": data, "timestamp": now_iso()}
        with self._lock:
            self._history.append(event)
            if len(self._history) > self._history_size:
                self._history = self._history[-self._history_size :]
            targets = list(self._subscribers)

        try:
            current: Optional[asyncio.AbstractEventLoop] = asyncio.get_running_loop()
        except RuntimeError:
            current = None  # called from a plain worker thread

        for q, loop in targets:
            try:
                if loop is current:
                    q.put_nowait(event)          # already on the owning loop
                elif loop.is_closed():
                    continue
                else:
                    loop.call_soon_threadsafe(q.put_nowait, event)
            except (asyncio.QueueFull, RuntimeError):  # slow consumer / loop shutting down
                continue
        return event

    def recent(self, limit: int = 50) -> List[Dict[str, Any]]:
        with self._lock:
            return self._history[-limit:]

    # ------------------------------------------------------------------
    async def event_stream(self, replay: int = 0, limit: int = 0):
        """`limit == 0` => infinite stream (what Member 4's dashboard uses).
        `limit > 0` => close after emitting that many events (used by tests and by
        one-shot consumers so the connection terminates cleanly)."""
        entry = await self.subscribe()
        q, _loop = entry
        try:
            emitted = 0
            if replay:
                for event in self.recent(replay):
                    yield _sse_format(event)
                    emitted += 1
                    if limit and emitted >= limit:
                        return
            while True:
                try:
                    event = await asyncio.wait_for(q.get(), timeout=15.0)
                    yield _sse_format(event)
                    emitted += 1
                    if limit and emitted >= limit:
                        return
                except asyncio.TimeoutError:
                    yield ": keep-alive\n\n"
                    if limit:
                        return
        finally:
            await self.unsubscribe(entry)


def _sse_format(event: Dict[str, Any]) -> str:
    return f"event: {event['event']}\ndata: {json.dumps(event)}\n\n"
