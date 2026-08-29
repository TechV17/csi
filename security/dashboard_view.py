"""Member 4's dashboard contract, projected from REAL security-layer data.

WHY THIS EXISTS
---------------
Member 4 built the React dashboard against `dev_backend.py`, a stub that
FABRICATED every verdict from hardcoded constants -- it had to, because the real
security layer was not available to them while they worked.

The real layer already serves every endpoint that stub mocked. What it does not
serve is M4's exact JSON *shape*: our `/verdicts` returns verdict rows and our
`/audit` returns audit entries, while the dashboard expects one flat
`VerdictEvent` joining action + risk + verdict.

This module is that projection, and only that.

WHAT THIS IS NOT
----------------
NOT a second set of contracts. M4's `shared/contracts/schemas.py` declared its
own `RiskAssessment`, which would have been a SECOND production definition of a
canonical name. The models here are read-only VIEW models: they are built FROM
canonical rows, are never accepted as input, and never reach the aggregator, the
execution gate or the wallet.

NOT a source of verdicts. Every number below is read out of the database after
the real pipeline wrote it. Nothing here can evaluate, approve, hold or execute
anything. If the pipeline never ran, these endpoints return nothing -- they
cannot invent a verdict, which is precisely the property `dev_backend.py`
lacked.
"""

from __future__ import annotations

from typing import Any

from security.db import Database

#: Verdicts the dashboard understands. Mirrors `VerdictType`, but the dashboard
#: is a viewer -- it never decides, so it does not import the enum's behaviour.
DASHBOARD_VERDICTS = ("execute", "constrain", "delay", "verify", "block_escalate")


def _risk_summary(assessment: dict[str, Any] | None) -> dict[str, Any]:
    """The five per-dimension signals, in M4's `risk_assessment` shape.

    A missing row means the action was rejected before scoring (malformed
    payload, unknown agent). We report that honestly as "unknown" rather than
    substituting zeros, which a viewer would read as "all clear".

    A SCORE THAT WAS NEVER COMPUTED IS NOT A SCORE OF 1.0
    -----------------------------------------------------
    When a hard override fires, the pipeline short-circuits BEFORE consulting
    the intent judge -- that is the design, and `intent_score` keeps its
    unconsulted default. Rendering that default as a number would tell an
    operator the judge found a blocked action "fully consistent", which is the
    opposite of what happened. The same applies to a cold-start anomaly score of
    0.0, which means "no baseline yet", not "perfectly normal".

    So both are reported as `None` alongside an explicit reason whenever the
    stage did not actually run.
    """
    if not assessment:
        return {
            "identity_ok": None,
            "policy_violated": None,
            "memory_match": None,
            "intent_score": None,
            "intent_skipped": None,
            "anomaly_score": None,
            "anomaly_cold_start": None,
            "scored": False,
        }

    detail = Database.loads(assessment.get("detail")) or {}
    intent_skipped = detail.get("intent_skipped")
    cold_start = bool(detail.get("anomaly_cold_start"))

    return {
        "identity_ok": bool(assessment.get("identity_ok")),
        "policy_violated": bool(assessment.get("policy_violated")),
        "memory_match": bool(assessment.get("memory_match")),
        # None when the judge never ran -- see the docstring.
        "intent_score": None if intent_skipped else assessment.get("intent_score"),
        "intent_skipped": intent_skipped,
        "intent_degraded": bool(detail.get("intent_degraded")),
        # None when there is no behavioural baseline to compare against.
        "anomaly_score": None if cold_start else assessment.get("anomaly_score"),
        "anomaly_cold_start": cold_start,
        "counterparty_risk": assessment.get("counterparty_risk"),
        "context_risk": assessment.get("context_risk"),
        "scored": True,
    }


def verdict_event(
    action: dict[str, Any],
    assessment: dict[str, Any] | None,
    verdict: dict[str, Any] | None,
) -> dict[str, Any]:
    """Join one action + its risk assessment + its verdict into a flat event."""
    verdict = verdict or {}
    return {
        "action_id": action.get("action_id"),
        "agent_id": action.get("agent_id"),
        "action_type": action.get("action_type"),
        "to": action.get("to_address"),
        "amount_usd": action.get("amount_usd"),
        "counterparty_id": action.get("counterparty_id"),
        "rationale": action.get("rationale"),
        "verdict": verdict.get("verdict"),
        "risk_score": verdict.get("risk_score"),
        "reasons": Database.loads(verdict.get("reasons")) or [],
        "risk_assessment": _risk_summary(assessment),
        # Constraint detail, so the dashboard can show WHAT was constrained
        # rather than just that something was.
        "constrained_amount": verdict.get("constrained_amount"),
        "delay_seconds": verdict.get("delay_seconds"),
        "verify_method": verdict.get("verify_method"),
        "complaint_ref": verdict.get("complaint_ref"),
        "timestamp": verdict.get("timestamp") or action.get("timestamp"),
    }


def recent_verdict_events(db: Database, limit: int = 50) -> list[dict[str, Any]]:
    """The last `limit` evaluated actions, newest first, in dashboard shape.

    Driven off `proposed_actions` rather than `verdicts` so an action that was
    rejected BEFORE a verdict was reached still appears. A viewer that silently
    drops those would under-report exactly the cases an operator most needs.
    """
    actions = db.query(
        "SELECT * FROM proposed_actions ORDER BY timestamp DESC LIMIT ?", (limit,)
    )
    if not actions:
        return []

    ids = [a["action_id"] for a in actions]
    placeholders = ",".join("?" for _ in ids)
    assessments = {
        r["action_id"]: r
        for r in db.query(
            f"SELECT * FROM risk_assessments WHERE action_id IN ({placeholders})",
            tuple(ids),
        )
    }
    verdicts = {
        r["action_id"]: r
        for r in db.query(
            f"SELECT * FROM verdicts WHERE action_id IN ({placeholders})", tuple(ids)
        )
    }
    return [
        verdict_event(a, assessments.get(a["action_id"]), verdicts.get(a["action_id"]))
        for a in actions
    ]


def agent_status_view(status: dict[str, Any]) -> dict[str, Any]:
    """`SecurityLayer.status()` in the shape M4's Header component reads.

    `status` is the canonical dict; this only renames and flattens. The `modes`
    block is passed through untouched so the dashboard can always show whether
    it is looking at a mock or a live run -- a demo that cannot tell those apart
    is a demo that can mislead.
    """
    wallet = status.get("wallet", {})
    return {
        "agent_id": status.get("agent_id"),
        "status": "locked" if status.get("circuit_breaker_open") else "active",
        "treasury_balance_usd": status.get("total_usd"),
        "balances": status.get("balances", {}),
        "wallet_address": wallet.get("safe_address") or wallet.get("address"),
        "network": wallet.get("network"),
        "modes": status.get("modes", {}),
        "objective": status.get("objective"),
        "last_cycle_timestamp": status.get("last_cycle_timestamp"),
        # The limits the dashboard's gauges are drawn against. Passed through
        # from the policy THIS LAYER LOADED, so a gauge can never show a
        # headroom figure computed from a limit that is not actually in force.
        "policy": status.get("policy", {}),
        "thresholds": status.get("thresholds", {}),
        "attack_patterns": status.get("attack_patterns", 0),
        "pending_approvals": status.get("pending_approvals", 0),
        "pending_holds": status.get("pending_holds", 0),
        "feed": status.get("feed", {}),
    }


__all__ = [
    "DASHBOARD_VERDICTS",
    "verdict_event",
    "recent_verdict_events",
    "agent_status_view",
]
