import HelpLink from './operator-help/HelpLink';
import React, { useCallback, useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { Link, useSearchParams } from 'react-router-dom';
import { fetchWithHardwareApproval } from './api/csrfRequest';
import VD2PrepareChoice from './components/VD2PrepareChoice';
import ElyseStop from './components/ElyseStop';
import ElyseStart from './components/ElyseStart';
import ExperimentStageProgress from './components/ExperimentStageProgress';
import { preparationElapsed, preparationPhase } from './experimentPreparationProgress';
import './css/ExperimentPreparation.css';

const EXPERIMENTS = {
  V0: { controlPath: '/pump-probe-v0' },
  VD2: { controlPath: '/pump-probe-vd2' },
};
const isExperiment = value => Object.prototype.hasOwnProperty.call(EXPERIMENTS, value);

async function readJson(response, fallback) {
  let payload;
  try {
    payload = await response.json();
  } catch (_error) {
    throw new Error(fallback);
  }
  if (!response.ok || payload.success === false) {
    const failure = new Error(payload.error || payload.recommendation || payload.message || fallback);
    failure.checks = payload.checks || payload.steps || [];
    failure.responseReceived = true;
    failure.job = payload.job;
    throw failure;
  }
  return payload;
}

export async function prepareV0(updateStep) {
  updateStep(0, 'running', 'Confirming and enabling required V0 supplies; STANDA and DG645 timing remain read-only.');
  const response = await fetchWithHardwareApproval('/api/pump-probe-v0/hardware/initialize', {
    method: 'POST', credentials: 'include',
  });
  const result = await readJson(response, 'V0 preparation failed');
  [0, 1, 2].forEach((index) => updateStep(index, 'complete', index === 2
    ? 'DG645 timing checked without changes; acquisition not started.' : 'Required V0 equipment checked.'));
  return result;
}

export async function prepareVD2(updateStep) {
  updateStep(0, 'running', 'Reading the streak-camera equipment state.');
  const stateResponse = await fetch('/api/pump-probe-vd2/state', { credentials: 'include' });
  let initialEquipmentAvailable = false;
  if (stateResponse.ok) {
    const state = await stateResponse.json();
    initialEquipmentAvailable = true;
    updateStep(0, 'complete', `Hamamatsu Tango state: ${state.state || 'available'}.`);
  } else {
    updateStep(0, 'warning', 'Some equipment is unavailable; automatic recovery will be attempted.');
  }

  updateStep(1, 'running', 'Starting PDU servers, confirming power, then checking/reinitializing servers and starting VD2 software.');
  const initializeResponse = await fetchWithHardwareApproval('/api/pump-probe-vd2/initialize', {
    method: 'POST',
    credentials: 'include',
  });
  const preparation = await readJson(initializeResponse, 'VD2 automatic preparation failed');
  if (preparation.already_ready) {
    const message = preparation.message || 'VD2 is already running; all checks passed. No restart or settings change was needed.';
    updateStep(0, 'complete', 'All required VD2 equipment checks passed.');
    updateStep(1, 'complete', 'No restart, power change or settings reset was necessary.');
    updateStep(2, 'complete', message);
    return { checks: preparation.steps || [], alreadyReady: true, message };
  }
  if (!initialEquipmentAvailable) {
    updateStep(0, 'complete', 'Initial equipment availability was restored successfully.');
  }
  updateStep(1, 'complete', 'Required VD2 equipment has been prepared.');

  const directTango = preparation.readout_backend === 'tango';
  updateStep(2, 'running', directTango ? 'Checking the VD2 Tango coordinator.' : 'Checking RemoteEx and HPD-TA.');
  const runtimeResponse = await fetch('/api/pump-probe-vd2/runtime/state', { credentials: 'include' });
  const runtime = await readJson(runtimeResponse, 'VD2 final verification failed');
  if (directTango ? !runtime.device?.coordinator?.prepared : !runtime.remoteex_running || !runtime.hpdta_running) {
    updateStep(2, 'error', directTango ? 'VD2 Tango is not prepared.' : 'RemoteEx or HPD-TA is not ready.');
    throw new Error('VD2 software did not reach the ready state');
  }
  updateStep(2, 'complete', directTango ? 'VD2 Tango is prepared.' : 'RemoteEx is connected and HPD-TA is running.');
  return { checks: preparation.steps || [] };
}

function vd2ShutdownHeaders(zeroVoltageConfirmed) {
  if (zeroVoltageConfirmed !== true) throw new Error('Confirm 0 V on the VD2 flash lamp power supply before Unprepare.');
  return { 'X-VD2-Zero-Voltage-Confirmed': 'true' };
}

export async function shutdownVD2(updateStep, zeroVoltageConfirmed) {
  const headers = vd2ShutdownHeaders(zeroVoltageConfirmed);
  updateStep(0, 'running', 'Stopping acquisition, closing shutters and verifying Focus before software closure and power-off.');
  const response = await fetchWithHardwareApproval('/api/pump-probe-vd2/deinitialize', {
    method: 'POST', credentials: 'include', headers,
  });
  const result = await readJson(response, 'VD2 safe shutdown failed');
  updateStep(0, 'complete', result.readout_backend === 'tango' ? 'Acquisition stopped. Focus verified and DCAM released.'
    : 'Acquisition stopped; Focus verified, HPD-TA / RemoteEx closed and SDK ownership released.');
  const warnings = result.warnings || [];
  updateStep(1, warnings.length ? 'warning' : 'complete',
    warnings.length ? warnings.join(' ') : 'VD2 stages stopped without homing; Zaber and shared OWIS supplies retained.');
  updateStep(2, 'complete', result.readout_backend === 'tango' ? result.message
    : 'Flashlamp / camera / trigger supplies verified OFF. Xe lamp cooling power, Zaber power, control supply and unrelated outputs unchanged.');
  return { checks: result.steps || [], message: result.message, warnings };
}

export async function readVD2Lifecycle(experiment = 'VD2') {
  const controller = new AbortController(), timer = setTimeout(() => controller.abort(), 8000);
  let job;
  try {
    const response = await fetch(`/api/pump-probe-${experiment.toLowerCase()}/lifecycle`, {
      credentials: 'include', cache: 'no-store', signal: controller.signal,
    });
    job = (await readJson(response, `Cannot restore ${experiment} preparation state`)).job;
  } finally {clearTimeout(timer);}
  if (!job || !['idle', 'running', 'completed', 'failed', 'interrupted'].includes(job.status)) {
    throw new Error('Invalid preparation snapshot; hardware state is unknown');
  }
  if (job.experiment && job.experiment !== experiment) throw new Error('Wrong experiment snapshot; hardware state is unknown');
  return { ...job, experiment };
}

export async function startVD2Lifecycle(operation, experiment = 'VD2', { restoreChoice, zeroVoltageConfirmed } = {}) {
  const action = operation === 'shutdown' ? 'deinitialize'
    : experiment === 'V0' ? 'hardware/initialize' : 'initialize';
  const options = operation === 'shutdown' && experiment === 'VD2'
    ? { headers: vd2ShutdownHeaders(zeroVoltageConfirmed) }
    : restoreChoice ? { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(restoreChoice) } : {};
  const response = await fetchWithHardwareApproval(`/api/pump-probe-${experiment.toLowerCase()}/${action}?background=1`, {
    method: 'POST', credentials: 'include',
    ...options,
  });
  const payload = await readJson(response, `Cannot start ${experiment} operation`);
  if (!payload.job) throw new Error('Backend does not support durable preparation. Update the web server before retrying.');
  return { ...payload.job, experiment };
}

function V0ShutdownConfirmation({ onCancel, onConfirm }) {
  const okButton = useRef(null);
  const cancelButton = useRef(null);
  useEffect(() => {
    const previousFocus = document.activeElement;
    okButton.current?.focus();
    return () => { previousFocus?.focus(); };
  }, []);

  const handleKeyDown = (event) => {
    if (event.key === 'Escape') {
      event.preventDefault();
      onCancel();
    } else if (event.key === 'Enter') {
      event.preventDefault();
      // Holding Enter must not turn one confirmation into repeated requests.
      if (!event.repeat) {
        if (event.target === cancelButton.current) onCancel();
        else onConfirm();
      }
    } else if (event.key === 'Tab') {
      event.preventDefault();
      (document.activeElement === okButton.current ? cancelButton.current : okButton.current)?.focus();
    }
  };

  return createPortal(
    <div className="experiment-confirmation-backdrop">
      <section className="experiment-shutdown-confirmation" role="alertdialog" aria-modal="true"
        aria-labelledby="experiment-shutdown-confirmation-title" aria-describedby="experiment-shutdown-confirmation-description"
        onKeyDown={handleKeyDown}>
        <h2 id="experiment-shutdown-confirmation-title">Unprepare V0?</h2>
        <p id="experiment-shutdown-confirmation-description">Are you sure you want to safely switch off the V0 experiment?</p>
        <p>Only Andor / UV-vis (SD1 output 1), DG645 (SD2 output 2), Power_current (SD2 output 4) and Power_control (SD2 output 3) will switch off. Acquisition and triggers stop first; V0 TranslationStage1 (OWIS axis 3) then returns to 0 mm with position verification, without homing or redefining coordinates. Andor power is retained until CCD warm-up and SDK release are verified. An unavailable camera server blocks camera power-off and is reported as a failure, not a completed shutdown. Shutdown is blocked while another experiment uses the shared supplies. STANDA / Elysium2, other OWIS axes and shared OWIS power remain unchanged; Tango servers remain running.</p>
        <p className="experiment-confirmation-hint">Click OK or press Enter to begin. Cancel or Escape leaves equipment unchanged.</p>
        <div className="experiment-confirmation-actions">
          <button data-help="Leave V0 prepared. No shutdown request will be sent."
            ref={cancelButton} type="button" className="experiment-confirmation-cancel" onClick={onCancel}>Cancel</button>
          <button data-help="Start the V0 shutdown sequence described above, including the stage return."
            ref={okButton} type="button" className="experiment-shutdown-button" onClick={onConfirm}>OK</button>
        </div>
      </section>
    </div>, document.body
  );
}

function VD2ShutdownConfirmation({ onCancel, onConfirm }) {
  const [zeroVoltageConfirmed, setZeroVoltageConfirmed] = useState(false);
  const cancelButton = useRef(null);
  const checkbox = useRef(null);
  const confirmButton = useRef(null);

  useEffect(() => {
    const previousFocus = document.activeElement;
    cancelButton.current?.focus();
    return () => { previousFocus?.focus(); };
  }, []);

  const handleKeyDown = event => {
    if (event.key === 'Escape') {
      event.preventDefault();
      onCancel();
    } else if (event.key === 'Tab') {
      const last = zeroVoltageConfirmed ? confirmButton.current : cancelButton.current;
      if (event.shiftKey && document.activeElement === checkbox.current) {
        event.preventDefault();
        last?.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        checkbox.current?.focus();
      }
    }
  };

  return createPortal(
    <div className="experiment-confirmation-backdrop">
      <section className="experiment-shutdown-confirmation vd2-voltage-confirmation" role="alertdialog" aria-modal="true"
        aria-labelledby="vd2-zero-voltage-title" aria-describedby="vd2-zero-voltage-instruction" onKeyDown={handleKeyDown}>
        <h2 id="vd2-zero-voltage-title">Set the VD2 flash lamp supply to 0 V</h2>
        <p id="vd2-zero-voltage-instruction">Reduce the voltage on the flash lamp power supply manually. Verify that its display reads <strong>0 V</strong> before continuing.</p>
        <label className="vd2-zero-voltage-check">
          <input data-help="Confirm an independent voltage check. This checkbox does not measure voltage."
            ref={checkbox} type="checkbox" checked={zeroVoltageConfirmed}
            onChange={event => setZeroVoltageConfirmed(event.target.checked)} />
          I verified 0 V on the power supply.
        </label>
        <div className="experiment-confirmation-actions">
          <button data-help="Close without sending an Unprepare request."
            ref={cancelButton} type="button" className="experiment-confirmation-cancel" onClick={onCancel}>Cancel</button>
          <button data-help="Start the VD2 shutdown sequence after the operator check."
            ref={confirmButton} type="button" className="experiment-shutdown-button" disabled={!zeroVoltageConfirmed}
            onClick={() => zeroVoltageConfirmed && onConfirm(zeroVoltageConfirmed)}>Confirm and Unprepare VD2</button>
        </div>
      </section>
    </div>, document.body
  );
}

const ExperimentPreparation = () => {
  const [searchParams, setSearchParams] = useSearchParams();
  const requested = String(searchParams.get('experiment') || 'V0').toUpperCase();
  const [experiment, setExperiment] = useState(isExperiment(requested) ? requested : 'V0');
  const [job, setJob] = useState(null);
  const [restoring, setRestoring] = useState(true);
  const [available, setAvailable] = useState(false);
  const [starting, setStarting] = useState('');
  const [error, setError] = useState('');
  const [connectionError, setConnectionError] = useState('');
  const [restored, setRestored] = useState(false);
  const [clock, setClock] = useState({ server: 0, client: 0 });
  const [now, setNow] = useState(Date.now());
  const [shutdownConfirmation, setShutdownConfirmation] = useState(false);
  const [prepareChoice, setPrepareChoice] = useState(false);
  const [stopOpen, setStopOpen] = useState(false);
  const [startOpen, setStartOpen] = useState(false);
  const requestActive = useRef(false);
  const latestJob = useRef(null);
  const autoStarted = useRef(false);
  const running = Boolean(starting) || job?.status === 'running';
  const operation = starting || job?.operation || 'prepare';
  const locked = restoring || running || shutdownConfirmation || prepareChoice || stopOpen || startOpen || !available;

  const applyJob = useCallback((next, fromPoll = false) => {
    const previous = latestJob.current;
    latestJob.current = next;
    setConnectionError('');
    if (fromPoll && previous && previous.job_id === next.job_id && previous.status === next.status
        && previous.updated_at === next.updated_at && previous.phase === next.phase) return;

    setJob(next);
    setError(next.error || (['failed', 'interrupted'].includes(next.status)
      ? 'Operation did not complete; equipment state is not verified.' : ''));
    if (next.status === 'running' || (previous && previous.job_id !== next.job_id)) setRestored(false);
    if (next.status === 'running') {
      setPrepareChoice(false);
      setShutdownConfirmation(false);
    }
    setClock({ server: next.server_time || Date.now() / 1000, client: Date.now() });
    setNow(Date.now());
  }, []);

  useEffect(() => {
    let active = true;
    setRestoring(true);
    setAvailable(false);
    readVD2Lifecycle(experiment).then(next => {
      if (!active) return;
      applyJob(next);
      setAvailable(true);
      setRestored(next.status !== 'idle' && next.status !== 'running');
      if (next.status !== 'idle') autoStarted.current = true;
    }).catch(failure => {
      if (!active) return;
      setConnectionError(`${failure.message}. Controls remain locked until the backend state is available.`);
      autoStarted.current = true;
    }).finally(() => { if (active) setRestoring(false); });
    return () => { active = false; };
  }, [applyJob, experiment]);

  useEffect(() => {
    if (restoring || starting) return undefined;
    let active = true;
    let timer;
    const poll = async () => {
      try {
        const next = await readVD2Lifecycle(experiment);
        if (active && !requestActive.current) {
          applyJob(next, true);
          setAvailable(true);
        }
      } catch (failure) {
        if (active && !requestActive.current) {
          setAvailable(false);
          setPrepareChoice(false);
          setShutdownConfirmation(false);
          setConnectionError(`${failure.message}. Reconnecting without restarting hardware.`);
        }
      }
      if (active) timer = setTimeout(poll, 1000);
    };
    timer = setTimeout(poll, 1000);
    return () => { active = false; clearTimeout(timer); };
  }, [applyJob, experiment, restoring, starting]);

  useEffect(() => {
    if (!running) return undefined;
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [running]);

  const run = useCallback(async (action, options) => {
    if (requestActive.current || !available || latestJob.current?.status === 'running') return;
    requestActive.current = true;
    setStarting(action);
    setError('');
    setConnectionError('');
    setRestored(false);
    try {
      applyJob(await startVD2Lifecycle(action, experiment, options));
    } catch (failure) {
      if(failure.job?.status==='running'&&(!failure.job.experiment||failure.job.experiment===experiment)) {
        applyJob({...failure.job,experiment});
        setError(failure.message);
        return;
      }
      setError(failure.message || 'Operation failed');
      // A lost POST response does not mean the background job failed to start.
      // Reconcile by GET before allowing another command; never replay the POST.
      if (!failure.responseReceived) {
        setAvailable(false);
        setConnectionError(`${failure.message}. Operation response unavailable. Reading saved progress without repeating the command.`);
      }
    } finally {
      requestActive.current = false;
      setStarting('');
    }
  }, [applyJob, available, experiment]);

  useEffect(() => {
    if (startOpen || stopOpen || restoring || !available || running || searchParams.get('autostart') !== '1' || autoStarted.current) return;
    autoStarted.current = true;
    if (experiment === 'VD2') setPrepareChoice(true);
    else run('prepare');
  }, [available, restoring, run, running, searchParams, experiment, stopOpen, startOpen]);

  const selectExperiment = next => {
    if (!isExperiment(next) || locked) return;
    latestJob.current = null;
    setExperiment(next);
    setJob(null);
    setError('');
    setConnectionError('');
    setRestored(false);
    setRestoring(true);
    setAvailable(false);
    setSearchParams({ experiment: next });
  };
  const serverNow = clock.server + (now - clock.client) / 1000;
  const remaining = Math.max(0, Math.ceil((job?.wait_until || 0) - serverNow));
  const warnings = job?.result?.warnings || [];
  const message = connectionError || error || (restoring ? 'Reading saved operation…'
    : starting ? `${starting === 'shutdown' ? 'Starting safe shutdown' : 'Checking equipment'}…`
    : job?.status === 'running' ? preparationPhase(job.phase)
    : job?.status === 'completed' ? [job.result?.message || job.phase || 'Operation completed.', ...warnings].join(' ')
    : 'Ready. Select Prepare or Unprepare.');
  const failed = Boolean(connectionError || error);
  const relatedHelp = (failed || warnings.length > 0) && <HelpLink area={experiment.toLowerCase()} message={message}
    fallback={operation === 'shutdown' && experiment === 'VD2' ? 'vd2-unprepare' : 'prepare-failed'} />;
  const historical = restored && job?.status !== 'running' && !restoring;
  const previousFailure = historical && !connectionError && ['failed', 'interrupted'].includes(job?.status);
  const completedAt = previousFailure && Number.isFinite(job?.updated_at) ? new Date(job.updated_at * 1000) : null;
  const stageProgress = <ExperimentStageProgress job={job} experiment={experiment} />;

  return (
    <main className="experiment-preparation-page">
      <section className="experiment-preparation-shell" aria-label="Experiment preparation">
        <header className="experiment-preparation-header">
          <h1>Prepare experiment</h1>
          <label className="experiment-preparation-selector" data-help="Choose V0 for the direct line or VD2 for the streak camera. Check the selected name before starting.">Experiment
            <select aria-label="Experiment" value={experiment} disabled={locked} onChange={event => selectExperiment(event.target.value)}>
              <option value="V0">V0</option><option value="VD2">VD2</option>
            </select>
          </label>
        </header>
        <div className="experiment-preparation-actions">
          <button type="button" className="experiment-prepare-button" disabled={locked}
            data-help={locked ? 'Check the current operation or open dialog before starting another operation.'
              : experiment === 'VD2' ? 'Choose how to prepare VD2, then follow each device check in the progress panel.'
              : 'Start V0 preparation. Follow the device checks until preparation completes.'}
            onClick={() => experiment === 'VD2' ? setPrepareChoice(true) : run('prepare')}>
            {running && operation === 'prepare' ? `Preparing ${experiment}...` : `Prepare ${experiment}`}
          </button>
          <button type="button" className="experiment-shutdown-button" disabled={locked}
            data-help={`Review shutdown for ${experiment}. Wait for recording and saving to finish before confirming.`}
            onClick={() => setShutdownConfirmation(true)}>
            {running && operation === 'shutdown' ? `Unpreparing ${experiment}...` : `Unprepare ${experiment}`}
          </button>
          {experiment === 'VD2' && <Link className="experiment-control-link" data-help="Open the camera dark-readout diagnostic. Use Open VD2 controls for a sample recording." to="/pump-probe-vd2?readout=dcam">DCAM dark readout</Link>}
          <Link className="experiment-control-link" data-help={`Open the ${experiment} workspace. This link does not start preparation.`} to={EXPERIMENTS[experiment].controlPath + (experiment === 'VD2' && job?.status === 'completed' && job.result?.restored
            ? `?tab=${job.result.restored.ui?.tab === 'alignment' ? 'alignment' : 'acquisition'}&restore_job=${encodeURIComponent(job.job_id)}` : '')}>Open {experiment} controls</Link>
        </div>
        <div className="elyse-stop-entry">
          <button type="button" className="experiment-prepare-button" disabled={locked}
            data-help="Open accelerator startup controls for SuperVision operators. Use Prepare for the selected experiment."
            onClick={() => setStartOpen(true)}>START ELYSE</button>
          <button type="button" className="experiment-shutdown-button" disabled={running || restoring || prepareChoice || shutdownConfirmation || startOpen}
            data-help="Open accelerator shutdown controls for SuperVision operators. Use Unprepare to shut down only the selected experiment."
            onClick={() => setStopOpen(true)}>STOP ELYSE</button>
          <span>Accelerator controls · SuperVision operators only</span>
        </div>
        {startOpen && <ElyseStart onClose={() => setStartOpen(false)} />}
        {stopOpen && <ElyseStop onClose={() => setStopOpen(false)} />}
        {previousFailure ? (
          <details className="experiment-current-action is-warning" key={job.job_id}>
            <summary data-help="Review the previous operation and its failed checks before retrying.">
              <span role="alert">Previous {experiment} {operation === 'shutdown' ? 'Unprepare' : 'Prepare'} {job.status}
                {completedAt && <> · <time dateTime={completedAt.toISOString()}>
                  {completedAt.toLocaleString('en-GB', { dateStyle: 'medium', timeStyle: 'short' })}
                </time></>}
              </span>
            </summary>
            <p>{message}{relatedHelp}</p>
            {stageProgress}
          </details>
        ) : <>
          <p className={`experiment-current-action${failed ? ' is-error' : warnings.length ? ' is-warning' : ''}`}
            role={failed ? 'alert' : 'status'} aria-live="polite" aria-atomic="true">
            {historical && <span className="experiment-history-label">Last operation · </span>}{message}{relatedHelp}
            {job?.status === 'running' && !starting ? <span role="timer" aria-label="Operation elapsed time" aria-live="off"> · {preparationElapsed(job, serverNow)}</span> : null}
            {running && job?.wait_until && !failed ? <span role="timer" aria-label="Power-up wait"> · {remaining > 0 ? `${remaining} s remaining` : 'Checking power-up completion…'}</span> : null}
          </p>
          {stageProgress}
        </>}
      </section>
      {shutdownConfirmation && (experiment === 'VD2'
        ? <VD2ShutdownConfirmation onCancel={() => setShutdownConfirmation(false)}
          onConfirm={zeroVoltageConfirmed => { setShutdownConfirmation(false); run('shutdown', { zeroVoltageConfirmed }); }} />
        : <V0ShutdownConfirmation onCancel={() => setShutdownConfirmation(false)}
          onConfirm={() => { setShutdownConfirmation(false); run('shutdown'); }} />)}
      {prepareChoice && <VD2PrepareChoice onCancel={() => setPrepareChoice(false)}
        onConfirm={restoreChoice => {setPrepareChoice(false); run('prepare', { restoreChoice });}} />}
    </main>
  );
};

export default ExperimentPreparation;
