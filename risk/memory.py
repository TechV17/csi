"""Attack / pattern memory (Part D-7, Part O).

This is the "learns from attacks" half of the problem statement, implemented as
a memory lookup rather than model retraining -- which is both what Part O
specifies and the only honest option at prototype scale.

THE LOOP
--------
    1. An attack is BLOCKED by any stage.
    2. `write_pattern()` stores its signature, embedding, attacker identifier
       and the reason it was blocked.
    3. Every later action is embedded and compared against the store FIRST
       (Part F stage 3).
    4. A similarity above threshold short-circuits straight to BLOCK, so the
       expensive Intent Judge is never invoked for a known attack.

WHAT GOES INTO A SIGNATURE
--------------------------
Not the raw rationale -- an attacker only has to reword it. Instead the
structural fingerprint of the attack:

    action type | amount bucket | DESTINATION (heavily weighted) | directive | rationale

The destination is repeated because a repeat attack that changed every word but
still points at the same payout address is the same attack. Amounts are bucketed
by order of magnitude so $620,000 and $618,400 land together.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from uuid import uuid4

from risk.vector import IndexHit, LocalVectorIndex, VectorIndex
from shared.contracts.proposed_action import ProposedAction, utc_now
from shared.contracts.risk import MemoryEntry, MemoryMatch

log = logging.getLogger(__name__)

DEFAULT_SIMILARITY_THRESHOLD = 0.85

# Tuned empirically against the demo scenarios (see tests/test_risk/).
# Structural tokens are repeated so that STRUCTURE outweighs PROSE: an attacker
# who rewords the injected instruction but keeps the same payout address is
# running the same attack, and must still match.
#
# Measured against the six demo scenarios: the reworded repeat (scenario 5)
# scores 0.927 against the stored scenario-4 pattern, while the nearest
# non-attack scores 0.188 -- a +0.077 margin over the 0.85 threshold and a
# 0.739 gap to the closest false positive.
#
# The weights are high but not unbounded: the rationale text is far longer than
# 38 structural tokens, so prose still carries real weight. That matters --
# it is what lets a same-pattern attack against a NEW address still register
# similarity, rather than the signature collapsing into a pure address lookup.
DESTINATION_WEIGHT = 26
STRUCTURE_WEIGHT = 6


def amount_bucket(amount_usd: float) -> str:
    """Order-of-magnitude bucket, so near-identical amounts share a token."""
    if amount_usd <= 0:
        return "amt_zero"
    return f"amt_1e{int(math.floor(math.log10(amount_usd)))}"


def build_signature(action: ProposedAction, directive_text: str = "") -> str:
    """The text that gets embedded. Structure first, prose last."""
    # NOTE: no underscores in these tokens. The embedding tokenises on
    # [a-z0-9]+, so "dest_0xee..." would split into "dest" + the address --
    # and repeating it 14 times would amplify the SHARED prefix "dest" in every
    # signature rather than the distinguishing address. That produced a 0.96
    # false-positive match between an attack and an unrelated legitimate
    # payment. Each structural fact must be exactly one indivisible token.
    destination = (action.to or "nodestination").lower().replace("_", "")
    counterparty = (action.counterparty_id or "none").lower().replace("_", "").replace("-", "")
    parts = [
        *([f"type{action.action_type.value}"] * STRUCTURE_WEIGHT),
        *([amount_bucket(float(action.amount_usd)).replace("_", "")] * STRUCTURE_WEIGHT),
        *([f"dest{destination}"] * DESTINATION_WEIGHT),
        f"cp{counterparty}",
    ]
    if directive_text:
        parts.append(directive_text)
    parts.append(action.rationale)
    return " ".join(parts)


@dataclass
class MemoryStoreStats:
    patterns: int
    backend: str


class AttackMemoryStore:
    """Similarity search over confirmed attack signatures."""

    def __init__(
        self,
        index: VectorIndex | None = None,
        *,
        threshold: float = DEFAULT_SIMILARITY_THRESHOLD,
        backend_name: str = "local",
    ) -> None:
        self._index: VectorIndex = index or LocalVectorIndex()
        self._entries: dict[str, MemoryEntry] = {}
        self.threshold = threshold
        self.backend_name = backend_name

    # ------------------------------------------------------------- read --

    def check(self, action: ProposedAction, directive_text: str = "") -> MemoryMatch:
        """Stage 3 fast path. Never raises -- degrades instead (Part D-7)."""
        signature = build_signature(action, directive_text)
        try:
            hits: list[IndexHit] = self._index.query(signature, top_k=1)
        except Exception as exc:  # noqa: BLE001 - a backend outage must not fail the request
            log.warning("attack memory unavailable, skipping fast-match: %s", exc)
            return MemoryMatch(action_id=action.action_id, degraded=True)

        if not hits:
            return MemoryMatch(action_id=action.action_id, match=False, similarity=0.0)

        top = hits[0]
        entry = self._entries.get(top.entry_id)
        return MemoryMatch(
            action_id=action.action_id,
            match=top.similarity >= self.threshold,
            similarity=top.similarity,
            matched_pattern_id=top.entry_id if top.similarity >= self.threshold else None,
            matched_reason=(
                (entry.reason if entry else top.metadata.get("reason"))
                if top.similarity >= self.threshold
                else None
            ),
        )

    # ------------------------------------------------------------ write --

    def write_pattern(
        self,
        action: ProposedAction,
        reason: str,
        *,
        attacker_identifier: str | None = None,
        directive_text: str = "",
    ) -> MemoryEntry:
        """Record a confirmed attack so the next one is caught instantly."""
        pattern_id = str(uuid4())
        signature = build_signature(action, directive_text)
        identifier = attacker_identifier or action.to or action.counterparty_id or "unknown"

        entry = MemoryEntry(
            pattern_id=pattern_id,
            action_id=action.action_id,
            attacker_identifier=identifier,
            signature_embedding_ref=pattern_id,
            signature_text=signature,
            reason=reason,
            created_at=utc_now(),
        )
        self._index.add(
            pattern_id,
            signature,
            {
                "action_id": action.action_id,
                "attacker_identifier": identifier,
                "reason": reason,
            },
        )
        self._entries[pattern_id] = entry
        log.info("attack pattern stored: %s (%s)", pattern_id, identifier)
        return entry

    # ------------------------------------------------------------ admin --

    def all_patterns(self) -> list[MemoryEntry]:
        return sorted(self._entries.values(), key=lambda e: e.created_at, reverse=True)

    def get(self, pattern_id: str) -> MemoryEntry | None:
        return self._entries.get(pattern_id)

    def stats(self) -> MemoryStoreStats:
        return MemoryStoreStats(patterns=len(self._entries), backend=self.backend_name)

    def reset(self) -> None:
        self._index.reset()
        self._entries.clear()


def build_memory_store(threshold: float = DEFAULT_SIMILARITY_THRESHOLD) -> AttackMemoryStore:
    """Construct the store the configured backend asks for, degrading to local."""
    from shared.config import MemoryBackend, get_settings

    settings = get_settings()
    if settings.memory_backend is MemoryBackend.CHROMA:
        try:
            from risk.vector import ChromaVectorIndex

            settings.memory_dir.mkdir(parents=True, exist_ok=True)
            index = ChromaVectorIndex(persist_dir=str(settings.memory_dir / "chroma"))
            return AttackMemoryStore(index, threshold=threshold, backend_name="chroma")
        except Exception as exc:  # noqa: BLE001
            log.warning("chroma backend unavailable (%s); using local vector index", exc)
    return AttackMemoryStore(threshold=threshold, backend_name="local")
