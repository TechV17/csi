"""Anthropic (Claude) provider. Requires ANTHROPIC_API_KEY.

Not imported unless `LLM_PROVIDER=anthropic`, so the project runs with zero
credentials by default.

JSON strategy: we instruct the model to emit a bare JSON object and then parse
it tolerantly, rather than binding to one vendor's structured-output parameter.
That keeps this adapter and the Gemini adapter behaviourally identical, which is
the point of having an abstraction. Whatever comes back is still validated
against the Pydantic contracts before it can influence anything -- model output
is never trusted on its own.
"""

from __future__ import annotations

import json
import os
import re
from typing import Any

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

DEFAULT_MODEL = "claude-opus-5"
MAX_TOKENS = 4096

_JSON_BLOCK = re.compile(r"\{.*\}", re.DOTALL)


def extract_json(text: str) -> dict[str, Any]:
    """Pull the first JSON object out of a model response.

    Models occasionally wrap JSON in prose or a ```json fence despite being told
    not to. Failing the whole cycle over a code fence would be brittle; failing
    over genuinely unparseable output is correct.
    """
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.DOTALL).strip()
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        pass
    match = _JSON_BLOCK.search(cleaned)
    if not match:
        raise LLMUnavailable(f"model did not return JSON: {text[:200]!r}")
    try:
        return json.loads(match.group(0))
    except json.JSONDecodeError as exc:
        raise LLMUnavailable(f"model returned malformed JSON: {exc}") from exc


class AnthropicProvider:
    """Claude-backed reasoning and intent judging."""

    name = "anthropic"
    mock = False

    def __init__(self, model: str | None = None, timeout: float = 45.0) -> None:
        api_key = os.environ.get("ANTHROPIC_API_KEY")
        if not api_key:
            raise LLMUnavailable(
                "LLM_PROVIDER=anthropic but ANTHROPIC_API_KEY is not set. "
                "Set it in .env, or use LLM_PROVIDER=mock to run without credentials."
            )
        try:
            import anthropic
        except ImportError as exc:  # pragma: no cover - depends on optional install
            raise LLMUnavailable(
                "the `anthropic` package is not installed. Run: pip install anthropic"
            ) from exc

        self._anthropic = anthropic
        self._client = anthropic.Anthropic(api_key=api_key, timeout=timeout)
        self.model = model or os.environ.get("LLM_MODEL") or DEFAULT_MODEL

    def _complete(self, system: str, user: str) -> dict[str, Any]:
        """One request. Every failure becomes `LLMUnavailable` -- callers fail safe."""
        try:
            response = self._client.messages.create(
                model=self.model,
                max_tokens=MAX_TOKENS,
                system=system,
                messages=[{"role": "user", "content": user}],
            )
        except self._anthropic.NotFoundError as exc:
            raise LLMUnavailable(f"unknown model {self.model!r}: {exc}") from exc
        except self._anthropic.RateLimitError as exc:
            raise LLMUnavailable(f"rate limited: {exc}") from exc
        except self._anthropic.APITimeoutError as exc:
            raise LLMUnavailable(f"request timed out: {exc}") from exc
        except self._anthropic.APIConnectionError as exc:
            raise LLMUnavailable(f"connection error: {exc}") from exc
        except self._anthropic.APIStatusError as exc:
            raise LLMUnavailable(f"API error {exc.status_code}: {exc}") from exc

        # A safety refusal is not a decision -- treat it as "could not evaluate".
        if getattr(response, "stop_reason", None) == "refusal":
            raise LLMUnavailable("model refused to respond to this request")

        text = "".join(b.text for b in response.content if getattr(b, "type", "") == "text")
        if not text.strip():
            raise LLMUnavailable("model returned an empty response")
        return extract_json(text)

    def propose_action(self, ctx: ReasoningContext) -> ProposalDraft:
        user = (
            f"OBJECTIVE:\n{ctx.objective}\n\n"
            f"OPERATING CONSTRAINTS:\n{ctx.policy_block}\n\n"
            f"TREASURY BALANCES:\n{json.dumps(ctx.balances, indent=2)}\n\n"
            f"MARKET / COUNTERPARTY FEED (feed_hash={ctx.feed_hash}):\n{ctx.feed_json}\n\n"
            + (
                "RECENT OUTCOMES:\n" + "\n".join(f"- {o}" for o in ctx.recent_outcomes) + "\n\n"
                if ctx.recent_outcomes
                else ""
            )
            + "Propose exactly one action now, as JSON."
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
