import HelpLink from '../operator-help/HelpLink';
import React, { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { fetchWithHardwareApproval } from '../api/csrfRequest';
import './ElyseStop.css';

const url = '/api/elyse/stop';

async function requestStop(body) {
  const response = await fetchWithHardwareApproval(url, {
    credentials: 'include', cache: 'no-store',
    ...(body ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) } : {}),
  });
  const result = await response.json();
  if (!response.ok || !Array.isArray(result.steps)) throw new Error(result.error || 'Shutdown status unavailable.');
  return result;
}

export default function ElyseStop({ onClose }) {
  const [job, setJob] = useState(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [confirmed, setConfirmed] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const password = useRef(null);
  const dialog = useRef(null);
  const pending = useRef(false);
  const generation = useRef(0);
  const running = job?.status === 'running';

  useEffect(() => {
    const node = dialog.current;
    node.showModal?.();
    return () => node.close?.();
  }, []);

  useEffect(() => {
    if (busy || (job && !running)) return undefined;
    let active = true;
    const id = generation.current;
    const timer = setTimeout(async () => {
      try {
        const result = await requestStop();
        if (active && id === generation.current) {
          setJob(result);
          setError('');
        }
      } catch (e) {
        if (active && id === generation.current) setError(e.message);
      }
    }, job ? 1000 : 0);
    return () => { active = false; clearTimeout(timer); };
  }, [busy, job, running, refresh]);

  async function send(action) {
    if (pending.current || !job) return;
    const body = { action, job_id: job.job_id };
    if (action === 'start') {
      if (!confirmed || !password.current.value) return;
      body.confirmed = true;
      body.password = password.current.value;
      password.current.value = '';
      setConfirmed(false);
    }
    pending.current = true;
    generation.current += 1;
    setBusy(true);
    setError('');
    try {
      setJob(await requestStop(body));
    } catch (e) {
      // Reconcile an unknown result by GET only. Never replay a POST.
      try { setJob(await requestStop()); } catch { setJob(null); }
      setError(e.message);
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }

  return createPortal(<dialog className="elyse-stop-dialog" ref={dialog} aria-labelledby="elyse-stop-title"
    onCancel={event => { event.preventDefault(); if (!busy) onClose(); }}>
    <header><h2 id="elyse-stop-title">STOP ELYSE</h2>
      <button data-help="Hide the window. An active shutdown continues on the server."
        type="button" disabled={busy} onClick={onClose}>{running ? 'Hide progress' : 'Close'}</button>
    </header>
    <p>Accelerator shutdown affects both beamlines. This is separate from Unprepare V0 and VD2.</p>
    {job && <>
      <ol>{job.steps.map((name, i) => <li key={name}
        className={i < job.step ? 'done' : i === job.step ? 'current' : ''}>
        {name}{i < job.step ? ' ✓' : ''}
      </li>)}</ol>
      <div role="status" aria-live="polite">
        {job.status !== 'idle' && <strong>{job.status} · {job.operator}</strong>}
        {job.detail && <div>{job.detail}</div>}
      </div>
      {job.error && <p role="alert">{job.error}<HelpLink area="elyse" message={job.error} /></p>}
      {running ? <>
        <p>Hiding this window leaves the sequence running. Cancelling stops further commands and keeps current settings.</p>
        <div className="elyse-stop-buttons">
          <button data-help="Ask the server to cancel the sequence. Completed steps stay in effect."
            type="button" disabled={busy} onClick={() => send('cancel')}>Cancel sequence</button>
          {job.prompt && <button data-help="Confirm the displayed condition and request the next shutdown step."
            type="button" disabled={busy} className="experiment-shutdown-button"
            onClick={() => send(job.prompt)}>
            {job.prompt === 'pulses' ? 'Pulses stopped · stop HT' : 'Cooling complete · stop FLUIDES and GENERAL'}
          </button>}
        </div>
      </> : <>
        <label><input data-help="Record the operator checks listed here. This does not read the equipment."
          type="checkbox" checked={confirmed} disabled={busy}
          onChange={event => setConfirmed(event.target.checked)} />
          Both beamlines are released, the beam is inhibited and I confirm the sequence above.
          If HT still reads 8.1 kV at 8.0 kV, one step to 7.9 kV is allowed.
          Confirm pulse stop before HT shutdown. Magnet controls may switch to X10.
          GENERAL stops last.
        </label>
        <div className="elyse-stop-buttons">
          <input data-help="Enter the separate shutdown password. It is required to start the sequence."
            ref={password} type="password" autoComplete="off" maxLength="128" disabled={busy}
            aria-label="Shutdown password" placeholder="Shutdown password" />
          <button data-help="Request the full ELYSE shutdown sequence shown above."
            type="button" disabled={busy || !confirmed} className="experiment-shutdown-button"
            onClick={() => send('start')}>Start STOP ELYSE</button>
        </div>
      </>}
    </>}
    {!job && !error && <p>Reading shutdown status…</p>}
    {error && <p role="alert">{error}<HelpLink area="elyse" message={error} /> <button data-help="Read the current shutdown status before considering another request."
      type="button" disabled={busy}
      onClick={() => { setError(''); setJob(null); generation.current += 1; setRefresh(n => n + 1); }}>Check status</button></p>}
  </dialog>, document.body);
}

