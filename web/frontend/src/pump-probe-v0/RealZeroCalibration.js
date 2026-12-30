import React, { useEffect, useRef, useState } from 'react';
import { pumpProbeRequest } from './shared';
import './RealZeroCalibration.css';

const LABELS = {
  coarse: 'Coarse search −300 to +300 ps · 50 ps · 1 pulse per point',
  refine: 'Refine −30 to +30 ps · 2 ps · 1 pulse per point',
  fine: 'Final fit −30 to +30 ps · 1 ps · 3 pulses per point',
};
const DEFAULT_POLL_MS = 1000;

const send = (request, path, body) => request(path, { method: 'POST', body: JSON.stringify(body) });

async function waitForPass(request, sample, state, control, {
  pollMs = DEFAULT_POLL_MS, onState = () => {},
} = {}) {
  let stopSent = false;
  for (;;) {
    if (state.run?.sample_name !== sample
        && !(stopSent && !state.running && state.run?.status === 'idle')) {
      throw new Error('The active V0 run changed');
    }
    onState(state);
    if (!state.running && state.run.status !== 'stopping') return state.run;
    if (control.stop && !stopSent) {
      stopSent = true;
      state = await send(request, '/run', { running: false, run_action: 'cancel' });
      continue;
    }
    if (pollMs) await new Promise(resolve => window.setTimeout(resolve, pollMs));
    state = await request('/state');
  }
}

function confirmPlan(expected, preview, session) {
  const actual = preview.plan?.scan_plan;
  if (!preview.commissioned || preview.diagnostic_dark) {
    throw new Error('Real Zero requires commissioned illuminated V0 acquisition');
  }
  if (actual?.fingerprint !== expected.fingerprint || preview.plan?.profile?.reference_quality
    || preview.plan?.real_zero_session !== session) {
    throw new Error('The authorized V0 plan does not match the Real Zero pass');
  }
}

export async function runRealZero({
  folder, centerPs, configure, control, onProgress, pollMs,
  request = pumpProbeRequest,
}) {
  let session;
  let configured = false;
  try {
    session = await send(request, '/real-zero/start', {
      folder, center_ps: centerPs, water_and_beam_confirmed: true,
    });
    while (session.pending) {
      if (control.stop) return { ...session, cancelled: true };
      const { stage, settings, plan, sample_name: sample } = session.pending;
      onProgress({ stage, phase: 'Preparing', session });
      configured = true;
      await configure(settings);
      if (control.stop) return { ...session, cancelled: true };
      const payload = { running: true, run_action: 'new', sample_name: sample, save_path: folder,
        real_zero_session: session.session };
      const preview = await send(request, '/run/plan', payload);
      confirmPlan(plan, preview, session.session);
      if (control.stop) return { ...session, cancelled: true };
      const started = await send(request, '/run', { ...payload, plan_fingerprint: preview.fingerprint });
      const run = await waitForPass(request, sample, started, control, {
        pollMs,
        onState: state => onProgress({ stage, phase: control.stop ? 'Stopping' : 'Acquiring', session,
          point: Math.min((state.current_index ?? 0) + 1, plan.delays_ps.length), points: plan.delays_ps.length }),
      });
      if (control.stop) return { ...session, cancelled: true };
      if (run.status !== 'completed' || !run.artifacts?.h5) {
        throw new Error(run.error || `The ${stage} pass did not save a completed H5`);
      }
      onProgress({ stage, phase: 'Fitting water onset', session });
      session = await send(request, '/real-zero/advance', { folder, session: session.session, h5_path: run.artifacts.h5 });
    }
    if (!Number.isFinite(session.real_zero?.real_zero_ps)) throw new Error('The measured Real Zero is unavailable');
    if (control.stop) return { ...session, cancelled: true };
    return { ...session, folder };
  } finally {
    try {
      if (configured) await configure({});
    } finally {
      if (control.stop && session?.pending) {
        await send(request, '/real-zero/stop', { folder, session: session.session });
      }
    }
  }
}

export default function RealZeroCalibration({
  disabled, running, runningStatus, ready, estimatedZero, createFolder, configure,
  runBusyRef, setRunBusy, onApply, onComplete,
}) {
  const dialog = useRef(null);
  const control = useRef(null);
  const [confirmed, setConfirmed] = useState(false);
  const [center, setCenter] = useState('');
  const [saved, setSaved] = useState(null);
  const [working, setWorking] = useState(false);
  const [progress, setProgress] = useState(null);
  const [outcome, setOutcome] = useState(null);
  const [error, setError] = useState('');
  useEffect(() => () => {
    if (control.current) control.current.stop = true;
  }, []);

  const close = event => {
    event?.preventDefault();
    if (working && !control.current) return;
    if (control.current) control.current.stop = true;
    else dialog.current.close();
  };
  const begin = async () => {
    const centerPs = center.trim() === '' ? NaN : Number(center);
    if (!confirmed || !Number.isFinite(centerPs) || running || runBusyRef.current || !ready) return;
    const operation = { stop: false };
    control.current = operation;
    runBusyRef.current = true;
    setRunBusy(true);
    setWorking(true);
    setProgress(null);
    setOutcome(null);
    setError('');
    try {
      const folder = await createFolder();
      if (!folder || operation.stop) return;
      const result = await runRealZero({
        folder, centerPs, configure, control: operation, onProgress: setProgress,
      });
      setOutcome(result);
      if (!result.cancelled && result.status === 'completed' && result.real_zero) onComplete?.(result.session);
    } catch (issue) {
      setError(issue.message);
    } finally {
      control.current = null;
      runBusyRef.current = false;
      setRunBusy(false);
      setWorking(false);
    }
  };
  const save = async () => {
    if (!outcome?.real_zero || running || runBusyRef.current) return;
    runBusyRef.current = true;
    setRunBusy(true);
    setWorking(true);
    setError('');
    try {
      const zero = outcome.real_zero.real_zero_ps;
      await configure({ real_zero_ps: zero });
      const result = await send(pumpProbeRequest, '/real-zero/save', { folder: outcome.folder, session: outcome.session });
      onApply(zero);
      setSaved(result.project_manifest);
    } catch (issue) {
      setError(issue.message);
    } finally {
      runBusyRef.current = false;
      setRunBusy(false);
      setWorking(false);
    }
  };

  const open = () => {
    setConfirmed(false);
    setCenter(Number.isFinite(estimatedZero) ? String(estimatedZero) : '');
    setSaved(null);
    setProgress(null);
    setOutcome(null);
    setError('');
    dialog.current.showModal();
  };

  return <>
    <button data-help="Review the calibration scan and estimated time zero before starting."
      type="button" disabled={disabled || running || runningStatus === 'stopping' || !ready}
      onClick={open}>Find Real Zero</button>
    <dialog ref={dialog} className="pp-real-zero" aria-labelledby="pp-real-zero-title" onCancel={close}>
      <h2 id="pp-real-zero-title">Find Real Zero on water</h2>
      <p>The scan records water kinetics at 640–660 nm. Faraday opens for each pass and returns to its initial position.</p>
      <label className="pp-real-zero-confirm">
        <input data-help="Confirm the physical water cell and beam conditions specified above." type="checkbox" checked={confirmed} disabled={working}
          onChange={event => setConfirmed(event.target.checked)} />Water in the cell and ready for electrons
      </label>
      <div className="pp-real-zero-settings">
        <label>Estimated Real Zero (ps)<input data-help="Approximate coincidence time in ps used to center the search."
          type="number" step="any" value={center}
          disabled={working} onChange={event => setCenter(event.target.value)} /></label>
      </div>
      {progress && <p role="status">{progress.phase} · {LABELS[progress.stage]}
        {progress.points ? ` · ${progress.point}/${progress.points}` : ''}</p>}
      {(outcome?.manifest || progress?.session?.manifest) && <p>Manifest <code>{outcome?.manifest || progress.session.manifest}</code></p>}
      {outcome?.cancelled && <p role="status">Calibration stopped.</p>}
      {outcome?.real_zero && !outcome.cancelled && <p role="status">
        Measured Real Zero <strong>{outcome.real_zero.real_zero_ps.toFixed(1)} ps</strong> · stage {outcome.real_zero.position_mm.toFixed(2)} mm
      </p>}
      {saved && <p role="status">Saved to Scan settings and <code>{saved}</code></p>}
      {error && <p role="alert">{error}</p>}
      <div className="pp-real-zero-actions">
        {!outcome?.real_zero && <button data-help="Begin the water scan. The sequence moves the delay line and operates Faraday." type="button"
          disabled={working || !confirmed || center.trim() === '' || !Number.isFinite(Number(center))}
          onClick={begin}>Start calibration</button>}
        {outcome?.real_zero && !outcome.cancelled && !saved && <button data-help="Use the fitted time zero as the scan reference." type="button"
          disabled={working || running || disabled} onClick={save}>Save Real Zero</button>}
        <button data-help={working ? "Request cancellation and verify the final equipment state." : "Close calibration without saving a new reference."}
          type="button" onClick={close} disabled={working && !control.current}>{working ? 'Cancel calibration' : 'Close'}</button>
      </div>
    </dialog>
  </>;
}
