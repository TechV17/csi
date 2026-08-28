// CSI Dashboard API Client
//
// INTEGRATION NOTE (M1+M2+M3+M4)
// ------------------------------
// Member 4 wrote this against `dev_backend.py`, a stub that fabricated every
// verdict. It now talks to the REAL security layer (`scripts/run_server.py`).
// Three routes changed, because the real layer serves richer data than the stub:
//
//   /audit         -> /dev/verdict_events   real layer's /audit is the raw audit
//                                           log; /dev/verdict_events is the flat
//                                           VerdictEvent shape this UI expects
//   /agent/status  -> /dev/agent_status     flattened view of the real status
//   /dev/trigger_scenario/{id}              now injects a real feed and runs a
//                                           real agent cycle -- the verdict it
//                                           returns was actually reached by the
//                                           pipeline, not synthesised
//
// Everything displayed here is therefore produced by the security layer. The
// dashboard is a VIEWER: it cannot approve, execute, or move value.

const API_BASE_URL = import.meta.env.VITE_API_BASE_URL || '';

async function getJSON(path, options) {
  const res = await fetch(`${API_BASE_URL}${path}`, options);
  if (!res.ok) {
    throw new Error(`HTTP ${res.status} from ${path}`);
  }
  return await res.json();
}

export function getAgentStatus() {
  return getJSON('/dev/agent_status');
}

export function getAuditTrail() {
  return getJSON('/dev/verdict_events');
}

export function getComplaints() {
  return getJSON('/complaints');
}

/** Raw audit log (stage-by-stage), for drilling into one action. */
export function getAuditLog(actionId) {
  const q = actionId ? `?action_id=${encodeURIComponent(actionId)}` : '';
  return getJSON(`/audit${q}`);
}

/** The five demo scenarios the real layer exposes, as {id: feedName}. */
export function getScenarios() {
  return getJSON('/dev/scenarios');
}

/**
 * Run one real agent cycle against scenario `scenarioId`.
 * Returns { scenario, feed, verdict, executed, event, stopped_reason }.
 */
export function triggerScenario(scenarioId) {
  return getJSON(`/dev/trigger_scenario/${scenarioId}`, { method: 'POST' });
}

export function resetSimulation() {
  return getJSON('/dev/reset', { method: 'POST' });
}
