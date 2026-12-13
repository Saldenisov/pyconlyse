import { useState } from 'react';
import { fireEvent, queryHelpers, render, screen, waitFor, within } from '@testing-library/react';
import PairedCapturePanel from './VD2PairedCapture';
import { fetchVd2 } from '../PumpProbeVD2.API_BASE';
import { DEFAULT_PAIRED_CORRECTION, pairedSpectralRegion } from '../vd2RoiMath';

jest.mock('../PumpProbeVD2.API_BASE', () => ({
  ...jest.requireActual('../PumpProbeVD2.API_BASE'), fetchVd2: jest.fn(),
}));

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
  expect(screen.queryByText('Start Live on the water reference.')).not.toBeInTheDocument();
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
  const capture = screen.getByRole('region', { name: 'Paired ABS/BASE acquisition' });
  const liveControls = queryHelpers.queryByAttribute('class', capture, 'vd2-paired-live');
  expect(liveControls).toContainElement(start);
  expect(liveControls).toContainElement(screen.getByRole('button', { name: 'Live' }));
  expect(screen.getByLabelText('Measure Bruit')).toBeChecked();
  expect(screen.queryByLabelText('5 Hz sync')).not.toBeInTheDocument();
  expect(screen.queryByLabelText('OD method')).not.toBeInTheDocument();
  expect(screen.queryByLabelText('Start delay')).not.toBeInTheDocument();
  fireEvent.click(start);
  await waitFor(() => expect(onUpdate).toHaveBeenCalledWith(undefined, initial));
  let [url, options] = fetchVd2.mock.calls.at(-1);
  expect(url).toMatch(/measurement\/start$/);
  expect(JSON.parse(options.body)).toMatchObject({ measure_bruit: true, bruit_frames: 100, method: 'pair_cubic_pool',
    band, reference_calibration_key: props.referenceCalibrationKey });
  expect(JSON.parse(options.body)).not.toHaveProperty('trigger_source');
  view.rerender(<VD2PairedCapture {...guided} disabled protocol={{ paired_measurement: initial }} />);
  const lightBlockPrompts = requiresLightBlock ? 1 : 0;
  const blockDialogs = screen.queryAllByRole('dialog', { name: 'Block light for Bruit' });
  const waiting = screen.queryAllByRole('progressbar', { name: 'Waiting for the light to be blocked' });
  expect(blockDialogs).toHaveLength(lightBlockPrompts);
  expect(waiting).toHaveLength(lightBlockPrompts);
  [...blockDialogs, ...waiting].forEach(element => expect(element).toBeVisible());
  const requestsBeforeBruit = fetchVd2.mock.calls.length;
  if (requiresLightBlock) fireEvent.click(screen.getByRole('button', { name: 'Light blocked · Record Bruit' }));
  await waitFor(() => expect(onUpdate).toHaveBeenCalledTimes(1 + lightBlockPrompts));
  const bruitRequests = fetchVd2.mock.calls.slice(requestsBeforeBruit).map(([path, request]) => [path, JSON.parse(request.body)]);
  expect(bruitRequests).toEqual(requiresLightBlock
    ? [[expect.stringMatching(/measurement\/bruit$/), { job_id: 'workflow', light_blocked: true }]]
    : []);
  view.rerender(<VD2PairedCapture {...guided} disabled protocol={{ paired_measurement: { ...initial, status: 'awaiting_faraday' } }} />);
  const faradayDialog = screen.getByRole('dialog', { name: 'Open Faraday' });
  expect(faradayDialog).toBeVisible();
  const reminders = within(faradayDialog).queryAllByText(/Remove the physical light block/);
  expect(reminders).toHaveLength(lightBlockPrompts);
  reminders.forEach(reminder => expect(reminder).toBeVisible());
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
  const start = screen.getByRole('button', { name: 'Do Measurement' });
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
    const capture = screen.getByRole('region', { name: 'Paired ABS/BASE acquisition' });
    const liveControls = queryHelpers.queryByAttribute('class', capture, 'vd2-paired-live');
    expect(liveControls).toContainElement(liveButton);
    expect(liveControls).toContainElement(bulb);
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

test('Do Measurement requests water setup only when the spectral reference needs to be found', async () => {
  fetchVd2.mockClear();
  fetchVd2.mockResolvedValueOnce({ ok: true, json: async () => ({ success: true }) });
  const onStartReference = jest.fn();
  const guided = { ...props, directTango: true, onStartReference };
  const view = render(<VD2PairedCapture {...guided} referenceConfirmed={false} referenceCalibrationKey={null} />);
  const start = screen.getByRole('button', { name: 'Do Measurement' });
  expect(start).toBeEnabled();
  fireEvent.click(start);
  expect(onStartReference).toHaveBeenCalledWith(expect.objectContaining({ sample_name: 'sample',
    band: { delay_range: null, precision_axis: 'kinetics' } }));
  expect(fetchVd2).not.toHaveBeenCalled();
  view.rerender(<VD2PairedCapture {...guided} />);
  fireEvent.click(start);
  await waitFor(() => expect(fetchVd2).toHaveBeenCalledTimes(1));
  expect(onStartReference).toHaveBeenCalledTimes(1);
  expect(JSON.parse(fetchVd2.mock.calls[0][1].body).reference_calibration_key).toBe(props.referenceCalibrationKey);
});

test('Do Measurement fills one progress bar from water positioning through saving', () => {
  const measurement = { job_id: 'workflow', bruit_job_id: 'dark', status: 'bruit', bruit_frames: 100 };
  const guided = { ...props, directTango: true, run: { active: true, mode: 'fixed', status: 'acquiring',
    stage: 'Recording 10 Hz pairs', pair_limit: 200, pairs_recorded: 60, first_map_with_electrons: true,
    trigger_source: 'external_rising', warmup_frames: 100, band } };
  const view = render(<VD2PairedCapture {...guided} run={null}
    referenceRun={{ stage: 'position', pending: 'move', measurementDraft: { measure_bruit: true } }} />);
  expect(screen.getByRole('progressbar', { name: 'Moving OWIS to water' })).toHaveAttribute('value', '3');
  view.rerender(<VD2PairedCapture {...guided} protocol={{
    paired_measurement: measurement, job_id: 'dark', status: 'acquiring', frames_recorded: 50,
  }} />);
  const capture = screen.getByRole('region', { name: 'Paired ABS/BASE acquisition' });
  const action = queryHelpers.queryByAttribute('class', capture, 'vd2-measure-action');
  const dark = screen.getByRole('progressbar', { name: 'Recording Bruit' });
  expect(action).toContainElement(screen.getByRole('button', { name: 'Do Measurement' }));
  expect(action).toContainElement(dark);
  expect(dark).toHaveAttribute('value', '35');
  view.rerender(<VD2PairedCapture {...guided} protocol={{
    paired_measurement: measurement, job_id: 'dark', status: 'processing', process_percent: 60,
  }} />);
  expect(screen.getByRole('progressbar', { name: 'Saving Bruit to H5' })).toHaveAttribute('value', '48');
  view.rerender(<VD2PairedCapture {...guided} run={null}
    protocol={{ paired_measurement: { ...measurement, status: 'awaiting_faraday' } }} />);
  expect(screen.getByRole('progressbar', { name: 'Waiting for Faraday confirmation' })).toHaveAttribute('value', '50');
  const paired = { paired_measurement: { ...measurement, status: 'paired' } };
  view.rerender(<VD2PairedCapture {...guided}
    protocol={paired} run={{ ...guided.run, stage: 'Warming lamp at 10 Hz', warmup_frames_recorded: 40 }} />);
  expect(screen.getByRole('progressbar', { name: 'Warming lamp' })).toHaveAttribute('value', '56');
  view.rerender(<VD2PairedCapture {...guided} protocol={paired} />);
  const pairs = screen.getByRole('progressbar', { name: 'Recording ABS/BASE pairs' });
  expect(action).toContainElement(pairs);
  expect(Number(pairs.value)).toBeCloseTo(81.5);
  expect(pairs.max).toBe(125);
  view.rerender(<VD2PairedCapture {...guided} protocol={paired} run={{ ...guided.run, status: 'saving' }} />);
  expect(screen.getByRole('progressbar', { name: 'Saving ABS/BASE to H5' })).toHaveAttribute('value', '120');
  view.rerender(<VD2PairedCapture {...guided} run={null}
    protocol={{ paired_measurement: { ...measurement, status: 'completed', close_faraday: true } }} />);
  expect(screen.getByRole('progressbar', { name: 'Measurement complete' })).toHaveAttribute('value', '125');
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
