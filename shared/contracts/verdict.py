"""`verdict` contract (Part G). TEAM-OWNED.

Member 2 produces this from POST /evaluate. Member 1 acts on it (only EXECUTE /
CONSTRAIN lead to on-chain execution, and only via Member 2's routing path).
"""
from __future__ import annotations

from typing import List, Optional

from pydantic import BaseModel, ConfigDict, Field

from .enums import SCHEMA_VERSION, Verdict


class VerdictModel(BaseModel):
    model_config = ConfigDict(extra="ignore")

    schema_version: str = SCHEMA_VERSION
    action_id: str
    verdict: Verdict
    risk_score: float
    reasons: List[str] = Field(default_factory=list)
    constrained_amount: Optional[float] = None
    delay_seconds: Optional[int] = None
    verify_method: Optional[str] = None
    complaint_ref: Optional[str] = None
    timestamp: str
