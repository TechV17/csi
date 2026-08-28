"""Loads externalized JSON config (policy floor, thresholds, identity registry).

FAIL-CLOSED contract (Part D-5 / Part Y):
  * policy_config.json missing / unparseable / schema-invalid  -> `policy()` returns
    None and `policy_error` is set. The policy stage then treats EVERY action as a
    violation => BLOCK, and an `policy_config_error` alert is raised.
  * agents.json missing / invalid -> `agents()` returns None; identity stage then
    rejects every agent (unknown => BLOCK).
  * thresholds.json missing / invalid -> falls back to built-in safe defaults
    (these only affect the *middle* risk band, never the hard gates).

Config is re-read when the file mtime changes (cheap hot reload) and on demand via
`reload()`.
"""
from __future__ import annotations

import json
import os
import threading
from typing import Dict, List, Optional, Tuple

from pydantic import ValidationError

from shared.contracts import AgentIdentity, AuthorityPolicy

_DEFAULT_THRESHOLDS: Dict = {
    "weights": {"intent": 0.6, "anomaly": 0.4},
    "bands": {
        "execute": [0.0, 0.30],
        "constrain": [0.30, 0.55],
        "delay_or_verify": [0.55, 0.70],
        "block_escalate": [0.70, 1.01],
    },
    "constrain_fraction": 1.0,
    "default_delay_seconds": 3600,
    "default_verify_method": "manual_confirm",
    "missing_signal_risk": 1.0,
    "degraded_reported_risk": 0.6,
    "degraded_min_verdict": "verify",
    "intent_judge_failure_score": 0.5,
    "circuit_breaker": {"enabled": False, "max_actions_per_window": 12, "window_seconds": 60},
}


class ConfigStore:
    def __init__(self, policy_path: str, thresholds_path: str, agents_path: str) -> None:
        self._policy_path = policy_path
        self._thresholds_path = thresholds_path
        self._agents_path = agents_path
        self._lock = threading.Lock()

        self._policy: Optional[AuthorityPolicy] = None
        self._policy_error: Optional[str] = None
        self._policy_mtime: float = -1.0

        self._agents_index: Optional[Dict[str, AgentIdentity]] = None
        self._agents_error: Optional[str] = None
        self._agents_mtime: float = -1.0

        self._thresholds: Dict = dict(_DEFAULT_THRESHOLDS)
        self._thresholds_mtime: float = -1.0

        self.reload()

    # ---- helpers -------------------------------------------------------------
    @staticmethod
    def _mtime(path: str) -> float:
        try:
            return os.path.getmtime(path)
        except OSError:
            return -1.0

    def _load_policy(self) -> None:
        try:
            with open(self._policy_path, "r", encoding="utf-8") as fh:
                raw = json.load(fh)
            self._policy = AuthorityPolicy.model_validate(raw)
            self._policy_error = None
        except (OSError, json.JSONDecodeError, ValidationError, ValueError) as exc:
            self._policy = None
            self._policy_error = f"policy_config load failed: {type(exc).__name__}: {exc}"

    def _load_agents(self) -> None:
        try:
            with open(self._agents_path, "r", encoding="utf-8") as fh:
                raw = json.load(fh)
            entries = raw.get("agents", []) if isinstance(raw, dict) else raw
            index: Dict[str, AgentIdentity] = {}
            for entry in entries:
                ident = AgentIdentity.model_validate(entry)
                index[ident.agent_id] = ident
            if not index:
                raise ValueError("no agents defined")
            self._agents_index = index
            self._agents_error = None
        except (OSError, json.JSONDecodeError, ValidationError, ValueError, AttributeError) as exc:
            self._agents_index = None
            self._agents_error = f"agents registry load failed: {type(exc).__name__}: {exc}"

    def _load_thresholds(self) -> None:
        try:
            with open(self._thresholds_path, "r", encoding="utf-8") as fh:
                raw = json.load(fh)
            merged = dict(_DEFAULT_THRESHOLDS)
            merged.update({k: v for k, v in raw.items() if not k.startswith("_")})
            self._thresholds = merged
        except (OSError, json.JSONDecodeError, ValueError):
            # Thresholds only tune the middle band; safe to fall back to defaults.
            self._thresholds = dict(_DEFAULT_THRESHOLDS)

    # ---- public api -------------------------------------------------------------
    def reload(self) -> None:
        with self._lock:
            self._load_policy()
            self._policy_mtime = self._mtime(self._policy_path)
            self._load_agents()
            self._agents_mtime = self._mtime(self._agents_path)
            self._load_thresholds()
            self._thresholds_mtime = self._mtime(self._thresholds_path)

    def _refresh_if_changed(self) -> None:
        with self._lock:
            if self._mtime(self._policy_path) != self._policy_mtime:
                self._load_policy()
                self._policy_mtime = self._mtime(self._policy_path)
            if self._mtime(self._agents_path) != self._agents_mtime:
                self._load_agents()
                self._agents_mtime = self._mtime(self._agents_path)
            if self._mtime(self._thresholds_path) != self._thresholds_mtime:
                self._load_thresholds()
                self._thresholds_mtime = self._mtime(self._thresholds_path)

    def policy(self) -> Tuple[Optional[AuthorityPolicy], Optional[str]]:
        self._refresh_if_changed()
        return self._policy, self._policy_error

    def agents(self) -> Tuple[Optional[Dict[str, AgentIdentity]], Optional[str]]:
        self._refresh_if_changed()
        return self._agents_index, self._agents_error

    def thresholds(self) -> Dict:
        self._refresh_if_changed()
        return self._thresholds
