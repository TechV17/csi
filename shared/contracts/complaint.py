"""`complaint` contract (Part G). TEAM-OWNED.

Member 4 owns POST /complaint; Member 2 calls it on BLOCK+ESCALATE and records the
returned `reference_id` in the verdict's `complaint_ref`.
"""
from __future__ import annotations

from typing import Any, Dict

from pydantic import BaseModel, ConfigDict, Field


class Complaint(BaseModel):
    model_config = ConfigDict(extra="ignore")

    complaint_id: str
    pattern_id: str
    attacker_identifier: str
    evidence: Dict[str, Any] = Field(default_factory=dict)
    reference_id: str
    status: str = "filed_mock"
    filed_at: str
