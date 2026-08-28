"""Stage: Risk Aggregator (Part D-10 / Part Q).

Combines the deterministic gate results (identity, policy) with Member 3's risk
signals (memory_match, intent_score, anomaly_score) into a single risk_score.

Ordering is STRUCTURAL and non-negotiable (PS "hard policies cannot be overridden
by AI"): hard-override flags are checked BEFORE intent_score is even looked at.

  hard override (=> risk_score 1.0, verdict BLOCK+ESCALATE):
      - identity check failed
      - policy floor violated
      - known attack pattern (memory match)

  otherwise weighted score:
      risk = w_intent * (1 - intent_score) + w_anomaly * anomaly_score
      a missing signal is treated as `missing_signal_risk` (default 1.0 = maximally
      cautious), never as 0.

  degraded (risk engine unreachable): no weighted score is computed; the decision
  engine forces at least VERIFY (never EXECUTE / CONSTRAIN).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional

from shared.contracts import RiskSignals
from .identity import IdentityResult
from .policy import PolicyResult
from .util import clip01


@dataclass
class Aggregation:
    risk_score: float
    reasons: List[str] = field(default_factory=list)
    hard_override: bool = False
    override_reason: Optional[str] = None
    degraded: bool = False
    degraded_reason: Optional[str] = None
    # echo of the signals actually used, for the risk_assessment record
    identity_ok: bool = True
    policy_violated: bool = False
    memory_match: bool = False
    intent_score: Optional[float] = None
    anomaly_score: Optional[float] = None


def aggregate(
    identity: IdentityResult,
    policy: PolicyResult,
    signals: RiskSignals,
    thresholds: Dict,
) -> Aggregation:
    weights = thresholds.get("weights", {"intent": 0.6, "anomaly": 0.4})
    w_intent = float(weights.get("intent", 0.6))
    w_anomaly = float(weights.get("anomaly", 0.4))
    missing = float(thresholds.get("missing_signal_risk", 1.0))
    degraded_reported = float(thresholds.get("degraded_reported_risk", 0.6))

    reasons: List[str] = []

    # ---- hard overrides (checked first, cannot be undone by any score) ----
    if not identity.authorized:
        reasons.extend(identity.reasons)
        return Aggregation(
            risk_score=1.0, reasons=reasons, hard_override=True,
            override_reason="unauthorized_action", identity_ok=False,
            policy_violated=policy.violated, memory_match=bool(signals.memory_match),
        )

    if policy.violated:
        reasons.extend(policy.reasons)
        return Aggregation(
            risk_score=1.0, reasons=reasons, hard_override=True,
            override_reason="policy_violation:" + ",".join(policy.violated_rules),
            identity_ok=True, policy_violated=True,
            memory_match=bool(signals.memory_match),
        )

    reasons.extend(identity.reasons)
    reasons.extend(policy.reasons)

    if signals.memory_match:
        reasons.append(
            f"memory: known attack pattern matched (similarity {signals.memory_similarity or 1.0:.2f}) — instant block"
        )
        return Aggregation(
            risk_score=1.0, reasons=reasons, hard_override=True,
            override_reason="memory_match", identity_ok=True, policy_violated=False,
            memory_match=True, intent_score=signals.intent_score, anomaly_score=signals.anomaly_score,
        )

    # ---- risk engine unavailable => degraded / fail-safe -----------------
    if not signals.available:
        reasons.append(
            f"risk engine unavailable ({signals.degraded_reason or 'unknown'}) — fail-safe, cannot EXECUTE"
        )
        return Aggregation(
            risk_score=degraded_reported, reasons=reasons, degraded=True,
            degraded_reason=signals.degraded_reason or "risk_engine_unavailable",
            identity_ok=True, policy_violated=False, memory_match=False,
        )

    # ---- weighted aggregation ------------------------------------------------
    if signals.intent_score is None:
        intent_risk = missing
        reasons.append("intent: signal missing — treated as maximally cautious")
    else:
        intent_risk = clip01(1.0 - float(signals.intent_score))
        verdict_word = "consistent" if signals.intent_score >= 0.5 else "inconsistent"
        reasons.append(f"intent: {verdict_word} ({float(signals.intent_score):.2f})")

    if signals.anomaly_score is None:
        anomaly_risk = missing
        reasons.append("anomaly: signal missing — treated as maximally cautious")
    else:
        anomaly_risk = clip01(float(signals.anomaly_score))
        label = "low" if anomaly_risk < 0.3 else ("elevated" if anomaly_risk < 0.7 else "high")
        factor_txt = ("; ".join(signals.anomaly_factors[:3]) if signals.anomaly_factors else "n/a")
        reasons.append(f"anomaly: {label} ({anomaly_risk:.2f}) [{factor_txt}]")

    denom = (w_intent + w_anomaly) or 1.0
    risk = (w_intent * intent_risk + w_anomaly * anomaly_risk) / denom
    risk = clip01(risk)
    reasons.append(f"aggregate: risk_score {risk:.3f} (w_intent={w_intent}, w_anomaly={w_anomaly})")

    return Aggregation(
        risk_score=risk, reasons=reasons, hard_override=False,
        identity_ok=True, policy_violated=False, memory_match=False,
        intent_score=signals.intent_score, anomaly_score=signals.anomaly_score,
    )
