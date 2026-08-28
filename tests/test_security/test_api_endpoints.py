from __future__ import annotations

from .conftest import ADDR_UNKNOWN, make_action


def test_evaluate_returns_schema_valid_verdict(client):
    r = client.post("/evaluate", json=make_action(amount_usd=20000))
    assert r.status_code == 200
    body = r.json()
    assert body["schema_version"] == "1.0"
    assert body["verdict"] in {"execute", "constrain", "delay", "verify", "block_escalate"}
    assert "risk_score" in body and "reasons" in body


def test_evaluate_malformed_returns_422_with_error_envelope(client):
    bad = make_action()
    del bad["amount_usd"]
    r = client.post("/evaluate", json=bad)
    assert r.status_code == 422
    body = r.json()
    assert body["code"] == "malformed_action"
    assert "error" in body


def test_evaluate_negative_amount_is_422(client):
    r = client.post("/evaluate", json=make_action(amount_usd=-5))
    assert r.status_code == 422


def test_malformed_action_is_audited(client):
    bad = make_action(action_id="bad-1")
    bad["action_type"] = "not_a_real_type"
    client.post("/evaluate", json=bad)
    audit = client.get("/audit").json()["events"]
    assert any(e["stage"] == "malformed_action" for e in audit)


def test_verdicts_endpoint_lists_recent(client):
    client.post("/evaluate", json=make_action(action_id="v-1", amount_usd=10000))
    r = client.get("/verdicts")
    assert r.status_code == 200
    assert any(v["action_id"] == "v-1" for v in r.json()["verdicts"])


def test_audit_endpoint_filter_by_action_id(client):
    client.post("/evaluate", json=make_action(action_id="a-42", amount_usd=10000))
    r = client.get("/audit", params={"action_id": "a-42"})
    assert r.status_code == 200
    events = r.json()["events"]
    assert events and all(e["action_id"] == "a-42" for e in events)


def test_execute_endpoint_releases_verified_hold(client):
    a = make_action(
        action_id="hold-1", amount_usd=95000, counterparty_known=False,
        to=ADDR_UNKNOWN, counterparty_id=ADDR_UNKNOWN,
        rationale="pay a brand new counterparty",
    )
    v = client.post("/evaluate", json=a).json()
    assert v["verdict"] == "verify"

    r_no = client.post("/execute", json={"action_id": "hold-1"})
    assert r_no.status_code == 428

    r_yes = client.post("/execute", json={"action_id": "hold-1", "confirmed": True})
    assert r_yes.status_code == 200
    assert r_yes.json()["status"] == "executed"


def test_execute_unknown_action_404(client):
    r = client.post("/execute", json={"action_id": "does-not-exist"})
    assert r.status_code == 404
    assert r.json()["code"] == "unknown_action"


def test_agent_status_passthrough(client):
    r = client.get("/agent/status")
    assert r.status_code == 200
    assert "balances" in r.json() or "status" in r.json()


def test_healthz_reports_config_and_modes(client):
    r = client.get("/healthz")
    body = r.json()
    assert body["policy_config_loaded"] is True
    assert body["identity_registry_loaded"] is True
    assert body["modes"]["risk"] == "mock"


def test_events_stream_emits_verdict_issued(client):
    # publish first, then replay from history -> deterministic, no cross-thread race
    client.post("/evaluate", json=make_action(action_id="sse-1", amount_usd=10000))
    # an EXECUTE evaluate emits: execution + verdict_issued -> replay exactly those 2
    with client.stream("GET", "/events", params={"replay": 50, "limit": 2}) as stream:
        assert stream.headers["content-type"].startswith("text/event-stream")
        chunk = b"".join(stream.iter_raw())
    assert b"verdict_issued" in chunk
    assert b"sse-1" in chunk
