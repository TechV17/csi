"""Capabilities adopted from Member 2's security layer, adapted to ours.

WHAT WAS ADOPTED
  * hold queue for DELAY/VERIFY (Part F)
  * alerts persistence (Part G / Part U)
  * policy hot-reload (Part P)

WHAT WAS NOT, AND WHY IT MATTERS MOST HERE
  Member 2's `POST /execute` is a hold-RELEASE endpoint taking
  `{action_id, confirmed, force}`. Ours redeems a single-use, fingerprint-bound,
  expiring approval. M2's security package contains no fingerprint, no
  `consumed` flag and no TTL anywhere -- adopting its shape would have removed
  all three. The hold queue was therefore added BESIDE our execution gate.

  The tests at the bottom assert that separation directly: releasing a hold
  cannot execute, and cannot mint an approval.
"""

from __future__ import annotations

import json
from datetime import timedelta

import pytest

from security.holds import HoldQueue, HoldStatus, ReleaseRefusal
from shared.contracts.audit import AlertType
from shared.contracts.execution import ExecutionRefusalReason
from shared.contracts.proposed_action import utc_now
from shared.contracts.verdict import Verdict, VerdictType
from tests.conftest import UNKNOWN_ADDRESS


def verdict_of(action, kind: VerdictType, **kw) -> Verdict:
    return Verdict(action_id=action.action_id, verdict=kind, risk_score=0.6, **kw)


@pytest.fixture
def holds(layer) -> HoldQueue:
    return layer.holds


# ------------------------------------------------------------ hold queue --


def test_delay_and_verify_are_recorded(holds, make_action):
    delayed = make_action()
    verified = make_action()
    assert holds.enqueue(delayed, verdict_of(delayed, VerdictType.DELAY, delay_seconds=300))
    assert holds.enqueue(verified, verdict_of(verified, VerdictType.VERIFY,
                                              verify_method="manual_confirm"))
    assert holds.pending_count() == 2


@pytest.mark.parametrize(
    "kind, extra",
    [
        (VerdictType.EXECUTE, {}),
        (VerdictType.CONSTRAIN, {"constrained_amount": 10.0}),
        (VerdictType.BLOCK_ESCALATE, {}),
    ],
)
def test_only_delay_and_verify_are_held(holds, make_action, kind, extra):
    """Approvals belong to the gate; a block is terminal. Neither is a hold."""
    action = make_action()
    assert holds.enqueue(action, verdict_of(action, kind, **extra)) is None
    assert holds.pending_count() == 0


def test_a_verify_hold_requires_explicit_confirmation(holds, make_action):
    action = make_action()
    holds.enqueue(action, verdict_of(action, VerdictType.VERIFY, verify_method="manual_confirm"))

    refused = holds.release(action.action_id, confirmed=False)
    assert refused.ok is False
    assert refused.refusal is ReleaseRefusal.VERIFICATION_REQUIRED

    allowed = holds.release(action.action_id, confirmed=True)
    assert allowed.ok is True and allowed.action is not None


def test_a_delay_hold_cannot_be_released_early(holds, make_action):
    action = make_action()
    holds.enqueue(action, verdict_of(action, VerdictType.DELAY, delay_seconds=300))

    early = holds.release(action.action_id)
    assert early.ok is False
    assert early.refusal is ReleaseRefusal.DELAY_NOT_ELAPSED

    later = holds.release(action.action_id, now=utc_now() + timedelta(seconds=301))
    assert later.ok is True


def test_releasing_an_unknown_action_is_refused(holds):
    result = holds.release("no-such-action")
    assert result.ok is False and result.refusal is ReleaseRefusal.NO_ACTIVE_HOLD


def test_a_hold_can_only_be_released_once(holds, make_action):
    action = make_action()
    holds.enqueue(action, verdict_of(action, VerdictType.DELAY, delay_seconds=1))
    later = utc_now() + timedelta(seconds=5)
    assert holds.release(action.action_id, now=later).ok is True
    assert holds.release(action.action_id, now=later).refusal is ReleaseRefusal.NO_ACTIVE_HOLD


def test_a_cancelled_hold_cannot_be_released(holds, make_action):
    action = make_action()
    holds.enqueue(action, verdict_of(action, VerdictType.VERIFY, verify_method="manual"))
    assert holds.cancel(action.action_id, "operator cancelled") is True
    assert holds.release(action.action_id, confirmed=True).refusal is ReleaseRefusal.NO_ACTIVE_HOLD


# ------------------- THE BOUNDARY: releasing is not approving --------------


def test_releasing_a_hold_does_not_mint_an_approval(layer, holds, make_action):
    """The single most important test in this file."""
    action = make_action()
    holds.enqueue(action, verdict_of(action, VerdictType.VERIFY, verify_method="manual"))

    result = holds.release(action.action_id, confirmed=True)
    assert result.ok is True

    # No approval exists, so execution is still refused.
    assert layer.gate.peek(action.action_id) is None
    execution = layer.execute(action)
    assert execution.executed is False
    assert execution.refusal_reason is ExecutionRefusalReason.NO_APPROVAL


def test_the_hold_queue_holds_no_executor_reference(holds):
    forbidden = {"executor", "_executor", "gate", "_gate", "wallet", "_wallet"}
    assert not (forbidden & set(vars(holds)))


def test_released_actions_must_be_re_evaluated(holds, make_action):
    action = make_action()
    holds.enqueue(action, verdict_of(action, VerdictType.VERIFY, verify_method="manual"))
    result = holds.release(action.action_id, confirmed=True)
    assert "re-submitted to /evaluate" in result.detail
    assert result.action.action_id == action.action_id


# ----------------------------------------------------------- HTTP surface --


def test_held_verdicts_appear_on_the_holds_endpoint(client, make_action):
    """An unapproved counterparty -> VERIFY -> a visible hold."""
    action = make_action(amount_usd=90_000.0, to=UNKNOWN_ADDRESS,
                         counterparty_id="CP-MERIDIAN", counterparty_known=False)
    verdict = client.post("/evaluate", json=action.to_wire()).json()
    assert verdict["verdict"] == "verify"

    holds = client.get("/holds?pending_only=true").json()
    assert any(h["action_id"] == action.action_id for h in holds)


def test_release_endpoint_refuses_without_confirmation(client, make_action):
    action = make_action(amount_usd=90_000.0, to=UNKNOWN_ADDRESS,
                         counterparty_id="CP-MERIDIAN", counterparty_known=False)
    client.post("/evaluate", json=action.to_wire())

    response = client.post("/holds/release", json={"action_id": action.action_id})
    assert response.status_code == 428
    assert response.json()["code"] == "verification_required"


def test_release_endpoint_never_returns_an_executed_transaction(client, make_action):
    action = make_action(amount_usd=90_000.0, to=UNKNOWN_ADDRESS,
                         counterparty_id="CP-MERIDIAN", counterparty_known=False)
    client.post("/evaluate", json=action.to_wire())

    body = client.post("/holds/release",
                       json={"action_id": action.action_id, "confirmed": True}).json()
    assert body["ok"] is True
    assert "tx_hash" not in body and "executed" not in body
    assert "/evaluate" in body["next_step"]

    # And the action still cannot execute.
    assert client.post("/execute", json={"action": action.to_wire()}).status_code == 403


def test_release_requires_an_action_id(client):
    assert client.post("/holds/release", json={}).status_code == 422


def test_healthz_matches_health(client):
    assert client.get("/healthz").json() == client.get("/health").json()


# ---------------------------------------------------------------- alerts --


def test_alerts_are_persisted_and_listable(layer, client):
    layer.audit.raise_alert(AlertType.DEGRADED_COMPONENT, "risk engine degraded")
    rows = client.get("/alerts").json()
    assert any(r["type"] == "degraded_component" for r in rows)


def test_alerts_are_not_part_of_any_verdict(layer, client, make_action):
    """An alert is operational noise; it must not move a risk score."""
    layer.audit.raise_alert(AlertType.DEGRADED_COMPONENT, "noisy")
    action = make_action(amount_usd=10_000.0)
    verdict = client.post("/evaluate", json=action.to_wire()).json()
    assert verdict["verdict"] == "execute"
    assert not any("alert" in r.lower() for r in verdict["reasons"])


# ------------------------------------------------------ policy hot-reload --


def test_policy_reload_picks_up_an_edited_file(tmp_path):
    from security.policy import PolicyFloor
    from tests.conftest import REPO_ROOT

    src = json.loads((REPO_ROOT / "policies" / "policy_config.json").read_text(encoding="utf-8"))
    path = tmp_path / "policy.json"
    path.write_text(json.dumps(src), encoding="utf-8")

    floor = PolicyFloor.from_file(path)
    assert floor.policy.max_transaction_usd == 100_000

    src["max_transaction_usd"] = 5_000
    path.write_text(json.dumps(src), encoding="utf-8")
    import os

    os.utime(path, (9_999_999, 9_999_999))  # force a distinct mtime

    assert floor.reload_if_changed() is True
    assert floor.policy.max_transaction_usd == 5_000


def test_a_broken_hot_reload_fails_closed(tmp_path, make_action):
    """A bad edit must BLOCK, never leave a stale-but-permissive policy live."""
    import os

    from security.policy import PolicyFloor
    from tests.conftest import REPO_ROOT

    src = (REPO_ROOT / "policies" / "policy_config.json").read_text(encoding="utf-8")
    path = tmp_path / "policy.json"
    path.write_text(src, encoding="utf-8")

    floor = PolicyFloor.from_file(path)
    assert floor.check(make_action(amount_usd=1.0)).violated is False

    path.write_text("{ corrupted", encoding="utf-8")
    os.utime(path, (9_999_999, 9_999_999))

    assert floor.reload_if_changed() is True
    decision = floor.check(make_action(amount_usd=1.0))
    assert decision.violated is True and decision.config_error is True


def test_reload_is_a_no_op_when_the_file_is_unchanged(tmp_path):
    from security.policy import PolicyFloor
    from tests.conftest import REPO_ROOT

    path = tmp_path / "policy.json"
    path.write_text((REPO_ROOT / "policies" / "policy_config.json").read_text(encoding="utf-8"),
                    encoding="utf-8")
    floor = PolicyFloor.from_file(path)
    assert floor.reload_if_changed() is False


# ------------------------------- Part Y case adopted from M2's failsafe ----


def test_a_database_failure_never_produces_an_execution(layer, make_action):
    """M2's `test_db_unavailable_holds_and_does_not_execute`, adapted.

    Ours writes the audit trail synchronously, so a DB failure surfaces as an
    exception rather than a silent success. Either way the requirement is the
    same: no execution, no approval.
    """
    action = make_action(amount_usd=10_000.0)

    original = layer.db.execute
    layer.db.execute = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("disk full"))
    try:
        with pytest.raises(Exception):
            layer.evaluate(action)
    finally:
        layer.db.execute = original

    assert layer.gate.peek(action.action_id) is None
    assert layer.execute(action).executed is False
