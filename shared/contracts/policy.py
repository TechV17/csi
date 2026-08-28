"""`authority_policy` contract (Part G). TEAM-OWNED.

Mirrors policies/policy_config.json. Loaded once at startup, hot-reloaded on file
change. Invalid / missing config => Member 2 fails CLOSED (treats every action as a
policy violation => BLOCK) until the file is restored.
"""
from __future__ import annotations

from typing import List

from pydantic import BaseModel, ConfigDict, Field


class AuthorityPolicy(BaseModel):
    model_config = ConfigDict(extra="ignore")

    policy_id: str
    max_transaction_usd: float = Field(gt=0)
    daily_limit_usd: float = Field(gt=0)
    approved_counterparties: List[str] = Field(default_factory=list)
    blocked_counterparties: List[str] = Field(default_factory=list)
    allowed_action_types: List[str] = Field(default_factory=list)
    max_yield_exposure_pct: float = 100.0
