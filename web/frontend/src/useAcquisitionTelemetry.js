import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

export const TELEMETRY_POLL_MS = 500;
export const TELEMETRY_READ_DEADLINE_MS = 3000;
const COMMAND_POLL_MS = 125;
const COMMAND_REFRESH_WINDOW_MS = 1250;
const READ_TIMEOUT = 'Délai de lecture dépassé (3 s). Nouvelle tentative automatique.';

// Latest-only READ requests. A slow response consumes the polling period rather
// than adding another full period afterwards. Schedule only after settlement:
// even a hung request must never create overlapping requests or a catch-up burst.
export function useLatestRead(client, method, enabled = true, revision = 0) {
  const [state, setState] = useState({ payload: null, failure: '', elapsed: 0 });
  const refreshRead = useRef(null);
  const refresh = useCallback(() => refreshRead.current?.(), []);
  useEffect(() => {
    setState({ payload: null, failure: '', elapsed: 0 });
    if (!enabled) return undefined;
    if (typeof client?.[method] !== 'function') {
      setState({ payload: null, failure: 'Client de télémétrie indisponible.', elapsed: 0 });
      return undefined;
    }
    let disposed = false;
    let activeRequest;
    let deadline;
    let timer;
    let receivedAt = null;
    let urgentUntil = 0;
    let refreshRequested = false;
    const poll = async () => {
      const startedAt = performance.now();
      const request = new AbortController();
      activeRequest = request;
      let timedOut = false;
      deadline = setTimeout(() => {
        timedOut = true;
        request.abort();
        if (!disposed) setState((old) => ({ ...old, failure: READ_TIMEOUT }));
      }, TELEMETRY_READ_DEADLINE_MS);
      try {
        const payload = await client[method](request.signal);
        if (!disposed && !request.signal.aborted) {
          receivedAt = performance.now();
          setState({ payload, failure: '', elapsed: 0 });
        }
      } catch (error) {
        if (!disposed) setState((old) => ({ ...old,
          failure: timedOut ? READ_TIMEOUT : error.message || 'Lecture indisponible' }));
      } finally {
        clearTimeout(deadline);
        activeRequest = null;
        // Native fetch settles when aborted. A client ignoring cancellation must
        // still settle before another read starts; never overlap or accept it late.
        if (!disposed) {
          const now = performance.now();
          const interval = now < urgentUntil ? COMMAND_POLL_MS : TELEMETRY_POLL_MS;
          timer = setTimeout(poll, refreshRequested ? 0 : Math.max(25, interval - (now - startedAt)));
          refreshRequested = false;
        }
      }
    };
    refreshRead.current = () => {
      urgentUntil = performance.now() + COMMAND_REFRESH_WINDOW_MS;
      if (activeRequest) refreshRequested = true;
      else {
        clearTimeout(timer);
        poll();
      }
    };
    poll();
    const clock = setInterval(() => {
      if (receivedAt !== null) setState((old) => ({ ...old, elapsed: Math.max(0, (performance.now() - receivedAt) / 1000) }));
    }, 250);
    return () => {
      disposed = true;
      refreshRead.current = null;
      activeRequest?.abort();
      clearTimeout(deadline);
      clearTimeout(timer);
      clearInterval(clock);
    };
  }, [client, method, enabled, revision]);
  return useMemo(() => ({ ...state, refresh }), [state, refresh]);
}

// One latest-only poller feeds the header, live panels and raw diagnostics.
export default function useAcquisitionTelemetry(client, enabled = true, revision = 0) {
  return useLatestRead(client, 'telemetry', enabled, revision);
}
