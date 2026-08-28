"""Runtime configuration for Member 2. No secrets in code — everything comes from
env vars (Part: "Externalize configuration"). Mock mode is the default so the
service runs standalone with zero external dependencies.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import List

_REPO_ROOT = Path(__file__).resolve().parent.parent


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default)


@dataclass
class Settings:
    # Persistence
    db_path: str = field(default_factory=lambda: _env("SECURITY_DB_PATH", str(_REPO_ROOT / "security_data.sqlite3")))

    # Externalized policy / threshold / identity config
    policy_config_path: str = field(default_factory=lambda: _env("POLICY_CONFIG_PATH", str(_REPO_ROOT / "policies" / "policy_config.json")))
    thresholds_path: str = field(default_factory=lambda: _env("THRESHOLDS_PATH", str(_REPO_ROOT / "policies" / "thresholds.json")))
    agents_path: str = field(default_factory=lambda: _env("AGENTS_PATH", str(_REPO_ROOT / "policies" / "agents.json")))

    # Member 3 — risk signal engine
    risk_mode: str = field(default_factory=lambda: _env("RISK_ENGINE_MODE", "mock"))          # mock | http
    risk_url: str = field(default_factory=lambda: _env("RISK_ENGINE_URL", "http://localhost:8003"))
    risk_assess_path: str = field(default_factory=lambda: _env("RISK_ENGINE_ASSESS_PATH", "/assess"))
    risk_memory_path: str = field(default_factory=lambda: _env("RISK_ENGINE_MEMORY_PATH", "/memory"))

    # Member 1 — wallet execution module
    wallet_mode: str = field(default_factory=lambda: _env("WALLET_MODE", "mock"))             # mock | http
    wallet_url: str = field(default_factory=lambda: _env("WALLET_URL", "http://localhost:8001"))
    wallet_execute_path: str = field(default_factory=lambda: _env("WALLET_EXECUTE_PATH", "/execute"))
    wallet_status_path: str = field(default_factory=lambda: _env("WALLET_STATUS_PATH", "/agent/status"))

    # Member 4 — mock complaint endpoint
    complaint_mode: str = field(default_factory=lambda: _env("COMPLAINT_MODE", "mock"))       # mock | http
    complaint_url: str = field(default_factory=lambda: _env("COMPLAINT_URL", "http://localhost:8004"))
    complaint_path: str = field(default_factory=lambda: _env("COMPLAINT_PATH", "/complaint"))

    http_timeout_s: float = field(default_factory=lambda: float(_env("HTTP_TIMEOUT_S", "5")))

    # Member 4 dashboard runs in a browser on another origin -> CORS is required.
    # Comma-separated list, or "*" (default: any origin; auth is out of scope per Part H).
    cors_origins: List[str] = field(
        default_factory=lambda: [o.strip() for o in _env("SECURITY_CORS_ORIGINS", "*").split(",") if o.strip()]
    )

    @staticmethod
    def load() -> "Settings":
        return Settings()
