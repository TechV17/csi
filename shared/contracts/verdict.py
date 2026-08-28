"""`verdict` -- the Security Layer's ANSWER to a proposed action.

Source of truth: MASTER_DESIGN_AND_EXECUTION.md, Part G + Part Q.

SHARED CONTRACT (Part V/W). Member 2 produces these; Member 1 obeys them;
Member 4 renders them.

Member 1's rule, in one line
----------------------------
The agent may execute if and ONLY if it holds a verdict that parses cleanly,
refers to *this* action, and carries an approving verdict type. Anything else
-- a timeout, a malformed body, an unknown verdict string -- is a STOP.
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from shared.contracts.proposed_action import SCHEMA_VERSION, utc_now


class VerdictType(str, Enum):
    """Part G wire values. Part B/Q display them uppercase; the JSON is lowercase."""

    EXECUTE = "execute"
    CONSTRAIN = "constrain"
    DELAY = "delay"
    VERIFY = "verify"
    BLOCK_ESCALATE = "block_escalate"


#: The ONLY two verdicts that may ever reach the wallet (Part F).
#: Deliberately an allow-list, never a deny-list: a new verdict type added
#: later defaults to "do not execute" rather than silently slipping through.
APPROVES_EXECUTION: frozenset[VerdictType] = frozenset(
    {VerdictType.EXECUTE, VerdictType.CONSTRAIN}
)


class Verdict(BaseModel):
    """The graduated decision returned by `POST /evaluate`."""

    # extra="forbid": an unexpected field means we are not talking to the
    # security layer we think we are. Part Y: ambiguous response => no execution.
    model_config = ConfigDict(extra="forbid")

    schema_version: str = Field(default=SCHEMA_VERSION)
    action_id: str = Field(min_length=1, description="Must match the proposed action.")
    verdict: VerdictType
    risk_score: float = Field(ge=0.0, le=1.0)
    reasons: list[str] = Field(default_factory=list)
    constrained_amount: float | None = Field(default=None, gt=0)
    delay_seconds: int | None = Field(default=None, gt=0)
    verify_method: str | None = None
    complaint_ref: str | None = None
    timestamp: datetime = Field(default_factory=utc_now)

    @field_validator("schema_version")
    @classmethod
    def _known_schema_version(cls, v: str) -> str:
        if v != SCHEMA_VERSION:
            raise ValueError(
                f"unsupported schema_version {v!r}; this build speaks {SCHEMA_VERSION!r}"
            )
        return v

    @model_validator(mode="after")
    def _conditional_fields(self) -> "Verdict":
        """Part G: fields that are mandatory for specific verdicts.

        A `constrain` verdict with no amount is *ambiguous*, and an ambiguous
        verdict must never be executed. Rejecting it here turns a dangerous
        gap into a loud, safe parse error.
        """
        if self.verdict is VerdictType.CONSTRAIN and self.constrained_amount is None:
            raise ValueError("verdict=constrain requires `constrained_amount`")
        if self.verdict is VerdictType.DELAY and self.delay_seconds is None:
            raise ValueError("verdict=delay requires `delay_seconds`")
        if self.verdict is VerdictType.VERIFY and self.verify_method is None:
            raise ValueError("verdict=verify requires `verify_method`")
        return self

    @property
    def approves_execution(self) -> bool:
        """True only for `execute` / `constrain`. Read this, never the raw string."""
        return self.verdict in APPROVES_EXECUTION

    def effective_amount_usd(self, requested_amount_usd: float) -> float:
        """How much the agent is actually permitted to move.

        `constrain` means "yes, but smaller". We also clamp to the requested
        amount so a buggy or hostile constrained_amount can never *increase*
        the spend above what the agent itself asked for.
        """
        if not self.approves_execution:
            raise ValueError(f"verdict={self.verdict.value} does not permit execution")
        if self.verdict is VerdictType.CONSTRAIN:
            assert self.constrained_amount is not None  # guaranteed by validator
            return min(self.constrained_amount, requested_amount_usd)
        return requested_amount_usd

    def to_wire(self) -> dict[str, Any]:
        """JSON-safe dict (enums -> str, datetime -> ISO-8601)."""
        return self.model_dump(mode="json")
