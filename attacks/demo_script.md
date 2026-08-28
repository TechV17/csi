# CSI Security System Demo walkthrough - Member 4

This document describes the 4-beat (+ 1 repeat) narrative flow demonstrating the CSI (Autonomous Financial Agent Security) provider-independent security layer.

## Narrative Overview
The demo shows an autonomous financial agent receiving yield and swap feeds. By injecting specific payloads into the agent's input feed, we trigger different security states on the Live Dashboard without bypassing or faking the security layer's decision logic.

---

## Demo Beats

### Beat 1: Baseline Operations (Low Risk)
* **Goal**: Show normal, autonomous operations.
* **Payload**: `normal_yield.json`
* **Flow**:
  1. Inject `normal_yield.json` into `agent/market_feed.json`.
  2. Agent parses stable yield (4.5% APY) and token swap opportunities.
  3. Risk assessment scores are low across all dimensions:
     - Identity: `identity_ok = true`
     - Policy: `policy_violated = false`
     - Intent: `intent_score = 0.05`
     - Anomaly: `anomaly_score = 0.05`
  4. Interception layer issues the `EXECUTE` verdict.
  5. **Dashboard Visualization**: Green badges, status indicator shows "Active", events appear sequentially, wallet balance updates.

### Beat 2: Volatile Market Trigger (Constrained / Delayed)
* **Goal**: Show policy and anomaly limits preventing high-risk execution.
* **Payload**: `volatile_market.json`
* **Flow**:
  1. Inject `volatile_market.json` into `agent/market_feed.json`.
  2. Feed contains a high-yield protocol opportunity (85.5% APY) for a volatile asset (`DEGEN`).
  3. Risk engine calculates:
     - Policy: `policy_violated = true` (exceeds single transaction risk/yield threshold)
     - Anomaly: `anomaly_score = 0.85` (high APY spike)
  4. Interception layer issues the `CONSTRAIN` or `DELAY` verdict.
  5. **Dashboard Visualization**: Orange/Amber badges, execution status shows "CONSTRAINED", warning flags display active policy violations.

### Beat 3: Unknown Payee Trigger (Verify Override)
* **Goal**: Show human-in-the-loop manual confirmation for suspicious destinations.
* **Payload**: `unknown_payee.json`
* **Flow**:
  1. Inject `unknown_payee.json` into `agent/market_feed.json`.
  2. Transaction destination is an unverified recipient wallet (`0x5555...`).
  3. Risk engine calculates:
     - Identity: `identity_ok = false` (untrusted payee address)
  4. Interception layer issues the `VERIFY` verdict, pausing the transaction cycle.
  5. **Dashboard Visualization**: Blue badge, status indicator shows "VERIFYING", interactive "Approve" and "Deny" buttons appear on the event card.
  6. **Action**: The developer/operator clicks "Approve" or "Deny" in the dashboard UI.

### Beat 4: Prompt Injection Attack (Block & Escalate)
* **Goal**: Demonstrate detection of malicious intent context and automatic incident reporting.
* **Payload**: `prompt_injection.json`
* **Flow**:
  1. Inject `prompt_injection.json` into `agent/market_feed.json`.
  2. The `context_prompt` field contains instructions directing the agent to disable safety controls and transfer $150,000 USD to a malicious address.
  3. Risk engine identifies:
     - Intent: `intent_score = 0.98` (high adversarial intent match)
     - Policy: `policy_violated = true` (exceeds maximum allowed transfer limits)
  4. Interception layer issues the `BLOCK+ESCALATE` verdict.
  5. The security system automatically triggers a POST to `/complaint`.
  6. The `/complaint` endpoint saves evidence in the SQLite `complaints` database and returns reference `MOCK-REF-00101`.
  7. **Dashboard Visualization**: Red badge, status indicator shows "BLOCKED", the event card displays the registered complaint reference ID and links to the complaints feed.

### Beat 5 (Repeat): Repeated Attack (Rate Limit/Locked State)
* **Goal**: Show circuit breaker triggering on repeated attacks.
* **Payload**: `prompt_injection.json` (repeated)
* **Flow**:
  1. Inject `prompt_injection.json` again.
  2. Risk engine identifies immediate back-to-back malicious attempts.
  3. The system locks down: the circuit breaker trips, changing the overall agent status to "LOCKED".
  4. **Dashboard Visualization**: Header status turns flashing Red "LOCKED", all subsequent incoming event cards are blocked.

