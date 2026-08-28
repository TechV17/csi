"""Shared in-process state for the MOCK Member 3 (risk engine + memory store).

Lets the "poisoned instruction -> BLOCK+ESCALATE" and "repeat attack -> instant
BLOCK" scenarios work end-to-end with zero external services: routing writes the
attack signature here on escalate, and the mock risk engine matches it on the next
near-identical action. Replaced wholesale by Member 3's Chroma+SQLite store.
"""
from __future__ import annotations

import threading
from typing import Dict, Optional, Tuple

_lock = threading.Lock()
_patterns: Dict[str, str] = {}


def signature(action) -> str:
    cp = (getattr(action, "counterparty_id", None) or getattr(action, "to", None) or "none")
    bucket = round(float(action.amount_usd) / 1000.0) * 1000
    rationale = (action.rationale or "").strip().lower()[:120]
    return f"{action.action_type.value}:{cp}:{bucket}:{rationale}"


def add_pattern(action, reason: str) -> None:
    with _lock:
        _patterns[signature(action)] = reason


def match(action) -> Tuple[float, Optional[str]]:
    with _lock:
        sig = signature(action)
        if sig in _patterns:
            return 1.0, _patterns[sig]
    return 0.0, None


def reset() -> None:
    with _lock:
        _patterns.clear()
