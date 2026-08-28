"""`audit_event` contract (Part G). TEAM-OWNED. Append-only."""
from __future__ import annotations

from typing import Any, Dict, Optional

from pydantic import BaseModel, ConfigDict, Field


class AuditEvent(BaseModel):
    model_config = ConfigDict(extra="ignore")

    event_id: str
    action_id: Optional[str] = None  # nullable for system-level events
    stage: str
    detail: Dict[str, Any] = Field(default_factory=dict)
    timestamp: str
