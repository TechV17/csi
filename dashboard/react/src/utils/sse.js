// CSI Dashboard Server-Sent Events (SSE) Connection
//
// INTEGRATION NOTE (M1+M2+M3+M4)
// ------------------------------
// Member 4's stub emitted NAMED SSE events (`event: verdict_issued`). The real
// security layer emits UNNAMED messages carrying a typed envelope:
//
//     data: {"type": "verdict_issued", "payload": { ... }}
//
// so every event travels one channel and a client can see the whole audit
// stream, not just verdicts. Named events do not fire `onmessage`, so this
// listens on `onmessage` and dispatches on `type` instead. The server contract
// is unchanged -- the existing zero-build dashboard reads the same stream.

const API_BASE_URL = import.meta.env.VITE_API_BASE_URL || '';

/**
 * Stream security events from the real layer.
 *
 * @param {Function} onEvent  - called with the payload of each `verdict_issued`
 * @param {Function} onError  - called on stream error/disconnect
 * @param {Function} onOpen   - called when the stream connects
 * @param {Function} onAny    - optional; called with ({type, payload}) for EVERY
 *                              event, so the UI can show holds, refusals,
 *                              feed injections and execution results too.
 * @returns {EventSource}
 */
export function connectToEventStream(onEvent, onError, onOpen, onAny) {
  const eventSource = new EventSource(`${API_BASE_URL}/events`);

  eventSource.onopen = (e) => {
    if (onOpen) onOpen(e);
  };

  eventSource.onerror = (e) => {
    if (onError) onError(e);
  };

  eventSource.onmessage = (e) => {
    let msg;
    try {
      msg = JSON.parse(e.data);
    } catch (err) {
      console.error('Error parsing SSE payload:', err);
      return;
    }
    if (!msg || typeof msg !== 'object') return;

    if (onAny) onAny(msg);

    if (msg.type === 'verdict_issued' && onEvent) {
      // The audit envelope nests the verdict detail; flatten it so components
      // keep reading `event.verdict`, `event.risk_score`, `event.action_id`.
      const p = msg.payload || {};
      onEvent({ ...(p.detail || {}), action_id: p.action_id, timestamp: p.timestamp });
    }
  };

  return eventSource;
}

/** Event types the real layer publishes, for callers that use `onAny`. */
export const EVENT_TYPES = [
  'verdict_issued',
  'action_held',
  'execution_refused',
  'execution_result',
  'feed_injected',
];
