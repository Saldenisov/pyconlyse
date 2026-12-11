import { useEffect, useRef, useState } from 'react';

export const TELEMETRY_POLL_MS = 500;
export const TELEMETRY_READ_DEADLINE_MS = 3000;
const READ_TIMEOUT = 'Délai de lecture dépassé (3 s). Nouvelle tentative automatique.';

function preserveSampleAge(payload, progress, now) {
  const records = payload?.snapshot?.publications;
  if (!records) return payload;
  const limit = Math.min(2, payload.stale_after_seconds || 2);
  const publications = {};
  const staleBanks = new Set(payload.stale_banks || []);
  for (const [name, record] of Object.entries(records)) {
    const { session_id: session, sequence, age_seconds: age } = record;
    publications[name] = record;
    if (typeof session !== 'string' || !session || !Number.isSafeInteger(sequence) || sequence < 0
        || !Number.isFinite(age) || age < 0) continue;
    const previous = progress.get(name);
    const born = now - 1000 * age;
    if (previous && ((session === previous.session && sequence < previous.sequence)
        || previous.retired.has(session))) {
      publications[name] = { ...record, stale: true, freshness_reason: 'REPLAYED_PRODUCER_SEQUENCE' };
    } else if (previous?.session === session && previous.sequence === sequence) {
      previous.born = Math.min(previous.born, born);
      previous.stale = previous.stale || record.stale !== false;
      const age_seconds = Math.max(age, (now - previous.born) / 1000);
      publications[name] = { ...record, age_seconds, stale: previous.stale || age_seconds >= limit };
      if (age < limit && age_seconds >= limit) {
        publications[name].freshness_reason = record.freshness_reason || 'NO_PRODUCER_PROGRESS';
      }
    } else {
      const retired = previous?.retired || new Set();
      if (previous && previous.session !== session && retired.size >= 64) {
        publications[name] = { ...record, stale: true, freshness_reason: 'BROWSER_PRODUCER_SESSION_LIMIT' };
      } else {
        if (previous && previous.session !== session) retired.add(previous.session);
        progress.set(name, { session, sequence, born, retired, stale: record.stale !== false });
      }
    }
    if (publications[name].stale && record.data != null) staleBanks.add(name);
  }
  return { ...payload, snapshot: { ...payload.snapshot, publications }, stale_banks: [...staleBanks],
    quality: payload.quality === 'FRESH' && staleBanks.size ? 'STALE' : payload.quality };
}

// Latest-only READ requests. A slow response consumes the polling period rather
// than adding another full period afterwards. Schedule only after settlement:
// even a hung request must never create overlapping requests or a catch-up burst.
export function useLatestRead(client, method, enabled = true, revision = 0) {
  const [state, setState] = useState({ payload: null, failure: '', elapsed: 0 });
  const progress = useRef({ client, banks: new Map() });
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
    if (progress.current.client !== client) progress.current = { client, banks: new Map() };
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
          const current = method === 'telemetry'
            ? preserveSampleAge(payload, progress.current.banks, receivedAt) : payload;
          setState({ payload: current, failure: '', elapsed: 0,
            readSeconds: Math.max(0, (receivedAt - startedAt) / 1000) });
        }
      } catch (error) {
        if (!disposed) setState((old) => ({ ...old,
          failure: timedOut ? READ_TIMEOUT : error.message || 'Lecture indisponible' }));
      } finally {
        clearTimeout(deadline);
        // Native fetch settles when aborted. A client ignoring cancellation must
        // still settle before another read starts; never overlap or accept it late.
        if (!disposed) {
          const duration = Math.max(0, performance.now() - startedAt);
          timer = setTimeout(poll, Math.max(25, TELEMETRY_POLL_MS - duration));
        }
      }
    };
    poll();
    const clock = setInterval(() => {
      if (receivedAt !== null) setState((old) => ({ ...old, elapsed: Math.max(0, (performance.now() - receivedAt) / 1000) }));
    }, 250);
    return () => {
      disposed = true;
      activeRequest?.abort();
      clearTimeout(deadline);
      clearTimeout(timer);
      clearInterval(clock);
    };
  }, [client, method, enabled, revision]);
  return state;
}

// One latest-only poller feeds the header, live panels and raw diagnostics.
export default function useAcquisitionTelemetry(client, enabled = true, revision = 0) {
  return useLatestRead(client, 'telemetry', enabled, revision);
}
