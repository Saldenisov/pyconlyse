import { useEffect, useRef, useState } from 'react';
import { useVD2Links } from './VD2Reconnect';
import { fetchWithHardwareApproval } from '../api/csrfRequest';

const API = '/api/pump-probe-vd2/arduino/status';

async function readStatus(signal, manual = false) {
  const response = await fetch(manual ? `${API}?refresh=1` : API, { signal, cache: 'no-store' });
  if (!response.ok) throw new Error('Arduino status unavailable');
  const result = await response.json();
  if (result.success !== true) throw new Error('Arduino status unavailable');
  return result;
}

export default function VD2ArduinoStatus({ checkOnOpen = false, heading = 'Arduino', showControlLink = false, simmerBlocked = '' }) {
  const [status, setStatus] = useState(null);
  const [checking, setChecking] = useState(false);
  const [igniting, setIgniting] = useState(false);
  const [ignitionError, setIgnitionError] = useState('');
  const submitted = useRef(false);
  const initialCheck = useRef(checkOnOpen);
  const links = useVD2Links();
  const setArduino = links?.setArduino;
  const connection = !status ? null : status.configured === false ? 'unconfigured'
    : !status.connected || status.error ? 'offline' : 'online';
  const unavailable = connection === 'offline';
  useEffect(() => {
    setArduino?.(connection);
  }, [setArduino, connection]);

  useEffect(() => {
    if (checking || igniting) return undefined;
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
  }, [checking, igniting]);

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
    : status?.configured === false ? 'Unconfigured' : unavailable ? 'Unavailable' : 'Awaiting status';
  const analog = status?.simmer_input === 'A0' && status.connected;
  const volts = code => '≈ '+(code*5/1024).toFixed(3)+' V';
  const level = status?.input_d2 === true ? 'HIGH' : status?.input_d2 === false ? 'LOW' : '—';
  const permit = status?.relay_requested === true ? 'On' : status?.relay_requested === false ? 'Off' : '—';
  const blocked = simmerBlocked || (!status?.connected || status.error ? 'Check Arduino connection'
    : !analog || !status.a0_window_configured ? 'Requires configured A0 feedback'
    : !Number.isInteger(status.a0_adc) || status.a0_adc < 0 || status.a0_adc >= 1023 ? 'Check A0 input'
    : status.relay_requested !== false ? 'Flash permit must be off'
    : status.simmer_confirmed !== false || status.a0_in_range !== false ? 'Check simmer signal' : '');

  async function startSimmer() {
    if (blocked || checking || submitted.current) return;
    submitted.current = true;
    setIgniting(true);
    setIgnitionError('');
    try {
      const response = await fetchWithHardwareApproval('/api/pump-probe-vd2/arduino/simmer', {
        method: 'POST', credentials: 'include', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action: 'ignite' }),
      });
      const result = await response.json();
      if (!response.ok || result.success !== true || result.simmer_confirmed !== true || result.relay_requested !== false) {
        throw new Error(result.error || 'Ignition unverified. Check Arduino status.');
      }
    } catch (error) {
      setIgnitionError(error.message || 'Ignition unverified. Check Arduino status.');
    } finally {
      initialCheck.current = true;
      setStatus(null);
      setIgniting(false);
      submitted.current = false;
    }
  }
  return <section className="vd2-card vd2-card-arduino" aria-label="Arduino status">
    <header>
      <h2 {...links?.bind('arduino')} tabIndex={links ? 0 : undefined}>{heading}</h2>
      {showControlLink && <a data-help="Open the detailed Arduino status and control panel."
        className="vd2-header-link" href="/pump-probe-vd2/arduino">Arduino control</a>}
    </header>
    <dl className="vd2-table" aria-live="polite">
      <div className="vd2-table-row"><dt>Connection</dt><dd className="vd2-readonly">{link}</dd></div>
      {analog ? <>
        <div className="vd2-table-row"><dt title="Estimated using nominal 5 V AVcc">Test simmer · A0</dt>
          <dd className="vd2-readonly">{volts(status.a0_adc)} · {status.a0_adc}/1023</dd></div>
        <div className="vd2-table-row"><dt>Min / max since report</dt>
          <dd className="vd2-readonly">{volts(status.a0_min_adc)} / {volts(status.a0_max_adc)}</dd></div>
        <div className="vd2-table-row"><dt>Simmer signal</dt><dd className="vd2-readonly">
          {!status.a0_window_configured ? 'Monitor only · ARM blocked' : status.a0_in_range ? 'Detected' : 'Not confirmed'}</dd></div>
        {status.last_a0_fall && <div className="vd2-table-row"><dt>Last A0 loss ({status.a0_falls})</dt>
          <dd className="vd2-readonly">{new Date(status.last_a0_fall).toLocaleString()}</dd></div>}
      </> : <div className="vd2-table-row"><dt>{level === '—' ? 'Simmer signal' : 'D2 input'}</dt>
        <dd className="vd2-readonly">{level !== '—' ? level : status?.simmer_confirmed === true ? 'Detected'
          : status?.simmer_confirmed === false ? 'Not confirmed' : '—'}</dd></div>}
      <div className="vd2-table-row"><dt>Flash permit</dt><dd className="vd2-readonly">{permit}</dd></div>
      {status?.last_d2_fall && <div className="vd2-table-row">
        <dt title="Observed by the status stream since Web started">D2 HIGH → LOW ({status.d2_falls})</dt>
        <dd className="vd2-readonly">{new Date(status.last_d2_fall).toLocaleString()}</dd>
      </div>}
    </dl>
    <div className="vd2-arduino-status-actions">
      <button type="button" disabled={igniting || checking || Boolean(blocked)}
        title={blocked || 'Start simmer only. Flash permit stays off.'} onClick={startSimmer}>
        {igniting ? 'Igniting…' : status?.simmer_confirmed === true ? 'Simmer detected' : 'Start Simmer'}
      </button>
      <button data-help="Request a fresh status reading from the Arduino." type="button" disabled={checking || igniting || status?.configured === false}
        onClick={checkStatus}>{checking ? 'Checking…' : 'Check status'}</button>
      {ignitionError && <small role="alert">{ignitionError}</small>}
      {status?.observed_at && <small>
        Last reading <time dateTime={status.observed_at}>{new Date(status.observed_at).toLocaleTimeString()}</time>
      </small>}
      {status?.error && <small role="alert">{status.error}</small>}
      {status?.last_gate_fault && <small>Last gate fault · {new Date(status.last_gate_fault.at).toLocaleString()}
        {' · '}{status.last_gate_fault.message}</small>}
    </div>
  </section>;
}
