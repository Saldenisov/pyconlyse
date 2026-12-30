import { useState } from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import PairedCapturePanel from './VD2PairedCapture';
import { fetchVd2 } from '../PumpProbeVD2.API_BASE';
import { DEFAULT_PAIRED_CORRECTION, pairedSpectralRegion } from '../vd2RoiMath';
import { confirmExperimentFolder } from '../experimentFolders';

jest.mock('../PumpProbeVD2.API_BASE', () => ({
  ...jest.requireActual('../PumpProbeVD2.API_BASE'), fetchVd2: jest.fn(),
}));
jest.mock('../experimentFolders', () => ({
  confirmExperimentFolder: jest.fn(),
}));

beforeEach(() => {
  localStorage.clear();
  confirmExperimentFolder.mockImplementation(async (_experiment, path) => path);
});

const band = { center_nm: 510, half_width_nm: 60, monitor_rows: 5 };
const props = {
  cameraIdle: true, live: false, correctionFixed: true, referenceConfirmed: true,
  referenceCalibrationKey: 'a'.repeat(64),
  correctionRange: { band, spectralBand: band },
  correction: { ...DEFAULT_PAIRED_CORRECTION, monitorRows: '5' },
  available: true,
  settings: { outputRoot: 'E:/DATA_VD2/test', runName: 'sample', reuseBruit: 'latest' },
  preview: { width: 10, height: 20 },
  onUpdate: jest.fn(), onStop: jest.fn(),
};

function VD2PairedCapture(props) {
  const [mode, setMode] = useState('fixed');
  return <PairedCapturePanel {...props} mode={mode} onModeChange={setMode} />;
}

test('paired acquisition shows only the requested camera controls and A, E and G in µs', () => {
  const onApply = jest.fn();
  render(<VD2PairedCapture {...props} instrumentSettings={{ onApply, values: {
    mcp_gain: 10, time_range: '1 us', gate_mode: 'Normal', streak_trigger_mode: 'Single',
    delay_a: 0.021887123456, delay_b: 0.021889123456, delay_e: 0.022, delay_g: 0.023,
  } }} />);
  const controls = within(screen.getByRole('group', { name: 'Paired instrument settings' }));
  for (const label of ['II-Gain', 'Gate mode', 'Time range', 'Mode', 'Delay A', 'Delay E', 'Delay G']) {
    expect(controls.getByLabelText(label)).toBeVisible();
  }
  for (const label of ['Trig. mode', 'Trigger status', 'Delay B']) expect(controls.queryByLabelText(label)).toBeNull();
  const b = controls.getByLabelText('Delay E');
  expect(b).toHaveValue(22000);
  fireEvent.focus(b);
  fireEvent.change(b, { target: { value: '21890.123456' } });
  fireEvent.blur(b);
  expect(onApply.mock.calls[0][0]).toBe('delay_e');
  expect(Number(onApply.mock.calls[0][1])).toBeCloseTo(0.021890123456, 12);
});

test('precision mode sends the wavelength band and operator phase', async () => {
  fetchVd2.mockResolvedValueOnce({ ok: true, json: async () => ({ success: true, paired: { active: true } }) });
  const view = render(<VD2PairedCapture {...props} />);
  fireEvent.change(screen.getByLabelText('Stop condition'), { target: { value: 'precision' } });
  expect(screen.getByRole('button', { name: 'Measurement' })).toBeEnabled();
  view.rerender(<VD2PairedCapture {...props} roi={{ x0: 8, x1: 2, y0: 4, y1: 8 }} />);
  fireEvent.click(screen.getByLabelText('First frame with electrons'));
  fireEvent.click(screen.getByRole('button', { name: 'Measurement' }));
  await waitFor(() => expect(props.onUpdate).toHaveBeenCalledWith({ active: true }));
  const [url, options] = fetchVd2.mock.calls.at(-1);
  expect(url).toBe('/api/pump-probe-vd2/paired/start');
  expect(JSON.parse(options.body)).toMatchObject({
    first_map_with_electrons: false, mode: 'precision', target_mod: 2, method: 'lamp_matched',
    band,
    roi: { x0: 2, x1: 8, y0: 4, y1: 8, width: 10, height: 20 },
  });
});

test('shows signed OD and permits stopping the recording', () => {
  render(<VD2PairedCapture {...props} run={{ active: true, status: 'acquiring', mode: 'precision',
    job_id: 'job', target_mod: 2, first_map_with_electrons: true, trigger_source: 'external_rising',
    pairs_recorded: 200, pair_limit: 5000, estimate_mod: -6.32, error_mod: 1.85 }} />);
  expect(screen.getByText('· ΔOD -6.32 mOD')).toBeInTheDocument();
  expect(screen.getByText('· Maximum pointwise error 1.85 mOD')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Stop pairs' }));
  expect(props.onStop).toHaveBeenCalled();
});

test('missing Bruit closes the streak shutter and resumes after the new reference is verified', async () => {
  const onBruit = jest.fn();
  const previous = { job_id: 'older', phase: 'BASE', status: 'completed' };
  const run = { job_id: 'paired', sample_name: 'sample', status: 'bruit_required', active: false };
  fetchVd2.mockResolvedValue({ ok: true, json: async () => ({ success: true, paired: { active: true } }) });
  const view = render(<VD2PairedCapture {...props} run={run} protocol={previous} onBruit={onBruit} />);
  fireEvent.click(screen.getByRole('button', { name: 'Record Bruit' }));
  await waitFor(() => expect(onBruit).toHaveBeenCalled());
  expect(fetchVd2.mock.calls.at(-1)[0]).toMatch(/parameter\/streak_shutter$/);
  view.rerender(<VD2PairedCapture {...props} run={run} onBruit={onBruit}
    protocol={{ job_id: 'new-bruit', phase: 'BRUIT', sample_name: 'sample', status: 'completed' }} />);
  fireEvent.click(screen.getByRole('button', { name: 'Open shutters and continue' }));
  await waitFor(() => expect(fetchVd2.mock.calls.at(-1)[0]).toMatch(/paired\/start$/));
  expect(fetchVd2.mock.calls.at(-2)[0]).toMatch(/alignment\/open-shutters$/);
});


test('both selections are required to start a measurement', () => {
  const view = render(<VD2PairedCapture {...props} referenceConfirmed={false} />);
  expect(screen.getByRole('button', { name: 'Measurement' })).toBeDisabled();
  expect(screen.getByRole('button', { name: 'Confirm' })).toBeDisabled();
  expect(screen.getByLabelText('Bandwidth (nm)')).toBeDisabled();
  expect(screen.getByLabelText('Lamp reference rows')).toBeEnabled();

  view.rerender(<VD2PairedCapture {...props} correctionFixed={false} />);
  expect(screen.getByRole('button', { name: 'Measurement' })).toBeDisabled();
  expect(screen.getByLabelText('Bandwidth (nm)')).toBeEnabled();
  expect(screen.getByLabelText('Lamp reference rows')).toBeDisabled();
});

test('live paired capture explains why the spectral reference box is missing', () => {
  const preview = { ...props.preview, calibration_error: 'Kymera wavelength is outside the measured calibration scan' };
  const view = render(<VD2PairedCapture {...props} directTango live referenceConfirmed={false}
    correctionRange={{}} preview={preview} />);
  expect(screen.getByRole('alert')).toHaveTextContent(preview.calibration_error);
  expect(screen.queryByText('Start Live to inspect the pre-pulse reference.')).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Fix reference' })).toBeDisabled();

  view.rerender(<VD2PairedCapture {...props} directTango live referenceConfirmed={false} canConfirmReference />);
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  expect(screen.getByText('Drag the reference box on the live image, then click Fix reference.')).toBeVisible();
  expect(screen.getByRole('button', { name: 'Fix reference' })).toBeEnabled();
});

test.each([true, false])('guided 10 Hz requires physical light blocking only when needed (%s)', async requiresLightBlock => {
  const onUpdate = jest.fn();
  const initial = { job_id: 'workflow', status: requiresLightBlock ? 'awaiting_bruit_block' : 'bruit',
    bruit_frames: 100, requires_light_block: requiresLightBlock };
  fetchVd2.mockResolvedValue({ ok: true, json: async () => ({ success: true, measurement: initial }) });
  const guided = { ...props, directTango: true, cameraIdle: false, live: true, onUpdate };
  const view = render(<VD2PairedCapture {...guided} />);
  const start = screen.getByRole('button', { name: 'Do Measurement' });
  const actions = screen.getByRole('group', {name:'Paired acquisition actions'});
  expect(actions).toContainElement(start);
  expect(actions).toContainElement(screen.getByRole('button', { name: 'Live' }));
  expect(screen.getByLabelText('Measure Bruit')).toBeChecked();
  expect(screen.queryByLabelText('5 Hz sync')).not.toBeInTheDocument();
  expect(screen.queryByLabelText('OD method')).not.toBeInTheDocument();
  expect(screen.queryByLabelText('Start delay')).not.toBeInTheDocument();
  const diode = screen.getByLabelText('Photodiode');
  expect(diode).toHaveValue('auto');
  fireEvent.change(diode, {target: {value: 'record'}});
  fireEvent.click(start);
  await waitFor(() => expect(onUpdate).toHaveBeenCalledWith(undefined, initial));
  let [url, options] = fetchVd2.mock.calls.at(-1);
  expect(url).toMatch(/measurement\/start$/);
  expect(JSON.parse(options.body)).toMatchObject({ photodiode_mode: 'record', measure_bruit: true, bruit_frames: 100, method: 'pair_cubic_pool',
    band, reference_calibration_key: props.referenceCalibrationKey });
  expect(JSON.parse(options.body)).not.toHaveProperty('trigger_source');
  view.rerender(<VD2PairedCapture {...guided} disabled protocol={{ paired_measurement: initial }} />);
  const prompt = screen.queryByRole('dialog', { name: 'Block light for Bruit' });
  expect(Boolean(prompt)).toBe(requiresLightBlock);
  const lightStep = screen.queryByRole('progressbar', { name: 'Waiting for the light to be blocked' });
  expect(Boolean(lightStep)).toBe(requiresLightBlock);
  if (requiresLightBlock) fireEvent.click(within(prompt).getByRole('button', { name: 'Light blocked · Record Bruit' }));
  await waitFor(() => expect(onUpdate).toHaveBeenCalledTimes(requiresLightBlock ? 2 : 1));
  const darkRequests = fetchVd2.mock.calls.filter(([path]) => path.endsWith('/measurement/bruit'));
  expect(darkRequests.map(([,request]) => JSON.parse(request.body))).toEqual(
    requiresLightBlock ? [{job_id:'workflow', light_blocked:true}] : []);
  view.rerender(<VD2PairedCapture {...guided} disabled protocol={{ paired_measurement: { ...initial, status: 'awaiting_faraday' } }} />);
  expect(screen.getByRole('dialog', { name: 'Open Faraday' })).toBeVisible();
  expect(Boolean(screen.queryByText(/Remove the physical light block/))).toBe(requiresLightBlock);
  fireEvent.click(screen.getByRole('button', {
    name: requiresLightBlock ? 'Light restored · Faraday is open' : 'Faraday is open',
  }));
  await waitFor(() => expect(onUpdate).toHaveBeenCalledTimes(requiresLightBlock ? 3 : 2));
  [url, options] = fetchVd2.mock.calls.at(-1);
  expect(url).toMatch(/measurement\/confirm$/);
  expect(JSON.parse(options.body)).toEqual({ job_id: 'workflow', faraday_open: true,
    ...(requiresLightBlock && { light_restored: true }) });

  view.rerender(<VD2PairedCapture {...guided} protocol={{ paired_measurement: { ...initial, status: 'completed', close_faraday: true } }} />);
  fireEvent.click(screen.getByRole('button', { name: 'Leave open' }));
  await waitFor(() => expect(onUpdate).toHaveBeenCalledTimes(requiresLightBlock ? 4 : 3));
  [url, options] = fetchVd2.mock.calls.at(-1);
  expect(url).toMatch(/measurement\/acknowledge$/);
  expect(JSON.parse(options.body)).toEqual({ job_id: 'workflow', action: 'left_open' });
});

test('guided fixed count requires a reference and can reuse one without Live', () => {
  const view = render(<VD2PairedCapture {...props} directTango referenceConfirmed={false} />);
  fireEvent.click(screen.getByText('Before measurement'));
  expect(screen.getByRole('link', {name:'Help for Spectral reference'})).toHaveAttribute('href','/help#vd2-reference-check');
  const start = screen.getByRole('button', { name: 'Do Measurement' });
  expect(start.closest('[data-help]')).toHaveAttribute('data-help', expect.stringContaining('Set a spectral reference'));
  const condition = screen.getByLabelText('Stop condition');
  expect(start).toBeDisabled();
  expect(screen.getByLabelText('Center (nm)')).toBeVisible();
  expect(screen.getByLabelText('Start row')).toBeVisible();
  expect(screen.queryByLabelText('Start delay')).not.toBeInTheDocument();
  fireEvent.change(condition, { target: { value: 'precision' } });
  expect(start).toBeDisabled();
  expect(screen.getByLabelText('Center (nm)')).toBeVisible();
  expect(screen.getByLabelText('Start delay')).toBeVisible();
  fireEvent.change(condition, { target: { value: 'fixed' } });
  view.rerender(<VD2PairedCapture {...props} directTango />);
  expect(screen.queryByText('Help for Spectral reference')).toBeNull();
  expect(start).toBeEnabled();
  expect(screen.getByRole('button', { name: 'Edit reference' })).toBeVisible();
});

test('the bulb beside Live can toggle the lamp during Live and locks during paired measurement', async () => {
  const originalFetch = global.fetch;
  let relayRequested = false;
  const updates = [];
  global.fetch = jest.fn(async (_url, options) => {
    if (options?.method === 'POST') {
      relayRequested = JSON.parse(options.body).enabled;
      updates.push(relayRequested);
    }
    return { ok: true, json: async () => ({ success: true, configured: true, relay_requested: relayRequested }) };
  });
  const liveProps = { ...props, directTango: true, flashLamp: {} };
  const view = render(<VD2PairedCapture {...liveProps} />);
  try {
    const bulb = screen.getByRole('button', { name: 'Flash Lamp' });
    const liveButton = screen.getByRole('button', { name: 'Live' });
    const actions = screen.getByRole('group',{name:'Paired acquisition actions'});
    expect(actions).toContainElement(liveButton);
    expect(actions).toContainElement(bulb);
    await waitFor(() => expect(bulb).toHaveAttribute('aria-pressed', 'false'));
    expect(bulb).toBeDisabled();
    view.rerender(<VD2PairedCapture {...liveProps} cameraIdle={false} live />);
    expect(bulb).toBeEnabled();
    fireEvent.click(bulb);
    await waitFor(() => expect(bulb).toHaveAttribute('aria-pressed', 'true'));
    fireEvent.click(bulb);
    await waitFor(() => expect(bulb).toHaveAttribute('aria-pressed', 'false'));
    view.rerender(<VD2PairedCapture {...liveProps} live protocol={{ paired_measurement: { status: 'paired' } }} />);
    expect(bulb).toBeDisabled();
    expect(updates).toEqual([true, false]);
  } finally {
    view.unmount();
    global.fetch = originalFetch;
  }
});

test('Do Measurement stays separate from operator-controlled spectral reference setup', async () => {
  fetchVd2.mockClear();
  fetchVd2.mockResolvedValueOnce({ ok: true, json: async () => ({ success: true }) });
  const guided = { ...props, directTango: true, automaticReference: <button>Find reference automatically</button> };
  const view = render(<VD2PairedCapture {...guided} referenceConfirmed={false} referenceCalibrationKey={null} />);
  const start = screen.getByRole('button', { name: 'Do Measurement' });
  expect(start).toBeDisabled();
  expect(screen.getByText('Set a spectral reference in Live before starting measurement.')).toBeVisible();
  fireEvent.click(start);
  expect(fetchVd2).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: 'Manual reference' }));
  expect(screen.getByRole('button', { name: 'Fix reference' })).toBeVisible();
  view.rerender(<VD2PairedCapture {...guided} />);
  fireEvent.click(start);
  await waitFor(() => expect(fetchVd2).toHaveBeenCalledTimes(1));
  expect(fetchVd2.mock.calls[0][0]).toMatch(/measurement\/start$/);
  expect(JSON.parse(fetchVd2.mock.calls[0][1].body).reference_calibration_key).toBe(props.referenceCalibrationKey);
});

test('Do Measurement fills one progress bar from Bruit through saving', () => {
  const measurement = { job_id: 'workflow', bruit_job_id: 'dark', status: 'bruit', bruit_frames: 100 };
  const guided = { ...props, directTango: true, run: { active: true, mode: 'fixed', status: 'acquiring',
    stage: 'Recording 10 Hz pairs', pair_limit: 200, pairs_recorded: 60, first_map_with_electrons: true,
    trigger_source: 'external_rising', warmup_frames: 100, band } };
  const view = render(<VD2PairedCapture {...guided} run={null}
    referenceRun={{ stage: 'position', pending: 'move' }} />);
  expect(screen.queryByRole('progressbar')).not.toBeInTheDocument();
  for (const [lamp_step, label] of [['blocking_light', 'Moving lamp mirror to dark position'],
    ['restoring_light', 'Restoring continuous lamp']]) {
    view.rerender(<VD2PairedCapture {...guided} run={null} protocol={{
      paired_measurement: measurement, job_id: 'dark', status: 'preparing', lamp_step,
    }} />);
    expect(screen.getByRole('progressbar', { name: label })).toBeVisible();
    expect(screen.queryByRole('dialog', { name: 'Block light for Bruit' })).not.toBeInTheDocument();
  }
  view.rerender(<VD2PairedCapture {...guided} protocol={{
    paired_measurement: measurement, job_id: 'dark', status: 'acquiring', frames_recorded: 50,
  }} />);
  const action = screen.getByRole('group', { name: 'Measurement controls' });
  expect(action).toContainElement(screen.getByRole('button', {name:'Do Measurement'}));
  const dark = screen.getByRole('progressbar', { name: 'Recording Bruit' });
  expect(action).toContainElement(dark);
  expect(dark).toHaveAttribute('value', '10');
  view.rerender(<VD2PairedCapture {...guided} protocol={{
    paired_measurement: measurement, job_id: 'dark', status: 'processing', process_percent: 60,
  }} />);
  expect(screen.getByRole('progressbar', { name: 'Saving Bruit to H5' })).toHaveAttribute('value', '23');
  view.rerender(<VD2PairedCapture {...guided} run={null}
    protocol={{ paired_measurement: { ...measurement, status: 'awaiting_faraday' } }} />);
  expect(screen.getByRole('progressbar', { name: 'Waiting for Faraday confirmation' })).toHaveAttribute('value', '25');
  const paired = { paired_measurement: { ...measurement, status: 'paired' } };
  view.rerender(<VD2PairedCapture {...guided}
    protocol={paired} run={{ ...guided.run, stage: 'Warming lamp at 10 Hz', warmup_frames_recorded: 40 }} />);
  expect(screen.getByRole('progressbar', { name: 'Warming lamp' })).toHaveAttribute('value', '31');
  view.rerender(<VD2PairedCapture {...guided} protocol={paired} />);
  const pairs = screen.getByRole('progressbar', { name: 'Recording ABS/BASE pairs' });
  expect(action).toContainElement(pairs);
  expect(Number(pairs.value)).toBeCloseTo(56.5);
  expect(pairs.max).toBe(100);
  view.rerender(<VD2PairedCapture {...guided} protocol={paired} run={{ ...guided.run, status: 'saving' }} />);
  expect(screen.getByRole('progressbar', { name: 'Saving ABS/BASE to H5' })).toHaveAttribute('value', '95');
  view.rerender(<VD2PairedCapture {...guided} run={null}
    protocol={{ paired_measurement: { ...measurement, status: 'completed', close_faraday: true } }} />);
  expect(screen.getByRole('progressbar', { name: 'Measurement complete' })).toHaveAttribute('value', '100');
  view.rerender(<VD2PairedCapture {...guided} run={null} />);
  expect(screen.queryByRole('progressbar')).not.toBeInTheDocument();
});

test('spectral reference defaults to the first 30 rows and central ±75 nm clipped to the calibrated span', () => {
  const calibration = {
    wavelengths: [640, 590, 570, 490, 450, 420], height: 40,
    spectral_calibration: ['hg-r2', [1, 4]],
  };
  const result = pairedSpectralRegion(calibration, DEFAULT_PAIRED_CORRECTION);
  expect(result.band).toEqual({ center_nm: 520, half_width_nm: 70, monitor_rows: 30 });
  expect(result.bounds).toMatchObject({ x0: 1, x1: 4 });
  expect(result.referenceBounds).toMatchObject({ y0: 0, y1: 29 });
  expect(pairedSpectralRegion(calibration, { ...DEFAULT_PAIRED_CORRECTION, bandwidth: '150' }).band).toBeUndefined();
  const invalidRows = pairedSpectralRegion(calibration, { ...DEFAULT_PAIRED_CORRECTION, monitorRows: '40' });
  expect(invalidRows.band).toBeUndefined();
  expect(invalidRows.bounds).toEqual(result.bounds);
  expect(invalidRows.referenceRows).toBeNull();
});

test('direct 10 Hz reference fits the full default band within the CCD span', () => {
  const wavelengths = Array.from({ length: 640 }, (_, column) => 430 + column * 0.5);
  const calibration = { wavelengths, height: 508, center_wavelength_nm: 650,
    spectral_calibration: ['hg-r2', [227, 290]] };
  const result = pairedSpectralRegion(calibration, DEFAULT_PAIRED_CORRECTION, true);
  expect(result).toMatchObject({ center: '637', bandwidth: '225' });
  expect(result.band.monitor_rows).toBe(30);
  expect(result.band).toMatchObject({ center_nm: 637, half_width_nm: 112.5 });
  expect(result.referenceBounds).toMatchObject({ x0: 189, x1: 639, y0: 0, y1: 29 });
  const adjusted = pairedSpectralRegion(calibration,
    { ...DEFAULT_PAIRED_CORRECTION, center: '560', bandwidth: '75' }, true);
  expect(adjusted.band).toMatchObject({ center_nm: 560, half_width_nm: 37.5 });
  expect(adjusted.referenceBounds).toMatchObject({ x0: 185, x1: 335, y0: 0, y1: 29 });
  const narrow = pairedSpectralRegion({ wavelengths: [400, 420, 440, 460, 480, 500], height: 40,
    center_wavelength_nm: 470 }, DEFAULT_PAIRED_CORRECTION, true);
  expect(narrow).toMatchObject({ center: '450', bandwidth: '100', referenceBounds: { x0: 0, x1: 5, y0: 0, y1: 29 } });
});

test('only the current Bruit job can be stopped before saving', () => {
  const onStop = jest.fn();
  const panel = (id,status) => <VD2PairedCapture {...props} directTango onStop={onStop} protocol={{
    paired_measurement:{job_id:'workflow',bruit_job_id:'dark',status:'bruit',bruit_frames:10},
    phase_stop_available:true,job_id:id,status,acquisition_active:true,
  }} />;
  const view=render(panel('old','acquiring'));
  const stop=screen.getByRole('button',{name:'Stop Bruit'});
  expect(stop).toBeDisabled();
  view.rerender(panel('dark','acquiring'));
  fireEvent.click(stop);
  expect(onStop).toHaveBeenCalledTimes(1);
  view.rerender(panel('dark','saving'));
  expect(stop).toBeDisabled();
});

test.each(['auto','off','correct'])('passes the selected photodiode policy %s to guided acquisition', async mode => {
  const onUpdate = jest.fn();
  fetchVd2.mockResolvedValue({ok:true,json:async () => ({success:true, measurement:{status:'bruit'}})});
  render(<VD2PairedCapture {...props} directTango onUpdate={onUpdate} />);
  const diode = screen.getByLabelText('Photodiode');
  if (mode !== 'auto') fireEvent.change(diode, {target:{value:mode}});
  fireEvent.click(screen.getByRole('button',{name:'Do Measurement'}));
  await waitFor(() => expect(onUpdate).toHaveBeenCalled());
  expect(JSON.parse(fetchVd2.mock.calls.at(-1)[1].body).photodiode_mode).toBe(mode);
});

test('plan uses defined samples instead of a typed name and honors operator confirmation', async () => {
  const positions = require('./vd2SamplePositions');
  const stages = require('./VD2TranslationStages');
  const layout = {...positions.newLayout(),slots:[positions.slot('water'), positions.slot('gap'),
    {...positions.slot('sample'),name:'Test'},positions.slot('lanex')].slice(0,3),lanex:'90'};
  const read = jest.spyOn(positions,'layoutStore').mockResolvedValue(layout);
  const verify = jest.spyOn(stages,'verifyPlanStage').mockResolvedValue(0);
  const move = jest.spyOn(stages,'movePlanStage').mockResolvedValue(undefined);
  try {
    const settings = {...props.settings,runName:''};
    render(<VD2PairedCapture {...props} settings={settings} directTango
      instrumentSettings={{values:{operating_mcp_gain:0,operating_mcp_gain_max:20}}}
      sampleMap={{folder:settings.outputRoot,account:{username:'test'}}} />);
    const run = screen.getByRole('button',{name:'Do Measurement'});
    expect(run).toBeDisabled();
    fireEvent.click(screen.getByText('Plan Measurement'));
    fireEvent.click(await screen.findByLabelText('Select all samples'));
    expect(screen.queryByLabelText('Include LANEX')).toBeNull();
    expect(screen.queryByLabelText('Include Empty')).toBeNull();
    fireEvent.change(screen.getByLabelText('Pairs for Test'),{target:{value:'300'}});
    const source = screen.getByLabelText('Bruit');
    fireEvent.change(screen.getByLabelText('Shared Bruit frames'), {target:{value:'110'}});
    fireEvent.click(screen.getByLabelText('Duplicate Test'));
    const repeat = screen.getAllByLabelText('II-Gain for Test')[1];
    fireEvent.change(repeat,{target:{value:'21'}});
    expect(screen.getByText('Apply plan')).toBeDisabled();
    fireEvent.change(repeat,{target:{value:'10'}});
    expect(screen.getByText(/220 Bruit frames/)).toBeInTheDocument();
    fireEvent.click(screen.getAllByLabelText('Remove Test')[1]);
    fireEvent.change(source,{target:{value:'individual'}});
    const testNoise = screen.getByLabelText('Bruit frames for Test');
    expect(testNoise).toHaveValue(110);
    fireEvent.change(testNoise,{target:{value:'1'}});
    expect(screen.getByText('Apply plan')).toBeDisabled();
    fireEvent.change(testNoise,{target:{value:'220'}});
    expect(screen.getByText(/330 Bruit frames/)).toBeInTheDocument();
    fireEvent.click(screen.getByLabelText('Move Test up'));
    expect(screen.getByText(/500 pairs/)).toBeInTheDocument();
    fireEvent.click(screen.getByText('Apply plan'));
    expect(run).toBeDisabled(); // No standalone sample name.
    expect(move).not.toHaveBeenCalled();
    fireEvent.contextMenu(run);
    expect(verify).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('menuitem',{name:'Start measurement according to plan'}));
    await screen.findByText('Faraday is closed');
    expect(verify).toHaveBeenCalledWith([36,0], false, expect.any(AbortSignal));
    expect(move).not.toHaveBeenCalled();
    fireEvent.click(screen.getByText('Stop plan'));
    await screen.findByText('Plan interrupted');
    expect(move).not.toHaveBeenCalled();
    fireEvent.click(screen.getByText('Done'));
    fireEvent.click(screen.getByText('Plan Measurement (2)'));
    expect(await screen.findByLabelText('Bruit frames for Test')).toHaveValue(220);
    expect(screen.getByLabelText('Bruit')).toHaveValue('individual');
    fireEvent.click(screen.getByLabelText('Duplicate Test'));
    fireEvent.change(screen.getAllByLabelText('II-Gain for Test')[1],{target:{value:'7'}});
    fireEvent.click(screen.getByText('Apply plan'));
    fireEvent.click(screen.getByText('Plan Measurement (3)'));
    const gains = await screen.findAllByLabelText('II-Gain for Test');
    expect(gains.map(g => g.value)).toEqual(['0','7']);
    expect(screen.getAllByLabelText('Bruit frames for Test').map(n => n.value)).toEqual(['220','220']);
    fireEvent.click(screen.getByText('Clear plan'));
    expect(run).toBeDisabled();
  } finally { read.mockRestore(); verify.mockRestore(); move.mockRestore(); }
});

test('flash plan offers only calibrated sweeps through 5 µs and keeps Auto per repeat', async () => {
  const positions = require('./vd2SamplePositions');
  const layout = {...positions.newLayout(),slots:[positions.slot('water')],lanex:'90'};
  const read = jest.spyOn(positions,'layoutStore').mockResolvedValue(layout);
  try {
    const values = {operating_mcp_gain:0,operating_mcp_gain_max:30,grating_index:2,
      wavelength_nm:550,plan_sample_reference:true,time_range:'1 us'};
    render(<VD2PairedCapture {...props} directTango referenceConfirmed={false}
      referenceCalibrationKey={null} instrumentSettings={{values}}
      sampleMap={{folder:props.settings.outputRoot,account:{username:'test'}}} />);
    fireEvent.click(screen.getByText('Plan Measurement'));
    const repeat = await screen.findByLabelText(/Duplicate /);
    fireEvent.click(repeat);
    const sweeps = screen.getAllByLabelText(/Sweep for /);
    expect(sweeps[0]).toHaveValue('1 us');
    expect(within(sweeps[0]).queryByRole('option',{name:/^10 µs/})).toBeNull();
    fireEvent.change(sweeps[1], {target:{value:'5 us'}});
    fireEvent.click(screen.getAllByLabelText(/Auto gain for /)[1]);
    fireEvent.click(screen.getByText('Apply plan'));
    const run = screen.getByRole('button',{name:'Do Measurement'});
    expect(run).toBeDisabled(); // A single recording still needs its own reference.
    fireEvent.contextMenu(run);
    const start = screen.getByRole('menuitem',{name:'Start measurement according to plan'});
    expect(start).toBeEnabled();
    fireEvent.keyDown(start,{key:'Escape'});
    fireEvent.click(screen.getByText('Plan Measurement (2)'));
    expect((await screen.findAllByLabelText(/Sweep for /)).map(i=>i.value)).toEqual(['1 us','5 us']);
    expect(screen.getAllByLabelText(/Auto gain for /).map(i=>i.checked)).toEqual([false,true]);
  } finally { read.mockRestore(); }
});
