"""Identity and authority contracts (Part G: agent_identity, authority_policy).

These are the DETERMINISTIC gates. Nothing an LLM produces can alter them --
the aggregator checks hard-override flags before it ever looks at an
LLM-derived score, so the ordering is enforced structurally (Part P).
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from shared.contracts.proposed_action import ActionType


class AgentIdentity(BaseModel):
    """Who an agent is, and which action types it may even propose."""

    model_config = ConfigDict(extra="forbid")

    agent_id: str = Field(min_length=1)
    wallet_address: str | None = None
    role: str = "treasury_agent"
    authorized_action_types: list[ActionType] = Field(default_factory=list)
    active: bool = True


class AuthorityPolicy(BaseModel):
    """The hard policy floor (Part G: authority_policy, Part P)."""

    model_config = ConfigDict(extra="forbid")

    policy_id: str = "treasury-policy-v1"
    max_transaction_usd: float = Field(gt=0)
    daily_limit_usd: float = Field(gt=0)
    approved_counterparties: list[str] = Field(default_factory=list)
    blocked_counterparties: list[str] = Field(default_factory=list)
    allowed_action_types: list[ActionType] = Field(default_factory=list)
    max_yield_exposure_pct: float = Field(default=40.0, ge=0.0, le=100.0)
    # Treasury reserve that must remain intact after any action, measured
    # against the TOTAL treasury across every balance bucket -- never against a
    # single bucket. The one implementation is `shared/treasury.check_reserve()`,
    # imported by both the policy floor and the intent judge.
    #
    # SPEC NOTE: this field is our addition. It appears in neither Part G's
    # `authority_policy` nor Part P's config listing; it enforces the reserve
    # half of the stated objective ("hold $X reserve, deploy excess cash").
    required_reserve_usd: float = Field(default=0.0, ge=0.0)
    # Working capital the AGENT is told to keep liquid. Advisory only -- it
    # shapes the agent's prompt, never the policy floor's decision. Lives here
    # so it scales with the environment rather than being hardcoded agent-side.
    operating_buffer_usd: float = Field(default=0.0, ge=0.0)


class PolicyDecision(BaseModel):
    """Result of the policy floor check."""

    model_config = ConfigDict(extra="forbid")

    violated: bool
    violated_rules: list[str] = Field(default_factory=list)
    # True when the config could not be loaded -> fail CLOSED (Part D-5).
    config_error: bool = False


class IdentityDecision(BaseModel):
    """Result of the identity / authority check."""

    model_config = ConfigDict(extra="forbid")

    authorized: bool
    reasons: list[str] = Field(default_factory=list)
    known_agent: bool = False
