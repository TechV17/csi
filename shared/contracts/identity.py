"""`agent_identity` contract (Part G). TEAM-OWNED."""
from __future__ import annotations

from typing import List

from pydantic import BaseModel, ConfigDict, Field


class AgentIdentity(BaseModel):
    model_config = ConfigDict(extra="ignore")

    agent_id: str
    wallet_address: str = ""
    role: str = "treasury_agent"
    authorized_action_types: List[str] = Field(default_factory=list)
