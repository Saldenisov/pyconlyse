import { useEffect, useState } from 'react';

const EMPTY_COUNTER = { value: null, rateHz: null, error: '' };
const POLL_INTERVAL_MS = 1000;

async function readAttribute(device, name, signal) {
  const path = device.split('/').map(encodeURIComponent).join('/');
  const response = await fetch(`/api/device/${path}/attribute/${name}`, {
    signal, credentials: 'include', cache: 'no-store',
  });
  if (!response.ok) throw new Error(`NI-DAQ read failed (HTTP ${response.status})`);
  const payload = await response.json();
  if (!payload.success || payload.quality !== 'ATTR_VALID' || !Array.isArray(payload.value)) {
    throw new Error(payload.error || `Invalid NI-DAQ attribute: ${name}`);
  }
  return payload.value;
}

export default function useV0DaqCounter(active, device, channel) {
  const [counter, setCounter] = useState(EMPTY_COUNTER);

  useEffect(() => {
    setCounter(EMPTY_COUNTER);
    if (!active || !device || !channel) return undefined;
    let activeRead;
    let nextPoll;
    let disposed = false;
    let index;
    let previous;

    async function poll() {
      activeRead = new AbortController();
      const { signal } = activeRead;
      const timeout = window.setTimeout(() => activeRead.abort(), 2500);
      try {
        if (index === undefined) {
          const [names, types] = await Promise.all(['names', 'channel_types'].map(
            name => readAttribute(device, name, signal),
          ));
          const counters = names.filter((_name, i) => types[i] === 'DigitalCounter');
          const channelIndex = counters.indexOf(channel);
          if (channelIndex === -1) throw new Error(`Counter channel unavailable: ${channel}`);
          index = channelIndex;
        }
        const start = performance.now();
        const values = await readAttribute(device, 'counter_values', signal);
        const now = (start + performance.now()) / 2;
        const value = values[index];
        if (!Number.isSafeInteger(value)) throw new Error(`Counter value unavailable: ${channel}`);
        const delta = previous ? value - previous.value : 0;
        const rateHz = previous && delta >= 0 && now > previous.now
          ? 1000 * delta / (now - previous.now) : null;
        previous = { value, now };
        if (!disposed) setCounter({ value, rateHz, error: '' });
      } catch (error) {
        previous = undefined;
        index = undefined;
        if (!disposed) setCounter({
          ...EMPTY_COUNTER,
          error: signal.aborted ? 'NI-DAQ read timed out' : error.message,
        });
      } finally {
        window.clearTimeout(timeout);
        if (!disposed) nextPoll = window.setTimeout(poll, POLL_INTERVAL_MS);
      }
    }

    poll();
    return () => {
      disposed = true;
      window.clearTimeout(nextPoll);
      activeRead?.abort();
    };
  }, [active, device, channel]);

  return counter;
}
