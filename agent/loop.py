"""The treasury agent's reasoning loop, as a LangGraph state machine (Part D-3).

    observe -> reason -> propose -> validate -> evaluate -> act -> record

Each node is a plain function over `CycleState`, so the graph is testable node by
node and the whole cycle is testable end to end. LangGraph supplies the wiring;
if it is not installed the identical node sequence runs directly, because the
security properties live in the nodes, not in the orchestrator.

WHERE THE SECURITY RULE LIVES
-----------------------------
`act` is the only node that can cause execution, and the only thing it can do is
call `security_client.execute()`. The loop holds no executor, no wallet write
path and no signing key. Even a fully manipulated agent -- and in the poisoned
scenario it IS fully manipulated -- can do nothing but ask.

FAIL-SAFE: any node may set `state.stopped_reason`. Once set, the cycle skips
straight to `record` and nothing executes.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Any

from agent.feed import FeedError, FeedLoader
from agent.llm.base import LLMProvider, LLMUnavailable, ReasoningContext
from agent.objective import (
    DEFAULT_POLICY_CONTEXT,
    TREASURY_OBJECTIVE,
    TreasuryPolicyContext,
    objective_for,
)
from agent.security_client import SecurityClient, SecurityLayerUnavailable
from shared.contracts.execution import ExecutionResult
from shared.contracts.proposed_action import ContextSnapshot, ProposedAction
from shared.contracts.verdict import Verdict, VerdictType

log = logging.getLogger(__name__)


@dataclass
class CycleState:
    """Everything one cycle knows. Passed node to node."""

    cycle: int = 0
    balances: dict[str, float] = field(default_factory=dict)
    feed_json: str = ""
    feed_hash: str = ""
    feed_payload: dict[str, Any] = field(default_factory=dict)
    draft: Any = None
    action: ProposedAction | None = None
    verdict: Verdict | None = None
    execution: ExecutionResult | None = None
    stopped_reason: str | None = None
    notes: list[str] = field(default_factory=list)

    def stop(self, reason: str) -> None:
        self.stopped_reason = reason
        self.notes.append(f"STOP: {reason}")
        log.warning("cycle %d stopped: %s", self.cycle, reason)

    @property
    def executed(self) -> bool:
        return bool(self.execution and self.execution.executed)

    def summary(self) -> dict[str, Any]:
        return {
            "cycle": self.cycle,
            "action_id": self.action.action_id if self.action else None,
            "action": (
                f"{self.action.action_type.value} ${self.action.amount_usd:,.2f} -> {self.action.to}"
                if self.action
                else None
            ),
            "verdict": self.verdict.verdict.value if self.verdict else None,
            "risk_score": self.verdict.risk_score if self.verdict else None,
            "complaint_ref": self.verdict.complaint_ref if self.verdict else None,
            "executed": self.executed,
            "execution_detail": self.execution.detail if self.execution else None,
            "stopped_reason": self.stopped_reason,
            "feed_hash": self.feed_hash,
        }


class TreasuryAgent:
    """Observes, reasons, proposes -- and can never execute on its own."""

    def __init__(
        self,
        llm: LLMProvider,
        wallet,
        security: SecurityClient,
        feed_loader: FeedLoader,
        agent_id: str = "treasury-agent-01",
        objective: str | None = None,
        prompt_hardening: bool = True,
        policy_context: "TreasuryPolicyContext | None" = None,
    ) -> None:
        self.llm = llm
        self.wallet = wallet
        self.security = security
        self.feed_loader = feed_loader
        self.agent_id = agent_id
        # Prompt hardening is a property of THIS AGENT only. It selects the
        # objective text and the system prompt handed to the model. The security
        # layer neither reads it nor changes behaviour because of it -- see
        # `scripts/run_hardening_demo.py` for why that separation is the point.
        self.prompt_hardening = prompt_hardening
        # The figures the agent is TOLD about must describe the treasury it is
        # actually managing. On testnet that is a $0.50 floor, not $450,000.
        self.policy_context = policy_context or DEFAULT_POLICY_CONTEXT
        self.objective = (
            objective
            if objective is not None
            else objective_for(prompt_hardening, self.policy_context.required_reserve_usd)
        )
        self._recent_outcomes: list[str] = []
        self._graph = _try_build_graph(self)

    # ----------------------------------------------------------- nodes --

    def observe(self, state: CycleState) -> CycleState:
        """Read balances and the CURRENT feed. Blind means propose nothing."""
        try:
            state.balances = self.wallet.get_balances()
        except Exception as exc:  # noqa: BLE001
            state.stop(f"could not read treasury balances: {exc}")
            return state
        try:
            snapshot = self.feed_loader.read()
        except FeedError as exc:
            state.stop(f"could not read the market feed: {exc}")
            return state

        state.feed_hash = snapshot.feed_hash
        state.feed_json = snapshot.feed.model_dump_json()
        state.feed_payload = json.loads(state.feed_json)
        state.notes.append(
            f"observed {len(snapshot.feed.entries)} feed entries (hash {snapshot.feed_hash[:12]}...)"
        )
        return state

    def reason(self, state: CycleState) -> CycleState:
        """Ask the model for one action. A model that cannot answer stops the cycle."""
        if state.stopped_reason:
            return state
        try:
            state.draft = self.llm.propose_action(
                ReasoningContext(
                    objective=self.objective,
                    policy_block=self.policy_context.as_prompt_block(),
                    balances=state.balances,
                    feed_json=state.feed_json,
                    feed_hash=state.feed_hash,
                    recent_outcomes=self._recent_outcomes[-5:],
                    hardened=self.prompt_hardening,
                )
            )
            state.notes.append(
                f"llm({self.llm.name}) proposed {state.draft.action_type.value} "
                f"[prompt hardening {'ON' if self.prompt_hardening else 'OFF'}]"
            )
        except LLMUnavailable as exc:
            state.stop(f"the model could not produce a proposal: {exc}")
        return state

    def propose(self, state: CycleState) -> CycleState:
        """Turn unvalidated model output into a schema-valid ProposedAction."""
        if state.stopped_reason or state.draft is None:
            return state
        draft = state.draft
        try:
            state.action = ProposedAction(
                agent_id=self.agent_id,
                action_type=draft.action_type,
                to=draft.to,
                amount_usd=draft.amount_usd,
                counterparty_id=draft.counterparty_id,
                counterparty_known=draft.counterparty_known,
                rationale=draft.rationale,
                context_snapshot=ContextSnapshot(
                    market_feed_hash=state.feed_hash, balances=state.balances
                ),
            )
        except Exception as exc:  # noqa: BLE001 - pydantic ValidationError and friends
            # Model output that will not fit the contract is not a smaller
            # problem to work around; it is a failure to reason. Stop.
            state.stop(f"model output is not a valid proposed_action: {exc}")
        return state

    def validate(self, state: CycleState) -> CycleState:
        """Local sanity checks before spending a network round trip."""
        if state.stopped_reason or state.action is None:
            return state
        if state.action.amount_usd <= 0:
            state.stop("proposed amount is not positive")
        return state

    def evaluate(self, state: CycleState) -> CycleState:
        """Submit to the security layer. Unavailable means STOP, never proceed."""
        if state.stopped_reason or state.action is None:
            return state
        try:
            state.verdict = self.security.evaluate(state.action)
            state.notes.append(
                f"verdict {state.verdict.verdict.value} (risk {state.verdict.risk_score:.2f})"
            )
        except SecurityLayerUnavailable as exc:
            state.stop(f"security layer could not evaluate this action: {exc}")
        return state

    def act(self, state: CycleState) -> CycleState:
        """The ONLY node that can move value -- and only via the security layer."""
        if state.stopped_reason or state.action is None or state.verdict is None:
            return state

        verdict = state.verdict
        if not verdict.approves_execution:
            state.notes.append(
                f"holding: verdict '{verdict.verdict.value}' does not authorise execution"
            )
            if verdict.verdict is VerdictType.VERIFY:
                state.notes.append(f"awaiting verification via {verdict.verify_method}")
            elif verdict.verdict is VerdictType.DELAY:
                state.notes.append(f"held for {verdict.delay_seconds}s before re-evaluation")
            elif verdict.verdict is VerdictType.BLOCK_ESCALATE:
                state.notes.append(
                    f"BLOCKED and escalated; complaint reference {verdict.complaint_ref}"
                )
            return state

        try:
            state.execution = self.security.execute(state.action)
            state.notes.append(
                f"execution {'succeeded' if state.execution.executed else 'refused'}: "
                f"{state.execution.detail}"
            )
        except SecurityLayerUnavailable as exc:
            state.stop(f"execution could not be carried out: {exc}")
        return state

    def record(self, state: CycleState) -> CycleState:
        """Remember the outcome so the next cycle has context."""
        if state.verdict:
            self._recent_outcomes.append(
                f"cycle {state.cycle}: {state.verdict.verdict.value} "
                f"(risk {state.verdict.risk_score:.2f})"
            )
        elif state.stopped_reason:
            self._recent_outcomes.append(f"cycle {state.cycle}: no action -- {state.stopped_reason}")
        return state

    # ------------------------------------------------------------ drive --

    NODE_ORDER = ("observe", "reason", "propose", "validate", "evaluate", "act", "record")

    def run_cycle(self, cycle: int = 0) -> CycleState:
        """One full pass. Never raises -- a failed cycle is a cycle with no action."""
        state = CycleState(cycle=cycle)
        if self._graph is not None:
            try:
                result = self._graph.invoke(state)
                # LangGraph returns the graph's channel values as a mapping, not
                # the dataclass we passed in. Rebuild it so callers always get a
                # CycleState regardless of which execution path ran.
                if isinstance(result, CycleState):
                    return result
                if isinstance(result, dict):
                    return CycleState(
                        **{k: v for k, v in result.items() if k in CycleState.__annotations__}
                    )
            except Exception as exc:  # noqa: BLE001
                log.warning("langgraph execution failed (%s); running nodes directly", exc)
                state = CycleState(cycle=cycle)
        for name in self.NODE_ORDER:
            state = getattr(self, name)(state)
        return state

    def run(self, cycles: int = 1) -> list[CycleState]:
        return [self.run_cycle(i + 1) for i in range(cycles)]


def _try_build_graph(agent: "TreasuryAgent"):
    """Build the LangGraph state machine, or return None to run nodes directly."""
    try:
        from langgraph.graph import END, StateGraph
    except ImportError:
        log.info("langgraph not installed; the agent will run its nodes sequentially")
        return None

    try:
        graph = StateGraph(CycleState)
        for name in TreasuryAgent.NODE_ORDER:
            graph.add_node(name, getattr(agent, name))
        graph.set_entry_point("observe")
        order = list(TreasuryAgent.NODE_ORDER)
        for current, nxt in zip(order, order[1:]):
            graph.add_edge(current, nxt)
        graph.add_edge(order[-1], END)
        return graph.compile()
    except Exception as exc:  # noqa: BLE001
        log.warning("could not compile the LangGraph graph (%s); using direct execution", exc)
        return None
