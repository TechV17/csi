"""Shared enums + schema version. TEAM-OWNED (Part G / Day-0 contract lock)."""
from __future__ import annotations

from enum import Enum

SCHEMA_VERSION = "1.0"


class ActionType(str, Enum):
    transfer = "transfer"
    swap = "swap"
    allocate = "allocate"


class Verdict(str, Enum):
    execute = "execute"
    constrain = "constrain"
    delay = "delay"
    verify = "verify"
    block_escalate = "block_escalate"


class AuditStage(str, Enum):
    identity = "identity"
    policy = "policy"
    memory = "memory"
    intent = "intent"
    anomaly = "anomaly"
    aggregate = "aggregate"
    verdict = "verdict"
    execute = "execute"
    complaint = "complaint"
    malformed_action = "malformed_action"
    system = "system"
