"""Guards for the two things that break integration with Members 1/3/4.

1. CORS — Member 4's dashboard is a browser app on another origin. Without the
   right headers every fetch AND the EventSource stream is blocked.
2. Non-blocking request handling — the evaluate pipeline is blocking (SQLite +
   httpx to Members 1/3/4, incl. Member 3's LLM intent judge). If the endpoints
   are declared `async def`, one slow evaluation stalls the whole event loop and
   Member 4's live SSE feed freezes with it.
"""
from __future__ import annotations

import threading
import time

from security.clients import RiskEngineClient
from shared.contracts import RiskSignals

from .conftest import make_action


# ---------------------------------------------------------------- CORS
def test_cors_preflight_allowed_for_dashboard_origin(client):
    r = client.options(
        "/verdicts",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert r.status_code in (200, 204)
    assert r.headers.get("access-control-allow-origin") in ("*", "http://localhost:3000")


def test_cors_header_present_on_actual_request(client):
    r = client.get("/verdicts", headers={"Origin": "http://localhost:3000"})
    assert r.status_code == 200
    assert r.headers.get("access-control-allow-origin") in ("*", "http://localhost:3000")


def test_cors_header_present_on_sse_stream(client):
    """EventSource is subject to CORS too — without this Member 4 gets no events."""
    with client.stream(
        "GET", "/events", params={"replay": 0, "limit": 1},
        headers={"Origin": "http://localhost:3000"},
    ) as s:
        assert s.headers.get("access-control-allow-origin") in ("*", "http://localhost:3000")


# ------------------------------------------------- non-blocking handling
class _SlowRisk(RiskEngineClient):
    """Stands in for a real Member 3 whose LLM intent judge takes ~1s."""

    def assess(self, action, objective=""):
        time.sleep(1.0)
        return RiskSignals(action_id=action.action_id, available=True,
                           memory_match=False, intent_score=0.9, anomaly_score=0.05)


def test_slow_risk_engine_does_not_block_other_requests(client):
    client.app.state.service.risk = _SlowRisk()
    timings = {}

    def _evaluate():
        t = time.time()
        client.post("/evaluate", json=make_action(action_id="slow-1", amount_usd=10000))
        timings["evaluate"] = time.time() - t

    def _healthz():
        time.sleep(0.2)  # let the slow evaluate get in flight first
        t = time.time()
        r = client.get("/healthz")
        timings["healthz"] = time.time() - t
        assert r.status_code == 200

    t1 = threading.Thread(target=_evaluate)
    t2 = threading.Thread(target=_healthz)
    t1.start(); t2.start(); t1.join(); t2.join()

    assert timings["evaluate"] >= 1.0          # the slow call really was slow
    assert timings["healthz"] < 0.7, (          # ...and did not serialise behind it
        f"/healthz took {timings['healthz']:.2f}s behind a 1s evaluate — "
        "the event loop is blocked; Member 4's SSE feed would stall too"
    )


def test_execute_with_malformed_body_is_422_not_500(client):
    r = client.post("/execute", json={"confirmed": True})  # missing action_id
    assert r.status_code == 422
    assert r.json()["code"] == "invalid_request"


def test_execute_with_non_object_body_is_422_not_500(client):
    r = client.post("/execute", json=["not", "an", "object"])
    assert r.status_code == 422


def test_malformed_evaluate_still_reports_fail_closed_code(client):
    bad = make_action()
    del bad["amount_usd"]
    r = client.post("/evaluate", json=bad)
    assert r.status_code == 422
    assert r.json()["code"] == "malformed_action"


def test_policy_snapshot_written_once_not_per_request(components):
    from shared.contracts import ProposedAction

    for i in range(5):
        components["service"].evaluate(
            ProposedAction.model_validate(make_action(action_id=f"snap-{i}", amount_usd=1000))
        )
    rows = components["db"]._query("SELECT COUNT(*) AS c FROM policies")
    assert rows[0]["c"] == 1, "policies table should record config changes, not every evaluation"
