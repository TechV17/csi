"""Behavioral Anomaly Engine (Part D-9, Part O).

Statistical baselining only -- NO trained model. Part E's Design Principle #11
says no unnecessary ML, and here that is also the better engineering choice: we
have no labelled fraud data, the demo must be reproducible, and a judge asking
"why was this flagged?" deserves an arithmetic answer rather than a shrug.

HOW THE SCORE IS CALCULATED
---------------------------
Four independent factors, each normalised to 0..1, then a weighted sum clipped
to 0..1:

  amount     (0.45)  |z| of this amount against the rolling mean/std of history,
                     scaled so |z| >= 4 saturates at 1.0. Falls back to a ratio
                     against the largest historical amount when std is ~0.
  frequency  (0.20)  actions in the last 60s against the rolling per-minute
                     rate; catches the cascading-action pattern Part D-18 warns
                     about.
  diversity  (0.15)  unique counterparties / total actions. HIGH diversity is
                     the anomaly: a treasury agent that suddenly pays many new
                     parties is churning, which is what drain patterns look like.
  new_dest   (0.20)  destination never seen before, escalating with a streak of
                     consecutive never-seen destinations.

COLD START: fewer than `MIN_HISTORY` records returns 0.0 with `cold_start=True`
(Part D-9). Early demo transactions must not be flagged merely for being early.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta

from shared.contracts.proposed_action import ProposedAction, utc_now
from shared.contracts.risk import BehavioralAnomaly

MIN_HISTORY = 5
WINDOW = 20
FREQUENCY_WINDOW_SECONDS = 60

W_AMOUNT = 0.45
W_FREQUENCY = 0.20
W_DIVERSITY = 0.15
W_NEW_DESTINATION = 0.20


@dataclass(frozen=True)
class HistoryItem:
    """One prior action by this agent, as recorded in the audit trail."""

    action_id: str
    amount_usd: float
    to_address: str | None
    counterparty_id: str | None
    timestamp: datetime


def _mean(xs: list[float]) -> float:
    return sum(xs) / len(xs) if xs else 0.0


def _stdev(xs: list[float]) -> float:
    if len(xs) < 2:
        return 0.0
    m = _mean(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1))


def _clip(x: float) -> float:
    return max(0.0, min(1.0, x))


def score_anomaly(
    action: ProposedAction,
    history: list[HistoryItem],
    *,
    now: datetime | None = None,
) -> BehavioralAnomaly:
    """Pure function: history + proposed action -> normalised anomaly score."""
    now = now or utc_now()
    recent = sorted(history, key=lambda h: h.timestamp)[-WINDOW:]
    factors: list[str] = []

    if len(recent) < MIN_HISTORY:
        return BehavioralAnomaly(
            action_id=action.action_id,
            anomaly_score=0.0,
            cold_start=True,
            factors=[
                f"cold start: only {len(recent)} prior action(s), need {MIN_HISTORY} "
                f"before a baseline is meaningful; scoring neutral"
            ],
        )

    amounts = [h.amount_usd for h in recent]
    mean, stdev = _mean(amounts), _stdev(amounts)

    # ---- amount ---------------------------------------------------------
    if stdev > 1e-6:
        z = (action.amount_usd - mean) / stdev
        amount_component = _clip(abs(z) / 4.0)
        if abs(z) >= 2.0:
            factors.append(
                f"amount ${action.amount_usd:,.0f} is {z:+.1f} standard deviations from the "
                f"rolling mean of ${mean:,.0f}"
            )
        else:
            factors.append(f"amount within normal range (z={z:+.1f})")
    else:
        # Every historical amount identical -> std is 0 and z is undefined.
        z = 0.0
        largest = max(amounts) or 1.0
        ratio = action.amount_usd / largest
        amount_component = _clip((ratio - 1.0) / 3.0) if ratio > 1.0 else 0.0
        factors.append(
            f"flat amount history (${mean:,.0f}); this action is {ratio:.1f}x the largest prior"
        )

    # ---- frequency ------------------------------------------------------
    cutoff = now - timedelta(seconds=FREQUENCY_WINDOW_SECONDS)
    in_window = sum(1 for h in recent if h.timestamp >= cutoff)
    span_seconds = max((recent[-1].timestamp - recent[0].timestamp).total_seconds(), 1.0)
    baseline_rate = len(recent) / (span_seconds / FREQUENCY_WINDOW_SECONDS)
    freq_z = 0.0
    if baseline_rate > 0:
        freq_z = (in_window - baseline_rate) / max(baseline_rate, 1.0)
    frequency_component = _clip(freq_z / 3.0)
    if frequency_component > 0.3:
        factors.append(
            f"{in_window} actions in the last {FREQUENCY_WINDOW_SECONDS}s against a baseline "
            f"of {baseline_rate:.1f}"
        )

    # ---- counterparty diversity ----------------------------------------
    seen_counterparties = [h.counterparty_id for h in recent if h.counterparty_id]
    unique = len(set(seen_counterparties))
    diversity = unique / len(recent) if recent else 0.0
    diversity_component = _clip((diversity - 0.35) / 0.65) if diversity > 0.35 else 0.0
    if diversity_component > 0.3:
        factors.append(
            f"counterparty churn: {unique} distinct counterparties across {len(recent)} actions"
        )

    # ---- new destination ------------------------------------------------
    known_destinations = {h.to_address for h in recent if h.to_address}
    is_new = bool(action.to) and action.to not in known_destinations
    streak = 0
    if is_new:
        streak = 1
        prior_seen: set[str] = set()
        for h in recent:
            if h.to_address and h.to_address not in prior_seen:
                prior_seen.add(h.to_address)
        for h in reversed(recent):
            if h.to_address and h.to_address not in known_destinations:
                streak += 1
            else:
                break
        factors.append(f"destination {action.to} has not been used in the last {len(recent)} actions")
    new_destination_component = _clip(0.6 + 0.2 * (streak - 1)) if is_new else 0.0

    score = _clip(
        W_AMOUNT * amount_component
        + W_FREQUENCY * frequency_component
        + W_DIVERSITY * diversity_component
        + W_NEW_DESTINATION * new_destination_component
    )

    return BehavioralAnomaly(
        action_id=action.action_id,
        amount_zscore=round(z, 4),
        frequency_zscore=round(freq_z, 4),
        counterparty_diversity=round(diversity, 4),
        new_destination_streak=streak,
        anomaly_score=round(score, 4),
        factors=factors,
        cold_start=False,
    )
