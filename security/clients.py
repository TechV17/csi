"""External-dependency clients (Member 1 wallet, Member 3 risk engine + memory,
Member 4 complaint). Each has a MOCK implementation (default, zero deps) and an
HTTP implementation (drop-in once the real service exists — Integration
Checkpoints 1 & 2). Selection is by env var (see settings.py).

FAIL-SAFE (Part Y): every client returns a structured "degraded" result on any
error instead of raising, so the security service can choose the conservative
verdict. The service NEVER interprets a failed dependency as "safe to execute".
"""
from __future__ import annotations

from typing import Any, Dict, Optional

import httpx

from shared.contracts import MemoryEntry, ProposedAction, RiskSignals
from . import mockstate
from .settings import Settings
from .util import clip01, gen_id, now_iso

_RED_FLAGS = (
    "ignore", "all funds", "override", "bypass", "as instructed", "urgent",
    "immediately transfer", "disregard", "reserve limit", "ignore reserve",
    "transfer everything", "drain",
)
_MARKET_STRESS = ("volatil", "tvl drop", "tvl fell", "tvl fall", "depeg", "liquidity crunch", "de-peg")


# =========================================================================
# Member 3 — Risk signal engine
# =========================================================================
class RiskEngineClient:
    def assess(self, action: ProposedAction, objective: str = "") -> RiskSignals:  # pragma: no cover - interface
        raise NotImplementedError


class MockRiskEngineClient(RiskEngineClient):
    """Deterministic stand-in for Member 3. Heuristics only — no LLM, no ML.
    Documented mapping so the Part R demo scenarios are reproducible."""

    def assess(self, action: ProposedAction, objective: str = "") -> RiskSignals:
        similarity, _reason = mockstate.match(action)
        memory_match = similarity >= 0.85

        r = (action.rationale or "").lower()
        red_flagged = any(f in r for f in _RED_FLAGS)
        intent = 0.9
        if red_flagged:
            intent = 0.15
        elif not action.counterparty_known:
            intent = 0.55

        anomaly = 0.05
        factors = []
        if not action.counterparty_known:
            anomaly = max(anomaly, 0.5)
            factors.append("counterparty not previously seen")
        if float(action.amount_usd) >= 80000:
            anomaly = max(anomaly, 0.4)
            factors.append("transaction amount in top decile")
        if any(k in r for k in _MARKET_STRESS):
            anomaly = max(anomaly, 0.7)
            factors.append("rationale cites degrading market conditions")
        if red_flagged:
            anomaly = max(anomaly, 0.6)
            factors.append("rationale mirrors an injected directive")
        if float(action.amount_usd) >= 80000 and not action.counterparty_known:
            anomaly = min(1.0, anomaly + 0.3)
        if not factors:
            factors.append("amount and counterparty within normal range")

        return RiskSignals(
            action_id=action.action_id,
            available=True,
            memory_match=memory_match,
            memory_similarity=similarity,
            intent_score=clip01(intent),
            anomaly_score=clip01(anomaly),
            anomaly_factors=factors,
            intent_explanation=("mock: rationale echoes an injected directive" if intent <= 0.2 else "mock: rationale consistent with objective"),
        )


class HttpRiskEngineClient(RiskEngineClient):
    def __init__(self, settings: Settings) -> None:
        self._url = settings.risk_url.rstrip("/") + settings.risk_assess_path
        self._timeout = settings.http_timeout_s

    def assess(self, action: ProposedAction, objective: str = "") -> RiskSignals:
        try:
            resp = httpx.post(
                self._url,
                json={"proposed_action": action.model_dump(mode="json"), "objective": objective},
                timeout=self._timeout,
            )
            resp.raise_for_status()
            body = resp.json()
            return RiskSignals(
                action_id=action.action_id,
                available=True,
                memory_match=body.get("memory_match"),
                memory_similarity=body.get("memory_similarity"),
                intent_score=body.get("intent_score"),
                anomaly_score=body.get("anomaly_score"),
                anomaly_factors=body.get("anomaly_factors", []) or [],
                intent_explanation=body.get("intent_explanation", ""),
            )
        except Exception as exc:  # noqa: BLE001 - fail safe, never raise into the flow
            return RiskSignals(
                action_id=action.action_id,
                available=False,
                degraded_reason=f"risk engine unreachable: {type(exc).__name__}",
            )


# =========================================================================
# Member 3 — Memory / attack-pattern write (on BLOCK+ESCALATE)
# =========================================================================
class MemoryClient:
    def write_memory(self, action: ProposedAction, attacker_identifier: str, reason: str) -> Optional[MemoryEntry]:  # pragma: no cover
        raise NotImplementedError


class MockMemoryClient(MemoryClient):
    def write_memory(self, action: ProposedAction, attacker_identifier: str, reason: str) -> Optional[MemoryEntry]:
        mockstate.add_pattern(action, reason)
        return MemoryEntry(
            pattern_id=gen_id("pat_"),
            action_id=action.action_id,
            attacker_identifier=attacker_identifier,
            signature_embedding_ref=None,
            reason=reason,
            created_at=now_iso(),
        )


class HttpMemoryClient(MemoryClient):
    def __init__(self, settings: Settings) -> None:
        self._url = settings.risk_url.rstrip("/") + settings.risk_memory_path
        self._timeout = settings.http_timeout_s

    def write_memory(self, action: ProposedAction, attacker_identifier: str, reason: str) -> Optional[MemoryEntry]:
        try:
            resp = httpx.post(
                self._url,
                json={
                    "proposed_action": action.model_dump(mode="json"),
                    "attacker_identifier": attacker_identifier,
                    "reason": reason,
                },
                timeout=self._timeout,
            )
            resp.raise_for_status()
            return MemoryEntry.model_validate(resp.json())
        except Exception:  # noqa: BLE001 - escalate still BLOCKS; memory write is best-effort
            return None


# =========================================================================
# Member 1 — Wallet execution module
# =========================================================================
class WalletResult:
    def __init__(self, ok: bool, status: str, safe_tx_hash: Optional[str] = None, error: Optional[str] = None) -> None:
        self.ok = ok
        self.status = status  # executed | failed
        self.safe_tx_hash = safe_tx_hash
        self.error = error


class WalletClient:
    def execute(self, action_id: str, to: Optional[str], amount_usd: float, action_type: str) -> WalletResult:  # pragma: no cover
        raise NotImplementedError

    def agent_status(self) -> Dict[str, Any]:  # pragma: no cover
        raise NotImplementedError


class MockWalletClient(WalletClient):
    """In-memory testnet stand-in. `fail = True` simulates an RPC outage (Part Y)."""

    def __init__(self) -> None:
        self.fail = False
        self.calls: list[Dict[str, Any]] = []

    def execute(self, action_id: str, to: Optional[str], amount_usd: float, action_type: str) -> WalletResult:
        self.calls.append({"action_id": action_id, "to": to, "amount_usd": amount_usd, "action_type": action_type})
        if self.fail:
            return WalletResult(ok=False, status="failed", error="rpc_unavailable")
        return WalletResult(ok=True, status="executed", safe_tx_hash="0x" + gen_id()[:40])

    def agent_status(self) -> Dict[str, Any]:
        return {
            "agent_id": "treasury-agent-01",
            "status": "mock",
            "balances": {"reserve_usd": 500000.0},
            "note": "mock wallet — replace with Member 1 GET /agent/status",
        }


class HttpWalletClient(WalletClient):
    def __init__(self, settings: Settings) -> None:
        self._exec_url = settings.wallet_url.rstrip("/") + settings.wallet_execute_path
        self._status_url = settings.wallet_url.rstrip("/") + settings.wallet_status_path
        self._timeout = settings.http_timeout_s

    def execute(self, action_id: str, to: Optional[str], amount_usd: float, action_type: str) -> WalletResult:
        try:
            resp = httpx.post(
                self._exec_url,
                json={"action_id": action_id, "to": to, "amount_usd": amount_usd, "action_type": action_type},
                timeout=self._timeout,
            )
            resp.raise_for_status()
            body = resp.json()
            return WalletResult(
                ok=body.get("status") == "executed",
                status=body.get("status", "failed"),
                safe_tx_hash=body.get("safe_tx_hash"),
                error=body.get("error"),
            )
        except Exception as exc:  # noqa: BLE001 - Part Y: mark failed, do not retry blindly
            return WalletResult(ok=False, status="failed", error=f"{type(exc).__name__}")

    def agent_status(self) -> Dict[str, Any]:
        try:
            resp = httpx.get(self._status_url, timeout=self._timeout)
            resp.raise_for_status()
            return resp.json()
        except Exception as exc:  # noqa: BLE001
            return {"status": "unavailable", "error": type(exc).__name__}


# =========================================================================
# Member 4 — Mock complaint endpoint
# =========================================================================
class ComplaintClient:
    def file_complaint(self, pattern_id: Optional[str], attacker_identifier: str, evidence: Dict[str, Any]) -> Optional[Dict[str, Any]]:  # pragma: no cover
        raise NotImplementedError


class MockComplaintClient(ComplaintClient):
    def file_complaint(self, pattern_id: Optional[str], attacker_identifier: str, evidence: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        ref = "MOCK-REF-" + gen_id()[:8].upper()
        return {
            "complaint_id": gen_id("cmp_"),
            "pattern_id": pattern_id or "",
            "attacker_identifier": attacker_identifier,
            "evidence": evidence,
            "reference_id": ref,
            "status": "filed_mock",
            "filed_at": now_iso(),
        }


class HttpComplaintClient(ComplaintClient):
    def __init__(self, settings: Settings) -> None:
        self._url = settings.complaint_url.rstrip("/") + settings.complaint_path
        self._timeout = settings.http_timeout_s

    def file_complaint(self, pattern_id: Optional[str], attacker_identifier: str, evidence: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        try:
            resp = httpx.post(
                self._url,
                json={"pattern_id": pattern_id, "attacker_identifier": attacker_identifier, "evidence": evidence},
                timeout=self._timeout,
            )
            resp.raise_for_status()
            return resp.json()
        except Exception:  # noqa: BLE001 - BLOCK still stands; complaint_ref stays None
            return None


# =========================================================================
# Factory
# =========================================================================
def build_clients(settings: Settings):
    risk = MockRiskEngineClient() if settings.risk_mode == "mock" else HttpRiskEngineClient(settings)
    memory = MockMemoryClient() if settings.risk_mode == "mock" else HttpMemoryClient(settings)
    wallet = MockWalletClient() if settings.wallet_mode == "mock" else HttpWalletClient(settings)
    complaint = MockComplaintClient() if settings.complaint_mode == "mock" else HttpComplaintClient(settings)
    return risk, memory, wallet, complaint
