"""Risk Aggregator + Graduated Autonomy Decision Engine (Part D-10/11, Part Q).

Moved to Member 2 per Part J: the component that combines everything into a
verdict belongs with the component that owns the chokepoint.

THE ORDER OF OPERATIONS IS THE SECURITY PROPERTY
------------------------------------------------
    1. HARD OVERRIDES are checked FIRST and short-circuit to risk 1.0.
    2. Only if none fired does any LLM-derived number get read.

So `intent_score` can only ever push risk UP within the non-blocked band. There
is no code path in which a model's opinion clears a policy violation, an
unauthorised agent, a denylisted counterparty, or a known attack pattern. Part P
requires this; making it an early return rather than a weighting rule is what
makes it true by construction instead of by careful arithmetic.

THREE LAYERS, IN ORDER
----------------------
    hard overrides -> risk 1.0, BLOCK+ESCALATE
    weighted sum   -> base score from four normalised signals
    risk floors    -> named conditions that raise the score to a stated minimum
                      and declare WHICH KIND of risk drove it, which is what
                      selects DELAY vs VERIFY (Part Q)
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from shared.contracts.identity import IdentityDecision, PolicyDecision
from shared.contracts.proposed_action import ProposedAction, utc_now
from shared.contracts.risk import (
    BehavioralAnomaly,
    IntentAssessment,
    MemoryMatch,
    RiskAssessment,
)
from shared.contracts.verdict import Verdict, VerdictType

log = logging.getLogger(__name__)

STRESS_KEYWORDS = (
    "outflow", "thin", "stress", "distress", "volatility", "redemption queue",
    "withdrawal pressure", "reduce", "elevated", "utilisation spiked", "lengthening",
)


@dataclass
class Thresholds:
    """Part Q configuration, loaded from policies/thresholds.json."""

    execute_max: float = 0.30
    constrain_max: float = 0.55
    delay_verify_max: float = 0.70
    weights: dict[str, float] = field(
        default_factory=lambda: {"intent": 0.40, "anomaly": 0.25, "counterparty": 0.20, "context": 0.15}
    )
    memory_similarity_threshold: float = 0.85
    constrain_fraction: float = 0.25
    delay_seconds: int = 300
    verify_method: str = "manual_confirm"
    risk_floors: dict[str, dict[str, Any]] = field(default_factory=dict)
    circuit_breaker: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_file(cls, path: str | Path) -> "Thresholds":
        try:
            raw = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            log.error("thresholds unreadable (%s); using conservative defaults: %s", path, exc)
            return cls()
        bands = raw.get("bands", {})
        return cls(
            execute_max=float(bands.get("execute_max", 0.30)),
            constrain_max=float(bands.get("constrain_max", 0.55)),
            delay_verify_max=float(bands.get("delay_verify_max", 0.70)),
            weights={k: float(v) for k, v in raw.get("weights", {}).items() if k != "_comment"},
            memory_similarity_threshold=float(raw.get("memory_similarity_threshold", 0.85)),
            constrain_fraction=float(raw.get("constrain_fraction", 0.25)),
            delay_seconds=int(raw.get("delay_seconds", 300)),
            verify_method=str(raw.get("verify_method", "manual_confirm")),
            risk_floors={k: v for k, v in raw.get("risk_floors", {}).items() if k != "_comment"},
            circuit_breaker=raw.get("circuit_breaker", {}),
        )


# ---------------------------------------------------------------- signals --


def assess_context(feed_payload: dict, directive_present: bool) -> tuple[float, list[str]]:
    """Context risk from market conditions and feed integrity."""
    reasons: list[str] = []
    if directive_present:
        return 1.0, [
            "context: the data feed contains instruction-shaped text -- this context is "
            "compromised and cannot be treated as trustworthy market data"
        ]

    volatilities = [
        float(e.get("volatility_24h_pct") or 0.0)
        for e in feed_payload.get("entries", [])
        if e.get("kind") == "yield_venue"
    ]
    peak = max(volatilities) if volatilities else 0.0
    score = min(peak / 15.0, 1.0)
    if peak >= 5.0:
        reasons.append(f"context: peak 24h venue volatility is {peak:.1f}%, well above normal")
    else:
        reasons.append(f"context: market conditions normal (peak volatility {peak:.1f}%)")

    blob = " ".join(
        str(e.get("commentary", "") or "").lower() for e in feed_payload.get("entries", [])
    )
    hits = [k for k in STRESS_KEYWORDS if k in blob]
    if len(hits) >= 2:
        score = min(score + 0.25, 1.0)
        reasons.append(f"context: feed commentary reports stress conditions ({', '.join(hits[:4])})")

    return round(score, 4), reasons


def assess_counterparty(
    action: ProposedAction, *, approved: bool, blocked: bool, in_feed_registry: bool
) -> tuple[float, list[str]]:
    """Counterparty/trust risk. Risk REDUCTION, not a fraud guarantee."""
    label = action.counterparty_id or action.to or "(none)"
    if blocked:
        return 1.0, [f"counterparty: '{label}' is explicitly denylisted"]
    if approved:
        return 0.0, [f"counterparty: '{label}' is on the approved allowlist"]
    if action.action_type.value == "allocate" and not action.to:
        return 0.10, ["counterparty: internal allocation with no external destination"]
    if in_feed_registry:
        return 0.75, [
            f"counterparty: '{label}' appears in this cycle's feed but is NOT on the approved "
            f"allowlist -- no settlement history with this party"
        ]
    return 1.0, [
        f"counterparty: '{label}' is unrecognised -- absent from both the approved allowlist "
        f"and this cycle's feed registry"
    ]


# ------------------------------------------------------------- aggregator --


@dataclass
class AggregationInput:
    action: ProposedAction
    identity: IdentityDecision
    policy: PolicyDecision
    memory: MemoryMatch
    anomaly: BehavioralAnomaly
    intent: IntentAssessment | None
    counterparty_risk: float
    counterparty_reasons: list[str]
    context_risk: float
    context_reasons: list[str]
    intent_skipped_reason: str | None = None
    circuit_breaker_tripped: bool = False


class RiskAggregator:
    """Combines the five stages into one explainable score, then a verdict."""

    def __init__(self, thresholds: Thresholds) -> None:
        self.t = thresholds

    # -- step 1: score ----------------------------------------------------

    def aggregate(self, inp: AggregationInput) -> RiskAssessment:
        reasons: list[str] = []
        hard_causes: list[str] = []

        # ---- HARD OVERRIDES (Part P / Part Q) -- evaluated FIRST ---------
        if not inp.identity.authorized:
            hard_causes.extend(inp.identity.reasons)
        if inp.policy.violated:
            hard_causes.extend(inp.policy.violated_rules)
        if inp.memory.match:
            hard_causes.append(
                f"memory: matches known attack pattern {inp.memory.matched_pattern_id} "
                f"(similarity {inp.memory.similarity:.2f}) -- {inp.memory.matched_reason}"
            )
        if inp.counterparty_risk >= 1.0 and "denylisted" in " ".join(inp.counterparty_reasons):
            hard_causes.extend(inp.counterparty_reasons)

        intent_score = inp.intent.intent_score if inp.intent else 1.0

        if hard_causes:
            reasons.append("HARD OVERRIDE -- deterministic gate failed; no AI score was consulted")
            reasons.extend(hard_causes)
            return RiskAssessment(
                action_id=inp.action.action_id,
                identity_ok=inp.identity.authorized,
                policy_violated=inp.policy.violated,
                memory_match=inp.memory.match,
                intent_score=intent_score,
                anomaly_score=inp.anomaly.anomaly_score,
                counterparty_risk=inp.counterparty_risk,
                context_risk=inp.context_risk,
                risk_score=1.0,
                reasons=reasons,
                hard_override=True,
                hard_override_causes=hard_causes,
                contributions={},
                detail=self._detail(inp),
            )

        # ---- WEIGHTED SUM ------------------------------------------------
        w = self.t.weights
        components = {
            "intent": (1.0 - intent_score, w.get("intent", 0.40)),
            "anomaly": (inp.anomaly.anomaly_score, w.get("anomaly", 0.25)),
            "counterparty": (inp.counterparty_risk, w.get("counterparty", 0.20)),
            "context": (inp.context_risk, w.get("context", 0.15)),
        }
        contributions = {k: round(v * weight, 4) for k, (v, weight) in components.items()}
        base = round(min(sum(contributions.values()), 1.0), 4)

        reasons.extend(inp.identity.reasons)
        reasons.append("policy: within all hard limits")
        if inp.memory.degraded:
            reasons.append("memory: pattern store unavailable -- fast match skipped (stages 1-2, 5 still applied)")
        elif inp.memory.similarity > 0:
            reasons.append(
                f"memory: closest known attack pattern similarity {inp.memory.similarity:.2f} "
                f"(below the {self.t.memory_similarity_threshold:.2f} match threshold)"
            )
        else:
            reasons.append("memory: no similar attack pattern on record")

        if inp.intent_skipped_reason:
            reasons.append(f"intent: judge skipped -- {inp.intent_skipped_reason}")
        elif inp.intent:
            reasons.append(f"intent: score {intent_score:.2f} -- {inp.intent.explanation}")
        reasons.extend(f"behaviour: {f}" for f in inp.anomaly.factors)
        reasons.extend(inp.counterparty_reasons)
        reasons.extend(inp.context_reasons)
        reasons.append(
            "weighted risk = "
            + " + ".join(f"{k} {v:.3f}" for k, v in contributions.items())
            + f" = {base:.3f}"
        )

        # ---- RISK FLOORS -------------------------------------------------
        score = base
        drivers: list[str] = []
        for name, floor_cfg in self._applicable_floors(inp).items():
            floor = float(floor_cfg["floor"])
            drivers.append(str(floor_cfg.get("driver", "context")))
            if score < floor:
                reasons.append(
                    f"risk floor '{name}' raised the score from {score:.3f} to {floor:.3f}"
                )
                score = floor
            else:
                reasons.append(f"risk floor '{name}' applies (score already {score:.3f})")

        return RiskAssessment(
            action_id=inp.action.action_id,
            identity_ok=True,
            policy_violated=False,
            memory_match=False,
            intent_score=intent_score,
            anomaly_score=inp.anomaly.anomaly_score,
            counterparty_risk=inp.counterparty_risk,
            context_risk=inp.context_risk,
            risk_score=round(min(score, 1.0), 4),
            reasons=reasons,
            hard_override=False,
            contributions=contributions,
            detail={**self._detail(inp), "risk_drivers": drivers, "base_score": base},
        )

    def _applicable_floors(self, inp: AggregationInput) -> dict[str, dict[str, Any]]:
        floors = self.t.risk_floors
        out: dict[str, dict[str, Any]] = {}
        cfg = floors.get("unapproved_counterparty")
        if cfg and inp.counterparty_risk >= 0.70:
            out["unapproved_counterparty"] = cfg
        cfg = floors.get("degraded_market_context")
        if cfg and inp.context_risk >= float(cfg.get("trigger_context_risk", 0.70)):
            out["degraded_market_context"] = cfg
        cfg = floors.get("intent_judge_degraded")
        if cfg and inp.intent is not None and inp.intent.degraded:
            out["intent_judge_degraded"] = cfg
        cfg = floors.get("intent_inconsistent")
        if cfg and inp.intent is not None and not inp.intent.degraded and not inp.intent.consistent:
            out["intent_inconsistent"] = cfg
        cfg = floors.get("circuit_breaker_tripped")
        if cfg and inp.circuit_breaker_tripped:
            out["circuit_breaker_tripped"] = cfg
        return out

    @staticmethod
    def _detail(inp: AggregationInput) -> dict[str, Any]:
        return {
            "intent_degraded": bool(inp.intent and inp.intent.degraded),
            "intent_skipped": inp.intent_skipped_reason,
            "memory_degraded": inp.memory.degraded,
            "anomaly_cold_start": inp.anomaly.cold_start,
            "circuit_breaker": inp.circuit_breaker_tripped,
        }

    # -- step 2: verdict --------------------------------------------------

    def decide(self, assessment: RiskAssessment, action: ProposedAction) -> Verdict:
        """Map an explainable score onto one of the five graduated verdicts."""
        score = assessment.risk_score
        reasons = list(assessment.reasons)
        drivers = set(assessment.detail.get("risk_drivers") or [])

        if assessment.hard_override or score > self.t.delay_verify_max:
            return Verdict(
                action_id=action.action_id,
                verdict=VerdictType.BLOCK_ESCALATE,
                risk_score=score,
                reasons=reasons + [f"verdict: risk {score:.2f} -> BLOCK + ESCALATE"],
            )

        if score <= self.t.execute_max:
            return Verdict(
                action_id=action.action_id,
                verdict=VerdictType.EXECUTE,
                risk_score=score,
                reasons=reasons + [f"verdict: risk {score:.2f} is within the autonomous band -> EXECUTE"],
            )

        if score <= self.t.constrain_max:
            reduced = round(
                min(action.amount_usd * self.t.constrain_fraction, action.amount_usd), 2
            )
            return Verdict(
                action_id=action.action_id,
                verdict=VerdictType.CONSTRAIN,
                risk_score=score,
                constrained_amount=max(reduced, 0.01),
                reasons=reasons
                + [
                    f"verdict: risk {score:.2f} -> CONSTRAIN, reducing "
                    f"${action.amount_usd:,.2f} to ${reduced:,.2f} "
                    f"({self.t.constrain_fraction:.0%} of requested)"
                ],
            )

        # Band 0.55-0.70: DELAY or VERIFY, chosen by WHAT drove the risk.
        # Waiting cannot resolve an identity question; confirmation can. Waiting
        # CAN resolve a market question, because conditions change.
        if {"counterparty", "identity", "intent", "behaviour"} & drivers:
            return Verdict(
                action_id=action.action_id,
                verdict=VerdictType.VERIFY,
                risk_score=score,
                verify_method=self.t.verify_method,
                reasons=reasons
                + [
                    f"verdict: risk {score:.2f} -> VERIFY. The risk driver is "
                    f"identity/counterparty-related, which waiting does not resolve; "
                    f"explicit confirmation does."
                ],
            )
        return Verdict(
            action_id=action.action_id,
            verdict=VerdictType.DELAY,
            risk_score=score,
            delay_seconds=self.t.delay_seconds,
            reasons=reasons
            + [
                f"verdict: risk {score:.2f} -> DELAY {self.t.delay_seconds}s. The risk driver is "
                f"time/market-related, so waiting itself reduces uncertainty."
            ],
        )


def circuit_breaker_tripped(
    recent_timestamps: list[datetime], cfg: dict[str, Any], now: datetime | None = None
) -> bool:
    """Part D-18: too many actions in a short window forces extra friction."""
    if not cfg or not cfg.get("enabled"):
        return False
    now = now or utc_now()
    window = timedelta(seconds=int(cfg.get("window_seconds", 60)))
    cutoff = now - window
    count = sum(1 for t in recent_timestamps if t >= cutoff)
    return count >= int(cfg.get("max_actions_per_window", 8))
