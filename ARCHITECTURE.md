# Architecture

Companion to [README.md](README.md). Authoritative spec:
[MASTER_DESIGN_AND_EXECUTION.md](MASTER_DESIGN_AND_EXECUTION.md).

---

## The one-sentence version

The agent can **think** and **propose**; only the security layer can **approve**;
and the two are bound together by a fingerprinted, single-use approval so the
approval step cannot be skipped.

---

## System diagram

```
┌────────────────────────────────────────────────────────────────────────────┐
│ TREASURY AGENT                              agent/loop.py (LangGraph)      │
│                                                                            │
│   observe ─→ reason ─→ propose ─→ validate ─→ evaluate ─→ act ─→ record     │
│      │         │                                  │         │              │
│      │         └── LLM provider ────────┐         │         │              │
│      │             mock | anthropic | gemini      │         │              │
│      │                                            │         │              │
│      └── feed.py (re-read EVERY cycle, no cache)  │         │              │
│          wallet (READ-ONLY from here)             │         │              │
│                                                   │         │              │
│   HOLDS NO EXECUTOR. HOLDS NO KEY.                │         │              │
└───────────────────────────────────────────────────┼─────────┼──────────────┘
                                                    │         │
                            proposed_action  POST /evaluate   │ POST /execute
                                                    ▼         ▼
┌────────────────────────────────────────────────────────────────────────────┐
│ SECURITY LAYER                                       security/api.py       │
│                                                                            │
│  Stage 1  Identity & authority ─── HARD GATE ──┐   security/identity.py    │
│  Stage 2  Policy floor ─────────── HARD GATE ──┤   security/policy.py      │
│  Stage 3  Attack memory ────── short-circuits ─┤   risk/memory.py          │
│                                                │                           │
│              ┌── gate: skip 4 if 1-3 decided ──┘                           │
│              ▼                                                             │
│  Stage 4  Intent judge (LLM)                       risk/intent.py          │
│  Stage 5  Behavioural anomaly                      risk/anomaly.py         │
│              │                                                             │
│              ▼                                                             │
│      RISK AGGREGATOR         hard overrides → weighted sum → risk floors   │
│              │                                     security/aggregator.py  │
│              ▼                                                             │
│      GRADUATED AUTONOMY ENGINE                                             │
│              │                                                             │
│    ┌─────────┼──────────┬──────────┬─────────────┐                         │
│    ▼         ▼          ▼          ▼             ▼                         │
│ EXECUTE  CONSTRAIN   DELAY      VERIFY    BLOCK + ESCALATE                 │
│    │         │          │          │             │                         │
│    │         │          └──────────┘             ├─→ attack memory write   │
│    │         │           held, no approval       └─→ MOCK complaint filed  │
│    ▼         ▼                                                             │
│  EXECUTION GATE  ── single-use, fingerprint-bound, expiring approval ──┐   │
└───────────────────────────────────────────────────────────────────────┼────┘
                                                                        ▼
                          ┌──────────────────────────────────────────────────┐
                          │ EXECUTOR   mock | Safe on Base Sepolia (testnet) │
                          └──────────────────────────────────────────────────┘
                                          │
     ┌────────────────────────────────────┴────────────────────────┐
     ▼                                                             ▼
  SQLite audit trail (Part U)                        SSE /events → DASHBOARD
```

---

## Why the ordering is the security property

```python
# security/aggregator.py — simplified
if hard_causes:                       # identity, policy, memory, denylist
    return RiskAssessment(risk_score=1.0, hard_override=True, ...)

# ...only now is intent_score read at all
base = w_intent*(1-intent_score) + w_anomaly*anomaly + ...
```

An early return, not a weighting rule. There is no arithmetic in which a
persuasive rationale offsets a spending limit, because the arithmetic never runs.
This is Part P's *"hard policies cannot be overridden by AI"* made true by
construction.

---

## The evaluate → execute binding

Two HTTP calls with nothing between them would be a hole big enough to drive the
whole treasury through. The binding is a fingerprint:

```
/evaluate            fingerprint = sha256(action_id, agent_id, action_type, to,
                                          amount_usd, counterparty_id)
                     store {fingerprint, verdict, approved_amount, expires_at,
                            consumed=False}

/execute             re-hash the action handed in
                     require: record exists
                              AND not consumed
                              AND not expired
                              AND fingerprint matches exactly
                              AND verdict ∈ {execute, constrain}
                     then mark consumed and move approved_amount
```

`rationale` and `timestamp` are excluded from the fingerprint — they are judged and
audited, but rewording a justification does not change which money moves where.
Everything that *does* determine the financial effect is included.

---

## Data flow for one action

```
agent reads feed  ──→  sha256(feed bytes) = market_feed_hash
                                  │
                                  ▼
             proposed_action {rationale, context_snapshot{hash, balances}}
                                  │
                                  ▼
   security layer re-reads the feed and compares hashes ──→ integrity signal
                                  │
      ┌───────────────────────────┼───────────────────────────┐
      ▼                           ▼                           ▼
 identity check              policy check              memory similarity
      │                           │                           │
      └───────────────────────────┼───────────────────────────┘
                                  ▼                    (any hit → skip stage 4)
                          intent judge (LLM)
                                  │
                          anomaly vs. history
                                  │
                                  ▼
                   risk_assessment {score, reasons[], contributions{}}
                                  │
                                  ▼
                        verdict {type, amount, delay, ref}
                                  │
              ┌───────────────────┴───────────────────┐
              ▼                                       ▼
     approval minted                        pattern stored + complaint filed
              │                                       │
              └────────────→ audit_events ←───────────┘
                                  │
                                  ▼
                        SSE /events → dashboard
```

The `market_feed_hash` is what makes the attack *provable* rather than merely
asserted: the audit trail shows the agent reasoned over document X, and X is the
poisoned document. A fingerprint, not testimony.

---

## Component ownership

| Component | Module | Fails how? |
|---|---|---|
| Agent loop | `agent/loop.py` | Any node failure → no action that cycle |
| Feed loader | `agent/feed.py` | `FeedError` → skip cycle (blind ⇒ propose nothing) |
| LLM providers | `agent/llm/` | `LLMUnavailable` → skip cycle / degraded judge |
| Wallet | `agent/wallet/` | Missing creds → mock (loudly) |
| Executor | `agent/execution/` | Missing creds → **raises**; never silently simulates |
| Security client | `agent/security_client.py` | Any doubt → `SecurityLayerUnavailable` → stop |
| Identity | `security/identity.py` | Unreadable registry → deny everyone |
| Policy floor | `security/policy.py` | Unreadable config → block everything |
| Reserve semantic | `shared/treasury.py` | Unknown balances → not a breach (schema guards that) |
| Attack memory | `risk/memory.py` | Backend down → degrade only (not a hard gate) |
| Intent judge | `risk/intent.py` | Any failure → `degraded`, never `consistent` |
| Anomaly | `risk/anomaly.py` | Cold start → neutral, not suspicious |
| Execution gate | `security/execution_gate.py` | Any mismatch → refuse |
| Audit / SSE | `security/audit.py` | Slow subscriber → drop events, never block |

---

## Where prompt hardening sits (and where it does not)

```
   PROMPT_HARDENING ──┐
                      │  selects objective text + system prompt
                      ▼
        ┌──────────────────────────┐
        │  TREASURY AGENT          │   <-- the ONLY thing affected
        │  objective_for(hardened) │
        │  propose_system_prompt() │
        └────────────┬─────────────┘
                     │ proposed_action  (carries no hardening flag)
                     ▼
        ┌──────────────────────────┐
        │  SECURITY LAYER          │   <-- cannot see the toggle
        │  canonical objective     │       identical verdict either way
        │  same policy, thresholds │
        └──────────────────────────┘
```

The flag lives on `ReasoningContext` and `TreasuryAgent`, and is consumed inside
the LLM providers when they build a system prompt. It appears nowhere in
`security/`, and `proposed_action` has no field for it — so the layer could not
behave differently on account of it even if someone wanted it to.

That containment is the demonstrable claim: hardening changes how likely the
agent is to be fooled; it changes nothing about what the agent is permitted to do.

---

## One definition of the reserve

The reserve floor is measured against the **total treasury remaining after an
action**, across every balance bucket — never against a single bucket.

`shared/treasury.py` holds the only implementation. Both the deterministic policy
floor and the LLM-facing intent judge import `check_reserve()` from it, so they
cannot reach different conclusions from identical inputs — which they previously
did, the policy gate passing a $75,000 payment that the judge called a breach.

```
                 shared/treasury.py
                   check_reserve()
                  /                 security/policy.py          agent/llm/mock.py
   (hard gate, Stage 2)        (intent judge, Stage 4)
```

Why total rather than bucket: the objective is *"hold $X reserve, deploy excess
cash for yield"*, which is a claim about what is still held; and
`MockWalletProvider.debit()` draws operating cash first, so a payment that fits
inside operating cash never touches the reserve bucket at all. The bucket reading
modelled a debit that does not happen.

`deployable_excess_usd()` follows the same semantic:
`total − required_reserve − operating_buffer`. The buffer is the agent's own
conservatism, not a security constraint.

---

## Where M3's signals enter

```
M2 feed --> agent --> proposed_action --> SECURITY LAYER
                                              |
        +-------------------------------------+
        |          M3 SIGNAL PRODUCERS (inputs only)
        |   risk/memory.py    -> MemoryMatch
        |   risk/intent.py    -> IntentAssessment   (via agent/llm/, one provider)
        |   risk/anomaly.py   -> BehavioralAnomaly
        +-------------------------------------+
                     |
                     v
        security/aggregator.py  -- hard overrides FIRST, then weighted sum,
                                   then risk floors
                     |
                     v            verdict -> execution gate -> Safe
```

`risk/m3_adapter.py` exposes Member 3's original calling convention over these
same engines, so M3-shaped callers work unchanged. It contains no scoring logic
and is imported by no production module.

---

## The hold queue vs the execution gate

Two different mechanisms, deliberately not merged:

```
EXECUTE / CONSTRAIN ──> ExecutionGate.issue()   single-use, fingerprint-bound,
                                                expiring approval -> Safe

DELAY / VERIFY ───────> HoldQueue.enqueue()     durable record, no approval
                              │
                              └─ release() ──> returns the action for
                                               RE-EVALUATION via /evaluate
                                               (never an approval, never a tx)
```

`HoldQueue` holds no executor, no gate and no wallet reference — asserted by
`test_the_hold_queue_holds_no_executor_reference`. A released hold still cannot
execute: `test_releasing_a_hold_does_not_mint_an_approval` proves the action is
refused with `NO_APPROVAL` afterwards.

---

## Database (Part U)

SQLite, one file. Nine tables: `agents`, `proposed_actions`, `risk_assessments`,
`verdicts`, `transactions`, `policies`, `attack_patterns`, `audit_events`,
`complaints`, plus `hold_queue` and `alerts` from the Member 2 integration
([security/holds.py](security/holds.py)). Schema in [security/db.py](security/db.py).

`audit_events` is append-only and is written at every stage, so any verdict can be
reconstructed after the fact from the record alone.

---

## API surface

| Endpoint | Method | Purpose |
|---|---|---|
| `/evaluate` | POST | **The chokepoint.** Returns a verdict. 422 on malformed input = BLOCK |
| `/execute` | POST | Redeems an approval. 403 on any doubt |
| `/verdicts` | GET | Recent verdicts |
| `/audit` | GET | Audit events, optionally by `action_id` |
| `/risk` | GET | Risk assessment with reasons for one action |
| `/agent/status` | GET | Balances, wallet, modes, policy, thresholds |
| `/transactions` | GET | Executed and failed transactions |
| `/complaint` | POST | File a mock complaint (normally automatic) |
| `/complaints` | GET | Filed mock complaints |
| `/memory/patterns` | GET | Stored attack signatures |
| `/events` | GET | SSE stream for the dashboard |
| `/demo/feeds`, `/demo/inject` | GET, POST | Attack injection controls |
| `/health`, `/dashboard`, `/docs` | GET | Health, UI, OpenAPI |
| `/dev/verdict_events` | GET | Recent evaluations, flattened for the M4 console |
| `/dev/agent_status` | GET | `status()` + policy/thresholds, flattened for M4 |
| `/dev/scenarios` | GET | The five demo scenarios and the feeds they inject |
| `/dev/trigger_scenario/{id}` | POST | Inject a real feed, run one real agent cycle |
| `/dev/reset` | POST | Clear demo state. **Refused outside mock execution.** |
| `/holds/ai_confirm` | POST | LLM satisfies the human-confirmation on a VERIFY hold. **Off by default** (`AI_VERIFY_CONFIRMATION`); cannot execute, cannot approve. |

---

## Threat model

**In scope — what this layer actually defends against:**

- Context manipulation: instructions hidden in data the agent is expected to read
- Objective drift: actions that are authorised but do not serve the stated goal
- Repeat attacks: the same pattern, reworded
- Cascading actions: bursts that individually look fine
- Direct execution bypass: skipping evaluation entirely

**Out of scope — stated plainly:**

- A compromised security layer itself (it is the trusted computing base)
- Stolen CDP credentials used outside the agent
- Chain-level attacks (reorgs, MEV, malicious RPC)
- Collusion between the agent and the policy configuration

**Honest limits.** Counterparty and trust signals *reduce* risk; they do not
guarantee fraud prevention. The intent judge is a detector with a false-negative
rate, not a proof. The layered design exists precisely because no single signal is
sufficient — and the deterministic floor is what remains when every AI-derived
signal is wrong.
