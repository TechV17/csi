// CSI Dashboard Server-Sent Events (SSE) Connection Abstraction

const API_BASE_URL = import.meta.env.VITE_API_BASE_URL || '';

/**
 * Establishes a persistent SSE connection to stream security events.
 * 
 * @param {Function} onEvent - Callback when a new verdict event is received.
 * @param {Function} onError - Callback when the stream encounters an error or disconnects.
 * @param {Function} onOpen - Callback when the stream successfully connects.
 * @returns {EventSource} The active EventSource object (useful for closing connection).
 */
export function connectToEventStream(onEvent, onError, onOpen) {
  const url = `${API_BASE_URL}/events`;
  const eventSource = new EventSource(url);

  eventSource.onopen = (e) => {
    if (onOpen) onOpen(e);
  };

  eventSource.onerror = (e) => {
    if (onError) onError(e);
  };

  eventSource.addEventListener('verdict_issued', (e) => {
    try {
      const eventData = JSON.parse(e.data);
      if (onEvent) onEvent(eventData);
    } catch (err) {
      console.error('Error parsing SSE verdict_issued payload:', err);
    }
  });

  return eventSource;
}

