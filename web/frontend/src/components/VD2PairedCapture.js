import useMeasurementPlan from './VD2MeasurementPlan';
import MeasurementChecklist, { destinationChecks } from '../operator-help/MeasurementChecklist';
import HelpLink, { errorTopic } from '../operator-help/HelpLink';
import { confirmExperimentFolder } from '../experimentFolders';
import { useContext, useEffect, useState } from 'react';
import { createPortal } from 'react-dom';
import { VD2WorkspaceContext } from './VD2OperatorWorkspace';
import { DeskIcon } from './VD2DeskGraphics';
import { API_BASE, fetchVd2, guidedMeasurementActive, roiBounds } from '../PumpProbeVD2.API_BASE';
import VD2FlashLamp from './VD2FlashLamp';
import VD2Dg645Output from './VD2Dg645Output';
import VD2LiveSettings from './VD2LiveSettings';
import VD2AcquisitionReference from './VD2AcquisitionReference';
import VD2MeasurementDemo from './VD2MeasurementDemo';

const SPECTRAL_METHOD = 'pair_cubic_pool';
const METHODS = [
  [SPECTRAL_METHOD, 'Per-pair spectral correction'],
  ['lamp_matched', 'Match BASE by lamp intensity'],
  ['sam_matched', 'SAM + matched BASE → OD of means'],
  ['mean_pair_od', 'Mean OD of adjacent pairs'],
  ['od_of_means', 'OD of mean ABS and BASE'],
  ['sam_od_of_means', 'SAM → OD of means'],
];

const STOP_LABELS = {
  precision_reached: 'Target reached',
  pair_count_reached: 'Pair count reached',
  pair_limit: 'Pair limit reached before the target',
  operator_stop: 'Stopped by operator',
};

function measurementProgress(measurement, protocol, run, pending) {
  const bruit = measurement?.bruit_frames ? 25 : 0;
  const warmup = 15;
  const capture = 55;
  const saving = 5;
  const max = bruit + warmup + capture + saving;
  const ratio = (count, total) => total > 0 ? Math.max(0, Math.min(1, (count ?? 0) / total)) : 0;
  const progress = (label, value) => ({ label, value, max });

  switch (measurement?.status) {
    case 'awaiting_bruit_block':
      return progress('Waiting for the light to be blocked', 0);
    case 'bruit': {
      if (!protocol || protocol.job_id !== measurement.bruit_job_id) return progress('Preparing Bruit', 0);
      if (protocol.lamp_step === 'blocking_light') return progress('Moving lamp mirror to dark position', 0);
      if (protocol.lamp_step === 'restoring_light') return progress('Restoring continuous lamp', 20);
      if (['saving', 'queued', 'processing', 'completed'].includes(protocol.status)) {
        return progress('Saving Bruit to H5', 20 + 5 * ratio(protocol.process_percent, 100));
      }
      return progress('Recording Bruit', 20 * ratio(protocol.frames_recorded, measurement.bruit_frames));
    }
    case 'awaiting_faraday':
      return progress('Waiting for Faraday confirmation', bruit);
    case 'paired':
      if (run?.status === 'saving') return progress('Saving ABS/BASE to H5', bruit + warmup + capture);
      if (run?.status !== 'acquiring') return progress('Preparing ABS/BASE', bruit);
      if (run.stage === 'Warming lamp at 10 Hz') {
        return progress('Warming lamp', bruit + warmup * ratio(run.warmup_frames_recorded, run.warmup_frames));
      }
      return progress('Recording ABS/BASE pairs', bruit + warmup + capture * ratio(run.pairs_recorded, run.pair_limit));
    case 'completed':
      return measurement.close_faraday ? { label: 'Measurement complete', value: max, max } : null;
    default:
      return pending ? progress('Starting measurement', 0) : null;
  }
}

export default function VD2PairedCapture({
  available, sampleMap, directTango = false, mode, onModeChange, run, settings, disabled, roi, preview, protocol, onUpdate, onStop, onBruit, hardwareCheck,
  cameraIdle, live, liveStarting, liveBlocked, onLive, flashLamp, dg645, sampleHolder, instrumentSettings,
  correction, correctionRange, correctionFixed,
  referenceConfirmed, canFixCorrection, canConfirmReference,
  onChangeCorrection, onFixCorrection, onConfirmReference, onBruitFrames,
  referenceCalibrationKey, onResetReference,
  automaticReference, referenceRun,
}) {
  const desk = useContext(VD2WorkspaceContext);
  const draft = desk?.pairedDraft;
  const remember = desk?.setPairedDraft;
  const [first, setFirst] = useState(draft?.first ?? true);
  const [pairs, setPairs] = useState(draft?.pairs ?? (directTango ? '200' : '100'));
  const [limit, setLimit] = useState(draft?.limit ?? (directTango ? '1000' : ''));
  const [target, setTarget] = useState(draft?.target ?? (directTango ? '1' : '2'));
  const [method, setMethod] = useState(draft?.method ?? (directTango ? SPECTRAL_METHOD : 'lamp_matched'));
  const [precisionAxis, setPrecisionAxis] = useState(draft?.precisionAxis ?? 'kinetics');
  const [delayStart, setDelayStart] = useState(draft?.delayStart ?? '');
  const [delayEnd, setDelayEnd] = useState(draft?.delayEnd ?? '');
  const [samSurface, setSamSurface] = useState(draft?.samSurface ?? '3');
  const [photodiode, setPhotodiode] = useState(draft?.photodiode ?? 'auto');
  const [measureBruit, setMeasureBruit] = useState(draft?.measureBruit ?? true);
  useEffect(() => {
    remember?.({first, pairs, limit, target, method, precisionAxis, delayStart, delayEnd, samSurface, measureBruit, photodiode});
  }, [remember, first, pairs, limit, target, method, precisionAxis, delayStart, delayEnd, samSurface, measureBruit, photodiode]);
  const [bruitAttempt, setBruitAttempt] = useState(null);
  const [pending, setPending] = useState(false);
  const [timingSlot, setTimingSlot] = useState(null);
  const [error, setError] = useState('');
  const active = Boolean(run?.active);
  const measurement = protocol?.paired_measurement;
  const lightBlockRequired = measurement?.requires_light_block === true;
  const waitingForLightBlock = measurement?.status === 'awaiting_bruit_block';
  const waitingForFaraday = measurement?.status === 'awaiting_faraday';
  const guidedActive = guidedMeasurementActive(measurement?.status);
  const showOperatorPrompt = waitingForLightBlock || waitingForFaraday || measurement?.close_faraday;
  const operatorTitle = waitingForLightBlock ? 'Block light for Bruit' : waitingForFaraday ? 'Open Faraday' : 'Close Faraday';
  const currentMode = active ? run.mode : mode;
  const fixedCorrection = directTango && currentMode === 'fixed';
  const measurementMethod = fixedCorrection ? SPECTRAL_METHOD : method;
  const corrected = (active ? run.method : measurementMethod) === SPECTRAL_METHOD;
  const delayRange = !fixedCorrection && (delayStart.trim() || delayEnd.trim())
    ? [Number(delayStart), Number(delayEnd)] : null;
  const validDelay = !delayRange || (delayStart.trim() && delayEnd.trim()
    && delayRange.every(Number.isFinite) && delayRange[0] < delayRange[1]);
  const targetMet = run?.precision_first_met_pair != null && Number.isFinite(run?.error_mod)
    && run.error_mod <= run.target_mod;
  const pairLimit = mode === 'precision' && !limit.trim() ? null : Number(mode === 'fixed' ? pairs : limit);
  const validTarget = Number(target) > 0 && Number(target) <= 1000;
  const band = active ? run.band : correctionRange.band;
  const spectralBand = active ? band : correctionRange.spectralBand;
  const needsBruit = run?.status === 'bruit_required' && run.sample_name === settings.runName;
  const bruitReady = bruitAttempt && protocol?.job_id !== bruitAttempt.prior
    && protocol?.phase === 'BRUIT' && protocol?.sample_name === settings.runName && protocol?.status === 'completed';
  const selected = roi && preview?.width > 0 && preview?.height > 0 ? {
    ...Object.fromEntries(Object.entries(roiBounds(roi, preview.width, preview.height))
      .map(([key, value]) => [key, Math.round(value)])),
    width: preview.width, height: preview.height,
  } : null;

  useEffect(() => {
    if (run?.active && run?.mode === 'precision') setTarget(String(run.target_mod));
  }, [run?.active, run?.mode, run?.target_mod]);

  const bruitFrames = Number(settings.framesPerHis ?? 100);
  const blocked = active || disabled || pending || guidedActive || Boolean(measurement?.close_faraday);
  const plan = useMeasurementPlan({sampleMap:directTango && sampleMap, mode, values:instrumentSettings?.values,
    measureBruit, defaultCount:pairLimit, noiseFrames:bruitFrames, disabled:blocked, update:onUpdate});
  if (!available) return null;
  const send = async (action, body) => {
    setPending(true);
    setError('');
    try {
      const response = await fetchVd2(API_BASE + '/paired/' + action, {
        method: 'POST', credentials: 'include',
        headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
      });
      const payload = await response.json();
      if (!response.ok || !payload.success) throw new Error(payload.error || 'Paired acquisition request failed');
      if (payload.measurement) onUpdate(payload.paired, payload.measurement);
      else if (payload.paired) onUpdate(payload.paired);
    } catch (exc) {
      setError(exc.message);
    } finally {
      setPending(false);
    }
  };
  const buildBody = folder => {
    const analysisBand = corrected ? { delay_range: delayRange, precision_axis: fixedCorrection ? 'kinetics' : precisionAxis } : {};
    const body = {
      output_root: folder,
      sample_name: settings.runName,
      sample_description: settings.sampleDescription || '',
      ...(settings.sampleVoice && {sample_voice:settings.sampleVoice}),
      reuse_bruit: directTango ? 'latest' : settings.reuseBruit || 'latest',
      mode,
      first_map_with_electrons: first,
      pair_limit: pairLimit,
      target_mod: mode === 'precision' ? Number(target) : null,
      ...(!directTango && { trigger_source: 'external_rising' }),
      roi: selected,
      band: band ? { ...band, ...analysisBand } : null,
      method: measurementMethod,
      sam_surface_percent: measurementMethod.startsWith('sam_') ? Number(samSurface) : 3,
      ...(directTango && { photodiode_mode: photodiode }),
      ...(directTango && { measure_bruit: measureBruit, bruit_frames: measureBruit ? bruitFrames : null,
        reference_calibration_key: referenceCalibrationKey }),
    };
    return body;
  };
  const start = async () => {
    setPending(true);
    setError('');
    let folder;
    try {
      folder = await confirmExperimentFolder('vd2', settings.outputRoot);
    } catch (error) {
      setError(error.message);
    } finally {
      setPending(false);
    }
    if (!folder) return;
    const body = buildBody(folder);
    return send(directTango ? 'measurement/start' : 'start', body);
  };
  const control = async (path, body, next) => {
    setPending(true);
    setError('');
    try {
      const response = await fetchVd2(API_BASE + path, {
        method: 'POST', credentials: 'include',
        headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
      });
      const data = await response.json();
      if (!response.ok || !data.success) throw new Error(data.error || 'Shutter operation failed');
      await next();
    } catch (exc) {
      setError(exc.message);
    } finally {
      setPending(false);
    }
  };
  const prepareBruit = () => {
    setBruitAttempt({ prior: protocol?.job_id });
    onBruit();
  };
  const recordBruit = () => directTango ? prepareBruit()
    : control('/parameter/streak_shutter', { value: 'Closed' }, prepareBruit);
  const resumePaired = async () => {
    setBruitAttempt(null);
    await start();
  };
  const resume = () => directTango ? resumePaired() : control('/alignment/open-shutters', {}, resumePaired);
  const locked = blocked || plan.running;
  const displayedCenter = active ? band?.center_nm : correctionRange.center ?? correction.center;
  const displayedBandwidth = active && band ? 2 * band.half_width_nm : correctionRange.bandwidth ?? correction.bandwidth;
  const validLimit = pairLimit === null || (Number.isInteger(pairLimit) && pairLimit >= 1 && pairLimit <= 10000);
  const validBruit = !directTango || !measureBruit
    || (Number.isInteger(bruitFrames) && bruitFrames >= (mode === 'precision' ? 8 : 2) && bruitFrames <= 65535);
  const hasReference = Boolean(band && referenceConfirmed && (directTango ? referenceCalibrationKey : correctionFixed));
  const acquisitionReason = plan.unresolved ? 'Review the interrupted plan before starting another run.'
    : settings.noteBusy ? 'Wait for the sample note to finish saving.'
    : referenceRun ? 'Wait for the reference operation to finish.'
    : locked ? 'Check the current operation and acquisition readiness.'
    : !cameraIdle && !(directTango && live) ? 'Wait for the current camera operation to finish.'
    : measurementMethod.startsWith('sam_') && !(Number(samSurface) > 0 && Number(samSurface) <= 100)
      ? 'Set the SAM surface threshold above 0 and at most 100%.'
    : mode === 'precision' && !validTarget ? 'Check the target error for this stop condition.'
    : corrected && !validDelay ? 'Check the analysis delay range.' : '';
  const startReason = acquisitionReason || (!settings.runName?.trim() ? 'Enter a sample name.'
    : !validLimit ? 'Set a whole number of pairs between 1 and 10000.'
    : !validBruit ? `Set Bruit frames between ${mode === 'precision' ? 8 : 2} and 65535.`
    : !hasReference ? 'Set a spectral reference for these settings first.' : '');
  const cannotStart = Boolean(startReason);
  const planBlocked = acquisitionReason || (!hasReference && !plan.cherenkov ? 'Set a spectral reference for these settings first.' : '');
  const progress = directTango ? measurementProgress(measurement, protocol, run, pending) : null;
  const confirmOperatorStep = () => {
    const job_id = measurement.job_id;
    if (waitingForLightBlock) return send('measurement/bruit', { job_id, light_blocked: true });
    if (waitingForFaraday) return send('measurement/confirm', { job_id, faraday_open: true,
      ...(lightBlockRequired && { light_restored: true }) });
    return send('measurement/acknowledge', { job_id, action: 'closed' });
  };
  const lampControl = flashLamp && <VD2FlashLamp compact keepBulb={Boolean(dg645)} {...flashLamp}
    disabled={locked || flashLamp.disabled} enableBlocked={(!dg645 && !live) || flashLamp.enableBlocked} />;
  const liveButton = <button type="button" className={desk ? 'vd2-desk-live' : undefined}
    aria-pressed={live} disabled={locked || liveBlocked || (!live && !cameraIdle)}
    data-help={live ? 'Stop the live preview.' : 'Preview the streak image for signal and region selection before recording.'}
    onClick={onLive}>{desk && <DeskIcon name={live ? 'stop' : 'play'} />}
    {liveStarting ? 'Starting Live…' : desk && live ? 'Stop Live' : 'Live'}</button>;
  const switches = dg645 ? <VD2Dg645Output {...dg645} compact outputLast={!desk} lamp={lampControl} secondaryTarget={timingSlot}
    disabled={locked || dg645.disabled} /> : lampControl;
  const instruments = instrumentSettings && <VD2LiveSettings paired timingSlot={dg645 ? setTimingSlot : undefined} {...instrumentSettings} live={live}
    directTango={directTango} disabled={locked || instrumentSettings.disabled} />;
  return (<>
    <section className="vd2-phase-protocol vd2-paired-capture" aria-label="Paired ABS/BASE acquisition">
      {(!desk || active || guidedActive) && <header><h2>Paired ABS/BASE · 10 Hz</h2><small role="status">{measurement?.status === 'bruit'
        ? (protocol?.status === 'processing' ? 'Saving Bruit to H5' : 'Recording Bruit at 10 Hz')
        : run?.stage || STOP_LABELS[run?.stop_reason] || ''}</small></header>}
      {desk && <div className="vd2-desk-sources">{switches}</div>}
      {sampleHolder?.(locked)}
      <div className="vd2-protocol-settings vd2-paired-settings">
        <label className="vd2-paired-stop-condition" data-help="Use a fixed number of ABS/BASE pairs or stop when the OD reaches the requested precision."><span>Stop condition</span><select value={currentMode} disabled={locked} onChange={event => onModeChange(event.target.value)}>
          <option value="fixed">Fixed pair count</option>
          <option value="precision">Target error</option>
        </select></label>
        <label className="vd2-paired-pair-count" data-help="One pair is one ABS frame and one BASE frame. A limit of 200 pairs records 400 frames."><span className="vd2-paired-count-label">
          <span>{currentMode === 'fixed' ? 'Pairs' : 'Pair limit'}</span>
          {currentMode === 'fixed' && <small aria-hidden="true">{2 * (active ? run.pair_limit : pairLimit)} frames</small>}
        </span><input type="number" min="1" max="10000" step="1"
          placeholder={currentMode === 'precision' ? 'No frame limit' : undefined}
          value={active ? run.pair_limit ?? '' : mode === 'fixed' ? pairs : limit} disabled={locked}
          onChange={event => (mode === 'fixed' ? setPairs : setLimit)(event.target.value)} /></label>
        {directTango && <label className="vd2-paired-bruit-count" data-help="Number of dark camera frames used to estimate detector background."><span>Bruit frames</span><input type="number"
          min={mode === 'precision' ? 8 : 2} max="65535" step="1" value={settings.framesPerHis ?? '100'}
          disabled={locked || !measureBruit} onChange={event => onBruitFrames(event.target.value)} /></label>}
        <label className="vd2-paired-check" data-help="Sets the phase of the alternating frames. Match it to the accelerator and camera trigger order."><input type="checkbox" checked={active ? run.first_map_with_electrons : first}
          disabled={locked} onChange={event => setFirst(event.target.checked)} /> First frame with electrons</label>
        {directTango && <label className="vd2-paired-check" data-help="Record a fresh Bruit or clear this option to reuse a compatible project Bruit.">
          <input type="checkbox" checked={measureBruit} disabled={locked}
            onChange={event => setMeasureBruit(event.target.checked)} /> Measure Bruit</label>}
      </div>
      {directTango && <div className="vd2-diode-mode">
        <label title="10 Hz flash. Auto saves synchronized C1 (DG645 E) and C2 (photodiode) traces when available. Required modes stop on a scope error. 2D also requires a matching air calibration.">
        Photodiode <select disabled={locked} value={active ? run.photodiode_mode ?? 'off'
          : guidedActive ? measurement.photodiode_mode ?? photodiode : photodiode}
          onChange={event => setPhotodiode(event.target.value)}>
          <option value="auto">Auto · save if available</option>
          <option value="off">Off</option>
          <option value="record">Required · save C1 + C2</option>
          <option value="correct">Required · save + 2D correction</option>
        </select>
        </label>
        {run?.photodiode && (!guidedActive || active) && <small title={run.photodiode.detail}>
          {active ? 'C1 + C2' : 'Last run'} · {run.photodiode.status} · {run.photodiode.frames}/{run.frames_recorded} frames
        </small>}
      </div>}
      {!desk && instruments}
      {(!fixedCorrection || currentMode === 'precision') && <div className="vd2-protocol-settings vd2-paired-advanced">
        {!fixedCorrection && <label><span>OD method</span><select data-help="Select the OD calculation used to monitor precision."
          value={active ? run.method : method} disabled={locked} onChange={event => setMethod(event.target.value)}>
          {METHODS.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select></label>}
        {!fixedCorrection && method.startsWith('sam_') && <label><span>SAM intensity tolerance (%)</span>
          <input data-help="Allowed surface deviation for SAM filtering, in percent."
            type="number" min="0.1" max="100" step="any" value={samSurface} disabled={locked}
            onChange={event => setSamSurface(event.target.value)} /></label>}
        {currentMode === 'precision' && <label><span>Maximum error (mOD)</span>
          <input data-help="Desired standard error in mOD for automatic stopping." type="number" min="0.001" max="1000" step="any" value={target}
            disabled={pending || (active ? run.status === 'saving' : disabled)} onChange={event => setTarget(event.target.value)} />
        </label>}
        {corrected && currentMode === 'precision' && <label><span>Precision target for</span>
          <select data-help="Choose which part of the measurement is monitored for precision."
            value={active ? run.precision_axis : precisionAxis} disabled={locked}
            onChange={event => setPrecisionAxis(event.target.value)}>
            <option value="kinetics">Kinetics</option>
            <option value="spectrum">Spectrum</option>
            <option value="both">Kinetics and spectrum</option>
          </select>
        </label>}
      </div>}
      {!active && !guidedActive && !plan.running && <MeasurementChecklist mode="10 Hz · single ABS/BASE recording" checks={[
        hardwareCheck,
        ...destinationChecks(settings.outputRoot, settings.runName, 'vd2-folder-check'),
        {label:'Acquisition', issue:acquisitionReason, value:'No pending operation or analysis blocker',
          topic:errorTopic('vd2', acquisitionReason, 'vd2-disabled')},
        {label:mode === 'precision' ? 'Pair limit' : 'Pairs', issue:!validLimit && 'Use a whole number from 1 to 10000.',
          value:pairLimit === null ? 'No limit set' : `${pairLimit} pairs · ${2 * pairLimit} frames`, topic:'vd2-disabled'},
        directTango && {label:'Bruit', issue:!validBruit && `Use ${mode === 'precision' ? 8 : 2} to 65535 dark frames.`,
          value:measureBruit ? `New background · ${bruitFrames} frames` : 'Reuse requested. Compatibility checked at launch.', topic:'vd2-background'},
        {label:'Spectral reference', issue:!hasReference && 'Confirm the pre-pulse region for these settings.',
          value:'Reference confirmed', topic:'vd2-reference-check'},
      ]}>
        Verify the sample position and first-frame choice. {first ? 'First frame marked ABS.' : 'First frame marked BASE.'}
        {directTango && <> Photodiode mode: {photodiode}. <HelpLink topic="vd2-photodiode-check" label="Scope modes" /></>}
        {plan.menu?.count > 0 && <> For a saved plan, check the rows in Plan Measurement.</>}
      </MeasurementChecklist>}
      <div className="vd2-paired-live" role="group" aria-label="Paired acquisition actions">
        {desk?.liveSlot ? createPortal(liveButton, desk.liveSlot) : liveButton}
        {!desk && switches}
        {plan.button}
        {directTango && <VD2MeasurementDemo disabled={cannotStart} disabledReason={startReason} onStart={start}
          plan={plan.menu} planBlocked={planBlocked} onStartPlan={() => plan.menu.start(buildBody(settings.outputRoot))}>
          {progress && <progress aria-label={progress.label} value={progress.value} max={progress.max ?? 1} />}
        </VD2MeasurementDemo>}
      </div>
      {plan.warning && <small role="alert">{plan.warning}<HelpLink topic="vd2-plan-check" /></small>}
      {measurement?.status === 'stopped' && !measurement.close_faraday && !active &&
        <small role="status">Stopped. Check the sample and Faraday, then use Do Measurement for a fresh run.</small>}
      {progress && <small className="vd2-measure-status" role="status">{progress.label}</small>}
      {directTango && !hasReference && !locked && !referenceRun &&
        <small className="vd2-measure-status" role="status">{plan.cherenkov ? 'A single measurement needs a spectral reference. Right-click for the Cherenkov plan.'
          : 'Set a spectral reference in Live before starting measurement.'}</small>}
      {!directTango && <fieldset className={`vd2-spectral-correction vd2-spectral-range ${correctionFixed || active ? 'is-fixed' : ''}`}>
        <legend>{corrected ? 'OD wavelength range' : 'Spectral Correction Range'}</legend>
        <div className="vd2-protocol-settings">
          <label><span>Center (nm)</span><input data-help="Center wavelength of the analysis band in nm."
            type="number" min="1" step="any" value={displayedCenter ?? ''}
            disabled={locked || correctionFixed} onChange={event => onChangeCorrection('center', event.target.value)} /></label>
          <label><span>Bandwidth (nm)</span><input data-help="Full width of the analysis band in nm."
            type="number" min="0.1" step="any" value={displayedBandwidth ?? ''}
            disabled={locked || correctionFixed} onChange={event => onChangeCorrection('bandwidth', event.target.value)} /></label>
          <button data-help="Lock or unlock the spectral range used for correction."
            type="button" disabled={locked || (!correctionFixed && !canFixCorrection)}
            onClick={onFixCorrection}>{correctionFixed ? 'Unfix' : 'Fix'}</button>
        </div>
        {spectralBand && <small>
          {(spectralBand.center_nm - spectralBand.half_width_nm).toFixed(1)}–{(spectralBand.center_nm + spectralBand.half_width_nm).toFixed(1)} nm
        </small>}
        {!active && !correctionFixed && <small role="status">
          {correctionRange.span
            ? `Calibrated span ${correctionRange.min.toFixed(1)}–${correctionRange.max.toFixed(1)} nm${correctionRange.span < 100 ? ' (less than 100 nm)' : ''}`
            : 'Start Live to see the calibrated span.'}
          {correctionRange.span && !correctionRange.bounds && ' · Adjust the range to fit the calibrated image.'}
        </small>}
      </fieldset>}
      {corrected && !fixedCorrection && <fieldset className="vd2-spectral-correction">
        <legend>{directTango ? 'OD delay range (µs)' : 'OD delay range (camera units)'}</legend>
        <div className="vd2-protocol-settings">
          <label><span>Start delay</span><input data-help="Start of the analysis interval. Leave blank to use the range after the reference."
            type="number" step="any" placeholder="After reference"
            value={active ? run.delay_range?.[0] ?? '' : delayStart} disabled={locked}
            onChange={event => setDelayStart(event.target.value)} /></label>
          <label><span>End delay</span><input data-help="End of the analysis interval. Leave blank to include the rest of the trace."
            type="number" step="any" placeholder="End of trace"
            value={active ? run.delay_range?.[1] ?? '' : delayEnd} disabled={locked}
            onChange={event => setDelayEnd(event.target.value)} /></label>
        </div>
      </fieldset>}
      {!directTango && <fieldset className={`vd2-spectral-correction ${referenceConfirmed || active ? 'is-fixed' : ''}`}>
        <legend>Lamp reference</legend>
        <div className="vd2-protocol-settings">
          <label><span>Lamp reference rows</span><input data-help="Rows before the signal used to measure lamp variation." type="number" min="1" step="1"
            value={active ? band?.monitor_rows ?? correction.monitorRows : correction.monitorRows}
            disabled={locked || referenceConfirmed} onChange={event => onChangeCorrection('monitorRows', event.target.value)} /></label>
          <button data-help="Confirm the reference rows or reopen them for editing."
            type="button" disabled={locked || (!referenceConfirmed && !canConfirmReference)}
            onClick={onConfirmReference}>{referenceConfirmed ? 'Edit' : 'Confirm'}</button>
        </div>
        {corrected && <small>Use rows before the signal.</small>}
      </fieldset>}
      {!directTango && correctionFixed && referenceConfirmed && live && <small>Stop Live before starting Measurement.</small>}
      <div className="vd2-phase-buttons">
        {!directTango && !needsBruit && <button data-help="Start the configured paired acquisition."
          type="button" className="vd2-measure-button" disabled={cannotStart} onClick={start}>Measurement</button>}
        {!directTango && needsBruit && !bruitReady &&
          <button data-help="Record a dark background for the paired measurement."
            type="button" disabled={locked || !cameraIdle || !onBruit} onClick={recordBruit}>Record Bruit</button>}
        {!directTango && needsBruit && bruitReady && <button data-help="Open the shutters and continue the measurement after the background."
          type="button" disabled={cannotStart} onClick={resume}>Open shutters and continue</button>}
        {measurement?.status === 'bruit' && protocol.phase_stop_available &&
          <button data-help="Request a stop during the background recording."
            type="button" className="vd2-stop" disabled={pending || protocol.stop_requested ||
            !['preparing','acquiring'].includes(protocol.status) || measurement.bruit_job_id !== protocol.job_id}
            onClick={onStop}>{protocol.stop_requested ? 'Stopping…' : 'Stop Bruit'}</button>}
        {active && <button data-help="Request a stop to pair acquisition and check the saving status."
          type="button" className="vd2-stop" disabled={pending || run.status === 'saving'} onClick={onStop}>Stop pairs</button>}
        {active && currentMode === 'precision' && <button data-help="Apply the edited precision target to the running acquisition." type="button"
          disabled={pending || run.status === 'saving' || !validTarget || Number(target) === run.target_mod}
          onClick={() => send('target', { job_id: run.job_id, target_mod: Number(target) })}>Set target</button>}
      </div>
      {run?.job_id && (!desk || active || guidedActive) && <div aria-live="polite">
        {run.pairs_recorded}{run.pair_limit != null && ` / ${run.pair_limit}`} pairs
        {Number.isFinite(run.estimate_mod) && <span> · ΔOD {run.estimate_mod.toFixed(2)} mOD</span>}
        {run.mode === 'precision' && Number.isInteger(run.roi_pairs) && run.roi_pairs !== run.pairs_recorded
          && <span> · {run.roi_pairs} pairs used by estimator</span>}
        {run.mode === 'precision' && <span> · Maximum pointwise error {Number.isFinite(run.error_mod) ? run.error_mod.toFixed(2) + ' mOD' : 'estimating'}</span>}
        {targetMet && <strong className="vd2-precision-met"> · Target met at {run.precision_first_met_pair} pairs</strong>}
      </div>}
      {!showOperatorPrompt && (error || measurement?.error || (!guidedActive && run?.error))
        && <small role="alert">{error || measurement?.error || run?.error}<HelpLink area="vd2" message={error || measurement?.error || run?.error} /></small>}
      {run?.manifest_warning && <small role="alert">{run.manifest_warning}<HelpLink topic="treatment-input" /></small>}
      {run?.export_warning && <small role="alert">{run.export_warning}<HelpLink topic="treatment-output" /></small>}
      {run?.treatment_status === 'processing' && <small role="status">Calculating DAT files…</small>}
      {run?.treatment_warning && <small role="alert">{run.treatment_warning}<HelpLink area="treatment" message={run.treatment_warning} /></small>}
      {!plan.running && showOperatorPrompt && <div className="vd2-modal-backdrop">
        <section className="vd2-phase-dialog" role="dialog" aria-modal="true" aria-label={operatorTitle}>
          <header><h2>{operatorTitle}</h2></header>
          {waitingForLightBlock ? <p>Physically block the light at the entrance slit. Keep it blocked until Bruit is saved.</p>
            : waitingForFaraday ? <p>{lightBlockRequired ? 'Bruit saved. Remove the physical light block.'
              : measurement.bruit_frames ? 'Bruit saved.' : 'Using the project Bruit.'} Open Faraday and confirm to start ABS/BASE.</p>
            : <p>{measurement.status === 'completed' && 'ABS/BASE recorded. '}Close Faraday when ready, or leave it open.</p>}
          {(error || measurement.error) && <p role="alert">{error || measurement.error}<HelpLink area="vd2" message={error || measurement.error} /></p>}
          <footer>
            <button data-help="Leave this step without confirming the requested change. Check the actual Faraday position."
              type="button" disabled={pending} onClick={() => send('measurement/acknowledge', {
              job_id: measurement.job_id, action: measurement.close_faraday ? 'left_open' : 'cancel',
            })}>{measurement.close_faraday ? 'Leave open' : 'Cancel'}</button>
            <button data-help="Confirm only after verifying the physical condition shown above."
              type="button" disabled={pending} onClick={confirmOperatorStep}>
              {waitingForLightBlock ? 'Light blocked · Record Bruit' : waitingForFaraday
                ? (lightBlockRequired ? 'Light restored · Faraday is open' : 'Faraday is open') : 'Faraday is closed'}
            </button>
          </footer>
        </section>
      </div>}
    </section>
    {directTango && <VD2AcquisitionReference {...{active, band, locked, correction, correctionRange,
      referenceConfirmed, canConfirmReference, onChangeCorrection, onConfirmReference, onResetReference,
      live, preview, automaticReference, referenceRun}} />}
    {desk && instruments}
  </>);
}
