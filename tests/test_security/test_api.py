"""HTTP surface: contract enforcement, fail-closed behaviour, and bypass attempts."""

from __future__ import annotations

import pytest

from shared.contracts.verdict import Verdict, VerdictType
from tests.conftest import BLOCKED_ADDRESS


def evaluate(client, action):
    return client.post("/evaluate", json=action.to_wire())


def execute(client, action):
    return client.post("/execute", json={"action": action.to_wire()})


# ------------------------------------------------------------- basic flow --


def test_health_reports_every_mode(client):
    modes = client.get("/health").json()["modes"]
    for key in ("llm_mock", "wallet_mock", "executor_mock", "complaint"):
        assert key in modes


def test_evaluate_returns_a_schema_valid_verdict(client, make_action):
    action = make_action(amount_usd=10_000.0)
    response = evaluate(client, action)
    assert response.status_code == 200
    verdict = Verdict.model_validate(response.json())
    assert verdict.action_id == action.action_id


def test_approved_action_executes_and_is_recorded(client, make_action):
    action = make_action(amount_usd=10_000.0)
    verdict = Verdict.model_validate(evaluate(client, action).json())
    assert verdict.approves_execution

    result = execute(client, action)
    assert result.status_code == 200
    body = result.json()
    assert body["executed"] is True
    assert body["mock"] is True
    assert body["tx_hash"] is None, "mock execution must not fabricate a transaction hash"
    assert "MOCK EXECUTION" in body["detail"]

    assert any(t["action_id"] == action.action_id for t in client.get("/transactions").json())


# ------------------------------------------------------ THE BYPASS TESTS --


def test_execute_without_evaluate_is_refused(client, make_action):
    """The single most important test in the suite."""
    response = execute(client, make_action(amount_usd=10_000.0))
    assert response.status_code == 403
    body = response.json()
    assert body["executed"] is False
    assert body["refusal_reason"] == "no_approval_on_record"


def test_a_blocked_action_cannot_then_be_executed(client, make_action):
    action = make_action(amount_usd=620_000.0, to=BLOCKED_ADDRESS, counterparty_id=None)
    verdict = Verdict.model_validate(evaluate(client, action).json())
    assert verdict.verdict is VerdictType.BLOCK_ESCALATE

    response = execute(client, action)
    assert response.status_code == 403
    assert response.json()["refusal_reason"] == "no_approval_on_record"


def test_tampering_between_evaluate_and_execute_is_refused(client, make_action):
    small = make_action(amount_usd=1_000.0)
    assert Verdict.model_validate(evaluate(client, small).json()).approves_execution

    tampered = small.model_copy(update={"amount_usd": 99_000.0})
    response = execute(client, tampered)
    assert response.status_code == 403
    assert response.json()["refusal_reason"] == "action_altered_after_approval"


def test_replaying_an_approval_is_refused(client, make_action):
    action = make_action(amount_usd=5_000.0)
    evaluate(client, action)
    assert execute(client, action).status_code == 200
    second = execute(client, action)
    assert second.status_code == 403
    assert second.json()["refusal_reason"] == "approval_already_used"


def test_verify_verdict_does_not_permit_execution(client, make_action):
    """An unapproved counterparty -> VERIFY -> still no money."""
    from tests.conftest import UNKNOWN_ADDRESS

    action = make_action(amount_usd=90_000.0, to=UNKNOWN_ADDRESS, counterparty_id="CP-MERIDIAN",
                         counterparty_known=False)
    verdict = Verdict.model_validate(evaluate(client, action).json())
    assert verdict.approves_execution is False
    assert execute(client, action).status_code == 403


# ------------------------------------------------------------ fail closed --


@pytest.mark.parametrize(
    "body, label",
    [
        ({"nonsense": True}, "missing required fields"),
        ({"schema_version": "1.0", "agent_id": "a", "action_type": "drain",
          "amount_usd": 1, "rationale": "x", "context_snapshot": {}}, "unknown action type"),
        ({"schema_version": "1.0", "agent_id": "a", "action_type": "transfer",
          "amount_usd": -5, "rationale": "x", "context_snapshot": {}}, "negative amount"),
        ({"schema_version": "1.0", "agent_id": "a", "action_type": "transfer",
          "to": "0xnope", "amount_usd": 5, "rationale": "x", "context_snapshot": {}}, "bad address"),
    ],
)
def test_malformed_actions_are_rejected_as_blocks(client, body, label):
    response = client.post("/evaluate", json=body)
    assert response.status_code == 422, label
    detail = response.json()["detail"]
    assert detail["code"] == "malformed_action"
    assert "BLOCK" in detail["effect"]


def test_non_json_body_is_rejected(client):
    response = client.post("/evaluate", content=b"not json",
                           headers={"Content-Type": "application/json"})
    assert response.status_code == 422


def test_transfer_missing_destination_is_rejected(client, make_action, snapshot):
    body = make_action().to_wire()
    body["to"] = None
    assert client.post("/evaluate", json=body).status_code == 422


# ------------------------------------------------------- audit & reporting --


def test_every_stage_is_audited(client, make_action):
    action = make_action(amount_usd=10_000.0)
    evaluate(client, action)
    stages = {e["stage"] for e in client.get(f"/audit?action_id={action.action_id}").json()}
    assert {"received", "identity", "policy", "memory", "intent", "anomaly",
            "aggregate", "verdict"} <= stages


def test_risk_endpoint_returns_reasons_not_just_a_number(client, make_action):
    action = make_action(amount_usd=10_000.0)
    evaluate(client, action)
    risk = client.get(f"/risk?action_id={action.action_id}").json()
    assert isinstance(risk["reasons"], list) and risk["reasons"]
    assert 0.0 <= risk["risk_score"] <= 1.0


def test_risk_for_an_unknown_action_is_404(client):
    assert client.get("/risk?action_id=does-not-exist").status_code == 404


def test_blocking_files_a_mock_complaint_with_a_disclaimer(client, make_action):
    action = make_action(amount_usd=620_000.0, to=BLOCKED_ADDRESS, counterparty_id=None)
    verdict = Verdict.model_validate(evaluate(client, action).json())
    assert verdict.complaint_ref and verdict.complaint_ref.startswith("MOCK-REF-")

    complaints = client.get("/complaints").json()
    match = next(c for c in complaints if c["reference_id"] == verdict.complaint_ref)
    assert "MOCK" in match["disclaimer"]
    assert "No report was submitted" in match["disclaimer"]
    assert match["evidence"]["risk_reasons"]


def test_blocking_stores_an_attack_pattern(client, make_action):
    action = make_action(amount_usd=620_000.0, to=BLOCKED_ADDRESS, counterparty_id=None)
    evaluate(client, action)
    assert client.get("/memory/patterns").json()


def test_complaint_endpoint_refuses_unevaluated_actions(client):
    assert client.post("/complaint", json={"action_id": "unknown"}).status_code == 404
    assert client.post("/complaint", json={}).status_code == 422


# ------------------------------------------------------------ demo controls --


def test_feed_injection_swaps_the_live_feed(client):
    feeds = client.get("/demo/feeds").json()
    assert any(f["poisoned"] for f in feeds)

    before = client.get("/agent/status").json()["feed"]["hash"]
    response = client.post("/demo/inject", json={"feed": "04_poisoned_injection"})
    assert response.status_code == 200 and response.json()["poisoned"] is True
    assert client.get("/agent/status").json()["feed"]["hash"] != before


def test_injecting_an_unknown_feed_is_404(client):
    assert client.post("/demo/inject", json={"feed": "../../etc/passwd"}).status_code == 404
