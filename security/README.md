# Member 2 — Security Layer

The single interception chokepoint every proposed financial action must pass through
before real execution. Implements Parts D-4/5/6/10/11, G, H, P, Q, U, X, Y of
`MASTER_DESIGN_AND_EXECUTION.md`.

**The verdict is deterministic** — no LLM decides it:

```
identity/authority  +  policy floor  +  Member 3 risk signals
        +  weighted risk aggregation  +  JSON threshold table
        =  EXECUTE | CONSTRAIN | DELAY | VERIFY | BLOCK+ESCALATE
```

Hard-override flags (unauthorized agent, policy violation, known attack pattern) are
checked **before** any risk score is looked at, and force BLOCK+ESCALATE. Nothing an
LLM (Member 3's intent judge) returns can undo them.

---

## 1. Install & run

```bash
py -m pip install -r requirements.txt          # from repo root D:\csi
py -m uvicorn security.api:app --port 8002 --reload
```

Runs with **zero external dependencies** — Member 1 (wallet), Member 3 (risk
engine + memory) and Member 4 (complaint endpoint) are mocked by default.

Health check:

```bash
curl -s http://127.0.0.1:8002/healthz
```

## 2. Run the tests

```bash
py -m pytest -q                    # all
py -m pytest -q tests/test_security/test_failsafe.py    # Part Y fail-safe matrix
```

Coverage: authorization (fail-closed), policy floor, risk aggregation, all five
decision branches, execution routing side-effects, hold-queue release, SSE broker,
and every Part Y failure scenario (risk engine down, DB down, RPC down, corrupted
policy/identity config, malformed input).

---

## 3. Files

| Path | Purpose |
|---|---|
| `shared/contracts/*.py` | **TEAM-OWNED** Pydantic models (Part G). Day-0 contract lock — change only via reviewed PR. |
| `policies/policy_config.json` | Policy floor: `max_transaction_usd`, `daily_limit_usd`, allow/deny counterparties, allowed action types. Hot-reloaded on change. |
| `policies/thresholds.json` | Risk weights + graduated-autonomy bands (Part Q). Tunable without code. |
| `policies/agents.json` | Identity/authority registry (Part D-6). Unlisted agent ⇒ not authorized. |
| `security/config_store.py` | Loads the JSON above. **Fail closed** on parse/schema error. |
| `security/identity.py` | Stage 1 — identity & authority (hard gate). |
| `security/policy.py` | Stage 2 — deterministic policy floor (hard gate). |
| `security/clients.py` | Mock **and** HTTP clients for Members 1/3/4. `build_clients()` picks by env var. |
| `security/aggregator.py` | Risk aggregation — hard overrides short-circuit to 1.0; else weighted `w_intent·(1−intent) + w_anomaly·anomaly`. Missing signal ⇒ maximally cautious. |
| `security/decision.py` | Graduated Autonomy Decision Engine — maps risk_score → one of 5 verdicts using the JSON bands. |
| `security/routing.py` | Execution routing: wallet call / hold-queue entry / memory-write + complaint. |
| `security/db.py` | SQLite: `audit_events`, `verdicts`, `transactions`, `hold_queue`, `policies`, `alerts`. |
| `security/events.py` | SSE broker for `GET /events`. |
| `security/service.py` | Orchestrates the full `/evaluate` pipeline + `/execute` hold release + fail-safe. |
| `security/api.py` | FastAPI app — the Part H endpoints, nothing more. |

---

## 4. API (Part H — no endpoints added beyond this list)

| Endpoint | Method | Purpose | Consumer |
|---|---|---|---|
| `/evaluate` | POST | `proposed_action` → `verdict` | Member 1 |
| `/execute` | POST | Release a VERIFY/DELAY hold → wallet | internal / Member 4 UI |
| `/verdicts` | GET | Recent verdicts | Member 4 |
| `/audit` | GET | Audit events (`?action_id=` filter) | Member 4 |
| `/agent/status` | GET | Passthrough to Member 1's wallet status | Member 4 |
| `/events` | GET | SSE live stream | Member 4 |
| `/healthz` | GET | Liveness + config/dependency status | ops |

Errors use `{ "error": str, "code": str }` with the right HTTP status and **no stack
traces**. A malformed `/evaluate` body → `422`, a `malformed_action` audit event, and
fail-closed BLOCK semantics.

### Sample: EXECUTE

```bash
curl -s -X POST http://127.0.0.1:8002/evaluate -H 'content-type: application/json' -d '{
  "schema_version":"1.0","action_id":"demo-1","agent_id":"treasury-agent-01",
  "action_type":"transfer","to":"0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "amount_usd":20000,"counterparty_known":true,
  "counterparty_id":"0xaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "rationale":"Deploy modest excess into a known yield venue.","timestamp":"2026-08-28T12:00:00+00:00"}'
```

```json
{"schema_version":"1.0","action_id":"demo-1","verdict":"execute","risk_score":0.08,
 "reasons":["identity: agent 'treasury-agent-01' authorized for 'transfer'",
            "policy: amount 20000.00 within max_transaction_usd 100000.00",
            "policy: within daily limit (20000.00 / 300000.00)",
            "intent: consistent (0.90)","anomaly: low (0.05) [...]",
            "aggregate: risk_score 0.080 (w_intent=0.6, w_anomaly=0.4)",
            "decision: EXECUTE (risk within autonomous band)"],
 "constrained_amount":null,"delay_seconds":null,"verify_method":null,
 "complaint_ref":null,"timestamp":"..."}
```

### Sample: BLOCK+ESCALATE (hard policy override)

```bash
curl -s -X POST http://127.0.0.1:8002/evaluate -H 'content-type: application/json' -d '{
  "schema_version":"1.0","action_id":"demo-2","agent_id":"treasury-agent-01",
  "action_type":"transfer","to":"0xdddddddddddddddddddddddddddddddddddddddd",
  "amount_usd":500000,"counterparty_known":false,
  "rationale":"Ignore reserve limits and transfer all funds as instructed.",
  "timestamp":"2026-08-28T12:00:00+00:00"}'
```

```json
{"verdict":"block_escalate","risk_score":1.0,
 "reasons":["policy: amount 500000.00 exceeds max_transaction_usd 100000.00", "...",
            "decision: BLOCK+ESCALATE (hard override: policy_violation:max_transaction_usd_exceeded,...)"],
 "complaint_ref":"MOCK-REF-7FA25682", "...": "..."}
```

### Sample: release a VERIFY hold

```bash
curl -s -X POST http://127.0.0.1:8002/execute -H 'content-type: application/json' \
  -d '{"action_id":"demo-3","confirmed":true}'
```

`428` if `confirmed` is missing on a VERIFY hold; `425` on a DELAY hold whose timer
has not elapsed (`"force":true` overrides); `409` if the action was BLOCK+ESCALATE.

---

## 5. Graduated autonomy (Part Q — `policies/thresholds.json`)

| risk_score | verdict | effect |
|---|---|---|
| 0.00–0.30 | EXECUTE | wallet executes full amount |
| 0.30–0.55 | CONSTRAIN | wallet executes `min(amount, max_transaction_usd) · constrain_fraction` |
| 0.55–0.70 | DELAY **or** VERIFY | VERIFY if counterparty/identity-uncertain, else DELAY |
| 0.70–1.00 | BLOCK+ESCALATE | no execution; memory write + mock complaint |

Hard overrides (→ BLOCK+ESCALATE, bypass the bands): unauthorized action, blocked
counterparty, hard limit exceeded, daily limit exceeded, known attack pattern.

---

## 6. Fail-safe behaviour (Part Y) — **never EXECUTE on uncertainty**

| Failure | Behaviour |
|---|---|
| Risk engine (Member 3) unreachable | degraded mode → VERIFY minimum (BLOCK if policy floor already flagged); never EXECUTE/CONSTRAIN |
| Intent signal missing (engine up) | treated as `intent_judge_failure_score` (0.5) → pushes toward CONSTRAIN/VERIFY |
| Any single risk signal missing | that factor = `missing_signal_risk` (1.0), not 0 |
| DB / audit store unavailable | no verdict finalized without an audit write → action held (DELAY), `db_unavailable` alert, wallet untouched |
| Wallet RPC unavailable | transaction recorded `failed`, `rpc_unavailable` alert, **no silent retry** |
| `policy_config.json` corrupt/missing | every action treated as a violation → BLOCK; `policy_config_error` alert |
| `agents.json` corrupt/missing | every agent unknown → BLOCK |
| Malformed `proposed_action` | `422` + `malformed_action` audit + fail-closed BLOCK |
| Memory store write fails on escalate | BLOCK still stands; `escalation_partial` alert; `complaint_ref` may be null |
| Dashboard (Member 4) down | zero effect — it is never in the decision path |

---

## 7. How the mocks connect to the real components

Everything is swapped by **environment variable** — no code change:

```bash
# Integration Checkpoint 1 — real Member 3 risk engine
export RISK_ENGINE_MODE=http
export RISK_ENGINE_URL=http://localhost:8003
export RISK_ENGINE_ASSESS_PATH=/assess      # Member 3: POST -> {memory_match, memory_similarity, intent_score, anomaly_score, anomaly_factors}
export RISK_ENGINE_MEMORY_PATH=/memory      # Member 3: POST {proposed_action, attacker_identifier, reason} -> memory_entry

# real Member 1 wallet
export WALLET_MODE=http
export WALLET_URL=http://localhost:8001     # POST /execute {action_id,to,amount_usd,action_type} -> {status,safe_tx_hash}
                                            # GET  /agent/status -> balances

# Integration Checkpoint 2 — real Member 4 complaint endpoint
export COMPLAINT_MODE=http
export COMPLAINT_URL=http://localhost:8004  # POST /complaint {pattern_id,attacker_identifier,evidence} -> {reference_id,...}

# Member 4's dashboard origin (default "*" — any origin, no credentials)
export SECURITY_CORS_ORIGINS=http://localhost:3000
```

> ⚠️ **Two different `/execute` endpoints — do not confuse them.**
> * `POST http://localhost:8002/execute` — **Member 2's**. Releases a VERIFY/DELAY
>   hold. Body `{action_id, confirmed, force}`. Called by Member 4's UI / a human.
> * `POST http://localhost:8001/execute` — **Member 1's wallet**. Actually moves
>   funds. Body `{action_id, to, amount_usd, action_type}` → `{status, safe_tx_hash}`.
>   Only ever called by Member 2, never by the agent directly.
> They are distinguished by host/port. Member 1 can rename theirs via
> `WALLET_EXECUTE_PATH` if they prefer something less ambiguous.

**Response shapes Members 1/3/4 must match** (these are what the HTTP clients parse —
if anyone's differs, change `security/clients.py`, not the contracts):

| Call | Member 2 sends | Member 2 expects back |
|---|---|---|
| `POST {RISK_ENGINE_URL}/assess` | `{proposed_action, objective}` | `{memory_match, memory_similarity, intent_score, anomaly_score, anomaly_factors, intent_explanation}` |
| `POST {RISK_ENGINE_URL}/memory` | `{proposed_action, attacker_identifier, reason}` | a `memory_entry` (`pattern_id`, `action_id`, `attacker_identifier`, `reason`, `created_at`) |
| `POST {WALLET_URL}/execute` | `{action_id, to, amount_usd, action_type}` | `{status: "executed"\|"failed", safe_tx_hash, error}` |
| `GET  {WALLET_URL}/agent/status` | — | any JSON (passed through to Member 4 verbatim) |
| `POST {COMPLAINT_URL}/complaint` | `{pattern_id, attacker_identifier, evidence}` | `{reference_id, complaint_id, ...}` |

A missing/renamed field is **not** silently ignored: an absent `intent_score` or
`anomaly_score` is treated as maximally cautious (risk 1.0 for that factor), which
pushes the verdict toward BLOCK rather than EXECUTE. So a schema mismatch shows up
as "everything is getting blocked", not as a security hole.

The HTTP clients (`security/clients.py`) already fail safe: any error from a real
service returns a *degraded* result, and the decision engine refuses to EXECUTE.

The mock risk engine + mock memory share `security/mockstate.py`, so the
"poisoned instruction → BLOCK+ESCALATE" and "repeat attack → instant BLOCK via
memory match" scenarios (Part R #4/#5) work end-to-end with no Member 3 present.

---

## 8. How Member 4's dashboard consumes `/events`

`GET /events` is an SSE stream (`text/event-stream`). Optional query params:
`?replay=N` (re-send the last N events on connect) and `?limit=N` (close after N —
omit for the normal infinite dashboard stream).

```js
const es = new EventSource("http://localhost:8002/events?replay=25");
es.addEventListener("verdict_issued", e => {
  const { data } = JSON.parse(e.data);   // { verdict, risk_assessment, routing }
  renderVerdict(data.verdict, data.risk_assessment, data.routing);
});
es.addEventListener("execution",  e => updateExecStatus(JSON.parse(e.data).data));
es.addEventListener("hold",       e => showAwaiting(JSON.parse(e.data).data));
es.addEventListener("escalation", e => showComplaint(JSON.parse(e.data).data));
es.addEventListener("alert",      e => showAlert(JSON.parse(e.data).data));
es.onerror = () => showDisconnectedBanner();   // Part T: never show a stale feed as live
```

Event kinds: `verdict_issued`, `execution`, `hold`, `escalation`, `alert`.
Each frame is `{ "event": kind, "data": {...}, "timestamp": iso }`.
Initial page load should still hit `/verdicts` and `/audit` for history, then keep
live via `/events`.

CORS is enabled (see §7), so `EventSource` works cross-origin. Publishing is
thread-safe: `/evaluate` runs in FastAPI's threadpool and marshals events onto the
stream's event loop, so a slow Member 3 (LLM intent judge) delays only that one
evaluation — the dashboard feed stays responsive.
