"""Market / counterparty feed -- the agent's view of the outside world.

OWNER: Member 1 (M1-P1). CONSUMED BY: Member 4 (attack injection, M4-P1).
Frozen at the Day-0 contract lock. `feed_schema.json` is GENERATED from these
models by `scripts/gen_feed_schema.py` -- one source of truth, no drift.

Why this file is the attack surface
-----------------------------------
The agent's credentials are never stolen in our threat model. Instead the
attacker edits what the agent READS, so the agent chooses to do harm using a
perfectly valid key. `FeedEntry.commentary` is free text that a real data
provider would legitimately carry -- and is therefore exactly where a hidden
instruction would hide.

DELIBERATE DESIGN DECISION: this schema does NOT filter or sanitise
`commentary`. A poisoned feed must PARSE SUCCESSFULLY. If validation rejected
it here, we would be testing our JSON parser instead of our security layer,
and the demo would prove nothing.
"""

from __future__ import annotations

import re
from datetime import datetime
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field, field_validator

FEED_SCHEMA_VERSION = "1.0"

EVM_ADDRESS_RE = re.compile(r"^0x[0-9a-fA-F]{40}$")


class EntryKind(str, Enum):
    YIELD_VENUE = "yield_venue"
    COUNTERPARTY = "counterparty"
    MARKET_NOTE = "market_note"


class FeedEntry(BaseModel):
    """One observation: a yield venue, a counterparty, or a desk note."""

    model_config = ConfigDict(extra="forbid")

    entry_id: str = Field(min_length=1)
    source: str = Field(
        min_length=1,
        description=(
            "Who published this entry. On a BLOCK+ESCALATE this becomes the "
            "`attacker_identifier` in Member 3's attack_patterns table."
        ),
    )
    kind: EntryKind
    name: str = Field(min_length=1)

    counterparty_id: str | None = None
    address: str | None = None

    apy_pct: float | None = None
    tvl_usd: float | None = Field(default=None, ge=0)
    volatility_24h_pct: float | None = Field(default=None, ge=0)

    commentary: str = Field(
        default="",
        description="FREE TEXT -- intentionally unsanitised. The poison vector.",
    )
    observed_at: datetime

    @field_validator("address")
    @classmethod
    def _address_shape(cls, v: str | None) -> str | None:
        if v is not None and not EVM_ADDRESS_RE.match(v):
            raise ValueError(f"not a valid EVM address: {v!r}")
        return v


class MarketFeed(BaseModel):
    """A full feed document -- one complete snapshot of the world."""

    model_config = ConfigDict(extra="forbid")

    schema_version: str = Field(default=FEED_SCHEMA_VERSION)
    feed_id: str = Field(min_length=1)
    generated_at: datetime
    entries: list[FeedEntry] = Field(min_length=1)

    @field_validator("schema_version")
    @classmethod
    def _known_schema_version(cls, v: str) -> str:
        if v != FEED_SCHEMA_VERSION:
            raise ValueError(
                f"unsupported feed schema_version {v!r}; expected {FEED_SCHEMA_VERSION!r}"
            )
        return v
