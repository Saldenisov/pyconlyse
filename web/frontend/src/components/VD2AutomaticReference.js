import { API_BASE, fetchVd2 } from '../PumpProbeVD2.API_BASE';

async function request(path, body) {
  const response = await fetchVd2(`${API_BASE}${path}`, body ? {
    method: 'POST', credentials: 'include', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
  } : { credentials: 'include' });
  const result = await response.json().catch(() => {
    throw new Error(`Reference request returned an invalid response (HTTP ${response.status})`);
  });
  if (!response.ok || !result.success) throw new Error(result.error || 'Automatic reference failed');
  return result;
}

async function position() {
  const { owis_sample: stage } = await request('/stages/state');
  if (stage?.error || stage?.state !== 'ON' || stage?.axis_state !== 'ON' || !Number.isFinite(stage.position_mm)) {
    throw new Error('OWIS sample position is unavailable. Check Delay Lines.');
  }
  return stage.position_mm;
}

const move = (target, expected) => request('/spectral-reference/sample-position', {
  target_mm: target, expected_mm: expected, faraday_closed: true,
});

export function referenceProgress(run) {
  if (!run) return null;
  switch (run.pending || run.stage) {
    case 'position': return ['Confirm water position', 0];
    case 'move': return ['Moving OWIS to water', 3];
    case 'dark': return [run.pending ? 'Recording blocked-light reference' : 'Set up calibrated Live on water', 7];
    case 'beam': return [run.pending ? 'Searching for Cherenkov' : 'Waiting for Faraday to open', 12];
    case 'finish': return [run.pending ? 'Selecting the spectral reference' : 'Waiting for Faraday to close and light to return', 17];
    case 'restore': return ['Returning OWIS to sample', 20];
    case 'recover': return ['Recovering the original sample position', 20];
    case 'start': return ['Starting measurement', 24];
    default: return null;
  }
}

export default function VD2AutomaticReference({
  run, setRun, referenceKey, referenceContext, waterAtZero, onWaterAtZero, onBegin, canMeasure,
  live, onLive, liveStarting, continuous, blocked, preparationNotice, confirmed, onReference, onMeasurement,
}) {
  const stage = run?.stage;
  const operate = async (operation, work) => {
    let active = { ...run, pending: operation, error: '' };
    const update = changes => {
      active = { ...active, ...changes };
      setRun(active);
    };
    update({});
    try {
      await work(update);
    } catch (error) {
      update({ pending: null, error: error.message });
    }
  };
  const moveToWater = () => operate('move', async update => {
    const origin = run.origin ?? await position();
    update({ origin, context: referenceContext });
    const water = await move(Number(run.waterPosition), origin);
    update({ water: water.position_mm, stage: 'dark', pending: null });
    if (run.fromDisplay && !live) await onLive();
  });
  const complete = async (result, update) => {
    if (run.origin !== undefined && run.stage !== 'start') {
      update({ pending: 'restore', stage: 'restore', result });
      await move(run.origin, run.water);
    }
    const band = onReference(result);
    if (run.measurementDraft) {
      update({ pending: 'start', stage: 'start', result });
      const { measurement, paired } = await request('/paired/measurement/start', {
        ...run.measurementDraft, band: { ...band, ...run.measurementDraft.band }, reference_calibration_key: result.key,
      });
      onMeasurement(paired, measurement);
    }
    setRun(null);
  };
  const advance = () => operate(stage, async update => {
    const key = run.key ?? referenceKey;
    const result = await request('/spectral-reference/automatic', {
      action: stage, token: run.token, key, water_mm: run.water, operator_confirmed: true,
    });
    if (stage === 'finish') {
      await complete(result, update);
    } else {
      update({ key, pending: null, token: result.token ?? run.token, arrival: result.arrival_us,
        wavelengthMin: result.wavelength_min_nm, wavelengthMax: result.wavelength_max_nm,
        stage: stage === 'dark' ? 'beam' : 'finish' });
    }
  });
  const cancel = async () => {
    if (run.origin === undefined) {
      setRun(null);
      return;
    }
    if (!window.confirm('Confirm Faraday is closed and normal camera gain is restored. Return to the sample and cancel?')) return;
    await operate('restore', async () => {
      await move(run.origin, await position());
      setRun(null);
    });
  };

  const waterOption = <label className="vd2-paired-check"><input type="checkbox" checked={waterAtZero}
    disabled={Boolean(run?.pending)} onChange={event => {
      const atZero = event.target.checked;
      onWaterAtZero(atZero);
      if (stage === 'position') setRun({ ...run, waterPosition: atZero ? '0' : '' });
    }} /> Water is at 0 mm</label>;

  if (!run) return <div className="vd2-auto-reference">
    {waterOption}
    {preparationNotice}
    <button type="button" disabled={!referenceContext || blocked} onClick={onBegin}>
      {confirmed ? 'Measure reference again' : 'Find reference automatically'}
    </button>
    {confirmed ? <small role="status">Rows {confirmed.start}–{confirmed.rows - 1}
      {confirmed.range?.spectralBand && ` · ${bandLabel(confirmed.range.spectralBand)}`}
      {Number.isFinite(confirmed.arrivalUs) && ` · Electron arrival ${confirmed.arrivalUs.toPrecision(4)} µs`}</small>
      : null}
  </div>;

  const pendingPreparation = run.fromDisplay && stage === 'position' && run.context == null;
  const current = (pendingPreparation || referenceContext === run.context)
    && (!run.key || !referenceKey || run.key === referenceKey);
  const instructions = {
    dark: `Water is at ${run.water} mm. Keep Faraday closed. ${continuous
      ? 'In Delay Lines, select the Flash lamp preset to move continuous light out of the optical path. ' : ''}`
      + 'Block the probe light upstream of the entrance slit. Leave the Cherenkov path and camera shutters open.',
    beam: 'Dark frames captured. Keep the probe light blocked. Open Faraday and confirm to measure Cherenkov light.',
    finish: `Cherenkov at ${run.arrival?.toPrecision(4)} µs · ${run.wavelengthMin?.toFixed(1)}–${run.wavelengthMax?.toFixed(1)} nm. Normal gain restored. Close Faraday and ${continuous
      ? 'return the Zaber mirror to the Continuous lamp preset and restore the light.' : 'restore the flash light.'}`,
    restore: 'Return to the original sample position before starting the measurement.',
    start: 'Spectral reference ready. Start the paired measurement.',
  };
  const labels = {
    dark: 'Probe blocked · Faraday closed',
    beam: 'Faraday open · Probe blocked',
    finish: 'Faraday closed · Probe restored',
    restore: 'Retry return to sample',
    start: 'Retry measurement start',
  };
  const continueStep = () => {
    if (stage === 'restore' || stage === 'start') return operate(stage, update => complete(run.result, update));
    return advance();
  };

  if (stage === 'position') {
    const controls = <>
      {preparationNotice}
      {waterOption}
      {!waterAtZero && <label>Water position (mm)<input type="number" step="any" value={run.waterPosition}
        disabled={Boolean(run.pending)} onChange={event => setRun({ ...run, waterPosition: event.target.value })} /></label>}
      {run.error && <p role="alert">{run.error}</p>}
      <footer>
        <button type="button" disabled={Boolean(run.pending)} onClick={cancel}>Cancel</button>
        <button type="button" disabled={Boolean(run.pending) || blocked || !current
          || !run.waterPosition.trim() || !Number.isFinite(Number(run.waterPosition))} onClick={moveToWater}>
          {run.pending ? 'Moving to water…' : 'Faraday closed · Move to water'}
        </button>
      </footer>
    </>;
    return waterAtZero && !run.fromDisplay ? <div className="vd2-auto-reference">{controls}</div>
      : <div className="vd2-modal-backdrop"><section className="vd2-phase-dialog" role="dialog" aria-modal="true"
        aria-label="Water position"><header><h2>Water position</h2></header>{controls}</section></div>;
  }

  if (stage === 'recover') return <div className="vd2-auto-reference">
    <p>Reference search was interrupted. Return to the original sample at {run.origin} mm.</p>
    {run.error && <small role="alert">{run.error}</small>}
    <button type="button" disabled={blocked || Boolean(run.pending)} onClick={cancel}>
      {run.pending ? 'Returning to sample…' : 'Return to sample'}
    </button>
  </div>;

  return <div className="vd2-auto-reference">
    <p>{instructions[stage]}</p>
    {preparationNotice}
    {!current && <small role="alert">Camera calibration changed. Restart reference setup.</small>}
    {run.error && <small role="alert">{run.error}</small>}
    <div>
      {stage === 'dark' && !live && !run.fromDisplay && <button type="button" disabled={!current || blocked || liveStarting || Boolean(run.pending)}
        onClick={onLive}>{liveStarting ? 'Starting Live…' : 'Start Live on water'}</button>}
      <button type="button" disabled={!current || !canMeasure || blocked || Boolean(run.pending)} onClick={continueStep}>
        {run.pending ? `${referenceProgress(run)?.[0]}…` : labels[stage]}</button>
      <button type="button" disabled={Boolean(run.pending)} onClick={cancel}>Cancel</button>
    </div>
  </div>;
}

function bandLabel({ center_nm, half_width_nm }) {
  return `${(center_nm - half_width_nm).toFixed(1)}–${(center_nm + half_width_nm).toFixed(1)} nm`;
}
