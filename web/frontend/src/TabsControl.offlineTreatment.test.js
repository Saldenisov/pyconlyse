import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import TabsControl from './TabsControl';
import { TreatmentContext } from './DataWindowVD2';
import {
  fetchCleaningView,
  fetchCompressionJob,
  fetchFileSummary,
  fetchFolderListing,
  fetchTreatmentQueue,
  fetchTreatmentSession,
  postTreatment,
  startCompressionJob,
  updateSelectionConfig,
} from './api/treatmentClient';

jest.mock('./api/treatmentClient', () => ({
  TREATMENT_AUTH_MESSAGE: 'Sign in to continue data treatment, then retry your action.',
  fetchCleaningView: jest.fn(),
  fetchCompressionJob: jest.fn(),
  fetchFileSummary: jest.fn(),
  fetchFolderListing: jest.fn(),
  fetchTreatmentQueue: jest.fn(),
  fetchTreatmentSession: jest.fn(),
  postTreatment: jest.fn(),
  startCompressionJob: jest.fn(),
  updateSelectionConfig: jest.fn(),
}));

const sessionId = 'offline-workspace';
const root = '/synthetic/data';
const folder = root + '/run';
const absPath = folder + '/abs.h5';
const basePath = folder + '/base.h5';
const configRoute = '/api/treatment/session/config';
const originalResizeObserver = window.ResizeObserver;
const previewRoute = '/api/treatment/stitch/od/preview';

function payload(session = {}, settings = {}) {
  return {
    success: true,
    allowed_root: root,
    allowed_root_exists: true,
    exp_types: ['ABS+BASE+NOISE', 'HIS+NOISE'],
    data_types: ['ABS', 'BASE', 'NOISE'],
    calc_modes: ['averaged', 'individual'],
    ...settings,
    session: {
      exp_type: 'ABS+BASE+NOISE',
      selected_data_type: 'ABS',
      calc_mode: 'averaged',
      first_map_with_electrons: true,
      folder_path: folder,
      paths: {},
      path_sources: {},
      required_data_types: ['ABS', 'BASE', 'NOISE'],
      active_data_type: '',
      ready_for_calc: false,
      result_ready: false,
      save_folder: folder,
      save_file_name: 'result.dat',
      ...session,
    },
  };
}

function file(name, directory = folder, supported = true) {
  return {
    name,
    path: directory + '/' + name,
    suffix: name.slice(name.lastIndexOf('.')),
    size_bytes: 4096,
    supported,
  };
}

function renderWorkspace({ context = {}, tree = false, initialTab = 'files' } = {}) {
  window.localStorage.setItem('pyconlyse.treatment.activeTab.' + sessionId, initialTab);
  window.localStorage.setItem('pyconlyse.treatment.folderTreeOpen.' + sessionId, 'true');
  return render(
    <TreatmentContext.Provider value={{ treatmentSessionId: sessionId, ...context }}>
      <TabsControl preview={tree ? <section aria-label="Preview" /> : null} />
    </TreatmentContext.Provider>
  );
}

function setListing(target, entries) {
  fetchFolderListing.mockImplementation(async (_session, path) => path === target
    ? { folders: [], files: [], ...entries }
    : { folders: [], files: [] });
}

beforeEach(() => {
  jest.resetAllMocks();
  window.localStorage.clear();
  fetchTreatmentSession.mockResolvedValue(payload());
  fetchCleaningView.mockResolvedValue({ cleaning_view: null });
  fetchFileSummary.mockResolvedValue({ file_summary: {} });
  fetchFolderListing.mockResolvedValue({ folders: [], files: [] });
  fetchTreatmentQueue.mockResolvedValue({ queue: { jobs: [], running: false } });
  postTreatment.mockRejectedValue(new Error('Unexpected offline request'));
});

afterEach(() => {
  window.ResizeObserver = originalResizeObserver;
  jest.useRealTimers();
  jest.restoreAllMocks();
  window.localStorage.clear();
});

test.each([
  { name: 'capture.his', error: null },
  { name: 'capture.h5', error: 'Output verification failed' },
])('compression of $name polls to a terminal state and reports the outcome', async ({ name, error }) => {
  jest.useFakeTimers();
  const source = file(name);
  const target = folder + '/capture.h5';
  setListing(folder, { files: [source] });
  startCompressionJob.mockResolvedValue({
    compression_job: {
      status: 'running', job_id: 'compression-fixture', phase: 'convert',
      current_bytes: 1, total_bytes: 4, message: 'Writing staged maps',
    },
  });
  fetchCompressionJob.mockResolvedValue({
    compression_job: error ? { status: 'error', error } : {
      status: 'completed',
      payload: {
        ...payload(),
        conversion: {
          converted: true, source_path: source.path, output_path: target,
          deleted_source: true, source_size_bytes: 4096, output_size_bytes: 1024,
        },
      },
    },
  });
  const refresh = jest.fn();
  renderWorkspace({ context: { requestSelectionRefresh: refresh }, tree: true });
  fireEvent.contextMenu(await screen.findByRole('button', { name }));
  fireEvent.click(screen.getByRole('button', { name: 'Convert/Compress' }));

  expect(await screen.findByText(/1 \/ 4 maps \(25.0%\)/)).toHaveTextContent('Writing staged maps');
  expect(screen.getByRole('button', { name })).toBeDisabled();
  expect(fetchCompressionJob).not.toHaveBeenCalled();
  await act(async () => { jest.advanceTimersByTime(500); });

  expect(startCompressionJob).toHaveBeenCalledWith(sessionId, source.path);
  expect(fetchCompressionJob).toHaveBeenCalledTimes(1);
  expect(fetchCompressionJob).toHaveBeenCalledWith(sessionId, 'compression-fixture');
  const outcome = error ? 'Convert/Compress failed for ' + name + '.' : /Convert\/Compress completed/;
  const message = screen.getByText(outcome);
  expect(message).toHaveTextContent(error ? name : 'Removed HIS: yes.');
  expect(message).toHaveTextContent(error ? name : 'Output: ' + target);
  expect(screen.queryAllByRole('alert').map(alert => alert.textContent)).toEqual(error ? [error] : []);
  expect(refresh).toHaveBeenCalledTimes(error ? 1 : 2);
  expect(screen.getByRole('button', { name })).toBeEnabled();
});

test('changing Data Root retains the new root when the linked folder is unavailable', async () => {
  const nextRoot = '/synthetic/next';
  const nextFile = file('new.h5', nextRoot);
  const unmanaged = payload({
    folder_path: nextRoot,
    exp_type: 'HIS+NOISE',
    selected_data_type: 'ABS+BASE',
  }, { allowed_root: nextRoot });
  const configured = payload({ folder_path: nextRoot }, { allowed_root: nextRoot });
  setListing(nextRoot, { files: [nextFile] });
  postTreatment
    .mockResolvedValueOnce(unmanaged)
    .mockRejectedValueOnce(new Error('Folder has moved'))
    .mockResolvedValueOnce(configured);
  renderWorkspace({ context: { initialFolder: folder } });

  fireEvent.click(await screen.findByText('Data location'));
  const rootInput = screen.getByRole('textbox', { name: 'Data Root' });
  expect(rootInput).toHaveValue(root);
  fireEvent.change(rootInput, { target: { value: '  ' + nextRoot + '  ' } });
  fireEvent.keyDown(rootInput, { key: 'Enter' });

  expect(await screen.findByRole('button', { name: nextFile.name })).toBeEnabled();
  expect(screen.getByRole('alert')).toHaveTextContent('Cannot open selected folder: Folder has moved. Check Data Root.');
  expect(rootInput).toHaveValue(nextRoot);
  expect(postTreatment.mock.calls).toEqual([
    [sessionId, '/api/treatment/session/root', { allowed_root: nextRoot }],
    [sessionId, '/api/treatment/session/folder', { folder_path: folder }],
    [sessionId, configRoute, {
      exp_type: 'ABS+BASE+NOISE', selected_data_type: 'ABS',
      calc_mode: 'matched_spectral_sum', first_map_with_electrons: true,
    }],
  ]);
});

test('changing a manifest-linked folder keeps the project root and browses the new sample', async () => {
  const nextFolder = root + '/linked';
  const nextFile = file('linked.h5', nextFolder);
  setListing(nextFolder, { files: [nextFile] });
  postTreatment.mockResolvedValueOnce(payload({ folder_path: nextFolder }));
  renderWorkspace({ context: { manifestProjectFolder: root } });

  fireEvent.click(await screen.findByText('Data location'));
  const rootInput = screen.getByRole('textbox', { name: 'Data Root' });
  expect(rootInput).toHaveValue(folder);
  fireEvent.change(rootInput, { target: { value: nextFolder } });
  fireEvent.blur(rootInput);

  expect(await screen.findByRole('button', { name: nextFile.name })).toBeVisible();
  expect(screen.getByRole('textbox', { name: 'Data Root' })).toHaveValue(nextFolder);
  expect(postTreatment.mock.calls).toEqual([
    [sessionId, '/api/treatment/session/folder', { folder_path: nextFolder }],
  ]);
});

test('saving commits both changed output fields first and keeps the receipt when clipboard fails', async () => {
  fetchTreatmentSession.mockResolvedValue(payload({ result_ready: true }));
  const nextFolder = folder + '/processed';
  const nextName = 'normalized.dat';
  const savedPath = nextFolder + '/' + nextName;
  let finishConfig;
  postTreatment
    .mockImplementationOnce(() => new Promise(resolve => { finishConfig = resolve; }))
    .mockResolvedValueOnce({
      ...payload({ result_ready: true, save_folder: nextFolder, save_file_name: nextName }),
      saved: { save_path: savedPath },
    });
  const originalClipboard = Object.getOwnPropertyDescriptor(navigator, 'clipboard');
  const writeText = jest.fn().mockRejectedValueOnce(new Error('Clipboard permission denied'))
    .mockResolvedValueOnce(undefined);
  Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText } });

  try {
    renderWorkspace();
    const save = await screen.findByRole('button', { name: 'Save Result' });
    fireEvent.change(screen.getByRole('textbox', { name: 'Save Folder' }), { target: { value: nextFolder } });
    fireEvent.change(screen.getByRole('textbox', { name: 'Save File Name' }), { target: { value: nextName } });
    fireEvent.click(save);

    expect(save).toBeDisabled();
    expect(postTreatment.mock.calls).toEqual([
      [sessionId, configRoute, { save_folder: nextFolder, save_file_name: nextName }],
    ]);

    finishConfig(payload({ save_folder: nextFolder, save_file_name: nextName }));
    const copy = await screen.findByRole('button', { name: 'Copy path' });
    expect(screen.getByText('Result saved to ' + savedPath)).toBeVisible();
    expect(postTreatment).toHaveBeenLastCalledWith(sessionId, '/api/treatment/save');

    fireEvent.click(copy);
    expect(await screen.findByRole('alert')).toHaveTextContent('Could not copy the result path.');
    expect(screen.getByRole('status')).toHaveTextContent(savedPath);
    fireEvent.click(copy);
    expect(await screen.findByText('Result path copied.')).toBeVisible();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    expect(writeText.mock.calls).toEqual([[savedPath], [savedPath]]);
  } finally {
    if (originalClipboard) Object.defineProperty(navigator, 'clipboard', originalClipboard);
    else delete navigator.clipboard;
  }
});

test('average noise and calculate OD can be retried after backend errors', async () => {
  fetchTreatmentSession.mockResolvedValue(payload({ ready_for_calc: true }));
  postTreatment
    .mockRejectedValueOnce(new Error('Noise maps are unavailable'))
    .mockResolvedValueOnce(payload({ ready_for_calc: true, noise_ready: true }))
    .mockRejectedValueOnce(new Error('OD calculation failed'))
    .mockResolvedValueOnce(payload({ ready_for_calc: true, result_ready: true }));
  renderWorkspace();
  fireEvent.click(await screen.findByText('Advanced settings'));
  const average = screen.getByRole('button', { name: 'Average Noise' });
  const calculate = screen.getByRole('button', { name: 'Calculate OD' });

  fireEvent.click(average);
  expect(await screen.findByRole('alert')).toHaveTextContent('Noise maps are unavailable');
  fireEvent.click(average);
  expect(await screen.findByText('Noise averaged on the backend.')).toBeVisible();

  fireEvent.click(calculate);
  expect(await screen.findByRole('alert')).toHaveTextContent('OD calculation failed');
  expect(screen.getByRole('button', { name: 'Save Result' })).toBeDisabled();
  fireEvent.click(calculate);
  expect(await screen.findByText('OD result calculated on the backend.')).toBeVisible();
  expect(screen.getByRole('button', { name: 'Save Result' })).toBeEnabled();
  expect(postTreatment.mock.calls).toEqual([
    [sessionId, '/api/treatment/average-noise'],
    [sessionId, '/api/treatment/average-noise'],
    [sessionId, '/api/treatment/calc-abs'],
    [sessionId, '/api/treatment/calc-abs'],
  ]);
});

const cleaningCounts = {
  source_measurements: 6, original_measurements: 8, cleaned_measurements: 4,
  removed_measurements: 4, pass_retention_rate: 66.7, retention_rate: 50,
  sam_angle_min: 0.1, sam_angle_max: 0.8, sam_angle_mean: 0.5,
  file_path: absPath,
};

test('cleaning locks the active role, invalidates a changed threshold, and applies a fresh mask', async () => {
  const ready = { ready_for_calc: true, active_data_type: 'ABS', paths: { ABS: absPath, BASE: basePath } };
  fetchTreatmentSession.mockResolvedValue(payload(ready));
  postTreatment
    .mockResolvedValueOnce({ cleaning: cleaningCounts })
    .mockResolvedValueOnce({ cleaning: { ...cleaningCounts, source_measurements: 8 } })
    .mockResolvedValueOnce({
      ...payload(ready),
      cleaning: { ...cleaningCounts, output_path: absPath, assigned_data_type: 'ABS' },
    });
  updateSelectionConfig.mockResolvedValue(payload({ ...ready, active_data_type: 'BASE' }));
  renderWorkspace({ tree: true });
  fireEvent.click(await screen.findByRole('button', { name: 'Cleaning', exact: true }));
  const analyze = screen.getByRole('button', { name: 'Preview cleaning' });
  const applyMask = screen.getByRole('button', { name: 'Apply mask to H5' });
  const base = screen.getByRole('button', { name: 'Base base.h5' });
  const calculate = screen.getByRole('button', { name: 'Calculate OD' });

  fireEvent.click(analyze);
  expect(await screen.findByText(/prepared from 6 currently included maps/)).toBeVisible();
  expect(applyMask).toBeEnabled();
  expect(calculate).toBeDisabled();

  fireEvent.click(base);
  expect(screen.getByRole('alert')).toHaveTextContent('Apply or reset the ABS cleaning preview before selecting another role.');
  expect(updateSelectionConfig).not.toHaveBeenCalled();

  fireEvent.click(screen.getByText('Cleaning settings'));
  fireEvent.change(screen.getByRole('spinbutton', { name: 'SAM angle (°)' }), { target: { value: '2.5' } });
  expect(screen.getByRole('status')).toHaveTextContent('must be refreshed with the current thresholds');
  expect(applyMask).toBeDisabled();

  fireEvent.click(analyze);
  expect(await screen.findByText(/prepared from original file maps/)).toBeVisible();
  expect(applyMask).toBeEnabled();
  fireEvent.click(applyMask);
  expect(await screen.findByText('Cleaned H5 saved to ' + absPath + ' and assigned as ABS.')).toBeVisible();
  expect(calculate).toBeEnabled();
  expect(postTreatment).toHaveBeenLastCalledWith(sessionId, '/api/treatment/cleaning/save', {
    angle_threshold: 2.5, surface_threshold: 1, output_file_name: '',
  });

  fireEvent.click(base);
  await waitFor(() => expect(base).toHaveAttribute('aria-pressed', 'true'));
  expect(updateSelectionConfig).toHaveBeenCalledWith(sessionId, { active_data_type: 'BASE', map_index: 0, selection: {} });
});

test('cleaning can reset and restore the raw map selection, and surfaces preview rejection', async () => {
  const ready = { ready_for_calc: true, active_data_type: 'ABS', paths: { ABS: absPath } };
  fetchTreatmentSession.mockResolvedValue(payload(ready));
  postTreatment
    .mockRejectedValueOnce(new Error('Map cannot be previewed'))
    .mockResolvedValueOnce({ cleaning: {
      ...cleaningCounts, state_updated: false, warning: 'No eligible maps in this sample.',
    } })
    .mockResolvedValueOnce({ cleaning: { discarded_measurements: 0 } })
    .mockResolvedValueOnce({
      ...payload(ready),
      cleaning: { ...cleaningCounts, restored: true, restored_measurements: 4, output_path: absPath },
    });
  renderWorkspace();
  fireEvent.click(await screen.findByRole('button', { name: 'Cleaning' }));
  const analyze = screen.getByRole('button', { name: 'Preview cleaning' });
  const applyMask = screen.getByRole('button', { name: 'Apply mask to H5' });

  fireEvent.click(analyze);
  expect(await screen.findByRole('alert')).toHaveTextContent('Map cannot be previewed');
  fireEvent.click(analyze);
  expect(await screen.findAllByText(/No eligible maps in this sample/)).toHaveLength(2);
  expect(applyMask).toBeDisabled();

  fireEvent.click(screen.getByRole('button', { name: 'Reset preview' }));
  expect(await screen.findByText('Cleaning state was already empty.')).toBeVisible();
  fireEvent.click(screen.getByText('Recovery options'));
  fireEvent.click(screen.getByRole('button', { name: 'Restore raw-map selection' }));
  expect(await screen.findByText('Re-included 4 maps for processing.')).toBeVisible();
  expect(applyMask).toBeDisabled();
  expect(postTreatment.mock.calls.map(([, route]) => route)).toEqual([
    '/api/treatment/cleaning/sam', '/api/treatment/cleaning/sam',
    '/api/treatment/cleaning/reset', '/api/treatment/cleaning/restore',
  ]);
});

test('stitching loads both chosen files, fits and reverts coefficients, then saves when refresh fails', async () => {
  window.ResizeObserver = class {
    observe() {}
    disconnect() {}
  };
  jest.useFakeTimers();
  const left = file('short.dat');
  const right = file('long.dat');
  const outputName = 'joined.dat';
  const output = folder + '/' + outputName;
  setListing(folder, { files: [left, right] });
  const map = { x: [500, 530], y: [-1, 0, 1], z: [[0, 1], [1, 2], [2, 3]] };
  const stitched = {
    left: map, right: map, stitched: map, spectra: [],
    overlap_range: [500, 530], timedelay_min: -1, timedelay_max: 1,
  };
  postTreatment.mockImplementation(async (_session, route, body) => {
    if (route === previewRoute) {
      return {
        stitch_preview: body.fit_right ? {
          ...stitched, coefficients: { right_scale: 2.5 },
          fit: { right_scale: 2.5, right_offset: -0.02 },
        } : stitched,
      };
    }
    if (route === '/api/treatment/stitch/od') {
      return { ...payload(), stitched: { output_path: output, wavelength_min: 500, wavelength_max: 530 } };
    }
    throw new Error('Unexpected offline request');
  });
  renderWorkspace();

  fireEvent.contextMenu(await screen.findByRole('button', { name: left.name }));
  fireEvent.click(screen.getByRole('button', { name: 'Stitch A' }));
  expect(screen.getByText('Set Stitch A: ' + left.name)).toBeVisible();
  fireEvent.contextMenu(screen.getByRole('button', { name: right.name }));
  fireEvent.click(screen.getByRole('button', { name: 'Stitch B' }));
  fireEvent.click(screen.getByText('More tools'));
  fireEvent.click(screen.getByRole('button', { name: 'Stitch', exact: true }));

  expect(screen.getByRole('combobox', { name: 'OD Map A' })).toHaveValue(left.path);
  expect(screen.getByRole('combobox', { name: 'OD Map B' })).toHaveValue(right.path);
  await act(async () => { jest.advanceTimersByTime(250); });
  expect(screen.getByRole('spinbutton', { name: 'Left W Start' })).toHaveValue(500);
  expect(screen.getByRole('spinbutton', { name: 'T End' })).toHaveValue(1);

  fireEvent.click(screen.getByRole('button', { name: 'Add Region' }));
  const extraRegion = screen.getByRole('button', { name: /^Region 2:/ });
  expect(extraRegion).toHaveTextContent('L 500.0-530.0');
  fireEvent.click(extraRegion);
  expect(screen.queryByRole('button', { name: /^Region 2:/ })).not.toBeInTheDocument();

  fireEvent.click(screen.getByRole('button', { name: 'Fit Right' }));
  expect(await screen.findByText(/Right map fitted by integrated profile/)).toHaveTextContent('2.50000');
  expect(screen.getByRole('spinbutton', { name: 'Right Scale' })).toHaveValue(2.5);
  expect(screen.getByRole('spinbutton', { name: 'Right Offset' })).toHaveValue(-0.02);
  expect(postTreatment).toHaveBeenLastCalledWith(sessionId, previewRoute, expect.objectContaining({
    file_a: left.path, file_b: right.path, right_scale: 1, right_offset: 0, fit_right: true,
  }));

  fireEvent.click(screen.getByRole('button', { name: 'Revert' }));
  expect(await screen.findByText('Stitch fit reverted.')).toBeVisible();
  expect(screen.getByRole('spinbutton', { name: 'Right Scale' })).toHaveValue(1);
  fireEvent.change(screen.getByRole('textbox', { name: 'Output DAT Name' }), { target: { value: outputName } });
  fetchFolderListing.mockRejectedValueOnce(new Error('Share refresh unavailable'));
  fireEvent.click(screen.getByRole('button', { name: 'OK and Save' }));

  expect(await screen.findByText('Stitched OD saved to ' + output + '.')).toBeVisible();
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  expect(postTreatment).toHaveBeenLastCalledWith(sessionId, '/api/treatment/stitch/od', expect.objectContaining({
    file_a: left.path, file_b: right.path, output_folder: folder, output_file_name: outputName,
    right_scale: 1, right_offset: 0, fit: null, time_regions: [expect.objectContaining({ label: 'Region 1' })],
  }));
  expect(fetchFolderListing).toHaveBeenLastCalledWith(sessionId, folder);
});

test('a keyboard file assignment can retry after a rejected cache request', async () => {
  const source = file('sample.h5');
  const cached = '/synthetic/cache/sample.h5';
  setListing(folder, { files: [source] });
  postTreatment
    .mockRejectedValueOnce(new Error('Input cache unavailable'))
    .mockResolvedValueOnce({
      ...payload({ paths: { ABS: cached } }),
      cached_file: { cached_path: cached },
    });
  renderWorkspace({ tree: true });
  const button = await screen.findByRole('button', { name: source.name });

  fireEvent.keyDown(button, { key: 'F10', shiftKey: true });
  fireEvent.click(screen.getByRole('button', { name: 'Set ABS' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('Input cache unavailable');
  expect(screen.queryByRole('button', { name: 'Set ABS' })).not.toBeInTheDocument();

  fireEvent.keyDown(button, { key: 'ContextMenu' });
  fireEvent.click(screen.getByRole('button', { name: 'Set ABS' }));
  expect(await screen.findByText('Set to ABS: ' + cached)).toBeVisible();
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  expect(postTreatment.mock.calls).toEqual(Array(2).fill([
    sessionId, '/api/treatment/session/cache-path', { data_type: 'ABS', file_path: source.path },
  ]));
});

test('folder manifest lookup reports missing metadata and opens the manifest when present', async () => {
  const sample = { name: 'sample', path: folder + '/sample' };
  const manifest = file('vd2-manifest.json', sample.path, false);
  setListing(folder, { folders: [sample] });
  const onOpenManifest = jest.fn();
  renderWorkspace({ context: { onOpenManifest }, tree: true });
  const sampleButton = await screen.findByRole('button', { name: sample.name });

  fireEvent.contextMenu(sampleButton);
  fireEvent.click(screen.getByRole('button', { name: 'Calculate according to manifest…' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('No vd2-manifest.json in this project folder.');
  expect(onOpenManifest).not.toHaveBeenCalled();

  fetchFolderListing.mockResolvedValueOnce({ folders: [], files: [manifest] });
  fireEvent.contextMenu(sampleButton);
  fireEvent.click(screen.getByRole('button', { name: 'Calculate according to manifest…' }));

  await waitFor(() => expect(onOpenManifest).toHaveBeenCalledWith(manifest.path));
  expect(fetchFolderListing).toHaveBeenLastCalledWith(sessionId, sample.path);
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
});

test('a stored Selection tab redirects to the Files workspace', async () => {
  const input = file('existing.h5');
  setListing(folder, { files: [input] });
  renderWorkspace({ initialTab: 'selection' });

  expect(await screen.findByRole('button', { name: input.name })).toBeVisible();
  expect(screen.getByRole('button', { name: 'Files', exact: true })).toHaveAttribute('aria-pressed', 'true');
  expect(screen.queryByRole('button', { name: 'Get Kinetics' })).not.toBeInTheDocument();
  expect(window.localStorage.getItem('pyconlyse.treatment.activeTab.' + sessionId)).toBe('files');
  expect(postTreatment).not.toHaveBeenCalled();
});
