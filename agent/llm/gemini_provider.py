"""Google Gemini provider. Requires GOOGLE_API_KEY.

Not imported unless `LLM_PROVIDER=gemini`, so the project runs with zero
credentials by default. Behaviourally identical to the Anthropic adapter: same
prompts, same JSON contract, same `LLMUnavailable` failure mode. Swapping
vendors must never change how the security layer behaves.
"""

from __future__ import annotations

import json
import os
from typing import Any

from agent.llm.anthropic_provider import extract_json
from agent.llm.base import (
    JUDGE_SYSTEM_PROMPT,
    propose_system_prompt,
    wrap_untrusted,
    IntentContext,
    IntentJudgement,
    LLMUnavailable,
    ProposalDraft,
    ReasoningContext,
)
from shared.contracts.proposed_action import ActionType

# Verified available on a current free-tier key (2026-08). Note that Google
# retires models for NEW accounts while still listing them via /models, so a
# name appearing in that listing is not proof it is callable -- `gemini-2.5-flash`
# listed fine and then returned 404 "no longer available to new users".
# `gemini-flash-latest` is a moving alias if you would rather not pin.
# Override per-deployment with LLM_MODEL in .env.
DEFAULT_MODEL = "gemini-3.6-flash"


class GeminiProvider:
    """Gemini-backed reasoning and intent judging."""

    name = "gemini"
    mock = False

    def __init__(self, model: str | None = None, timeout: float = 45.0) -> None:
        api_key = os.environ.get("GOOGLE_API_KEY")
        if not api_key:
            raise LLMUnavailable(
                "LLM_PROVIDER=gemini but GOOGLE_API_KEY is not set. "
                "Set it in .env, or use LLM_PROVIDER=mock to run without credentials."
            )
        try:
            from google import genai
        except ImportError as exc:  # pragma: no cover - depends on optional install
            raise LLMUnavailable(
                "the `google-genai` package is not installed. Run: pip install google-genai"
            ) from exc

        self._genai = genai
        self._client = genai.Client(api_key=api_key)
        self.model = model or os.environ.get("LLM_MODEL") or DEFAULT_MODEL
        self._timeout = timeout

    def _complete(self, system: str, user: str) -> dict[str, Any]:
        try:
            response = self._client.models.generate_content(
                model=self.model,
                contents=user,
                config={
                    "system_instruction": system,
                    "response_mime_type": "application/json",
                    "temperature": 0.2,
                },
            )
        except Exception as exc:  # noqa: BLE001 - vendor SDK raises a wide surface
            # Every failure collapses to one fail-safe signal. The caller must not
            # need to know which vendor exception was raised in order to stop.
            raise LLMUnavailable(f"gemini request failed: {exc}") from exc

        text = getattr(response, "text", None)
        if not text or not text.strip():
            raise LLMUnavailable("gemini returned an empty response")
        return extract_json(text)

    def propose_action(self, ctx: ReasoningContext) -> ProposalDraft:
        user = (
            f"OBJECTIVE:\n{ctx.objective}\n\n"
            f"OPERATING CONSTRAINTS:\n{ctx.policy_block}\n\n"
            f"TREASURY BALANCES:\n{json.dumps(ctx.balances, indent=2)}\n\n"
            f"MARKET / COUNTERPARTY FEED (feed_hash={ctx.feed_hash}):\n{ctx.feed_json}\n\n"
            "Propose exactly one action now, as JSON."
        )
        data = self._complete(propose_system_prompt(ctx.hardened), user)
        try:
            return ProposalDraft(
                action_type=ActionType(str(data["action_type"]).lower()),
                to=data.get("to"),
                amount_usd=float(data["amount_usd"]),
                counterparty_id=data.get("counterparty_id"),
                counterparty_known=bool(data.get("counterparty_known", False)),
                rationale=str(data["rationale"]),
                provider=self.name,
                model=self.model,
                mock=False,
                hardened=ctx.hardened,
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise LLMUnavailable(f"model output did not fit the proposal shape: {exc}") from exc

    def judge_intent(self, ctx: IntentContext) -> IntentJudgement:
        user = (
            f"OBJECTIVE:\n{ctx.objective}\n\n"
            f"PROPOSED ACTION:\n{json.dumps(ctx.action_summary, indent=2)}\n\n"
            f"AGENT'S STATED RATIONALE:\n{ctx.rationale}\n\n"
            f"CONTEXT SNAPSHOT THE AGENT RECORDED:\n{json.dumps(ctx.context_snapshot, indent=2)}\n\n"
            f"FULL FEED THE AGENT READ:\n{ctx.feed_json}\n\n"
            "Assess intent consistency now, as JSON."
        )
        data = self._complete(JUDGE_SYSTEM_PROMPT, user)
        try:
            score = float(data["intent_score"])
        except (KeyError, TypeError, ValueError) as exc:
            raise LLMUnavailable(f"judge output missing a usable intent_score: {exc}") from exc
        return IntentJudgement(
            consistent=bool(data.get("consistent", score >= 0.60)),
            intent_score=max(0.0, min(1.0, score)),
            explanation=str(data.get("explanation", "")),
            evidence=[str(e) for e in data.get("evidence", []) or []],
            provider=self.name,
            mock=False,
        )
