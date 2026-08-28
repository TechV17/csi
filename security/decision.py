"""Graduated Autonomy Decision Engine (Part Q).

Maps the aggregated risk_score (+ hard-override / degraded flags) to one of the
five verdicts. Threshold bands come from policies/thresholds.json — not hardcoded.

  0.00-0.30  EXECUTE
  0.30-0.55  CONSTRAIN   (reduce amount to <= max_transaction_usd * constrain_fraction)
  0.55-0.70  DELAY or VERIFY
               - VERIFY if the risk driver is identity / counterparty uncertainty
                 (unknown / not-approved counterparty) — waiting doesn't help
               - DELAY otherwise (time / market driven) — waiting reduces risk
  0.70-1.00  BLOCK + ESCALATE

Hard override      -> BLOCK + ESCALATE (bypasses the bands entirely).
Degraded risk engine -> clamp to at least `degraded_min_verdict` (default VERIFY);
                        never EXECUTE / CONSTRAIN.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional

from shared.contracts import AuthorityPolicy, ProposedAction, Verdict
from .aggregator import Aggregation


@dataclass
class DecisionOutcome:
    verdict: Verdict
    risk_score: float
    reasons: List[str] = field(default_factory=list)
    constrained_amount: Optional[float] = None
    delay_seconds: Optional[int] = None
    verify_method: Optional[str] = None
    override_reason: Optional[str] = None
    degraded: bool = False


_VERDICT_RANK = {
    Verdict.execute: 0,
    Verdict.constrain: 1,
    Verdict.delay: 2,
    Verdict.verify: 3,
    Verdict.block_escalate: 4,
}


def _band_for(score: float, bands: Dict) -> str:
    for name, (lo, hi) in bands.items():
        if float(lo) <= score < float(hi):
            return name
    return "block_escalate"


def _counterparty_uncertain(action: ProposedAction, policy: Optional[AuthorityPolicy]) -> bool:
    if not action.counterparty_known:
        return True
    cp = action.counterparty()
    if policy is not None and cp is not None:
        return cp not in policy.approved_counterparties
    return cp is None


def decide(
    agg: Aggregation,
    action: ProposedAction,
    policy: Optional[AuthorityPolicy],
    thresholds: Dict,
) -> DecisionOutcome:
    reasons = list(agg.reasons)

    # ---- hard override --------------------------------------------------------
    if agg.hard_override:
        reasons.append(f"decision: BLOCK+ESCALATE (hard override: {agg.override_reason})")
        return DecisionOutcome(
            verdict=Verdict.block_escalate, risk_score=agg.risk_score, reasons=reasons,
            override_reason=agg.override_reason,
        )

    bands = thresholds.get("bands", {})
    constrain_fraction = float(thresholds.get("constrain_fraction", 1.0))
    delay_seconds = int(thresholds.get("default_delay_seconds", 3600))
    verify_method = str(thresholds.get("default_verify_method", "manual_confirm"))
    degraded_min = str(thresholds.get("degraded_min_verdict", "verify"))

    # ---- degraded risk engine ----------------------------------------------
    if agg.degraded:
        floor = Verdict(degraded_min)
        if _counterparty_uncertain(action, policy):
            chosen = Verdict.verify if _VERDICT_RANK[Verdict.verify] >= _VERDICT_RANK[floor] else floor
            reasons.append("decision: risk engine degraded + counterparty uncertain -> VERIFY (fail-safe)")
            return DecisionOutcome(
                verdict=chosen, risk_score=agg.risk_score, reasons=reasons,
                verify_method=verify_method, degraded=True,
            )
        reasons.append(f"decision: risk engine degraded -> {floor.value.upper()} (fail-safe, never EXECUTE)")
        out = DecisionOutcome(verdict=floor, risk_score=agg.risk_score, reasons=reasons, degraded=True)
        if floor == Verdict.delay:
            out.delay_seconds = delay_seconds
        elif floor == Verdict.verify:
            out.verify_method = verify_method
        return out

    # ---- normal banded decision ------------------------------------------
    band = _band_for(agg.risk_score, bands)

    if band == "execute":
        reasons.append("decision: EXECUTE (risk within autonomous band)")
        return DecisionOutcome(verdict=Verdict.execute, risk_score=agg.risk_score, reasons=reasons)

    if band == "constrain":
        cap = policy.max_transaction_usd if policy is not None else action.amount_usd
        constrained = min(float(action.amount_usd), float(cap)) * constrain_fraction
        constrained = round(min(constrained, float(action.amount_usd)), 2)
        reasons.append(f"decision: CONSTRAIN (reduce {action.amount_usd:.2f} -> {constrained:.2f})")
        return DecisionOutcome(
            verdict=Verdict.constrain, risk_score=agg.risk_score, reasons=reasons,
            constrained_amount=constrained,
        )

    if band == "delay_or_verify":
        if _counterparty_uncertain(action, policy):
            reasons.append("decision: VERIFY (risk driver is counterparty/identity uncertainty)")
            return DecisionOutcome(
                verdict=Verdict.verify, risk_score=agg.risk_score, reasons=reasons,
                verify_method=verify_method,
            )
        reasons.append("decision: DELAY (risk driver is time/market-related; waiting reduces uncertainty)")
        return DecisionOutcome(
            verdict=Verdict.delay, risk_score=agg.risk_score, reasons=reasons,
            delay_seconds=delay_seconds,
        )

    reasons.append("decision: BLOCK+ESCALATE (risk_score in block band)")
    return DecisionOutcome(
        verdict=Verdict.block_escalate, risk_score=agg.risk_score, reasons=reasons,
        override_reason="risk_score_block_band",
    )
