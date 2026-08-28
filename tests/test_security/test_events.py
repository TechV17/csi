from __future__ import annotations

import asyncio

from security.events import EventBroker


def test_publish_and_recent_history():
    b = EventBroker()
    b.publish_nowait("verdict_issued", {"action_id": "x1"})
    b.publish_nowait("alert", {"type": "db_unavailable"})
    recent = b.recent(10)
    assert [e["event"] for e in recent] == ["verdict_issued", "alert"]
    assert recent[0]["data"]["action_id"] == "x1"


def test_event_stream_replays_then_closes_with_limit():
    b = EventBroker()
    b.publish_nowait("verdict_issued", {"action_id": "x2"})

    async def _drain():
        out = []
        async for chunk in b.event_stream(replay=10, limit=1):
            out.append(chunk)
        return out

    chunks = asyncio.run(_drain())
    assert len(chunks) == 1
    assert "event: verdict_issued" in chunks[0]
    assert "x2" in chunks[0]


def test_event_stream_delivers_live_event():
    b = EventBroker()

    async def _run():
        gen = b.event_stream(replay=0, limit=1)
        task = asyncio.ensure_future(gen.__anext__())
        await asyncio.sleep(0.05)
        b.publish_nowait("execution", {"action_id": "x3", "status": "executed"})
        chunk = await asyncio.wait_for(task, timeout=2.0)
        return chunk

    chunk = asyncio.run(_run())
    assert "event: execution" in chunk and "x3" in chunk
