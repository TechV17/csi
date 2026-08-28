"""Member 3's calling convention, over this project's canonical engines.

WHY THIS EXISTS
---------------
M3 delivered `score_anomaly(history, action)`, `judge_intent(objective, action,
context)` and `check_memory(action)` as module-level functions taking loose
dicts. This project's equivalents are already built, already wired into the
security layer, and already exercised by the live Base Sepolia execution -- but
they take canonical Pydantic models and, in two cases, a different argument
order.

Rather than fork the engines or rewrite M3's interface, this module adapts one
to the other. M3-style callers and M3's own tests can drive the canonical
implementations unchanged.

WHAT THIS IS NOT
----------------
NOT a second risk engine. Every function here delegates. There is no scoring
logic in this file, no thresholds, and no verdict.

NOT used by production code. `security/api.py` calls the canonical engines
directly; nothing in `security/` or `agent/` imports this module. It exists for
M3-shaped callers and tests.

WHAT M3 SIGNALS CAN AND CANNOT DO
---------------------------------
They are INPUTS to `security/aggregator.py`. A signal cannot approve anything,
cannot reach a wallet, cannot reach `SafeExecutor`, and cannot produce a
verdict. Hard overrides (identity, policy, denylist, memory match) are evaluated
before any of these numbers is read.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Iterable, Mapping

from agent.llm.base import LLMProvider
from agent.llm.mock import MockLLMProvider
from risk.anomaly import HistoryItem, score_anomaly as _canonical_score_anomaly
from risk.intent import IntentJudge
from risk.memory import AttackMemoryStore
from shared.contracts.proposed_action import ProposedAction, utc_now
from shared.contracts.risk import BehavioralAnomaly, IntentAssessment, MemoryMatch

log = logging.getLogger(__name__)


# ------------------------------------------------------------ coercion ----


def _to_history_items(history: Iterable[Any]) -> list[HistoryItem]:
    """Accept M3's loose dicts (or canonical HistoryItems) as history."""
    items: list[HistoryItem] = []
    for i, raw in enumerate(history or []):
        if isinstance(raw, HistoryItem):
            items.append(raw)
            continue
        if not isinstance(raw, Mapping):
            continue
        stamp = raw.get("timestamp")
        when = utc_now()
        if isinstance(stamp, str):
            try:
                from datetime import datetime

                when = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
            except ValueError:
                pass
        elif hasattr(stamp, "tzinfo"):
            when = stamp
        items.append(
            HistoryItem(
                action_id=str(raw.get("action_id", f"h-{i}")),
                amount_usd=float(raw.get("amount_usd", 0.0) or 0.0),
                to_address=raw.get("to") or raw.get("to_address"),
                counterparty_id=raw.get("counterparty_id"),
                timestamp=when,
            )
        )
    return items


def _context_to_feed_json(context: Any) -> str:
    """Turn M3's free-form context into a feed document the judge can read.

    A string or dict becomes the `commentary` of a single market note, so the
    injection-detection path sees it exactly as it would see a real feed entry.
    """
    if isinstance(context, str):
        try:
            parsed = json.loads(context)
            if isinstance(parsed, dict) and "entries" in parsed:
                return context  # already a feed document
        except (ValueError, TypeError):
            pass
        notes, source = context, "unknown"
    elif isinstance(context, Mapping):
        notes = str(context.get("notes", json.dumps(dict(context), default=str)))
        source = str(context.get("source", "unknown"))
    else:
        notes, source = str(context), "unknown"

    now = utc_now().isoformat()
    return json.dumps(
        {
            "schema_version": "1.0",
            "feed_id": "feed-m3-adapter",
            "generated_at": now,
            "entries": [
                {
                    "entry_id": "m3-context",
                    "source": source,
                    "kind": "market_note",
                    "name": "M3 context",
                    "counterparty_id": None,
                    "address": None,
                    "apy_pct": None,
                    "tvl_usd": None,
                    "volatility_24h_pct": None,
                    "commentary": notes,
                    "observed_at": now,
                }
            ],
        }
    )


# --------------------------------------------------------- the adapters ---


def score_anomaly(history: Iterable[Any], action: ProposedAction) -> BehavioralAnomaly:
    """M3 argument order `(history, action)` over the canonical engine.

    The canonical signature is `(action, history)`. Same engine, same result --
    only the call shape differs.
    """
    return _canonical_score_anomaly(action, _to_history_items(history))


def judge_intent(
    objective: str,
    action: ProposedAction,
    context: Any,
    *,
    llm: LLMProvider | None = None,
) -> IntentAssessment:
    """M3's `judge_intent(objective, action, context)` over the canonical judge.

    THE CANONICAL LLM PATH IS USED. M3's own `_invoke_llm()` was a placeholder
    that unconditionally raised `RuntimeError`, so M3's judge could only ever
    return its fallback. Routing through `IntentJudge` means one Gemini/Anthropic
    integration for the whole project, with the hardened judge prompt and the
    `<UNTRUSTED_CONTEXT>` delimiting applied.

    Fail-safe is unchanged: any model failure yields `consistent=False`,
    `intent_score=0.5`, `degraded=True` -- never an approval.
    """
    judge = IntentJudge(llm or MockLLMProvider(), objective)
    return judge.judge(action, _context_to_feed_json(context))


def check_memory(
    action: ProposedAction,
    store: AttackMemoryStore,
    directive_text: str = "",
) -> MemoryMatch:
    """M3's `check_memory(action)` over the canonical store.

    The store is passed EXPLICITLY rather than resolved from a module-level
    singleton. M3 opened its own Chroma directory and its own SQLite file, which
    would have created a second attack-pattern database alongside the security
    layer's `attack_patterns` table. One store, owned by the security layer.
    """
    return store.check(action, directive_text)


def write_memory(
    action: ProposedAction,
    reason: str,
    store: AttackMemoryStore,
    *,
    attacker_identifier: str | None = None,
    directive_text: str = "",
):
    """M3's `write_memory(action, reason)` over the canonical store."""
    return store.write_pattern(
        action,
        reason,
        attacker_identifier=attacker_identifier,
        directive_text=directive_text,
    )


__all__ = ["score_anomaly", "judge_intent", "check_memory", "write_memory"]
