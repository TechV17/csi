"""`transaction` contract (Part G). TEAM-OWNED.

Executed-action record. `status` is pending until the wallet (Member 1) confirms.
An RPC failure => status `failed`; Member 2 does NOT silently retry without
re-evaluation (Part Y).
"""
from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, ConfigDict


class Transaction(BaseModel):
    model_config = ConfigDict(extra="ignore")

    tx_id: str
    action_id: str
    safe_tx_hash: Optional[str] = None
    status: str = "pending"  # pending | executed | failed
    executed_at: Optional[str] = None
