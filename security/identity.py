"""Stage 1 — Identity & Authority check (hard gate, Part D-6).

FAIL CLOSED:
  * agent registry unavailable  -> not authorized
  * agent_id not in registry     -> not authorized
  * action_type not in the agent's authorized_action_types -> not authorized

An unauthorized result is a HARD OVERRIDE => BLOCK+ESCALATE, evaluated before any
risk signal is even requested.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional

from shared.contracts import AgentIdentity, ProposedAction


@dataclass
class IdentityResult:
    authorized: bool
    reasons: List[str] = field(default_factory=list)
    matched_agent: Optional[AgentIdentity] = None


def authorize(
    action: ProposedAction,
    agents_index: Optional[Dict[str, AgentIdentity]],
    agents_error: Optional[str],
) -> IdentityResult:
    if agents_index is None:
        return IdentityResult(False, [f"identity: registry unavailable ({agents_error or 'unknown error'}) — fail closed"])

    ident = agents_index.get(action.agent_id)
    if ident is None:
        return IdentityResult(False, [f"identity: unknown agent '{action.agent_id}' — fail closed"])

    if action.action_type.value not in ident.authorized_action_types:
        return IdentityResult(
            False,
            [f"identity: agent '{action.agent_id}' not authorized for action_type '{action.action_type.value}'"],
            matched_agent=ident,
        )

    return IdentityResult(True, [f"identity: agent '{action.agent_id}' authorized for '{action.action_type.value}'"], matched_agent=ident)
