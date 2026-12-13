import { act, renderHook, waitFor } from '@testing-library/react';
import { useV0HardwareAndFiles } from './PumpProbeV0.useV0HardwareAndFiles';
import { API_BASE, fetchJsonWithRetry, pumpProbeRequest } from './pump-probe-v0/shared';

jest.mock('./pump-probe-v0/shared', () => ({
  ...jest.requireActual('./pump-probe-v0/shared'),
  NETIO_POWER_CHANNELS: [
    { device: 'fixture/power/one', outputId: 2 },
    { device: 'fixture/power/one', outputId: 4 },
    { device: 'fixture/power/two', outputId: 1 },
  ],
  HARDWARE_TANGO_SERVERS: [
    { device: 'fixture/monitor/one', label: 'Fixture one' },
    { device: 'fixture/monitor/two', label: 'Fixture two' },
    { label: 'Unconfigured fixture' },
  ],
  fetchJsonWithRetry: jest.fn(),
  pumpProbeRequest: jest.fn(),
}));

const originalFetch = global.fetch;
const folderUrl = API_BASE + '/data/folder';
const listUrl = API_BASE + '/data/list';
const root = '/fixture/runs';
const folder = root + '/run & 42';
const dataFile = {
  path: folder + '/sample.dat',
  file_name: 'sample.dat',
  source_sha256: 'fixture-source',
  wavelengths: [500, 550],
  delays: [0, 1],
  heatmap: [[1, 2], [3, 4]],
};
const outputs = [{ id: '1', state: '1' }, { id: '2', state: 0 }, { id: '3', state: 0 }, { id: '4', state: 1 }];
const outlet = { device: 'fixture/power/one', outputId: 2 };
const powerOneUrl = '/api/device/fixture/power/one/pdu/outputs';
const powerTwoUrl = '/api/device/fixture/power/two/pdu/outputs';
const setPowerOneUrl = '/api/device/fixture/power/one/command/set_channels_states';

let lifecycle;
let hardwareConfig;
let telemetry;
let loadFile;
let preflight;

function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((accept, fail) => { resolve = accept; reject = fail; });
  return { promise, resolve, reject };
}

function response(body, status = 200) {
  return { ok: status < 400, status, json: async () => body };
}

function requestBody(call) {
  return JSON.parse(call[1].body);
}

async function invoke(work) {
  let result;
  await act(async () => { result = await work(); });
  return result;
}

async function openHook() {
  const view = renderHook(useV0HardwareAndFiles);
  await waitFor(() => expect(view.result.current.hardwareConfigReady).toBe(true));
  return view;
}

beforeEach(() => {
  jest.resetAllMocks();
  lifecycle = jest.fn().mockResolvedValue({});
  hardwareConfig = jest.fn().mockResolvedValue({ hardware_config: { control_mode: 'emulator' } });
  telemetry = jest.fn().mockResolvedValue({ running: false });
  loadFile = jest.fn().mockResolvedValue(dataFile);
  preflight = jest.fn();
  pumpProbeRequest.mockImplementation((path, options) => {
    switch (path) {
      case '/hardware-config': return hardwareConfig(options);
      case '/lifecycle': return lifecycle(options);
      case '/state': return telemetry(options);
      case '/data/load': return loadFile(options);
      case '/hardware/preflight': return preflight(options);
      default: throw new Error('Unmocked fixture request: ' + path);
    }
  });
  fetchJsonWithRetry.mockRejectedValue(new Error('Unmocked fixture device request'));
  global.fetch = jest.fn().mockRejectedValue(new Error('Unmocked fixture file request'));
});

afterEach(() => {
  global.fetch = originalFetch;
});

test('lists URL-encoded paths and preserves selected and top folders across a failed navigation', async () => {
  const next = deferred();
  const entry = { type: 'file', name: 'sample.dat', path: dataFile.path };
  global.fetch
    .mockResolvedValueOnce(response({ root, path: root, entries: [] }))
    .mockReturnValueOnce(next.promise)
    .mockResolvedValueOnce(response({}, 403));
  const { result } = await openHook();
  await invoke(() => result.current.loadDataPath());
  expect(result.current).toMatchObject({
    dataRoot: root, dataPath: root, dataParent: root, dataTopPath: root, dataSelectedPath: root,
  });

  let listing;
  act(() => { listing = result.current.loadDataPath(folder); });
  expect(result.current.dataLoading).toBe(true);
  await invoke(() => {
    next.resolve(response({ root, path: folder, parent: root, entries: [entry] }));
    return listing;
  });

  expect(global.fetch.mock.calls).toEqual([
    [listUrl, { credentials: 'include' }],
    [listUrl + '?path=' + encodeURIComponent(folder), { credentials: 'include' }],
  ]);
  expect(result.current).toMatchObject({
    dataPath: folder, dataParent: root, dataEntries: [entry], dataTopPath: root,
    dataSelectedPath: root, dataLoading: false, dataError: '',
  });

  await invoke(() => result.current.loadDataPath(root + '/forbidden'));
  expect(result.current).toMatchObject({
    dataPath: folder, dataEntries: [entry], dataTopPath: root, dataSelectedPath: root,
    dataLoading: false, dataError: 'Failed to list data path (403)',
  });
});

test('creates a trimmed sample folder beneath the browser path and opens the returned canonical path', async () => {
  const canonical = folder + '/sample A';
  global.fetch
    .mockResolvedValueOnce(response({ root, path: folder, parent: root }))
    .mockResolvedValueOnce(response({ path: canonical }))
    .mockResolvedValueOnce(response({ root, path: canonical, parent: folder, entries: [] }));
  const { result } = await openHook();
  await invoke(() => result.current.loadDataPath(folder));
  await invoke(() => result.current.createSampleFolder('  '));
  expect(global.fetch).toHaveBeenCalledTimes(1);

  await invoke(() => result.current.createSampleFolder('  sample A  '));

  expect(global.fetch.mock.calls[1]).toEqual([folderUrl, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, credentials: 'include',
    body: JSON.stringify({ parent: folder, name: 'sample A' }),
  }]);
  expect(global.fetch.mock.calls[2]).toEqual([
    listUrl + '?path=' + encodeURIComponent(canonical), { credentials: 'include' },
  ]);
  expect(result.current).toMatchObject({
    dataPath: canonical, dataParent: folder, dataSelectedPath: canonical,
    dataTopPath: root, dataLoading: false, dataError: '',
  });
});

test('a failed sample-folder creation retains the current listing and allows a later retry', async () => {
  global.fetch
    .mockResolvedValueOnce(response({ root, path: folder }))
    .mockResolvedValueOnce(response({ success: false, error: 'Folder already exists' }))
    .mockResolvedValueOnce(response({ path: folder + '/new' }))
    .mockResolvedValueOnce(response({ root, path: folder + '/new', parent: folder }));
  const { result } = await openHook();
  await invoke(() => result.current.loadDataPath(folder));

  await invoke(() => result.current.createSampleFolder('new'));
  expect(result.current).toMatchObject({
    dataError: 'Folder already exists', dataLoading: false, dataPath: folder, dataSelectedPath: folder,
  });
  expect(global.fetch).toHaveBeenCalledTimes(2);
  await invoke(() => result.current.createSampleFolder('new'));
  expect(result.current).toMatchObject({ dataError: '', dataPath: folder + '/new', dataSelectedPath: folder + '/new' });
});

test('run-folder creation needs a name and a parent, then uses the chosen top folder over browser navigation', async () => {
  const { result } = await openHook();
  await expect(result.current.createRunFolder()).rejects.toThrow('Enter a Folder name');
  act(() => result.current.setDataFolderName('  acquisition  '));
  await expect(result.current.createRunFolder()).rejects.toThrow('Choose a Top folder');
  expect(global.fetch).not.toHaveBeenCalled();

  const top = root + '/selected top';
  const canonical = top + '/acquisition';
  global.fetch
    .mockResolvedValueOnce(response({ root, path: folder }))
    .mockResolvedValueOnce(response({}, 409))
    .mockResolvedValueOnce(response({ path: canonical }));
  await invoke(() => result.current.loadDataPath(folder));
  act(() => result.current.setDataTopPath(top));

  await expect(result.current.createRunFolder()).rejects.toThrow('Failed to create Folder (409)');
  expect(result.current.dataSelectedPath).toBe(folder);
  await expect(invoke(() => result.current.createRunFolder())).resolves.toBe(canonical);
  expect(global.fetch.mock.calls.slice(1).map(requestBody)).toEqual([
    { parent: top, name: 'acquisition' }, { parent: top, name: 'acquisition' },
  ]);
  expect(result.current).toMatchObject({ dataSelectedPath: canonical, dataPath: folder, dataTopPath: top });
});

test('a failed file load preserves the displayed dataset and clears the error on a successful retry', async () => {
  const retry = folder + '/retry.dat';
  const next = { ...dataFile, path: retry, source_sha256: 'retry-fixture' };
  const failed = deferred();
  loadFile.mockResolvedValueOnce(dataFile).mockReturnValueOnce(failed.promise).mockResolvedValueOnce(next);
  const { result } = await openHook();
  await invoke(() => result.current.loadDataFile(''));
  expect(loadFile).not.toHaveBeenCalled();
  await invoke(() => result.current.loadDataFile(dataFile.path));
  let loading;
  act(() => { loading = result.current.loadDataFile(retry); });
  expect(result.current.dataLoading).toBe(true);
  await invoke(() => {
    failed.reject(new Error('File index unavailable'));
    return loading;
  });

  expect(result.current).toMatchObject({
    dataError: 'File index unavailable', dataLoading: false, dataSelectedPath: dataFile.path,
    loadedOdDataset: dataFile, odDisplayOwner: 'file', plotRevision: 1,
  });

  await invoke(() => result.current.loadDataFile(retry));
  expect(result.current).toMatchObject({
    dataError: '', dataSelectedPath: retry, loadedOdDataset: next, odDisplayOwner: 'file', plotRevision: 2,
  });
  expect(loadFile.mock.calls.map(([options]) => JSON.parse(options.body))).toEqual([
    { path: dataFile.path }, { path: retry }, { path: retry },
  ]);
});

test('an older failed load cannot replace a newer RAW file or its view mode', async () => {
  const older = deferred();
  const raw = { file_name: 'raw.zip', channels: [{ key: 'raw', values: [[5]] }] };
  const rawPath = folder + '/raw.zip';
  loadFile.mockResolvedValueOnce(dataFile).mockReturnValueOnce(older.promise).mockResolvedValueOnce(raw);
  const { result } = await openHook();
  await invoke(() => result.current.loadDataFile(dataFile.path));
  let previous;
  act(() => { previous = result.current.loadDataFile(folder + '/previous.dat'); });

  await invoke(() => result.current.loadDataFile(rawPath));
  await invoke(() => {
    older.reject(new Error('Late failure'));
    return previous;
  });

  expect(result.current).toMatchObject({
    dataError: '', dataSelectedPath: rawPath, loadedOdDataset: null, sourceOdDataset: null,
    odDisplayOwner: 'live', rawDataset: raw, spectraViewMode: 'raw',
  });
});

test('editing derived sources invalidates an in-flight derivation before reading a replacement file', async () => {
  const { result } = await openHook();
  const source = { path: dataFile.path, source_sha256: dataFile.source_sha256, file_name: dataFile.file_name };
  const deriving = new AbortController();
  const epoch = result.current.odDisplayEpochRef.current;
  act(() => {
    result.current.deriveControllerRef.current = deriving;
    result.current.setDeriveBusy(true);
    result.current.setDeriveError('Earlier derivation failed');
  });
  act(() => result.current.updateDerivedSources([source]));

  expect(deriving.signal.aborted).toBe(true);
  expect(result.current.deriveControllerRef.current).toBeNull();
  expect(result.current.odDisplayEpochRef.current).toBe(epoch + 1);
  expect(result.current).toMatchObject({ deriveBusy: false, deriveError: '', derivedSources: [source] });

  const stillDeriving = new AbortController();
  const derived = { ...dataFile, source_spec: { type: 'fixture-derived' } };
  loadFile.mockResolvedValueOnce(dataFile).mockResolvedValueOnce(derived);
  await invoke(() => result.current.loadDataFile(dataFile.path));
  act(() => {
    result.current.deriveControllerRef.current = stillDeriving;
    result.current.setDeriveBusy(true);
  });
  await invoke(() => result.current.loadDataFile(dataFile.path));

  expect(stillDeriving.signal.aborted).toBe(true);
  expect(result.current).toMatchObject({ deriveBusy: false, derivedSources: [source], loadedOdDataset: derived });
});

test('reports configuration failure without enabling hardware and aborts initial reads on unmount', async () => {
  hardwareConfig.mockRejectedValueOnce(new Error('Configuration unavailable'));
  const { result, unmount } = renderHook(useV0HardwareAndFiles);

  await waitFor(() => expect(result.current.configurationError).toBe('Configuration unavailable'));
  expect(result.current.hardwareConfigReady).toBe(false);
  unmount();
  expect(hardwareConfig.mock.calls[0][0].signal.aborted).toBe(true);
  expect(lifecycle.mock.calls[0][0].signal.aborted).toBe(true);
});

test('coalesces an in-flight state read, reports transport failure, then accepts the later control mode', async () => {
  const pending = deferred();
  telemetry.mockReturnValueOnce(pending.promise)
    .mockResolvedValueOnce({ hardware_config: { control_mode: 'fixture-mode' }, running: false });
  const { result } = await openHook();
  let first;
  act(() => { first = result.current.refreshState(); });
  await invoke(() => result.current.refreshState());
  expect(telemetry).toHaveBeenCalledTimes(1);

  await invoke(() => {
    pending.reject(new Error('State unreachable'));
    return first;
  });
  expect(result.current.backendError).toBe('State unreachable');
  await invoke(() => result.current.refreshState());

  expect(result.current).toMatchObject({
    backendError: '', hardwareConfig: { controlMode: 'fixture-mode' },
    backendState: { hardware_config: { control_mode: 'fixture-mode' }, running: false },
  });
});

test.each([
  ['completed', { result: { success: true, checks: [{ label: 'Verified' }] } }, { success: true, checks: [{ label: 'Verified' }] }],
  ['failed', { error: 'Preparation failed', steps: [{ label: 'Recorded check' }, {}] },
    { success: false, message: 'Preparation failed', checks: [{ label: 'Recorded check' }] }],
  ['interrupted', { phase: 'Preparation interrupted' },
    { success: false, message: 'Preparation interrupted', checks: [] }],
])('restores a %s preparation job from the read-only lifecycle request', async (status, observed, summary) => {
  const job = { operation: 'prepare', status, ...observed };
  lifecycle.mockResolvedValueOnce({ job });
  const { result } = await openHook();

  await waitFor(() => expect(result.current.hardwareInitStatus).toEqual(summary));
  expect(result.current.preparationJob).toEqual(job);
  expect(pumpProbeRequest.mock.calls.map(([path]) => path)).toEqual(['/hardware-config', '/lifecycle']);
});

test('a failed preflight clears loading and a retry publishes the verified result before refreshing state', async () => {
  const blocked = deferred();
  const verified = { success: true, checks: [{ label: 'Synthetic verification' }] };
  preflight.mockReturnValueOnce(blocked.promise).mockResolvedValueOnce(verified);
  const { result } = await openHook();
  let check;
  act(() => { check = result.current.runHardwareInitialization(false); });
  expect(result.current.hardwareInitLoading).toBe(true);
  await expect(invoke(() => {
    blocked.reject(new Error('Fixture preflight failed'));
    return check;
  })).resolves.toBeNull();

  expect(result.current).toMatchObject({
    backendError: 'Fixture preflight failed', hardwareInitLoading: false,
    hardwareInitStatus: { success: false, message: 'Fixture preflight failed', checks: [] },
  });
  await expect(invoke(() => result.current.runHardwareInitialization(false))).resolves.toBe(verified);
  expect(result.current).toMatchObject({ hardwareInitStatus: verified, hardwareInitLoading: false, backendError: '' });
  expect(preflight.mock.calls).toEqual([[{ method: 'POST', body: '{}' }], [{ method: 'POST', body: '{}' }]]);
  expect(telemetry).toHaveBeenCalledTimes(1);
});

test('a blocked preflight preserves the server recommendation when the subsequent state read fails', async () => {
  const blocked = { success: false, recommendation: 'Review the fixture', checks: [] };
  preflight.mockResolvedValueOnce(blocked);
  telemetry.mockRejectedValueOnce(new DOMException('State read aborted', 'AbortError'));
  const { result } = await openHook();
  await expect(invoke(() => result.current.runHardwareInitialization(false))).resolves.toBe(blocked);
  expect(result.current).toMatchObject({
    hardwareInitLoading: false, hardwareInitStatus: blocked, backendError: 'Review the fixture',
  });
});

test('synthetic outlet reads retain successful devices and a toggle uses verified values for the target device', async () => {
  const { result } = await openHook();
  await invoke(() => result.current.toggleNetioChannel(outlet, true));
  expect(result.current.netioError).toBe('No output table for fixture/power/one');
  expect(fetchJsonWithRetry).not.toHaveBeenCalled();
  fetchJsonWithRetry
    .mockResolvedValueOnce({ state: 'READY', outputs })
    .mockRejectedValueOnce(new Error('Fixture offline'));
  await invoke(() => result.current.loadNetioOutputs());
  expect(result.current.netioError).toContain('fixture/power/two: Fixture offline');
  expect(result.current.netioDevices['fixture/power/one'].outputs.map(({ state }) => state)).toEqual([1, 0, 0, 1]);

  fetchJsonWithRetry.mockRejectedValueOnce(new Error('Fixture rejected update'));
  await invoke(() => result.current.toggleNetioChannel(outlet, true));
  expect(result.current.netioError).toBe('Fixture rejected update');
  expect(result.current.netioDevices['fixture/power/one'].outputs.map(({ state }) => state)).toEqual([1, 0, 0, 1]);

  fetchJsonWithRetry.mockResolvedValueOnce({}).mockResolvedValueOnce({
    state: 'MEASURED',
    outputs: outputs.map((output, index) => index === 1 ? { ...output, state: '1' } : output),
  });
  await invoke(() => result.current.toggleNetioChannel(outlet, true));
  expect(fetchJsonWithRetry.mock.calls.slice(-2).map(([url]) => url)).toEqual([setPowerOneUrl, powerOneUrl]);
  expect(requestBody(fetchJsonWithRetry.mock.calls.at(-2))).toEqual({ args: [1, 1, 0, 1] });
  expect(result.current.netioDevices['fixture/power/one']).toMatchObject({
    state: 'MEASURED', outputs: [{ id: 1, state: 1 }, { id: 2, state: 1 }, { id: 3, state: 0 }, { id: 4, state: 1 }],
  });
  expect(result.current).toMatchObject({ netioLoading: false, netioError: '' });
});

test('bulk update of synthetic outlets preserves unrelated channels and reports a partial fixture failure', async () => {
  fetchJsonWithRetry.mockImplementation(async (url, options) => {
    if (url === powerTwoUrl) throw new Error('Fixture read failed');
    if (url === powerOneUrl) return { state: 'READY', outputs };
    if (url === setPowerOneUrl && options.method === 'POST') return {};
    throw new Error('Unexpected virtual outlet request');
  });
  const { result } = await openHook();
  await invoke(() => result.current.setNecessaryHardwarePower(false));

  expect(fetchJsonWithRetry.mock.calls.filter(([, options]) => options.method === 'POST').map(([url, options]) => [
    url, JSON.parse(options.body),
  ])).toEqual([[setPowerOneUrl, { args: [1, 0, 0, 0] }]]);
  expect(fetchJsonWithRetry.mock.calls.filter(([url]) => url === powerOneUrl)).toHaveLength(2);
  expect(result.current.netioDevices['fixture/power/one'].outputs.map(({ state }) => state)).toEqual([1, 0, 0, 1]);
  expect(result.current.netioError).toContain('fixture/power/two: Fixture read failed');
  expect(result.current.netioLoading).toBe(false);
});

test('device status distinguishes ready and offline fixtures and can close the hardware pane without writes', async () => {
  fetchJsonWithRetry
    .mockResolvedValueOnce({ state: 'DevState.ON', status: 'Fixture ready' })
    .mockRejectedValueOnce(new Error('Fixture offline'));
  const { result } = await openHook();
  act(() => result.current.setNetioOpen(true));
  await invoke(() => result.current.loadTangoStates());

  expect(result.current.tangoStates).toEqual({
    'fixture/monitor/one': { ok: true, state: 'ON', status: 'Fixture ready' },
    'fixture/monitor/two': { ok: false, state: 'OFFLINE', error: 'Fixture offline' },
  });
  expect(fetchJsonWithRetry.mock.calls).toEqual([
    ['/api/device/fixture/monitor/one/state', { credentials: 'include' }],
    ['/api/device/fixture/monitor/two/state', { credentials: 'include' }],
  ]);
  act(() => result.current.closeHardwareModal());
  expect(result.current).toMatchObject({ netioOpen: false, tangoLoading: false, tangoError: '', netioError: '' });
  expect(global.fetch).not.toHaveBeenCalled();
});
