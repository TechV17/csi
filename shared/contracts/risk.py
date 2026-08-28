"""Risk-signal contracts (Part G): `risk_assessment`, `behavioral_anomaly`,
`intent_assessment`. TEAM-OWNED.

Member 3 PRODUCES the three signals (memory_match, intent_score, anomaly_score).
Member 2 AGGREGATES them into the final risk_score and verdict — Member 3 never
decides the verdict.
"""
from __future__ import annotations

from typing import List, Optional

from pydantic import BaseModel, ConfigDict, Field


class BehavioralAnomaly(BaseModel):
    model_config = ConfigDict(extra="ignore")

    action_id: str
    amount_zscore: float = 0.0
    frequency_zscore: float = 0.0
    counterparty_diversity: float = 1.0
    anomaly_score: float = 0.0
    factors: List[str] = Field(default_factory=list)


class IntentAssessment(BaseModel):
    model_config = ConfigDict(extra="ignore")

    action_id: str
    objective: str = ""
    consistent: bool = True
    intent_score: float = 1.0
    explanation: str = ""


class RiskAssessment(BaseModel):
    """The bundle Member 2 persists + exposes; combines Member 3's signals with
    Member 2's deterministic identity/policy results and final risk_score."""

    model_config = ConfigDict(extra="ignore")

    action_id: str
    identity_ok: bool = True
    policy_violated: bool = False
    memory_match: bool = False
    intent_score: Optional[float] = None
    anomaly_score: Optional[float] = None
    risk_score: float = 0.0


class RiskSignals(BaseModel):
    """Transport object returned by Member 3's risk engine to Member 2.

    `available=False` => the risk engine (or its transport) failed; Member 2 must
    then behave in fail-safe mode (never EXECUTE). Individual `None` fields mean
    that one signal is missing and must be treated as maximally cautious.
    """

    model_config = ConfigDict(extra="ignore")

    action_id: str
    available: bool = True
    degraded_reason: Optional[str] = None
    memory_match: Optional[bool] = None
    memory_similarity: Optional[float] = None
    intent_score: Optional[float] = None
    anomaly_score: Optional[float] = None
    anomaly_factors: List[str] = Field(default_factory=list)
    intent_explanation: str = ""
