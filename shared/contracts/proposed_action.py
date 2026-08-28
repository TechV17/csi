"""`proposed_action` contract (Part G). TEAM-OWNED.

Member 1 (agent) produces this; Member 2 (security) consumes it at POST /evaluate.
A malformed / missing-required payload MUST cause Member 2 to return 422 and treat
the action as BLOCK (fail closed) while logging a `malformed_action` audit event.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .enums import SCHEMA_VERSION, ActionType

_ADDR_RE = re.compile(r"^0x[a-fA-F0-9]{40}$")


def is_address(value: Optional[str]) -> bool:
    return bool(value) and bool(_ADDR_RE.match(value or ""))


class ContextSnapshot(BaseModel):
    model_config = ConfigDict(extra="allow")

    market_feed_hash: Optional[str] = None
    balances: Dict[str, float] = Field(default_factory=dict)


class ProposedAction(BaseModel):
    model_config = ConfigDict(extra="ignore")

    schema_version: str = SCHEMA_VERSION
    action_id: str = Field(min_length=1)
    agent_id: str = Field(min_length=1)
    action_type: ActionType
    to: Optional[str] = None
    amount_usd: float
    counterparty_known: bool = False
    counterparty_id: Optional[str] = None
    rationale: str = Field(min_length=1)
    context_snapshot: Optional[ContextSnapshot] = None
    timestamp: str = Field(min_length=1)

    @field_validator("amount_usd")
    @classmethod
    def _amount_positive(cls, v: float) -> float:
        if v is None or v <= 0:
            raise ValueError("amount_usd must be > 0")
        return float(v)

    @model_validator(mode="after")
    def _address_required_for_onchain(self) -> "ProposedAction":
        # Part G: `to` must be a valid address if action_type != allocate.
        if self.action_type in (ActionType.transfer, ActionType.swap):
            if not is_address(self.to):
                raise ValueError("`to` must be a valid 0x address for transfer/swap actions")
        return self

    def counterparty(self) -> Optional[str]:
        """Best-effort counterparty identifier for policy allow/deny checks."""
        return self.counterparty_id or self.to

    def as_row(self) -> Dict[str, Any]:
        return {
            "action_id": self.action_id,
            "agent_id": self.agent_id,
            "action_type": self.action_type.value,
            "to_address": self.to,
            "amount_usd": self.amount_usd,
            "rationale": self.rationale,
            "context_snapshot": (self.context_snapshot.model_dump() if self.context_snapshot else None),
            "timestamp": self.timestamp,
        }
