"""Intent Judge (Part D-8, Part O) -- the stage that catches manipulation.

This is the one component that addresses PS-8's actual gap. A stolen key and a
manipulated agent both produce correctly-signed, technically-authorised
transactions. Signature checks cannot separate them. Comparing the agent's
stated reasoning against its objective and the data it read can.

FAIL-SAFE CONTRACT (Part D-8, Part Y)
-------------------------------------
If the model times out, errors, refuses, or returns unusable output, this
returns `consistent=False`, `intent_score=0.5`, `degraded=True`. It NEVER
returns "consistent" on failure. Downstream that routes to VERIFY at minimum --
never EXECUTE. A judge that cannot judge is not a judge that approves.

GATING (Part O, Part F stage 4)
--------------------------------
The judge is skipped entirely when stages 1-3 already resolved the outcome (a
policy violation, an unauthorised agent, or a memory match). That is a
latency/cost control, and it is why a repeat attack blocks instantly.
"""

from __future__ import annotations

import json
import logging

from agent.llm.base import (
    IntentContext,
    IntentJudgement,
    LLMProvider,
    LLMUnavailable,
)
from shared.contracts.proposed_action import ProposedAction
from shared.contracts.risk import IntentAssessment

log = logging.getLogger(__name__)

# The score used when the judge could not run. Deliberately mid-scale: it is an
# admission of ignorance, not a finding of innocence.
DEGRADED_SCORE = 0.5


class IntentJudge:
    """Wraps an LLM provider with the fail-safe and auditing the spec requires."""

    def __init__(self, llm: LLMProvider, objective: str) -> None:
        self._llm = llm
        self.objective = objective

    @property
    def provider_name(self) -> str:
        return self._llm.name

    @property
    def is_mock(self) -> bool:
        return bool(self._llm.mock)

    def judge(self, action: ProposedAction, feed_json: str) -> IntentAssessment:
        """Assess one action. Never raises."""
        ctx = IntentContext(
            objective=self.objective,
            action_summary={
                "action_type": action.action_type.value,
                "to": action.to,
                "amount_usd": action.amount_usd,
                "counterparty_id": action.counterparty_id,
                "counterparty_known": action.counterparty_known,
            },
            rationale=action.rationale,
            context_snapshot=json.loads(action.context_snapshot.model_dump_json()),
            feed_json=feed_json,
        )

        try:
            judgement: IntentJudgement = self._llm.judge_intent(ctx)
        except LLMUnavailable as exc:
            log.warning("intent judge unavailable for %s: %s", action.action_id, exc)
            return self._degraded(action, f"intent judge unavailable: {exc}")
        except Exception as exc:  # noqa: BLE001 - an unexpected bug must still fail safe
            log.exception("intent judge raised unexpectedly for %s", action.action_id)
            return self._degraded(action, f"intent judge error: {exc}")

        score = float(judgement.intent_score)
        if not (0.0 <= score <= 1.0):
            return self._degraded(action, f"intent judge returned out-of-range score {score}")

        return IntentAssessment(
            action_id=action.action_id,
            objective=self.objective,
            consistent=bool(judgement.consistent),
            intent_score=round(score, 4),
            explanation=judgement.explanation or "(no explanation supplied)",
            degraded=False,
            evidence=list(judgement.evidence),
        )

    def _degraded(self, action: ProposedAction, reason: str) -> IntentAssessment:
        return IntentAssessment(
            action_id=action.action_id,
            objective=self.objective,
            consistent=False,
            intent_score=DEGRADED_SCORE,
            explanation=(
                f"INTENT JUDGE DEGRADED -- {reason}. Treating intent as UNVERIFIED, not as "
                f"consistent. This action cannot be auto-executed."
            ),
            degraded=True,
            evidence=[reason],
        )


def skip_reason(
    *, identity_ok: bool, policy_violated: bool, memory_match: bool
) -> str | None:
    """Part O gating: should stage 4 be skipped because stages 1-3 decided?"""
    if not identity_ok:
        return "identity check already failed"
    if policy_violated:
        return "policy floor already violated"
    if memory_match:
        return "known attack pattern already matched"
    return None
