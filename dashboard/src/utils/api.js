// CSI Dashboard API Client - Abstraction layer separating Mock and Real backends

// Base URL configured via Vite environment variables. 
// Default is empty string (routing via Vite's local dev proxy).
// To switch to the real backend, change VITE_API_BASE_URL in dashboard/.env to the target host.
const API_BASE_URL = import.meta.env.VITE_API_BASE_URL || '';

export async function getAgentStatus() {
  const res = await fetch(`${API_BASE_URL}/agent/status`);
  if (!res.ok) {
    throw new Error(`HTTP error fetching agent status: ${res.status}`);
  }
  return await res.json();
}

export async function getAuditTrail() {
  const res = await fetch(`${API_BASE_URL}/audit`);
  if (!res.ok) {
    throw new Error(`HTTP error fetching audit trail: ${res.status}`);
  }
  return await res.json();
}

export async function getComplaints() {
  const res = await fetch(`${API_BASE_URL}/complaints`);
  if (!res.ok) {
    throw new Error(`HTTP error fetching complaints: ${res.status}`);
  }
  return await res.json();
}

export async function triggerScenario(scenarioId) {
  const res = await fetch(`${API_BASE_URL}/dev/trigger_scenario/${scenarioId}`);
  if (!res.ok) {
    throw new Error(`HTTP error triggering scenario: ${res.status}`);
  }
  return await res.json();
}

export async function resetSimulation() {
  const res = await fetch(`${API_BASE_URL}/dev/reset`, { method: 'POST' });
  if (!res.ok) {
    throw new Error(`HTTP error resetting state: ${res.status}`);
  }
  return await res.json();
}

