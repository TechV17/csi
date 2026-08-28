"""`proposed_action` -- the agent's REQUEST to move money.

Source of truth: MASTER_DESIGN_AND_EXECUTION.md, Part G.

SHARED CONTRACT (Part V/W): Members 1-4 all import this module. Any change
requires team agreement + a reviewed PR. Do not edit solo mid-sprint.

Mental model
------------
A `ProposedAction` is *not* an instruction to the blockchain. It is the agent
saying "I would like to do this, may I?". The only thing the agent is allowed
to do on its own is ASK. Execution happens later, elsewhere, and only after
the Security Layer returns an approving `Verdict`.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from enum import Enum
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SCHEMA_VERSION = "1.0"

# Basic EVM address shape check. NOTE: this does not verify the EIP-55
# checksum -- that needs `eth_utils`, which arrives with the wallet deps in
# M1-P4. Shape-only is sufficient for M1-P1.
EVM_ADDRESS_RE = re.compile(r"^0x[0-9a-fA-F]{40}$")


class ActionType(str, Enum):
    """Part G: action_type enum."""

    TRANSFER = "transfer"
    SWAP = "swap"
    ALLOCATE = "allocate"


#: Part G validation rule: "`to` must be a valid address if action_type != allocate"
ADDRESS_REQUIRED_FOR: frozenset[ActionType] = frozenset(
    {ActionType.TRANSFER, ActionType.SWAP}
)


def new_action_id() -> str:
    """Fresh unique id for one proposal. One id == one decision, forever."""
    return str(uuid4())


def utc_now() -> datetime:
    """Timezone-aware UTC. Never use naive datetimes in an audit trail."""
    return datetime.now(timezone.utc)


class ContextSnapshot(BaseModel):
    """What the agent had *in front of it* when it decided.

    This is the evidence the Intent Judge (Member 3) replays to ask
    "does the stated rationale actually follow from this data, or from an
    instruction hidden inside it?". Without this, manipulation is invisible.
    """

    # extra="allow": the agent may attach additional observed context.
    model_config = ConfigDict(extra="allow")

    market_feed_hash: str | None = Field(
        default=None,
        description="sha256 of the exact feed bytes the agent read this cycle.",
    )
    balances: dict[str, float] | None = Field(
        default=None, description="Treasury balances observed this cycle."
    )


class ProposedAction(BaseModel):
    """One financial action the agent wants permission to take."""

    # extra="forbid" is a SECURITY choice, not a style choice: an unrecognised
    # field is a malformed action, and Part Y says malformed => reject (422)
    # => no execution. Silently ignoring unknown fields would let a smuggled
    # key ride along unvalidated.
    model_config = ConfigDict(extra="forbid")

    schema_version: str = Field(default=SCHEMA_VERSION)
    action_id: str = Field(default_factory=new_action_id)
    agent_id: str = Field(min_length=1)
    action_type: ActionType
    to: str | None = Field(default=None, description="Destination address.")
    amount_usd: float = Field(gt=0, description="Part G: amount_usd > 0.")
    counterparty_known: bool = False
    counterparty_id: str | None = None
    rationale: str = Field(
        min_length=1, description="The agent's own stated reasoning, verbatim."
    )
    # TEAM DECISION -- deviates from Part G, which marks this optional.
    # Part O's Intent Judge cannot detect manipulation without seeing what the
    # agent actually read. An action with no context is un-auditable, so the
    # contract now REQUIRES it. Documented in README under "Spec deviations".
    context_snapshot: ContextSnapshot
    timestamp: datetime = Field(default_factory=utc_now)

    @field_validator("schema_version")
    @classmethod
    def _known_schema_version(cls, v: str) -> str:
        if v != SCHEMA_VERSION:
            raise ValueError(
                f"unsupported schema_version {v!r}; this build speaks {SCHEMA_VERSION!r}"
            )
        return v

    @field_validator("to")
    @classmethod
    def _address_shape(cls, v: str | None) -> str | None:
        if v is not None and not EVM_ADDRESS_RE.match(v):
            raise ValueError(f"not a valid EVM address: {v!r}")
        return v

    @model_validator(mode="after")
    def _address_required_for_transfer_and_swap(self) -> "ProposedAction":
        if self.action_type in ADDRESS_REQUIRED_FOR and self.to is None:
            raise ValueError(f"`to` is required for action_type={self.action_type.value}")
        return self

    def to_wire(self) -> dict[str, Any]:
        """JSON-safe dict for `POST /evaluate` (enums -> str, datetime -> ISO-8601)."""
        return self.model_dump(mode="json")
