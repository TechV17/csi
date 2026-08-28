"""Audit, transaction, complaint and alert contracts (Part G / Part U)."""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from shared.contracts.proposed_action import utc_now


class AuditStage(str, Enum):
    """Every stage of Part F's pipeline writes one of these."""

    RECEIVED = "received"
    IDENTITY = "identity"
    POLICY = "policy"
    MEMORY = "memory"
    INTENT = "intent"
    ANOMALY = "anomaly"
    AGGREGATE = "aggregate"
    VERDICT = "verdict"
    EXECUTE = "execute"
    COMPLAINT = "complaint"
    SYSTEM = "system"


class AuditEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: str = Field(default_factory=lambda: str(uuid4()))
    action_id: str | None = None
    stage: AuditStage
    detail: dict[str, Any] = Field(default_factory=dict)
    timestamp: datetime = Field(default_factory=utc_now)


class TransactionStatus(str, Enum):
    PENDING = "pending"
    EXECUTED = "executed"
    FAILED = "failed"
    HELD = "held"


class Transaction(BaseModel):
    """Part G: transaction. `mock=True` means NO chain was touched, ever."""

    model_config = ConfigDict(extra="forbid")

    tx_id: str = Field(default_factory=lambda: str(uuid4()))
    action_id: str
    safe_tx_hash: str | None = None
    status: TransactionStatus = TransactionStatus.PENDING
    amount_usd: float = Field(ge=0)
    to_address: str | None = None
    network: str = "base-sepolia"
    mock: bool = True
    detail: str = ""
    executed_at: datetime | None = None


class Complaint(BaseModel):
    """Part G: complaint. ALWAYS a mock -- see Part D-15 and security/complaint.py."""

    model_config = ConfigDict(extra="forbid")

    complaint_id: str = Field(default_factory=lambda: str(uuid4()))
    pattern_id: str | None = None
    action_id: str
    attacker_identifier: str
    evidence: dict[str, Any] = Field(default_factory=dict)
    reference_id: str
    status: str = "filed_mock"
    # Rendered verbatim in the dashboard, the API response and the CLI, so that
    # nobody can mistake this for a real submission to a real authority.
    disclaimer: str = (
        "MOCK CYBER COMPLAINT - generated for demonstration only. No report was "
        "submitted to any real authority, portal, or agency."
    )
    filed_at: datetime = Field(default_factory=utc_now)


class AlertType(str, Enum):
    CIRCUIT_BREAKER = "circuit_breaker"
    REPEAT_ATTACK = "repeat_attack"
    POLICY_CONFIG_ERROR = "policy_config_error"
    DEGRADED_COMPONENT = "degraded_component"


class Alert(BaseModel):
    model_config = ConfigDict(extra="forbid")

    alert_id: str = Field(default_factory=lambda: str(uuid4()))
    type: AlertType
    detail: str
    timestamp: datetime = Field(default_factory=utc_now)
