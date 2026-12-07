import { useEffect, useRef, useState } from 'react';

const API = '/api/pump-probe-vd2/arduino/status';

async function readStatus(signal, manual = false) {
  const response = await fetch(manual ? `${API}?refresh=1` : API, { signal, cache: 'no-store' });
  if (!response.ok) throw new Error('Arduino status unavailable');
  const result = await response.json();
  if (result.success !== true) throw new Error('Arduino status unavailable');
  return result;
}

export default function VD2ArduinoStatus({ checkOnOpen = false, heading = 'Arduino', showControlLink = false }) {
  const [status, setStatus] = useState(null);
  const [checking, setChecking] = useState(false);
  const initialCheck = useRef(checkOnOpen);

  useEffect(() => {
    if (checking) return undefined;
    const request = new AbortController();
    let timer;
    async function refresh() {
      try {
        const manual = initialCheck.current;
        initialCheck.current = false;
        const result = await readStatus(request.signal, manual);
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
  return <section className="vd2-card vd2-card-arduino" aria-label="Arduino status">
    <header>
      <h2>{heading}</h2>
      {showControlLink && <a className="vd2-header-link" href="/pump-probe-vd2/arduino">Arduino control</a>}
    </header>
    <dl className="vd2-table" aria-live="polite">
      <div className="vd2-table-row"><dt>Connection</dt><dd className="vd2-readonly">{link}</dd></div>
      <div className="vd2-table-row"><dt>D2 input</dt><dd className="vd2-readonly">{level}</dd></div>
      <div className="vd2-table-row"><dt>Flash permit</dt><dd className="vd2-readonly">{permit}</dd></div>
    </dl>
    <div className="vd2-arduino-status-actions">
      <button type="button" disabled={checking || status?.configured === false}
        onClick={checkStatus}>{checking ? 'Checking…' : 'Check status'}</button>
      {status?.observed_at && <small>
        Last reading <time dateTime={status.observed_at}>{new Date(status.observed_at).toLocaleTimeString()}</time>
      </small>}
      {status?.error && <small role="alert">{status.error}</small>}
    </div>
  </section>;
}
