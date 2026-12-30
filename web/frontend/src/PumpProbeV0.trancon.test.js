import React from 'react';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import PumpProbeV0 from './PumpProbeV0';
import { pumpProbeRequest } from './pump-probe-v0/shared';

jest.mock('./pump-probe-v0/shared', () => ({
  ...jest.requireActual('./pump-probe-v0/shared'),
  pumpProbeRequest: jest.fn(),
}));

jest.mock('./components/LaserPointingController', () => ({ deviceName }) => <p>{deviceName}</p>);

jest.mock('./pump-probe-v0/components', () => {
  const React = require('react');
  const Empty = () => null;
  return {
    PlotPanel: ({ title, leading, actions, headerDetails, children }) => <section>
      {leading}<h2>{title}</h2>{actions}{headerDetails}{children}
    </section>,
    HeatmapSelectorChart: ({ data, layout, wavelengthRange, delayRange, onRangesChange }) => <div>
      <pre data-testid="trancon-heatmap">{JSON.stringify({ trace: data[0], layout, wavelengthRange, delayRange })}</pre>
      <button type="button" onClick={() => onRangesChange(
        [data[0].x[0], data[0].x[data[0].x.length - 1]],
        [data[0].y[1], data[0].y[1]],
      )}>Select row one</button>
    </div>,
    PlotlyChart: ({ className, data, layout }) => {
      if (className?.includes('pp-plot-spectra')) {
        return <pre data-testid="trancon-spectra">{JSON.stringify(data)}</pre>;
      }
      if (className?.includes('pp-plot-od')) {
        return <pre data-testid="trancon-current-od" data-layout={JSON.stringify(layout)}>{JSON.stringify(data)}</pre>;
      }
      return null;
    },
    SampleStageControl: Empty, DeviceConfigModal: Empty, HardwareModal: Empty,
    StageControl: Empty,
    SettingsPanel: ({ settings, runControls, qualityControls, onConfigLoad }) => <section>
      {runControls}
      {qualityControls}
      <input type="number" aria-label="Pulses / point" value={settings?.pulsesPerPoint ?? ''} readOnly />
      <button onClick={() => onConfigLoad(JSON.stringify({
        settings: { pulsesPerPoint: 3, realZeroPs: 470, scanStartPs: -15, pointCount: 3 },
        qualityFilter: { enabled: true, maxMod: '8' },
        data: { sampleName: 'restored sample', folderPath: 'C:\\data\\existing' },
      }))}>Load saved scan settings</button>
    </section>,

  };
});

let mockTreatmentProps;
let mockDeletedPreview;
jest.mock('./pump-probe-v0/TreatmentPanel', () => (props) => {
  mockTreatmentProps = props;
  return <div>
    <pre data-testid="trancon-selection">{JSON.stringify(props.selection)}</pre>
    <button onClick={() => props.onPreview(mockDeletedPreview)}>Preview row deletion</button>
  </div>;
});

const LIVE = {
  running: false, control_mode: 'tango', current_index: 0,
  reference_quality_filter_supported: true,
  wavelengths: [400, 500], delays: [-1, 1], heatmap: [[1, 2], [3, 4]],
  live_od: [1, 2], spectra: { signal: [1, 2], reference: [2, 3], background: [0, 0] },
};
const LIT_SPECTRA = {
  signal: [130, 180], reference: [140, 190], background: [10, 10], background_available: true,
  sample_detector: { with_electrons: [60, 75], without_electrons: [70, 85], background: [8, 8] },
};
const SOURCE_A = {
  path: 'a.dat', file_name: 'a.dat', source_sha256: 'a'.repeat(64),
  wavelengths: [600, 700, 800], delays: [10, 20, 30],
  heatmap: [[10, 11, 12], [20, 21, 22], [30, 31, 32]],
  channels: [{ key: 'BG1', label: 'BG1', values: [[1, 2, 3], [10, 20, 30], [100, 200, 300]] }],
  frame_counts: [1, 2, 3], source_frame_counts: [1, 2, 3], source_row_indices: [0, 1, 2],
  capabilities: ['scale', 'kinetic_clean'], operations: [],
};
const SOURCE_B = { ...SOURCE_A, path: 'b.dat', file_name: 'b.dat', source_sha256: 'b'.repeat(64),
  heatmap: [[110, 111, 112], [120, 121, 122], [130, 131, 132]] };
const SOURCE_C = { ...SOURCE_A, path: 'c.dat', file_name: 'c.dat', source_sha256: 'c'.repeat(64),
  heatmap: [[210, 211, 212], [220, 221, 222], [230, 231, 232]] };

const originalFetch = global.fetch;
let files;
let currentState;
let runReply;
let planReply;

function heatmap() { return JSON.parse(screen.getByTestId('trancon-heatmap').textContent); }
function spectra() { return JSON.parse(screen.getByTestId('trancon-spectra').textContent); }
function selection() { return JSON.parse(screen.getByTestId('trancon-selection').textContent); }
function requests(path) { return pumpProbeRequest.mock.calls.filter(([value]) => value === path); }
function body(call) { return JSON.parse(call[1].body); }
async function load(letter) {
  const name = `${letter.toLowerCase()}.dat`;
  fireEvent.click(await screen.findByRole('button', { name: new RegExp(`Fixture ${letter}`) }));
  await waitFor(() => expect(heatmap().trace.z).toEqual(files[name].heatmap));
}

test('loading saved scan settings restores the sample and XGBoost threshold without starting a run', async () => {
  render(<PumpProbeV0 />);
  const loadSettings = await screen.findByRole('button', { name: 'Load saved scan settings' });
  await act(async () => fireEvent.click(loadSettings));
  expect(screen.getByRole('textbox', { name: 'Sample name' })).toHaveValue('restored sample');
  expect(screen.getByLabelText('Pulses / point')).toHaveValue(3);
  expect(screen.getByRole('checkbox', { name: 'Filter pulses (XGBoost)' })).toBeChecked();
  expect(screen.getByLabelText('Max predicted SD (mOD)')).toHaveValue(8);
  fireEvent.click(screen.getByText('Before measurement'));
  expect(screen.getByText('V0 · new scan').closest('details')).toHaveTextContent('Pulses per point · 3');
  expect(screen.getByText('V0 · new scan').closest('details')).toHaveTextContent('Quality filter · 8 mOD');
  expect(requests('/run')).toHaveLength(0);
});

beforeEach(() => {
  localStorage.clear();
  mockTreatmentProps = null;
  mockDeletedPreview = null;
  files = { 'a.dat': SOURCE_A, 'b.dat': SOURCE_B, 'c.dat': SOURCE_C, 'checkpoint.h5': { ...SOURCE_A, path: 'checkpoint.h5' } };
  currentState = LIVE;
  runReply = { ...LIVE, running: true, run: { id: 'running-run', output_dir: 'C:\\data\\existing' } };
  planReply = {
    commissioned: true, fingerprint: 'f'.repeat(64),
    plan: {
      profile: { background_level: 10 },
      scan_plan: {
        delays_ps: Array.from({ length: 100 }, (_item, index) => -25 + index),
        shots_per_point: 10, real_zero_ps: 465,
      },
    },
  };
  pumpProbeRequest.mockReset();
  pumpProbeRequest.mockImplementation(async (path, options) => {
    if (path === '/data/load') return files[JSON.parse(options.body).path];
    if (path.startsWith('/data/recordings?')) return { path: 'C:/data', entries: [
      ...['A', 'B', 'C'].map(letter => ({
        sample_name: `Fixture ${letter}`, path: `${letter.toLowerCase()}.dat`, file_name: `${letter}.dat`,
      })),
      { sample_name: 'Stopped scan', path: 'checkpoint.h5', file_name: 'checkpoint.h5', status: 'stopped' },
    ] };
    if (path === '/run') { currentState = runReply; return runReply; }
    if (path === '/run/plan') return planReply;
    return currentState;
  });
  global.fetch = jest.fn().mockResolvedValue({
    ok: true, status: 200,
    json: async () => ({ success: true, root: 'C:/data', path: 'C:/data/new-run', entries: [] }),
  });
});
afterEach(() => { global.fetch = originalFetch; localStorage.clear(); });

test('V0 keeps hardware controls off and plots empty when a stale server reports an emulator', async () => {
  currentState = { ...LIVE, control_mode: 'emulator', real_time: true };
  render(<PumpProbeV0 />);
  await waitFor(() => expect(requests('/state').length).toBeGreaterThan(0));
  const acquisition = within(screen.getByRole('tabpanel', { name: 'Acquisition' }));
  expect(acquisition.getByRole('button', { name: 'Real time off' })).toBeDisabled();
  expect(JSON.parse(acquisition.getByTestId('trancon-spectra').textContent).every(trace => trace.y.length === 0)).toBe(true);
});

test('Acquisition plots default to 350–750 nm and OD ignores idle detector updates', async () => {
  const wavelengths = [100, 350, 470, 750, 800];
  const emptyRow = wavelengths.map(() => null);
  const idle = { ...LIVE, wavelengths, heatmap: [emptyRow, emptyRow], real_time: true,
    live_od: [9, 8, 7, 6, 5] };
  currentState = idle;
  render(<PumpProbeV0 />);
  const acquisition = within(screen.getByRole('tabpanel', { name: 'Acquisition' }));
  const plot = title => within(acquisition.getByRole('heading', { name: title }).closest('section'))
    .getByTestId('trancon-current-od');
  const currentOd = () => JSON.parse(plot('Current OD').textContent);
  const spectrum = () => JSON.parse(plot('OD spectrum').textContent);
  await waitFor(() => expect(heatmap().trace.z).toEqual(idle.heatmap));
  expect(currentOd()).toEqual([]);
  expect(spectrum()).toEqual([]);
  for (const title of ['Current OD', 'OD spectrum']) {
    expect(JSON.parse(plot(title).dataset.layout).xaxis.range).toEqual([350, 750]);
  }

  fireEvent.click(acquisition.getByRole('button', { name: 'Select row one' }));
  const scan = { ...idle, running: true, heatmap: [[1, 2, 3, 4, 5], [6, 7, 8, 9, 10]] };
  currentState = scan;
  await waitFor(() => expect(spectrum()[0]).toMatchObject({ x: [350, 470, 750], y: [7, 8, 9] }));
  expect(currentOd()).toEqual(spectrum());

  currentState = { ...scan, running: false, live_od: [5, 6, 7, 8, 9] };
  const pollCount = requests('/state').length;
  await waitFor(() => expect(requests('/state').length).toBeGreaterThan(pollCount + 1));
  expect(spectrum()[0].y).toEqual([7, 8, 9]);
  expect(currentOd()).toEqual(spectrum());

  await load('A');
  fireEvent.click(acquisition.getByRole('button', { name: 'Select row one' }));
  expect(spectrum()[0]).toMatchObject({ x: [600, 700], y: [20, 21] });
  expect(currentOd()).toEqual(spectrum());
});

test('Alignment charts the latest dark-corrected Tango cycle independently of the scan map', async () => {
  currentState = {
    ...LIVE, control_mode: 'tango', hardware_config: { control_mode: 'tango' }, real_time: true,
    spectrometer_frames: 3, live_od: [0.003, null],
    spectra: { ...LIT_SPECTRA, phase_status: 'Dark corrected · measured cycle' },
  };
  render(<PumpProbeV0 />);
  fireEvent.click(screen.getByRole('tab', { name: 'Alignment' }));
  const alignment = within(screen.getByRole('tabpanel', { name: 'Alignment' }));
  await waitFor(() => {
    const data = JSON.parse(alignment.getByTestId('trancon-current-od').textContent);
    expect(data).toEqual([expect.objectContaining({ x: [400, 500], y: [0.003, null] })]);
  });
  expect(alignment.queryByText('Dark corrected · measured cycle')).not.toBeInTheDocument();
});

test('Alignment opens the OD controls first and loads each laser pointing controller on demand', async () => {
  render(<PumpProbeV0 />);
  await waitFor(() => expect(screen.getByRole('button', { name: 'Start' })).toBeEnabled());
  fireEvent.click(screen.getByRole('tab', { name: 'Alignment', exact: true }));
  await screen.findByText('No iTest device is registered.');
  const od = screen.getByRole('tab', { name: 'Optical Density Alignment' });
  const laser = screen.getByRole('tab', { name: 'Laser Alignment' });
  expect(od).toHaveAttribute('aria-selected', 'true');
  expect(screen.getByLabelText('Current spectra and OD')).toBeVisible();
  expect(screen.queryByText('manip/V0/LaserPointing-Cam1')).not.toBeInTheDocument();

  fireEvent.click(laser);
  expect(screen.getByText('manip/V0/LaserPointing-Cam1')).toBeVisible();
  expect(screen.queryByLabelText('Current spectra and OD')).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('tab', { name: 'Laser Pointing 2' }));
  expect(screen.getByText('manip/V0/LaserPointing-Cam2')).toBeVisible();
  expect(screen.queryByText('manip/V0/LaserPointing-Cam1')).not.toBeInTheDocument();
  fireEvent.keyDown(laser, { key: 'Home' });
  await screen.findByText('No iTest device is registered.');
  expect(od).toHaveFocus();
  expect(screen.getByLabelText('Current spectra and OD')).toBeVisible();
  expect(requests('/realtime')).toHaveLength(0);
});

test('Acquisition reads the configured ELYSE counter and its rate from NI-DAQ', async () => {
  currentState = {
    ...LIVE, hardware_config: {
      control_mode: 'tango',
      daqmx_device: 'control/DAQ/TRANCON-DAQ',
      daqmx_counter_channel: 'ELYSE Pulse Counter',
    },
  };
  const normalFetch = global.fetch.getMockImplementation();
  let value = 250;
  global.fetch.mockImplementation(async (url, options) => {
    const prefix = '/api/device/control/DAQ/TRANCON-DAQ/attribute/';
    if (!String(url).startsWith(prefix)) return normalFetch(url, options);
    const attribute = String(url).slice(prefix.length);
    const attributes = {
      names: ['Other counter', 'Digital input', 'ELYSE Pulse Counter'],
      channel_types: ['DigitalCounter', 'DigitalIn', 'DigitalCounter'],
      counter_values: [123, value],
    };
    if (attribute === 'counter_values') value += 5;
    return { ok: true, json: async () => ({ success: true, quality: 'ATTR_VALID', value: attributes[attribute] }) };
  });
  render(<PumpProbeV0 />);
  const badge = screen.getByText('ELYSE counter').parentElement;
  await waitFor(() => expect(badge).toHaveTextContent(/255 @ [1-9]\d*\.\d+ Hz/), { timeout: 2500 });
  expect(badge.querySelector('.pp-counter-led-active')).toBeVisible();
});

test('Continue from H5 binds the file and restores its scan controls', async () => {
  runReply = {
    ...LIVE, running: true,
    run: { id: 'continued', status: 'running', sample_name: 'test' },
    settings: { point_count: 50, scan_start_ps: -25, delay_step_ps: 10, real_zero_ps: 465,
      pulses_per_point: 5, delay_points_ps: null },
  };
  render(<PumpProbeV0 />);
  fireEvent.click(await screen.findByRole('button', { name: /Stopped scan/ }));
  fireEvent.click(await screen.findByRole('button', { name: 'Continue selected run' }));
  await waitFor(() => expect(requests('/run')).toHaveLength(1));
  expect(body(requests('/run/plan')[0])).toEqual({
    running: true, run_action: 'continue', resume_path: 'checkpoint.h5',
  });
  expect(body(requests('/run')[0])).toEqual({
    running: true, run_action: 'continue', resume_path: 'checkpoint.h5', plan_fingerprint: planReply.fingerprint,
  });
  const acquisition = await screen.findByRole('tabpanel', { name: 'Acquisition' });
  expect(within(acquisition).getByRole('spinbutton', { name: 'Pulses / point' })).toHaveValue(5);
  expect(screen.getByRole('textbox', { name: 'Sample name' })).toHaveValue('test');
});

test('Start refreshes the configuration and refuses a different server scan after restart', async () => {
  const expected = planReply.plan.scan_plan;
  planReply = { ...planReply, plan: { ...planReply.plan, scan_plan: { ...expected, shots_per_point: 1 } } };
  render(<PumpProbeV0 />);
  fireEvent.click(screen.getByRole('tab', { name: 'Acquisition', exact: true }));
  await waitFor(() => expect(requests('/config')).toHaveLength(1));
  fireEvent.change(screen.getByRole('textbox', { name: 'Folder' }), { target: { value: 'test' } });
  const configuredBeforeStart = requests('/config').length;
  fireEvent.click(screen.getByRole('button', { name: 'Start', exact: true }));
  await screen.findByText('The server scan plan differs from the requested delays or pulses per point.');
  expect(requests('/config')).toHaveLength(configuredBeforeStart + 1);
  expect(requests('/run')).toHaveLength(0);

  planReply = { ...planReply, plan: { ...planReply.plan, scan_plan: expected } };
  fireEvent.click(screen.getByRole('button', { name: 'Start', exact: true }));
  await waitFor(() => expect(requests('/run')).toHaveLength(1));
  expect(requests('/config')).toHaveLength(configuredBeforeStart + 2);
});

test('recordings switch the scan plots during acquisition and sound once after saving', async () => {
  const run = { id: 'active', status: 'running', output_dir: 'C:/data/new', sample_name: 'New sample' };
  currentState = { ...LIVE, running: true, run };
  const request = pumpProbeRequest.getMockImplementation();
  pumpProbeRequest.mockImplementation((path, options) => {
    if (path.startsWith('/data/recordings?')) {
      return Promise.resolve({ path: 'C:/data', entries: [
        { sample_name: 'Sample One', path: 'a.dat', file_name: 'v0_20261208_162238_1.h5' },
        { sample_name: 'Sample Two', path: 'b.dat', file_name: 'v0_20261208_162538_2.h5' },
      ] });
    }
    return request(path, options);
  });
  const play = jest.fn().mockResolvedValue(undefined);
  const audio = jest.spyOn(window, 'Audio').mockImplementation(() => ({ currentTime: 0, play }));
  try {
    render(<PumpProbeV0 />);
    const recordings = within(screen.getByRole('complementary', { name: 'Recordings' }));
    await recordings.findByText('Recording');
    fireEvent.click(await recordings.findByRole('button', { name: /Sample One/ }));
    await waitFor(() => expect(heatmap().trace.z).toEqual(SOURCE_A.heatmap));
    fireEvent.click(recordings.getByRole('button', { name: /Sample Two/ }));
    await waitFor(() => expect(heatmap().trace.z).toEqual(SOURCE_B.heatmap));
    expect(recordings.getByText('Recording')).toBeVisible();
    expect(requests('/run')).toHaveLength(0);
    expect(play).not.toHaveBeenCalled();

    currentState = { ...LIVE, run: { ...run, status: 'completed', artifacts: { h5: 'new.h5' } } };
    await waitFor(() => expect(play).toHaveBeenCalledTimes(1));
    expect(heatmap().trace.z).toEqual(SOURCE_B.heatmap);
    fireEvent.click(recordings.getByRole('button', { name: 'Current run' }));
    expect(heatmap().trace.z).toEqual(LIVE.heatmap);
    expect(play).toHaveBeenCalledTimes(1);
  } finally {
    audio.mockRestore();
  }
});

test('recordings can browse saved H5 files with the previous Web backend', async () => {
  currentState = { ...LIVE, run: { status: 'completed', output_dir: 'C:/data/project/sample' } };
  const request = pumpProbeRequest.getMockImplementation();
  pumpProbeRequest.mockImplementation(async (path, options) => {
    if (path.startsWith('/data/recordings?')) throw Object.assign(new Error('Missing endpoint'), { status: 404 });
    if (path === '/data/list?path=C%3A%2Fdata%2Fproject') {
      return { path: 'C:/data/project', entries: [{ is_dir: true, name: 'Sample One', path: 'C:/data/project/sample' }] };
    }
    if (path === '/data/list?path=C%3A%2Fdata%2Fproject%2Fsample') {
      return { entries: [
        { is_file: true, name: 'v0_20261208_162238_1.h5', path: 'a.dat' },
        { is_file: true, name: 'v0_running.h5.partial', path: 'b.dat' },
      ] };
    }
    return request(path, options);
  });
  render(<PumpProbeV0 />);
  const recordings = within(screen.getByRole('complementary', { name: 'Recordings' }));
  fireEvent.click(await recordings.findByRole('button', { name: /Sample One/ }));
  await waitFor(() => expect(heatmap().trace.z).toEqual(SOURCE_A.heatmap));
  expect(recordings.queryByText(/\.partial/)).toBeNull();
});

test('Alignment only averages quality-passing pulses and shares the threshold with Scan settings', async () => {
  const measured = { ...LIVE, real_time: true,
    spectra: LIT_SPECTRA,
  };
  const fallback = pumpProbeRequest.getMockImplementation();
  let score = 4;
  pumpProbeRequest.mockImplementation((path, options) => path === '/quality/predict'
    ? Promise.resolve({ predicted_noise_mod: score }) : fallback(path, options));
  render(<PumpProbeV0 />);
  fireEvent.click(screen.getByRole('tab', { name: 'Alignment' }));
  const alignment = within(screen.getByRole('tabpanel', { name: 'Alignment' }));
  const od = () => JSON.parse(alignment.getByTestId('trancon-current-od').textContent);
  expect(alignment.queryByText('Filter pulses (XGBoost)')).not.toBeInTheDocument();
  const toggle = alignment.getByRole('button', { name: 'XGBoost pulse filtering' });
  const limit = alignment.getByRole('spinbutton', { name: 'Max predicted SD (mOD)' });
  await waitFor(() => expect(toggle).toBeEnabled());
  expect(limit).toBeDisabled();
  expect(limit).toHaveValue(5);
  expect(toggle).toHaveAttribute('title', expect.stringMatching(/Right-click to enable XGBoost/));
  fireEvent.contextMenu(toggle);
  expect(toggle).toHaveAttribute('aria-pressed', 'true');
  expect(limit).toBeEnabled();
  expect(toggle).toHaveAttribute('title', expect.stringMatching(/Right-click to disable XGBoost/));
  fireEvent.contextMenu(limit);
  expect(limit).toBeDisabled();
  fireEvent.click(toggle, {detail: 0}); // keyboard activation
  expect(limit).toBeEnabled();
  fireEvent.change(alignment.getByRole('spinbutton', { name: 'Rolling average (cycles)' }), { target: { value: '2' } });
  currentState = { ...measured, spectrometer_frames: 3, live_od: [0.002, 0.003] };
  await alignment.findByText(/Quality accepted/);
  expect(od().find(trace => trace.name === 'XGBoost-selected OD').y).toEqual([0.002, 0.003]);

  score = 8;
  currentState = { ...measured, spectrometer_frames: 6, live_od: [0.020, 0.030] };
  await alignment.findByText(/Quality rejected/);
  expect(od().find(trace => trace.name === 'XGBoost-selected OD').y).toEqual([0.002, 0.003]);
  expect(od().find(trace => trace.name === 'Unfiltered OD').y).toEqual([0.011, 0.0165]);
  expect(alignment.getByRole('heading', { name: 'Current OD' })).toBeVisible();
  expect(alignment.getByText(/1 \/ 2.0 cycles/)).toBeVisible();
  expect(alignment.getByText(/1\/2 cycles/)).toBeInTheDocument();

  currentState = { ...measured, spectrometer_frames: 9, spectra: { background_available: false } };
  await alignment.findByText(/Waiting for dark/);
  expect(od().find(trace => trace.name === 'XGBoost-selected OD').y).toEqual([0.002, 0.003]);

  fireEvent.click(screen.getByRole('tab', { name: 'Acquisition' }));
  const acquisition = within(screen.getByRole('tabpanel', { name: 'Acquisition' }));
  expect(acquisition.getByRole('checkbox', { name: 'Filter pulses (XGBoost)' })).toBeChecked();
  expect(acquisition.getByRole('spinbutton', { name: 'Max predicted SD (mOD)' })).toHaveValue(5);
});

test('Scan sends the operator quality threshold to the plan and start request', async () => {
  planReply.plan.profile.reference_quality = { max_mod: 4 };
  render(<PumpProbeV0 />);
  fireEvent.click(screen.getByRole('tab', { name: 'Acquisition' }));
  const acquisition = within(screen.getByRole('tabpanel', { name: 'Acquisition' }));
  const toggle = acquisition.getByRole('checkbox', { name: 'Filter pulses (XGBoost)' });
  await waitFor(() => expect(toggle).toBeEnabled());
  fireEvent.click(toggle);
  fireEvent.change(acquisition.getByRole('spinbutton', { name: 'Max predicted SD (mOD)' }), { target: { value: '4' } });
  fireEvent.change(screen.getByRole('textbox', { name: 'Folder' }), { target: { value: 'test' } });
  fireEvent.click(acquisition.getByRole('button', { name: 'Start', exact: true }));
  await waitFor(() => expect(requests('/run')).toHaveLength(1));
  expect(body(requests('/run/plan')[0]).reference_quality).toEqual({ max_mod: 4 });
  expect(body(requests('/run')[0]).reference_quality).toEqual({ max_mod: 4 });
});

test('Alignment sets rolling average offline and averages each distinct measured cycle once', async () => {
  const measured = {
    ...LIVE, real_time: true,
    spectra: { ...LIT_SPECTRA, phase_status: 'Dark corrected · measured cycle' },
  };
  render(<PumpProbeV0 />);
  fireEvent.click(screen.getByRole('tab', { name: 'Alignment' }));
  const alignment = within(screen.getByRole('tabpanel', { name: 'Alignment' }));
  const count = alignment.getByRole('spinbutton', { name: 'Rolling average (cycles)' });
  expect(alignment.queryByRole('checkbox', { name: /Rolling average/i })).not.toBeInTheDocument();
  const od = () => JSON.parse(alignment.getByTestId('trancon-current-od').textContent);
  const layout = () => JSON.parse(alignment.getByTestId('trancon-current-od').dataset.layout);
  const realtime = alignment.getByRole('button', { name: 'Real time off' });
  expect(realtime).toBeVisible();
  const spectraTitle = alignment.getByRole('heading', { name: 'Current spectra' });
  expect(realtime.compareDocumentPosition(spectraTitle)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
  expect(alignment.queryByText('Rolling average')).not.toBeInTheDocument();
  expect(alignment.getByRole('checkbox', {name:'Archive'})).toBeVisible();
  expect(layout().yaxis.range).toEqual([-0.05, 0.05]);
  expect(layout().yaxis.autorange).toBe(false);
  expect(layout().xaxis.autorange).toBe(true);
  expect(count).toHaveValue(1);
  fireEvent.change(count, { target: { value: '2' } });
  fireEvent.blur(count);
  expect(count).toHaveValue(2);
  expect(requests('/realtime')).toHaveLength(0);

  currentState = { ...measured, spectrometer_frames: 3, live_od: [0.002, null] };
  await alignment.findByText(/1\/2 cycles/);
  expect(od()[0].y).toEqual([0.002, null]);
  // The same server frame can be returned by multiple polls.
  await waitFor(() => expect(requests('/state').length).toBeGreaterThanOrEqual(3));
  expect(alignment.getByText(/1\/2 cycles/)).toBeInTheDocument();

  currentState = { ...measured, spectrometer_frames: 6, live_od: [0.004, 0.006] };
  await alignment.findByText(/2\/2 cycles/);
  expect(od()[0].y).toEqual([0.003, 0.006]);
  fireEvent.change(count, { target: { value: '1' } });
  expect(od()[0].y).toEqual([0.004, 0.006]);
  fireEvent.change(count, { target: { value: '2' } });
  expect(od()[0].y).toEqual([0.003, 0.006]);

  expect(alignment.queryByRole('button', { name: 'Pause' })).not.toBeInTheDocument();
  fireEvent.click(alignment.getByRole('button', { name: 'Axes' }));
  const autoX = alignment.getByRole('checkbox', { name: 'Auto X' });
  const autoY = alignment.getByRole('checkbox', { name: 'Auto Y' });
  expect(autoX).toBeChecked();
  expect(autoY).not.toBeChecked();
  expect(alignment.getByRole('spinbutton', { name: 'X min (nm)' })).toBeDisabled();
  fireEvent.click(alignment.getByRole('button', { name: '±0.005' }));
  expect(layout().yaxis.range).toEqual([-0.005, 0.005]);
  expect(alignment.getByRole('spinbutton', { name: 'Y min (OD)' })).toHaveValue(-0.005);
  fireEvent.click(autoX);
  for (const [label, value] of [
    ['X min (nm)', '410'], ['X max (nm)', '490'], ['Y min (OD)', '-0.01'], ['Y max (OD)', '0.01'],
  ]) {
    fireEvent.change(alignment.getByRole('spinbutton', { name: label }), { target: { value } });
  }
  fireEvent.click(alignment.getByRole('button', { name: 'Set X' }));
  fireEvent.click(alignment.getByRole('button', { name: 'Set Y' }));
  expect(layout().xaxis.range).toEqual([410, 490]);
  expect(layout().yaxis.range).toEqual([-0.01, 0.01]);
  const xRevision = layout().xaxis.uirevision;
  fireEvent.click(autoY);
  expect(layout().yaxis.autorange).toBe(true);
  expect(layout().xaxis.uirevision).toBe(xRevision);
  fireEvent.click(autoY);
  expect(layout().yaxis.range).toEqual([-0.01, 0.01]);
  const yRevision = layout().yaxis.uirevision;
  const polls = requests('/state').length;
  currentState = { ...measured, spectrometer_frames: 9, live_od: [0.008, null] };
  await waitFor(() => expect(requests('/state').length).toBeGreaterThan(polls));
  await waitFor(() => expect(od()[0].y).toEqual([0.006, 0.006]));
  expect(layout().xaxis.uirevision).toBe(xRevision);
  expect(layout().yaxis.uirevision).toBe(yRevision);
  expect(layout().xaxis.range).toEqual([410, 490]);
  expect(layout().yaxis.range).toEqual([-0.01, 0.01]);

  currentState = { ...measured, real_time: false };
  await alignment.findByRole('button', { name: 'Real time off' });
  currentState = { ...measured, spectrometer_frames: 12, live_od: [0.01, null] };
  await alignment.findByText(/1\/2 cycles/);
  expect(od()[0].y).toEqual([0.01, null]);
});

test('Alignment shows six raw phase spectra and Acquisition shows both dark-corrected pairs', async () => {
  currentState = {
    ...LIVE, control_mode: 'tango', hardware_config: { control_mode: 'tango' }, real_time: true,
    spectra: {
      signal: [35, 40], reference: [40, 50], background: [23, 24], background_available: true,
      sample_detector: { with_electrons: [21, 22], without_electrons: [30, 40], background: [10, 13] },
    },
  };
  render(<PumpProbeV0 />);
  const traces = async (panel, count) => {
    const plot = await panel.findByTestId('trancon-spectra');
    await waitFor(() => expect(JSON.parse(plot.textContent)).toHaveLength(count));
    return JSON.parse(plot.textContent).map(({ name, y, line }) => [name, y, line.dash, line.color]);
  };
  const acquisition = within(screen.getByRole('tabpanel', { name: 'Acquisition' }));
  expect(await traces(acquisition, 4)).toEqual([
    ['Ie · Sample', [11, 9], 'solid', '#a78bfa'], ['Ie · Reference', [12, 16], 'solid', '#f05d5e'],
    ['I0 · Sample', [20, 27], 'solid', '#f252c4'], ['I0 · Reference', [17, 26], 'solid', '#33c5ff'],
  ]);
  fireEvent.click(screen.getByRole('tab', { name: 'Alignment' }));
  const alignment = within(screen.getByRole('tabpanel', { name: 'Alignment' }));
  expect(await traces(alignment, 6)).toEqual([
    ['Ie · Sample', [21, 22], 'solid', '#a78bfa'], ['Ie · Reference', [35, 40], 'solid', '#f05d5e'],
    ['BG · Sample', [10, 13], 'solid', '#f1c84b'], ['BG · Reference', [23, 24], 'solid', '#f1c84b'],
    ['I0 · Sample', [30, 40], 'solid', '#f252c4'], ['I0 · Reference', [40, 50], 'solid', '#33c5ff'],
  ]);
});

test('Tango start binds the exact preview fingerprint before requesting hardware approval', async () => {
  currentState = { ...LIVE, control_mode: 'tango' };
  render(<PumpProbeV0 />);
  fireEvent.change(screen.getByRole('textbox', { name: 'Folder' }), { target: { value: 'new-run' } });
  await waitFor(() => expect(screen.getByRole('button', { name: 'Start' })).toBeEnabled());
  fireEvent.click(screen.getByRole('button', { name: 'Start' }));
  await waitFor(() => expect(requests('/run')).toHaveLength(1));
  expect(requests('/config').every(call => body(call).hardware_config.control_mode === 'tango')).toBe(true);
  expect(requests('/run/plan')).toHaveLength(1);
  const preview = requests('/run/plan')[0];
  expect(body(requests('/run')[0])).toEqual({ ...body(preview), plan_fingerprint: planReply.fingerprint });
  expect(pumpProbeRequest.mock.calls.indexOf(preview)).toBeLessThan(pumpProbeRequest.mock.calls.indexOf(requests('/run')[0]));
});

test('uncommissioned Tango profile leaves RAW start unissued and shows calibration requirement', async () => {
  currentState = { ...LIVE, control_mode: 'tango' };
  planReply.commissioned = false;
  render(<PumpProbeV0 />);
  fireEvent.change(screen.getByRole('textbox', { name: 'Folder' }), { target: { value: 'new-run' } });
  await waitFor(() => expect(screen.getByRole('button', { name: 'Start' })).toBeEnabled());
  fireEvent.click(screen.getByRole('button', { name: 'Start' }));
  await screen.findByText('Tango RAW profile requires BG_level verification for the configured Andor readout.');
  expect(requests('/run')).toHaveLength(0);
  expect(screen.getByRole('button', { name: 'Start' })).toBeEnabled();
});

test('V0 keeps recordings in Acquisition and disables the Combine files tab', async () => {
  render(<PumpProbeV0 />);
  expect(screen.queryByRole('tab', { name: 'Files', exact: true })).not.toBeInTheDocument();
  expect(screen.getByRole('tab', { name: 'Combine files' })).toBeDisabled();
  expect(screen.getByRole('textbox', { name: 'Sample name' })).toBeVisible();
  expect(screen.getByRole('button', { name: 'Browse Folder' })).toBeVisible();
  await load('A');
  expect(screen.getByRole('tab', { name: 'Acquisition' })).toHaveAttribute('aria-selected', 'true');
});

test('Continue reuses saved run output directory without creating any folder', async () => {
  currentState = { ...LIVE, run: { resume_available: true, output_dir: 'C:\\data\\existing-run' } };
  render(<PumpProbeV0 />);
  fireEvent.click(await screen.findByRole('button', { name: 'Continue' }));
  await waitFor(() => expect(requests('/run')).toHaveLength(1));
  expect(body(requests('/run')[0])).toEqual(expect.objectContaining({
    running: true, run_action: 'continue', save_path: 'C:\\data\\existing-run',
  }));
  expect(global.fetch.mock.calls.filter(([url, options]) => String(url).endsWith('/data/folder')
    && options?.method === 'POST')).toHaveLength(0);
  await waitFor(() => expect(screen.getByRole('button', { name: 'Live OD' })).toHaveAttribute('aria-pressed', 'true'));
});

test('run rejection survives a successful state poll and retains file until explicit retry succeeds', async () => {
  const normalRequest = pumpProbeRequest.getMockImplementation();
  let rejectRun = true;
  pumpProbeRequest.mockImplementation(async (path, options) => {
    if (path === '/run' && rejectRun) throw new Error('Point commit rejected');
    return normalRequest(path, options);
  });
  render(<PumpProbeV0 />);
  await load('A');
  fireEvent.change(screen.getByRole('textbox', { name: 'Folder' }), { target: { value: 'new-run' } });
  fireEvent.click(screen.getByRole('button', { name: 'Start' }));
  await screen.findByText('Point commit rejected');
  const pollsAfterFailure = requests('/state').length;
  await waitFor(() => expect(requests('/state').length).toBeGreaterThan(pollsAfterFailure));
  expect(screen.getByText('Point commit rejected')).toBeInTheDocument();
  expect(heatmap().trace.z).toEqual(SOURCE_A.heatmap);
  expect(screen.getByRole('button', { name: 'File OD' })).toHaveAttribute('aria-pressed', 'true');
  rejectRun = false;
  fireEvent.click(screen.getByRole('button', { name: 'Start' }));
  await waitFor(() => expect(heatmap().trace.z).toEqual(LIVE.heatmap));
  expect(requests('/run')).toHaveLength(2);
  expect(screen.queryByText('Point commit rejected')).not.toBeInTheDocument();
});

test('nonmonotonic duplicate axes keep every heatmap row and select row one by position', async () => {
  files['a.dat'] = { ...SOURCE_A, wavelengths: [600, 500, 600], delays: [0, 5, 0],
    source_row_indices: [7, 8, 12] };
  render(<PumpProbeV0 />);
  await load('A');
  const { trace, layout } = heatmap();
  expect(trace.x).toEqual([0, 1, 2]);
  expect(trace.y).toEqual([0, 1, 2]);
  expect(trace.z).toEqual(SOURCE_A.heatmap);
  expect(layout.xaxis.range).toEqual([-0.5, 2.5]);
  expect(layout.yaxis.range).toEqual([-0.5, 2.5]);
  expect(layout.yaxis.tickvals).toEqual([0, 1, 2]);
  expect(layout.yaxis.ticktext.map(String)).toEqual([
    expect.stringContaining('0'), expect.stringContaining('5'), expect.stringContaining('0'),
  ]);
  expect(trace.customdata[1][0]).toEqual([600, 5, 0, 1, 8]);
  expect(trace.customdata[2][2]).toEqual([600, 0, 2, 2, 12]);
  fireEvent.click(screen.getByRole('button', { name: 'Select row one' }));
  fireEvent.click(screen.getByRole('button', { name: 'Corrections' }));
  expect(selection()).toEqual({ wavelength_pixels: [0, 2], delay_pixels: [1, 1] });
});

test('singleton axes use a nonzero positional plot extent without dropping their cell', async () => {
  files['a.dat'] = { ...SOURCE_A, wavelengths: [900], delays: [-7], heatmap: [[4]], channels: [],
    source_row_indices: [13] };
  render(<PumpProbeV0 />);
  await load('A');
  const { trace, layout } = heatmap();
  expect(trace.x).toEqual([0]);
  expect(trace.y).toEqual([0]);
  expect(trace.z).toEqual([[4]]);
  expect(layout.xaxis.range).toEqual([-0.5, 0.5]);
  expect(layout.yaxis.range).toEqual([-0.5, 0.5]);
  expect(trace.customdata[0][0]).toEqual([900, -7, 0, 0, 13]);
});

test('delete preview renders its corrected axes and aligned RAW view, retaining original applied source', async () => {
  mockDeletedPreview = { ...SOURCE_A, delays: [10, 30],
    heatmap: [SOURCE_A.heatmap[0], SOURCE_A.heatmap[2]], source_row_indices: [0, 2],
    frame_counts: [1, 3], source_frame_counts: [1, 2, 3],
    channels: [{ ...SOURCE_A.channels[0], values: [SOURCE_A.channels[0].values[0], SOURCE_A.channels[0].values[2]] }],
    operations: [{ kind: 'kinetic_clean', mode: 'delete' }], raw_lineage: { unchanged: true } };
  render(<PumpProbeV0 />);
  await load('A');
  fireEvent.click(screen.getByRole('button', { name: 'Corrections' }));
  fireEvent.click(screen.getByRole('button', { name: 'Preview row deletion' }));
  await waitFor(() => expect(heatmap().trace.z).toEqual(mockDeletedPreview.heatmap));
  expect(heatmap().trace.y).toEqual([10, 30]);
  expect(heatmap().trace.customdata[1][0][4]).toBe(2);
  fireEvent.click(screen.getByRole('button', { name: 'Select row one' }));
  fireEvent.click(screen.getByRole('button', { name: 'Raw', exact: true }));
  expect(spectra()[0]).toEqual(expect.objectContaining({ x: SOURCE_A.wavelengths, y: [100, 200, 300] }));
  expect(mockTreatmentProps.source.source_row_indices).toEqual([0, 1, 2]);
  expect(mockTreatmentProps.applied.frame_counts).toEqual([1, 2, 3]);
});
