"""Choose an LLM provider from configuration.

Import rule: live providers are imported LAZILY, inside the branch that needs
them. That is what lets the repo run, test and demo with `pip install -r
requirements.txt` alone -- `anthropic` and `google-genai` are optional extras
nobody needs until they switch to live mode.
"""

from __future__ import annotations

import logging

from agent.llm.base import LLMProvider, LLMUnavailable
from agent.llm.mock import MockLLMProvider
from shared.config import LLMProviderName, Settings, get_settings

log = logging.getLogger(__name__)


def build_llm_provider(settings: Settings | None = None, *, strict: bool = False) -> LLMProvider:
    """Return the configured provider.

    `strict=False` (default) falls back to the mock provider with a loud warning
    when a live provider cannot be constructed -- a missing key should degrade
    the demo, not break it. `strict=True` raises instead, which is what the
    tests and any real deployment should use so a silent downgrade to a mock
    model can never go unnoticed in production.
    """
    settings = settings or get_settings()
    provider = settings.llm_provider

    if provider is LLMProviderName.MOCK:
        return MockLLMProvider()

    try:
        if provider is LLMProviderName.ANTHROPIC:
            from agent.llm.anthropic_provider import AnthropicProvider

            return AnthropicProvider(model=settings.llm_model or None)
        if provider is LLMProviderName.GEMINI:
            from agent.llm.gemini_provider import GeminiProvider

            return GeminiProvider(model=settings.llm_model or None)
    except LLMUnavailable:
        if strict:
            raise
        log.warning(
            "LLM provider %r unavailable -- FALLING BACK TO MOCK LLM. "
            "Output is deterministic and NOT model-generated.",
            provider.value,
        )
        return MockLLMProvider()

    raise LLMUnavailable(f"unsupported LLM_PROVIDER: {provider!r}")
