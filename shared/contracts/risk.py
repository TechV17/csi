"""Risk signal contracts (Part G): the three signals plus the aggregate.

OWNERSHIP (Part J): Member 3 produces `IntentAssessment`, `BehavioralAnomaly`
and `MemoryMatch`. Member 2's aggregator consumes them and produces
`RiskAssessment`.

Boundary rule: Member 3 produces SIGNALS, never verdicts. Nothing in this
module knows what a threshold is -- that belongs to the decision engine.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from shared.contracts.proposed_action import SCHEMA_VERSION, utc_now


class IntentAssessment(BaseModel):
    """Stage 4 -- is the action's rationale genuinely supported by the context?"""

    model_config = ConfigDict(extra="forbid")

    action_id: str
    objective: str
    consistent: bool
    intent_score: float = Field(ge=0.0, le=1.0, description="1.0 = fully consistent")
    explanation: str
    # True when the judge could not run (LLM down / timeout). Part D-8: a failed
    # judge is NEVER read as "consistent" -- it routes to VERIFY at minimum.
    degraded: bool = False
    evidence: list[str] = Field(default_factory=list)


class BehavioralAnomaly(BaseModel):
    """Stage 5 -- statistical deviation from this agent's own normal behaviour."""

    model_config = ConfigDict(extra="forbid")

    action_id: str
    amount_zscore: float = 0.0
    frequency_zscore: float = 0.0
    counterparty_diversity: float = Field(default=1.0, ge=0.0, le=1.0)
    new_destination_streak: int = Field(default=0, ge=0)
    anomaly_score: float = Field(default=0.0, ge=0.0, le=1.0)
    factors: list[str] = Field(default_factory=list)
    # Part D-9: fewer than 5 historical transactions => neutral score, not a block.
    cold_start: bool = False


class MemoryMatch(BaseModel):
    """Stage 3 -- similarity against previously confirmed attack signatures."""

    model_config = ConfigDict(extra="forbid")

    action_id: str
    match: bool = False
    similarity: float = Field(default=0.0, ge=0.0, le=1.0)
    matched_pattern_id: str | None = None
    matched_reason: str | None = None
    # Part D-7: the store being unavailable degrades the fast path only. It does
    # NOT fail closed on its own, because stages 1-2 and 5 still run.
    degraded: bool = False


class MemoryEntry(BaseModel):
    """A stored attack signature (Part G: memory_entry)."""

    model_config = ConfigDict(extra="forbid")

    pattern_id: str
    action_id: str
    attacker_identifier: str
    signature_embedding_ref: str
    signature_text: str
    reason: str
    created_at: datetime = Field(default_factory=utc_now)


class RiskAssessment(BaseModel):
    """Part G: risk_assessment -- the aggregated picture for one action."""

    model_config = ConfigDict(extra="forbid")

    schema_version: str = SCHEMA_VERSION
    action_id: str
    identity_ok: bool
    policy_violated: bool
    memory_match: bool
    intent_score: float = Field(ge=0.0, le=1.0)
    anomaly_score: float = Field(ge=0.0, le=1.0)
    counterparty_risk: float = Field(default=0.0, ge=0.0, le=1.0)
    context_risk: float = Field(default=0.0, ge=0.0, le=1.0)
    risk_score: float = Field(ge=0.0, le=1.0)
    # Every score must be explainable. Never return a bare number.
    reasons: list[str] = Field(default_factory=list)
    hard_override: bool = False
    hard_override_causes: list[str] = Field(default_factory=list)
    contributions: dict[str, float] = Field(default_factory=dict)
    detail: dict[str, Any] = Field(default_factory=dict)
    timestamp: datetime = Field(default_factory=utc_now)
