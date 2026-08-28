"""MOCK cyber-complaint filing (Part D-15).

=============================================================================
NOTHING HERE CONTACTS ANY REAL AUTHORITY. No government portal, no law
enforcement API, no external network call of any kind. Every record is written
to the local SQLite database, carries a `MOCK-REF-` reference id, and ships with
an explicit disclaimer string that the API and dashboard render verbatim.
=============================================================================

Why this is mocked and stays mocked, per Part D-15 and Part S:
  * No such portal exposes a public automated-filing API.
  * Auto-filing reports against unverified suspects would be inappropriate
    regardless of whether an API existed -- our "attacker identifier" is an
    address scraped from a poisoned data feed, which is not evidence of who
    did anything.
  * A production version needs human review before submission. That is a
    process requirement, not a missing integration.
"""

from __future__ import annotations

import logging
import secrets
from typing import Any

from security.db import Database
from shared.contracts.audit import Complaint
from shared.contracts.proposed_action import ProposedAction
from shared.contracts.risk import RiskAssessment

log = logging.getLogger(__name__)

REFERENCE_PREFIX = "MOCK-REF-"


def generate_reference_id() -> str:
    """A deliberately un-real-looking reference. The prefix is the point."""
    return f"{REFERENCE_PREFIX}{secrets.token_hex(4).upper()}"


class MockComplaintSystem:
    """Builds and stores demonstration complaint records."""

    def __init__(self, db: Database) -> None:
        self._db = db

    def file(
        self,
        action: ProposedAction,
        assessment: RiskAssessment,
        *,
        pattern_id: str | None = None,
        attacker_identifier: str | None = None,
        extra_evidence: dict[str, Any] | None = None,
    ) -> Complaint:
        identifier = (
            attacker_identifier or action.to or action.counterparty_id or "unidentified"
        )
        evidence: dict[str, Any] = {
            "action_id": action.action_id,
            "agent_id": action.agent_id,
            "action_type": action.action_type.value,
            "amount_usd": action.amount_usd,
            "destination": action.to,
            "counterparty_id": action.counterparty_id,
            "agent_stated_rationale": action.rationale,
            "risk_score": assessment.risk_score,
            "risk_reasons": assessment.reasons,
            "hard_override_causes": assessment.hard_override_causes,
            "context_snapshot": action.context_snapshot.model_dump(mode="json"),
            "market_feed_hash": action.context_snapshot.market_feed_hash,
        }
        if extra_evidence:
            evidence.update(extra_evidence)

        complaint = Complaint(
            pattern_id=pattern_id,
            action_id=action.action_id,
            attacker_identifier=identifier,
            evidence=evidence,
            reference_id=generate_reference_id(),
        )

        self._db.execute(
            "INSERT INTO complaints (complaint_id, pattern_id, action_id, attacker_identifier, "
            "evidence, reference_id, status, filed_at) VALUES (?,?,?,?,?,?,?,?)",
            (
                complaint.complaint_id,
                complaint.pattern_id,
                complaint.action_id,
                complaint.attacker_identifier,
                Database.dumps(complaint.evidence),
                complaint.reference_id,
                complaint.status,
                complaint.filed_at.isoformat(),
            ),
        )
        log.info(
            "MOCK complaint %s filed for action %s (target %s) -- NOT submitted anywhere",
            complaint.reference_id,
            action.action_id,
            identifier,
        )
        return complaint

    def all(self, limit: int = 50) -> list[dict[str, Any]]:
        rows = self._db.query(
            "SELECT * FROM complaints ORDER BY filed_at DESC LIMIT ?", (limit,)
        )
        for r in rows:
            r["evidence"] = Database.loads(r.get("evidence"))
            r["disclaimer"] = Complaint.model_fields["disclaimer"].default
        return rows

    def get(self, reference_id: str) -> dict[str, Any] | None:
        row = self._db.query_one(
            "SELECT * FROM complaints WHERE reference_id=?", (reference_id,)
        )
        if row:
            row["evidence"] = Database.loads(row.get("evidence"))
            row["disclaimer"] = Complaint.model_fields["disclaimer"].default
        return row
