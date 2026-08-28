"""`memory_entry` contract (Part G). TEAM-OWNED.

Written by Member 2's routing on every BLOCK+ESCALATE (delegated to Member 3's
memory store). Read by Member 3's fast-match and by Member 4's complaint system.
"""
from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, ConfigDict


class MemoryEntry(BaseModel):
    model_config = ConfigDict(extra="ignore")

    pattern_id: str
    action_id: str
    attacker_identifier: str
    signature_embedding_ref: Optional[str] = None
    reason: str = ""
    created_at: str
