import { useEffect, useState } from 'react';

const API = '/api/pump-probe-vd2/arduino/status';

async function readStatus(signal, manual = false) {
  const response = await fetch(manual ? `${API}?refresh=1` : API, { signal, cache: 'no-store' });
  if (!response.ok) throw new Error('Arduino status unavailable');
  const result = await response.json();
  if (result.success !== true) throw new Error('Arduino status unavailable');
  return result;
}

export default function VD2ArduinoStatus() {
  const [status, setStatus] = useState(null);
  const [checking, setChecking] = useState(false);

  useEffect(() => {
    if (checking) return undefined;
    const request = new AbortController();
    let timer;
    async function refresh() {
      try {
        const result = await readStatus(request.signal);
        if (!request.signal.aborted) setStatus(result);
      } catch (error) {
        if (!request.signal.aborted) setStatus({ error: error.message });
      } finally {
        if (!request.signal.aborted) timer = window.setTimeout(refresh, 1000);
      }
    }
    refresh();
    return () => {
      request.abort();
      window.clearTimeout(timer);
    };
  }, [checking]);

  async function checkStatus() {
    setChecking(true);
    try {
      setStatus(await readStatus(AbortSignal.timeout(4000), true));
    } catch (error) {
      setStatus({ error: error.message });
    } finally {
      setChecking(false);
    }
  }

  const link = status?.connected ? (status.mode === 'automatic' ? 'Connected · Auto' : 'Connected · Manual')
    : status?.configured === false ? 'Unconfigured' : status?.error ? 'Unavailable' : 'Awaiting status';
  const level = status?.input_d2 === true ? 'HIGH' : status?.input_d2 === false ? 'LOW' : '—';
  const permit = status?.relay_requested === true ? 'On' : status?.relay_requested === false ? 'Off' : '—';
  return <section className="vd2-arduino-status" aria-label="Arduino">
    <strong>Arduino</strong>
    <output aria-live="polite" title={status?.observed_at || undefined}>
      {link} · D2 <strong>{level}</strong> · Flash permit {permit}
    </output>
    <button type="button" disabled={checking || status?.configured === false}
      onClick={checkStatus}>{checking ? 'Checking…' : 'Check status'}</button>
    {status?.error && <small role="alert">{status.error}</small>}
  </section>;
}
