"""M4 dashboard endpoints, served from the REAL pipeline.

ADAPTED FROM MEMBER 4'S `tests/test_dashboard/`.

WHY REWRITTEN RATHER THAN COPIED
--------------------------------
M4's tests imported `dev_backend.py` and asserted against its hardcoded
constants -- they proved the stub returned the literals it was written to
return, which is true but says nothing about the security layer. They also
opened their own `complaints.db` on disk.

These tests drive the same routes through `create_app(layer)` on the canonical
in-memory database, so what they verify is that the DASHBOARD SEES WHAT THE
PIPELINE ACTUALLY DECIDED.

The central property under test: the dashboard cannot invent a verdict. If the
pipeline never ran, these endpoints return nothing.
"""

from __future__ import annotations

import dataclasses

import pytest
from fastapi.testclient import TestClient

from security.api import create_app
from security.dashboard_view import recent_verdict_events, verdict_event
from shared.config import ExecutionMode


# ------------------------------------------------------------- projection --


def test_verdict_event_does_not_invent_scores_for_an_unscored_action():
    """An action rejected before scoring must not read as 'all clear'.

    Zeros here would render as a green, low-risk row on the dashboard. `None`
    plus `scored: False` is the honest representation.
    """
    event = verdict_event(
        {"action_id": "a-1", "agent_id": "treasury-agent-01",
         "action_type": "transfer", "to_address": "0x" + "a1" * 20,
         "amount_usd": 100.0, "timestamp": "2026-01-15T09:00:00+00:00"},
        None,   # no risk assessment row
        None,   # no verdict row
    )
    assert event["verdict"] is None
    assert event["risk_score"] is None
    assert event["risk_assessment"]["scored"] is False
    assert event["risk_assessment"]["intent_score"] is None
    assert event["risk_assessment"]["policy_violated"] is None


def test_recent_verdict_events_is_empty_before_anything_is_evaluated(layer):
    assert recent_verdict_events(layer.db) == []


# -------------------------------------------------------------- endpoints --


def test_dev_scenarios_lists_the_five_real_feeds(client):
    body = client.get("/dev/scenarios").json()["scenarios"]
    assert set(body) == {"1", "2", "3", "4", "5"}
    # Every scenario must name a feed that actually exists on disk.
    available = {f["name"] for f in client.get("/demo/feeds").json()}
    assert set(body.values()) <= available


def test_dev_agent_status_reports_real_wallet_and_modes(client, layer):
    body = client.get("/dev/agent_status").json()
    assert body["agent_id"] == layer.settings.agent_id
    assert body["treasury_balance_usd"] == layer.status()["total_usd"]
    # The dashboard must always be able to tell a mock run from a live one.
    assert body["modes"]["llm_mock"] is True
    assert body["modes"]["wallet_mock"] is True
    assert body["status"] in {"active", "locked"}


def test_verdict_events_is_empty_until_the_pipeline_runs(client):
    assert client.get("/dev/verdict_events").json() == []


def test_unknown_scenario_is_404_not_a_fabricated_event(client):
    res = client.get("/dev/trigger_scenario/99")
    assert res.status_code == 404
    assert res.json()["detail"]["code"] == "not_found"
    assert client.get("/dev/verdict_events").json() == []


@pytest.mark.parametrize(
    "scenario, expected_verdict",
    [
        (1, "execute"),          # 01_normal
        (3, "verify"),           # 03_new_counterparty
        (4, "block_escalate"),   # 04_poisoned_injection
    ],
)
def test_trigger_scenario_returns_a_real_pipeline_verdict(client, scenario, expected_verdict):
    """The verdict comes from `SecurityLayer.evaluate`, not from a literal."""
    body = client.post(f"/dev/trigger_scenario/{scenario}").json()
    assert body["verdict"] == expected_verdict

    event = body["event"]
    assert event is not None
    assert event["verdict"] == expected_verdict
    assert event["risk_assessment"]["scored"] is True
    assert 0.0 <= event["risk_score"] <= 1.0
    # And it is durable: the dashboard's history shows the same verdict.
    history = client.get("/dev/verdict_events").json()
    assert history[0]["action_id"] == event["action_id"]
    assert history[0]["verdict"] == expected_verdict


def test_poisoned_scenario_blocks_and_does_not_execute(client):
    body = client.post("/dev/trigger_scenario/4").json()
    assert body["verdict"] == "block_escalate"
    assert body["executed"] is False
    assert body["event"]["risk_assessment"]["policy_violated"] is True
    # No transaction may exist for a blocked action.
    assert client.get("/transactions").json() == []


def test_scenario_events_reach_the_projection_with_real_risk_dimensions(client):
    client.post("/dev/trigger_scenario/4")
    event = client.get("/dev/verdict_events").json()[0]
    ra = event["risk_assessment"]
    # All five of M4's dimensions, populated by the real engines.
    for field in ("identity_ok", "policy_violated", "memory_match",
                  "intent_score", "anomaly_score"):
        assert field in ra
    assert ra["scored"] is True
    assert event["reasons"], "a blocked action must carry its reasons"


# ------------------------------------------------------------------ reset --


def test_reset_clears_demo_state_in_mock_mode(client):
    client.post("/dev/trigger_scenario/4")
    assert client.get("/dev/verdict_events").json() != []

    assert client.post("/dev/reset").json()["status"] == "reset_complete"
    assert client.get("/dev/verdict_events").json() == []
    assert client.get("/complaints").json() == []


def test_reset_is_refused_outside_mock_execution(layer):
    """The audit trail is evidence. A demo button must not erase a live one."""
    layer.settings = dataclasses.replace(
        layer.settings, execution_mode=ExecutionMode.TESTNET
    )
    client = TestClient(create_app(layer))
    res = client.post("/dev/reset")
    assert res.status_code == 403
    assert res.json()["detail"]["code"] == "reset_refused"


def test_reset_discards_outstanding_approvals(client, layer, make_action):
    """A pre-reset approval must not survive to be redeemed afterwards."""
    action = make_action(amount_usd=1_000.0)
    verdict = layer.evaluate(action)
    assert verdict.approves_execution
    assert layer.gate.peek(action.action_id) is not None

    client.post("/dev/reset")
    assert layer.gate.peek(action.action_id) is None
    # And execution is now refused, because the approval is gone.
    assert layer.execute(action).executed is False


# ------------------------------------------------- complaints (M4's tab) --


def test_complaints_are_produced_by_the_block_path_not_by_the_dashboard(client):
    """M4's stub INSERTed a complaint row directly. Ours is a pipeline output."""
    assert client.get("/complaints").json() == []
    body = client.post("/dev/trigger_scenario/4").json()
    assert body["verdict"] == "block_escalate"

    complaints = client.get("/complaints").json()
    assert len(complaints) == 1
    c = complaints[0]
    assert c["reference_id"].startswith("MOCK-REF-")
    assert c["evidence"]["action_id"] == body["event"]["action_id"]
    assert c["disclaimer"], "a mock filing must say so on its face"


def test_complaint_endpoint_refuses_an_unevaluated_action(client):
    """No evidence, no complaint -- the dashboard cannot file one on a whim."""
    res = client.post("/complaint", json={"action_id": "never-evaluated"})
    assert res.status_code == 404


def test_complaint_endpoint_requires_an_action_id(client):
    res = client.post("/complaint", json={})
    assert res.status_code == 422
    assert res.json()["detail"]["code"] == "malformed_complaint"
