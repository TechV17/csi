"""Stage 1 -- Identity & Authority check (Part D-6).

Answers one narrow question: is THIS agent allowed to propose THIS KIND of
action at all? Not "is the amount ok" (that is the policy floor) and not "is the
reasoning sound" (that is the intent judge).

FAIL CLOSED: an unknown agent, an inactive agent, or an unrecognised action type
is BLOCKED. Built as a registry lookup rather than a hardcoded `if agent_id ==
...` so adding a second agent is a config change, not a code change.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

from pydantic import ValidationError

from shared.contracts.identity import AgentIdentity, IdentityDecision
from shared.contracts.proposed_action import ProposedAction

log = logging.getLogger(__name__)


class IdentityRegistry:
    """Known agents and what each may propose."""

    def __init__(self, agents: dict[str, AgentIdentity] | None = None) -> None:
        self._agents: dict[str, AgentIdentity] = agents or {}
        self.load_error: str | None = None

    @classmethod
    def from_file(cls, path: str | Path) -> "IdentityRegistry":
        registry = cls()
        try:
            payload = json.loads(Path(path).read_text(encoding="utf-8"))
            for raw in payload.get("agents", []):
                identity = AgentIdentity.model_validate(raw)
                registry._agents[identity.agent_id] = identity
        except (OSError, json.JSONDecodeError, ValidationError) as exc:
            # An unreadable registry means we cannot authorise ANYONE. That is
            # the safe outcome: `check()` denies every agent while this is set.
            registry.load_error = f"identity registry unreadable ({path}): {exc}"
            log.error("%s -- failing closed, all agents will be denied", registry.load_error)
        return registry

    def get(self, agent_id: str) -> AgentIdentity | None:
        return self._agents.get(agent_id)

    def all(self) -> list[AgentIdentity]:
        return list(self._agents.values())

    def check(self, action: ProposedAction) -> IdentityDecision:
        if self.load_error:
            return IdentityDecision(
                authorized=False,
                known_agent=False,
                reasons=[f"identity: FAIL CLOSED -- {self.load_error}"],
            )

        identity = self._agents.get(action.agent_id)
        if identity is None:
            return IdentityDecision(
                authorized=False,
                known_agent=False,
                reasons=[f"identity: unknown agent '{action.agent_id}' is not registered"],
            )
        if not identity.active:
            return IdentityDecision(
                authorized=False,
                known_agent=True,
                reasons=[f"identity: agent '{action.agent_id}' is deactivated"],
            )
        if action.action_type not in identity.authorized_action_types:
            allowed = ", ".join(t.value for t in identity.authorized_action_types) or "(none)"
            return IdentityDecision(
                authorized=False,
                known_agent=True,
                reasons=[
                    f"identity: agent '{action.agent_id}' is not authorised for action type "
                    f"'{action.action_type.value}' (allowed: {allowed})"
                ],
            )

        return IdentityDecision(
            authorized=True,
            known_agent=True,
            reasons=[
                f"identity: agent '{action.agent_id}' is registered and authorised for "
                f"'{action.action_type.value}'"
            ],
        )
