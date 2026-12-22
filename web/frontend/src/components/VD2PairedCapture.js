import { useEffect, useState } from 'react';
import { API_BASE, fetchVd2, guidedMeasurementActive, ProfilePlot, roiBounds } from '../PumpProbeVD2.API_BASE';
import VD2FlashLamp from './VD2FlashLamp';
import { referenceProgress } from './VD2AutomaticReference';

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

function odPoints(profile, axis) {
  return profile?.od_mod?.flatMap((y, index) => Number.isFinite(y)
    ? [{ x: profile[axis][index], y, error: profile.se_mod?.[index] }] : []) ?? [];
}

function measurementProgress(measurement, protocol, run, pending, referenceRun) {
  const reference = 25;
  const bruit = (referenceRun?.measurementDraft ? referenceRun.measurementDraft.measure_bruit : measurement?.bruit_frames) ? 25 : 0;
  const warmup = 15;
  const capture = 55;
  const saving = 5;
  const max = reference + bruit + warmup + capture + saving;
  const ratio = (count, total) => total > 0 ? Math.max(0, Math.min(1, (count ?? 0) / total)) : 0;
  const progress = (label, value) => ({ label, value: reference + value, max });
  const searching = referenceProgress(referenceRun);
  if (searching) return { label: searching[0], value: searching[1], max };

  switch (measurement?.status) {
    case 'awaiting_bruit_block':
      return progress('Waiting for the light to be blocked', 0);
    case 'bruit': {
      if (!protocol || protocol.job_id !== measurement.bruit_job_id) return progress('Preparing Bruit', 0);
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
      return pending ? progress('Using saved spectral reference · Starting measurement', 0) : null;
  }
}

export default function VD2PairedCapture({
  available, directTango = false, mode, onModeChange, run, settings, disabled, roi, preview, protocol, onUpdate, onStop, onBruit,
  cameraIdle, live, liveStarting, liveBlocked, onLive, flashLamp, correction, correctionRange, correctionFixed,
  referenceConfirmed, canFixCorrection, canConfirmReference,
  onChangeCorrection, onFixCorrection, onConfirmReference, onBruitFrames,
  referenceCalibrationKey, onResetReference,
  automaticReference, referenceRun, onStartReference,
}) {
  const [first, setFirst] = useState(true);
  const [pairs, setPairs] = useState(directTango ? '200' : '100');
  const [limit, setLimit] = useState(directTango ? '1000' : '');
  const [target, setTarget] = useState(directTango ? '1' : '2');
  const [method, setMethod] = useState(directTango ? SPECTRAL_METHOD : 'lamp_matched');
  const [precisionAxis, setPrecisionAxis] = useState('kinetics');
  const [delayStart, setDelayStart] = useState('');
  const [delayEnd, setDelayEnd] = useState('');
  const [samSurface, setSamSurface] = useState('3');
  const [measureBruit, setMeasureBruit] = useState(true);
  const [manualReferenceOpen, setManualReferenceOpen] = useState(false);
  const [photodiode, setPhotodiode] = useState('off');
  const [bruitAttempt, setBruitAttempt] = useState(null);
  const [pending, setPending] = useState(false);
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
  const showPrecision = active && currentMode === 'precision';
  const corrected = (active ? run.method : measurementMethod) === SPECTRAL_METHOD;
  const kineticsPoints = odPoints(run?.kinetics, 'time');
  const spectrumPoints = odPoints(run?.spectrum, 'wavelength_nm');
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
  const bruitFrames = Number(settings.framesPerHis ?? 100);
  const start = () => {
    const analysisBand = corrected ? { delay_range: delayRange, precision_axis: fixedCorrection ? 'kinetics' : precisionAxis } : {};
    const body = {
      output_root: settings.outputRoot,
      sample_name: settings.runName,
      sample_description: settings.sampleDescription || '',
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
      ...(directTango && photodiode !== 'off' && { photodiode_mode: photodiode }),
      ...(directTango && { measure_bruit: measureBruit, bruit_frames: measureBruit ? bruitFrames : null,
        reference_calibration_key: referenceCalibrationKey }),
    };
    if (directTango && !referenceConfirmed && onStartReference) {
      onStartReference({ ...body, band: analysisBand });
    } else {
      send(directTango ? 'measurement/start' : 'start', body);
    }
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
  const locked = active || disabled || pending || guidedActive || Boolean(measurement?.close_faraday);
  const displayedCenter = active ? band?.center_nm : correctionRange.center ?? correction.center;
  const displayedBandwidth = active && band ? 2 * band.half_width_nm : correctionRange.bandwidth ?? correction.bandwidth;
  const validLimit = pairLimit === null || (Number.isInteger(pairLimit) && pairLimit >= 1 && pairLimit <= 10000);
  const validBruit = !directTango || !measureBruit
    || (Number.isInteger(bruitFrames) && bruitFrames >= (mode === 'precision' ? 8 : 2) && bruitFrames <= 65535);
  const hasReference = Boolean(band && referenceConfirmed && (directTango ? referenceCalibrationKey : correctionFixed));
  const cannotStart = locked || Boolean(referenceRun) || (!cameraIdle && !(directTango && live)) || !settings.runName?.trim() || !validLimit || !validBruit
    || (!hasReference && !onStartReference)
    || (measurementMethod.startsWith('sam_') && !(Number(samSurface) > 0 && Number(samSurface) <= 100))
    || (mode === 'precision' && !validTarget) || (corrected && !validDelay);
  const progress = directTango ? measurementProgress(measurement, protocol, run, pending, referenceRun) : null;
  const confirmOperatorStep = () => {
    const job_id = measurement.job_id;
    if (waitingForLightBlock) return send('measurement/bruit', { job_id, light_blocked: true });
    if (waitingForFaraday) return send('measurement/confirm', { job_id, faraday_open: true,
      ...(lightBlockRequired && { light_restored: true }) });
    return send('measurement/acknowledge', { job_id, action: 'closed' });
  };
  const manualReference = <div className="vd2-protocol-settings vd2-paired-reference">
      <div className="vd2-paired-reference-fields">
        <label><span>Center (nm)</span><input type="number" min="1" step="any" value={displayedCenter ?? ''}
          disabled={locked || referenceConfirmed} onChange={event => onChangeCorrection('center', event.target.value)} /></label>
        <label><span>Bandwidth (nm)</span><input type="number" min="0.1" step="any" value={displayedBandwidth ?? ''}
          disabled={locked || referenceConfirmed} onChange={event => onChangeCorrection('bandwidth', event.target.value)} /></label>
        <label><span>Start row</span><input type="number" min="0" step="1"
          value={active ? band?.monitor_start ?? correction.monitorStart ?? '0' : correction.monitorStart ?? '0'}
          disabled={locked || referenceConfirmed} onChange={event => onChangeCorrection('monitorStart', event.target.value)} /></label>
        <label><span title="Exclusive">End row</span><input aria-label="End row (exclusive)" type="number" min="2" step="1"
          value={active ? band?.monitor_rows ?? correction.monitorRows : correction.monitorRows}
          disabled={locked || referenceConfirmed} onChange={event => onChangeCorrection('monitorRows', event.target.value)} /></label>
      </div>
      <div className="vd2-paired-reference-actions">
        <button type="button" disabled={locked || (!referenceConfirmed && !canConfirmReference)}
          onClick={onConfirmReference}>{referenceConfirmed ? 'Edit reference' : 'Fix reference'}</button>
        <button type="button" disabled={locked} onClick={onResetReference}>Reset</button>
      </div>
    </div>;
  const manualReferenceHint = !referenceConfirmed && !active && (live && preview?.calibration_error
      ? <small role="alert">The dashed box is a pixel guide. {preview.calibration_error}.</small>
      : <small role="status">{!live
        ? 'Start Live on the water reference.'
        : canConfirmReference
          ? 'Drag the reference box on the live image, then click Fix reference.'
          : 'A fresh calibrated frame and a valid pre-pulse window are required.'}</small>);
  return (
    <section className="vd2-phase-protocol vd2-paired-capture" aria-label="Paired ABS/BASE acquisition">
      <header><h2>Paired ABS/BASE · 10 Hz</h2><small role="status">{measurement?.status === 'bruit'
        ? (protocol?.status === 'processing' ? 'Saving Bruit to H5' : 'Recording Bruit at 10 Hz')
        : run?.stage || STOP_LABELS[run?.stop_reason] || ''}</small></header>
      <div className="vd2-protocol-settings vd2-paired-settings">
        <label><span>Stop condition</span><select value={currentMode} disabled={locked} onChange={event => onModeChange(event.target.value)}>
          <option value="fixed">Fixed pair count</option>
          <option value="precision">Target error</option>
        </select></label>
        <label><span className="vd2-paired-count-label">
          <span>{currentMode === 'fixed' ? 'Pairs' : 'Pair limit'}</span>
          {currentMode === 'fixed' && <small aria-hidden="true">{2 * (active ? run.pair_limit : pairLimit)} frames</small>}
        </span><input type="number" min="1" max="10000" step="1"
          placeholder={currentMode === 'precision' ? 'No frame limit' : undefined}
          value={active ? run.pair_limit ?? '' : mode === 'fixed' ? pairs : limit} disabled={locked}
          onChange={event => (mode === 'fixed' ? setPairs : setLimit)(event.target.value)} /></label>
      {directTango && <label className="vd2-diode-mode"
        title="10 Hz flash only. Connect DG645 E to C1 and the photodiode to C2. 2D uses the selected spectral reference (first 30 rows by default), C2 amplitude and decay, and a matching air calibration.">
        Photodiode <select disabled={locked} value={active ? run.photodiode_mode ?? 'off' : photodiode}
          onChange={event => setPhotodiode(event.target.value)}>
          <option value="off">Off</option>
          <option value="record">Save C1 + C2 in H5</option>
          <option value="correct">Save + 2D · amplitude and decay</option>
        </select>
      </label>}
        {!fixedCorrection && <label><span>OD method</span><select value={active ? run.method : method} disabled={locked} onChange={event => setMethod(event.target.value)}>
          {METHODS.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select></label>}
        {!fixedCorrection && method.startsWith('sam_') && <label><span>SAM intensity tolerance (%)</span>
          <input type="number" min="0.1" max="100" step="any" value={samSurface} disabled={locked}
            onChange={event => setSamSurface(event.target.value)} /></label>}
        {currentMode === 'precision' && <label><span>Maximum error (mOD)</span>
          <input type="number" min="0.001" max="1000" step="any" value={target}
            disabled={pending || (active ? run.status === 'saving' : disabled)} onChange={event => setTarget(event.target.value)} />
        </label>}
        {corrected && currentMode === 'precision' && <label><span>Precision target for</span>
          <select value={active ? run.precision_axis : precisionAxis} disabled={locked}
            onChange={event => setPrecisionAxis(event.target.value)}>
            <option value="kinetics">Kinetics</option>
            <option value="spectrum">Spectrum</option>
            <option value="both">Kinetics and spectrum</option>
          </select>
        </label>}
      </div>
      <div className="vd2-protocol-settings vd2-paired-options">
        <label className="vd2-paired-check"><input type="checkbox" checked={active ? run.first_map_with_electrons : first}
          disabled={locked} onChange={event => setFirst(event.target.checked)} /> First frame with electrons</label>
        {directTango && <div className="vd2-paired-bruit">
          <label className="vd2-paired-check"><input type="checkbox" checked={measureBruit} disabled={locked}
            onChange={event => setMeasureBruit(event.target.checked)} /> Measure Bruit</label>
          {measureBruit
            ? <label className="vd2-paired-bruit-count"><span>Bruit frames</span><input type="number"
              min={mode === 'precision' ? 8 : 2} max="65535" step="1" value={settings.framesPerHis ?? '100'}
              disabled={locked} onChange={event => onBruitFrames(event.target.value)} /></label>
            : <small>Latest compatible completed Bruit in project</small>}
        </div>}
      </div>
      <div className="vd2-paired-live">
        <button type="button" aria-pressed={live} disabled={locked || liveBlocked || (!live && !cameraIdle)}
          onClick={onLive}>{liveStarting ? 'Starting Live…' : 'Live'}</button>
        {flashLamp && <VD2FlashLamp compact continuous={flashLamp.continuous} disabled={locked || flashLamp.disabled}
          enableBlocked={!live || flashLamp.enableBlocked} />}
        {directTango && <span className="vd2-measure-action">
          <button type="button" className="vd2-measure-button" disabled={cannotStart} onClick={start}>Do Measurement</button>
          {progress && <progress aria-label={progress.label} value={progress.value} max={progress.max ?? 1} />}
        </span>}
      </div>
      {progress && <small className="vd2-measure-status" role="status">{progress.label}</small>}
      {!directTango && <fieldset className={`vd2-spectral-correction vd2-spectral-range ${correctionFixed || active ? 'is-fixed' : ''}`}>
        <legend>{corrected ? 'OD wavelength range' : 'Spectral Correction Range'}</legend>
        <div className="vd2-protocol-settings">
          <label><span>Center (nm)</span><input type="number" min="1" step="any" value={displayedCenter ?? ''}
            disabled={locked || correctionFixed} onChange={event => onChangeCorrection('center', event.target.value)} /></label>
          <label><span>Bandwidth (nm)</span><input type="number" min="0.1" step="any" value={displayedBandwidth ?? ''}
            disabled={locked || correctionFixed} onChange={event => onChangeCorrection('bandwidth', event.target.value)} /></label>
          <button type="button" disabled={locked || (!correctionFixed && !canFixCorrection)}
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
          <label><span>Start delay</span><input type="number" step="any" placeholder="After reference"
            value={active ? run.delay_range?.[0] ?? '' : delayStart} disabled={locked}
            onChange={event => setDelayStart(event.target.value)} /></label>
          <label><span>End delay</span><input type="number" step="any" placeholder="End of trace"
            value={active ? run.delay_range?.[1] ?? '' : delayEnd} disabled={locked}
            onChange={event => setDelayEnd(event.target.value)} /></label>
        </div>
      </fieldset>}
      {!directTango && <fieldset className={`vd2-spectral-correction ${referenceConfirmed || active ? 'is-fixed' : ''}`}>
        <legend>Lamp reference</legend>
        <div className="vd2-protocol-settings">
          <label><span>Lamp reference rows</span><input type="number" min="1" step="1"
            value={active ? band?.monitor_rows ?? correction.monitorRows : correction.monitorRows}
            disabled={locked || referenceConfirmed} onChange={event => onChangeCorrection('monitorRows', event.target.value)} /></label>
          <button type="button" disabled={locked || (!referenceConfirmed && !canConfirmReference)}
            onClick={onConfirmReference}>{referenceConfirmed ? 'Edit' : 'Confirm'}</button>
        </div>
        {corrected && <small>Use rows before the signal.</small>}
      </fieldset>}
      {directTango && <section aria-label="Spectral reference" className={`vd2-spectral-correction vd2-spectral-range ${referenceConfirmed || active ? 'is-fixed' : ''}`}>
        <div className={referenceRun ? 'vd2-reference-row is-running' : 'vd2-reference-row'}>
          <strong>Spectral reference</strong>
          {automaticReference || manualReference}
          {automaticReference && !referenceRun && <button type="button" className="vd2-manual-reference-toggle"
            aria-expanded={manualReferenceOpen} onClick={() => setManualReferenceOpen(current => !current)}>Manual reference</button>}
        </div>
        {automaticReference && !referenceRun && manualReferenceOpen && manualReference}
        {(!automaticReference || (!referenceRun && manualReferenceOpen)) && manualReferenceHint}
      </section>}
      {!directTango && correctionFixed && referenceConfirmed && live && <small>Stop Live before starting Measurement.</small>}
      <div className="vd2-phase-buttons">
        {!directTango && !needsBruit && <button type="button" className="vd2-measure-button" disabled={cannotStart} onClick={start}>Measurement</button>}
        {!directTango && needsBruit && !bruitReady &&
          <button type="button" disabled={locked || !cameraIdle || !onBruit} onClick={recordBruit}>Record Bruit</button>}
        {!directTango && needsBruit && bruitReady && <button type="button" disabled={cannotStart} onClick={resume}>Open shutters and continue</button>}
        {active && <button type="button" className="vd2-stop" disabled={pending || run.status === 'saving'} onClick={onStop}>Stop pairs</button>}
        {active && currentMode === 'precision' && <button type="button"
          disabled={pending || run.status === 'saving' || !validTarget || Number(target) === run.target_mod}
          onClick={() => send('target', { job_id: run.job_id, target_mod: Number(target) })}>Set target</button>}
      </div>
      {run?.job_id && <div aria-live="polite">
        {run.pairs_recorded}{run.pair_limit != null && ` / ${run.pair_limit}`} pairs
        {Number.isFinite(run.estimate_mod) && <span> · ΔOD {run.estimate_mod.toFixed(2)} mOD</span>}
        {run.mode === 'precision' && Number.isInteger(run.roi_pairs) && run.roi_pairs !== run.pairs_recorded
          && <span> · {run.roi_pairs} pairs used by estimator</span>}
        {run.mode === 'precision' && <span> · Maximum pointwise error {Number.isFinite(run.error_mod) ? run.error_mod.toFixed(2) + ' mOD' : 'estimating'}</span>}
        {targetMet && <strong className="vd2-precision-met"> · Target met at {run.precision_first_met_pair} pairs</strong>}
      </div>}
      {(kineticsPoints.length > 0 || spectrumPoints.length > 0 || showPrecision) && <section
        className={showPrecision ? 'vd2-paired-progress' : undefined}
        role={showPrecision ? 'dialog' : undefined}
        aria-label={showPrecision ? (run.method === SPECTRAL_METHOD ? 'Live OD' : 'Live OD kinetics') : undefined}>
        <div className={spectrumPoints.length ? 'vd2-paired-profiles' : undefined}>
          {kineticsPoints.length > 0 && <ProfilePlot title="OD kinetics (mOD)"
            summary={precisionSummary(run.kinetics_error_mod ?? (run.method !== SPECTRAL_METHOD ? run.error_mod : null))}
            axis={run.time_scale ? `Time (${run.time_scale})` : 'Time'} hideLegend scale={1}
            series={[{ id: 'od', index: 0, color: '#4c98da', points: kineticsPoints }]} />}
          {spectrumPoints.length > 0 && <ProfilePlot title="OD spectrum (mOD)"
            summary={precisionSummary(run.spectrum_error_mod)} axis="Wavelength (nm)" hideLegend scale={1}
            series={[{ id: 'od', index: 0, color: '#63cb90', points: spectrumPoints }]} />}
        </div>
        {!kineticsPoints.length && !spectrumPoints.length && <p role="status">{run.stage || 'Waiting for the first OD estimate'}</p>}
        {run.error_reference === 'fixed_bruit' && <small>Standard error with fixed Bruit reference</small>}
      </section>}
      {!showOperatorPrompt && (error || measurement?.error || (!guidedActive && run?.error))
        && <small role="alert">{error || measurement?.error || run?.error}</small>}
      {measurement?.sample_name && measurement.sample_name !== settings.runName && <small>
        Run name: {measurement.sample_name}
      </small>}
      {run?.manifest_warning && <small role="alert">{run.manifest_warning}</small>}
      {run?.export_warning && <small role="alert">{run.export_warning}</small>}
      {run?.treatment_status === 'processing' && <small role="status">Calculating DAT files…</small>}
      {run?.dat_paths?.averaged && <small title={run.dat_paths.averaged}>Average DAT saved</small>}
      {run?.dat_paths?.matched_spectral_sum && <small title={run.dat_paths.matched_spectral_sum}>Spectral DAT saved</small>}
      {run?.treatment_warning && <small role="alert">{run.treatment_warning}</small>}
      {run?.h5_path && !active && <small title={run.h5_path}>{run.h5_path}</small>}
      {showOperatorPrompt && <div className="vd2-modal-backdrop">
        <section className="vd2-phase-dialog" role="dialog" aria-modal="true" aria-label={operatorTitle}>
          <header><h2>{operatorTitle}</h2></header>
          {waitingForLightBlock ? <p>Physically block the light at the entrance slit. Keep it blocked until Bruit is saved.</p>
            : waitingForFaraday ? <p>{lightBlockRequired ? 'Bruit saved. Remove the physical light block.'
              : measurement.bruit_frames ? 'Bruit saved.' : 'Using the project Bruit.'} Open Faraday and confirm to start ABS/BASE.</p>
            : <p>{measurement.status === 'completed' && 'ABS/BASE recorded. '}Close Faraday when ready, or leave it open.</p>}
          {(error || measurement.error) && <p role="alert">{error || measurement.error}</p>}
          <footer>
            <button type="button" disabled={pending} onClick={() => send('measurement/acknowledge', {
              job_id: measurement.job_id, action: measurement.close_faraday ? 'left_open' : 'cancel',
            })}>{measurement.close_faraday ? 'Leave open' : 'Cancel'}</button>
            <button type="button" disabled={pending} onClick={confirmOperatorStep}>
              {waitingForLightBlock ? 'Light blocked · Record Bruit' : waitingForFaraday
                ? (lightBlockRequired ? 'Light restored · Faraday is open' : 'Faraday is open') : 'Faraday is closed'}
            </button>
          </footer>
        </section>
      </div>}
    </section>
  );
}

function precisionSummary(error) {
  return Number.isFinite(error) ? `Max SE ${error.toFixed(2)} mOD` : undefined;
}
