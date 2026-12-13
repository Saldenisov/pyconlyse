import React, { useState } from 'react';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import Plotly from 'plotly.js-dist';
import TopSection, { SelectionHeatmap } from './TopSection';
import { TreatmentContext } from './DataWindowVD2';
import { fetchSelection, postTreatment, updateSelectionConfig } from './api/treatmentClient';
import { previewCurve } from './treatmentPreviewCurves';

jest.mock('./DataWindowVD2', () => ({ TreatmentContext: require('react').createContext() }));
jest.mock('./api/treatmentClient', () => ({
  fetchSelection: jest.fn(),
  postTreatment: jest.fn(),
  updateSelectionConfig: jest.fn(),
}));
jest.mock('plotly.js-dist', () => ({
  react: jest.fn(),
  purge: jest.fn(),
  Plots: { resize: jest.fn() },
}));

const workspace = 'fixture-session';
const path = '/fixture/measurement.dat';
const columns = [500, 520, 540, 560, 580];
const delays = [-2, -1, 0, 1, 2];
const windowRange = { x1: 1, x2: 3, y1: 1, y2: 2 };
const heatmap = [
  [2, 4, 8, 16, 32],
  [1, 3, 7, 9, 13],
  [10, 12, 16, 18, 22],
  [2, null, 4, 6, 8],
  [4, 8, 12, 16, 20],
];

function selection(changes = {}) {
  return {
    active_data_type: 'DAT',
    assigned_data_types: ['DAT', 'I'],
    map_index: 1,
    file_info: { file_path: path, number_maps: 3, wavelengths_length: 5, timedelays_length: 5 },
    cursors: { ...windowRange, x1_value: 520, x2_value: 560, y1_value: -1, y2_value: 0 },
    heatmap: { z: heatmap, wavelengths: columns, timedelays: delays },
    kinetics: { x: delays, y: [3, 6, 9, 12, 15], time_scale: 'ns' },
    spectrum: { x: columns, y: [4, 7, 10, 13, 16] },
    ...changes,
  };
}

function deferred() {
  let resolve;
  const promise = new Promise((done) => { resolve = done; });
  return { promise, resolve };
}

function Workspace({ config }) {
  const [comparisonCurves, setComparisonCurves] = useState(config.seedCurves || []);
  const [selectionRefreshToken, setSelectionRefreshToken] = useState(0);
  const requestSelectionRefresh = () => {
    config.onRefresh?.();
    if (config.refetch) setSelectionRefreshToken((token) => token + 1);
  };

  return <TreatmentContext.Provider value={{
    treatmentSessionId: config.session || workspace,
    treatmentProfile: config.profile || 'V0',
    setReferenceSession: config.onReference,
    selectionRefreshToken,
    requestSelectionRefresh,
    comparisonCurves,
    setComparisonCurves,
  }}>
    <TopSection fillPanel />
  </TreatmentContext.Provider>;
}

const originalPointerEvent = window.PointerEvent;
const originalResizeObserver = window.ResizeObserver;
let observers;

beforeEach(() => {
  jest.resetAllMocks();
  observers = [];
  window.ResizeObserver = class {
    constructor(callback) {
      this.callback = callback;
      this.observe = (target) => { this.target = target; };
      this.disconnect = jest.fn();
      observers.push(this);
    }
  };
  window.PointerEvent = class extends MouseEvent {
    constructor(type, options) {
      super(type, options);
      this.pointerId = options.pointerId;
    }
  };
  jest.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockReturnValue({
    left: 0, top: 0, width: 318, height: 258,
  });
  Plotly.react.mockResolvedValue(undefined);
  Plotly.Plots.resize.mockResolvedValue(undefined);
  fetchSelection.mockResolvedValue({ selection: selection() });
  updateSelectionConfig.mockResolvedValue({});
});

afterEach(() => {
  jest.restoreAllMocks();
  window.PointerEvent = originalPointerEvent;
  window.ResizeObserver = originalResizeObserver;
});

function lastPlot(kind) {
  return Plotly.react.mock.calls.filter(([node]) => node.classList.contains(kind)).pop();
}

function region(selector) {
  return screen.getByText('', { selector });
}

function findRegion(selector) {
  return screen.findByText('', { selector });
}

function pointer(x, y, pointerId = 1) {
  return { button: 0, clientX: x, clientY: y, pointerId };
}

function controlFrames() {
  let callback;
  const request = jest.spyOn(window, 'requestAnimationFrame').mockImplementation((next) => {
    callback = next;
    return 17;
  });
  const flush = () => act(() => callback(0));
  return { request, flush };
}

test('applies edited data and map to the active session before refreshing the preview', async () => {
  const saved = deferred();
  const onRefresh = jest.fn();
  const next = selection({ active_data_type: 'I', map_index: 2 });
  fetchSelection.mockResolvedValueOnce({ selection: selection() }).mockResolvedValueOnce({ selection: next });
  updateSelectionConfig.mockReturnValueOnce(saved.promise);
  render(<Workspace config={{ onRefresh, refetch: true }} />);
  await screen.findByText(path);

  fireEvent.change(screen.getByRole('combobox', { name: 'Data' }), { target: { value: 'I' } });
  fireEvent.change(screen.getByRole('spinbutton', { name: 'Map' }), { target: { value: '2' } });
  fireEvent.click(screen.getByRole('button', { name: 'Apply' }));

  expect(updateSelectionConfig.mock.calls).toEqual([[workspace, {
    active_data_type: 'I',
    map_index: 2,
    selection: windowRange,
  }]]);
  expect(screen.getByRole('button', { name: 'Applying...' })).toBeDisabled();
  expect(screen.getByRole('button', { name: 'Next' })).toBeDisabled();
  expect(fetchSelection.mock.calls).toEqual([[workspace]]);

  await act(async () => saved.resolve({ selection: next }));
  expect(await screen.findByRole('button', { name: 'Apply' })).toBeEnabled();
  expect(fetchSelection.mock.calls).toEqual([[workspace], [workspace]]);
  expect(onRefresh).toHaveBeenCalledTimes(1);
  expect(lastPlot('kinetics-plot')[1][0].name).toBe('measurement.dat · I · Map 2 (current)');
});

test('map stepping uses the last loaded map for an empty draft, reports failures and clamps both ends', async () => {
  const onRefresh = jest.fn();
  updateSelectionConfig.mockRejectedValueOnce(new Error('Map unavailable'));
  render(<Workspace config={{ onRefresh }} />);
  await screen.findByText(path);
  const map = screen.getByRole('spinbutton', { name: 'Map' });

  fireEvent.change(map, { target: { value: '' } });
  fireEvent.click(screen.getByRole('button', { name: 'Next' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('Map unavailable');
  expect(map).toHaveValue(2);
  expect(onRefresh).not.toHaveBeenCalled();

  fireEvent.click(screen.getByRole('button', { name: 'Next' }));
  await waitFor(() => expect(screen.queryByRole('alert')).not.toBeInTheDocument());
  expect(map).toHaveValue(2);
  fireEvent.change(map, { target: { value: '0' } });
  fireEvent.click(screen.getByRole('button', { name: 'Prev' }));
  await waitFor(() => expect(onRefresh).toHaveBeenCalledTimes(2));

  expect(map).toHaveValue(0);
  expect(updateSelectionConfig.mock.calls).toEqual([2, 2, 0].map((mapIndex) => [workspace, {
    active_data_type: 'DAT', map_index: mapIndex, selection: windowRange,
  }]));
});

test('an unsuccessful Apply shows the failure without refreshing and can be retried', async () => {
  const onRefresh = jest.fn();
  updateSelectionConfig.mockRejectedValueOnce(new Error('Selection was not saved'));
  render(<Workspace config={{ onRefresh }} />);
  await screen.findByText(path);

  fireEvent.change(screen.getByRole('spinbutton', { name: 'Map' }), { target: { value: '' } });
  fireEvent.click(screen.getByRole('button', { name: 'Apply' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('Selection was not saved');
  expect(onRefresh).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: 'Apply' }));

  await waitFor(() => expect(onRefresh).toHaveBeenCalledTimes(1));
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  expect(updateSelectionConfig.mock.calls).toEqual(Array.from({ length: 2 }, () => [workspace, {
    active_data_type: 'DAT', map_index: 0, selection: windowRange,
  }]));
});

test('retries a failed preview and ignores a pending result from a previously selected workspace', async () => {
  const earlier = deferred();
  const nextPath = '/fixture/second.dat';
  const next = selection({ file_info: { ...selection().file_info, file_path: nextPath } });
  fetchSelection
    .mockReturnValueOnce(earlier.promise)
    .mockRejectedValueOnce(new Error('Preview unavailable'))
    .mockResolvedValueOnce({ selection: next });
  const view = render(<Workspace config={{ session: 'earlier', refetch: true }} />);
  expect(screen.getByText('Loading selection preview...')).toBeVisible();

  view.rerender(<Workspace config={{ session: 'later', refetch: true }} />);
  expect(await screen.findByRole('alert')).toHaveTextContent('Preview unavailable');
  fireEvent.click(screen.getByRole('button', { name: 'Retry preview' }));
  expect(await screen.findByText(nextPath)).toBeVisible();

  await act(async () => earlier.resolve({ selection: selection() }));
  expect(screen.queryByText(path)).not.toBeInTheDocument();
  expect(screen.getByText(nextPath)).toBeVisible();
  expect(lastPlot('kinetics-plot')[1][0].name).toBe('second.dat · DAT · Map 1 (current)');
  expect(fetchSelection.mock.calls).toEqual([['earlier'], ['later'], ['later']]);
});

test('coalesces drag preview frames, plots local averages, then commits the normalized range', async () => {
  const frames = controlFrames();
  const saved = deferred();
  const onRefresh = jest.fn();
  updateSelectionConfig.mockReturnValueOnce(saved.promise);
  render(<Workspace config={{ onRefresh }} />);
  await screen.findByText(path);
  const start = await findRegion('.selection-region-x .selection-region-handle-start');

  fireEvent.pointerDown(start, pointer(112, 137));
  fireEvent.pointerMove(window, pointer(212, 137));
  fireEvent.pointerMove(window, pointer(262, 137));
  expect(frames.request).toHaveBeenCalledTimes(1);
  expect(updateSelectionConfig).not.toHaveBeenCalled();

  frames.flush();
  expect(lastPlot('kinetics-plot')[1][0]).toMatchObject({ x: delays, y: [24, 11, 20, 7, 18] });
  expect(lastPlot('spectrum-plot')[1][0]).toMatchObject({ x: columns, y: [5.5, 7.5, 11.5, 13.5, 17.5] });
  expect(screen.getByRole('button', { name: 'Add curves' })).toBeDisabled();

  fireEvent.pointerUp(window, pointer(262, 137));
  expect(updateSelectionConfig.mock.calls).toEqual([[workspace, {
    active_data_type: 'DAT', map_index: 1, selection: { x1: 3, x2: 4, y1: 1, y2: 2 },
  }]]);
  expect(screen.getByRole('button', { name: 'Applying...' })).toBeDisabled();
  expect(onRefresh).not.toHaveBeenCalled();
  await act(async () => saved.resolve({}));
  expect(onRefresh).toHaveBeenCalledTimes(1);
  expect(screen.getByRole('button', { name: 'Add curves' })).toBeEnabled();
});

test.each([
  ['move wavelength interval beyond upper edge', '.selection-region-x', pointer(162, 137), pointer(400, 137),
    { x1: 2, x2: 4, y1: 1, y2: 2 }],
  ['collapse upper wavelength handle to the lower one', '.selection-region-x .selection-region-handle-end',
    pointer(212, 137), pointer(112, 137), { x1: 1, x2: 2, y1: 1, y2: 2 }],
  ['move delay interval beyond lower edge', '.selection-region-y', pointer(162, 137), pointer(162, 400),
    { x1: 1, x2: 3, y1: 0, y2: 1 }],
  ['cross the lower delay handle above the upper one', '.selection-region-y .selection-region-handle-end',
    pointer(162, 162), pointer(162, 12), { x1: 1, x2: 3, y1: 2, y2: 4 }],
  ['extend the upper delay handle to the final row', '.selection-region-y .selection-region-handle-start',
    pointer(162, 112), pointer(162, 12), { x1: 1, x2: 3, y1: 1, y2: 4 }],
])('%s', async (_title, selector, from, to, result) => {
  const frames = controlFrames();
  const onRefresh = jest.fn();
  render(<Workspace config={{ onRefresh }} />);
  await screen.findByText(path);

  fireEvent.pointerDown(await findRegion(selector), from);
  fireEvent.pointerMove(window, to);
  frames.flush();
  fireEvent.pointerUp(window, to);

  await waitFor(() => expect(onRefresh).toHaveBeenCalledTimes(1));
  expect(updateSelectionConfig.mock.calls).toEqual([[workspace, {
    active_data_type: 'DAT', map_index: 1, selection: result,
  }]]);
});

test('closes the capture after an edge drag and leaves a rejected selection available for retry', async () => {
  const frames = controlFrames();
  const onRefresh = jest.fn();
  const initial = selection();
  fetchSelection.mockResolvedValue({
    selection: { ...initial, cursors: { ...initial.cursors, x2: 4, x2_value: 580 } },
  });
  updateSelectionConfig.mockRejectedValueOnce(new Error('Range rejected'));
  render(<Workspace config={{ onRefresh }} />);
  await screen.findByText(path);
  const start = await findRegion('.selection-region-x .selection-region-handle-start');
  start.setPointerCapture = jest.fn();
  start.hasPointerCapture = jest.fn(() => true);
  start.releasePointerCapture = jest.fn();

  fireEvent.pointerMove(window, pointer(162, 137));
  fireEvent.pointerDown(start, { ...pointer(112, 137), button: 2 });
  fireEvent.pointerUp(window, pointer(262, 137));
  expect(frames.request).not.toHaveBeenCalled();
  expect(updateSelectionConfig).not.toHaveBeenCalled();

  fireEvent.pointerDown(start, pointer(112, 137));
  fireEvent.pointerMove(window, pointer(262, 137));
  frames.flush();
  fireEvent.pointerUp(window, pointer(262, 137));

  expect(await screen.findByRole('alert')).toHaveTextContent('Range rejected');
  expect(start.setPointerCapture).toHaveBeenCalledWith(1);
  expect(start.releasePointerCapture).toHaveBeenCalledWith(1);
  expect(onRefresh).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: 'Apply' }));
  await waitFor(() => expect(onRefresh).toHaveBeenCalledTimes(1));
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();

  const request = [workspace, { active_data_type: 'DAT', map_index: 1, selection: { x1: 3, x2: 4, y1: 1, y2: 2 } }];
  expect(updateSelectionConfig.mock.calls).toEqual([request, request]);
});

test('maps sampled Plotly coordinates onto a single wavelength without inventing a second column', async () => {
  const frames = controlFrames();
  const onRefresh = jest.fn();
  const initial = selection();
  fetchSelection.mockResolvedValue({
    selection: {
      ...initial,
      file_info: { ...initial.file_info, wavelengths_length: 1 },
      cursors: { ...initial.cursors, x1: 0, x2: 0, x1_value: 530, x2_value: 530 },
      heatmap: { z: [[8], [null], [4]], wavelengths: [530], timedelays: [-2, 0, 2] },
      kinetics: { x: [-2, 0, 2], y: [3, 6, 9], time_scale: 'ns' },
      spectrum: { x: [530], y: [4] },
    },
  });
  Plotly.react.mockImplementation(async (node) => {
    if (node.classList.contains('imshow-graph')) {
      node._fullLayout = {
        xaxis: { _offset: 62, _length: 200, p2l: () => 530 },
        yaxis: { _offset: 12, _length: 200, p2l: (pixel) => 2 - pixel / 50 },
      };
    }
  });
  render(<Workspace config={{ onRefresh }} />);
  await screen.findByText(path);

  fireEvent.pointerDown(await findRegion('.selection-region-x'), pointer(62, 112));
  fireEvent.pointerMove(window, pointer(262, 112));
  frames.flush();
  expect(lastPlot('kinetics-plot')[1][0]).toMatchObject({ x: [-2, 0, 2], y: [8, 0, 4] });
  expect(lastPlot('spectrum-plot')[1][0]).toMatchObject({ x: [530], y: [0] });

  fireEvent.pointerUp(window, pointer(262, 112));
  await waitFor(() => expect(onRefresh).toHaveBeenCalledTimes(1));
  expect(updateSelectionConfig.mock.calls).toEqual([[workspace, {
    active_data_type: 'DAT', map_index: 1, selection: { x1: 0, x2: 0, y1: 1, y2: 2 },
  }]]);
});

test('teardown cancels an outstanding preview frame without committing the drag', async () => {
  const frames = controlFrames();
  const cancel = jest.spyOn(window, 'cancelAnimationFrame').mockImplementation(() => {});
  const preview = jest.fn();
  const commit = jest.fn();
  const draw = deferred();
  Plotly.react.mockReturnValueOnce(draw.promise);
  const { unmount } = render(<SelectionHeatmap
    selection={selection()} fillPanel onSelectRange={commit} onPreviewRange={preview}
  />);
  await act(async () => draw.resolve());

  fireEvent.pointerDown(region('.selection-region-x'), pointer(112, 112));
  fireEvent.pointerMove(window, pointer(162, 112));
  expect(frames.request).toHaveBeenCalledTimes(1);
  unmount();
  fireEvent.pointerUp(window, pointer(162, 112));

  expect(cancel).toHaveBeenCalledWith(17);
  expect(preview).not.toHaveBeenCalled();
  expect(commit).not.toHaveBeenCalled();
});

test('stores a pre-pulse range using original delay rows, then clears the reference for that workspace', async () => {
  const measuredDelays = [-4, -3.5, -1, 0, 2];
  const initial = selection({
    spectral_reference_source: 'fixture-abs',
    heatmap: { z: [heatmap[0], heatmap[2], heatmap[4]], wavelengths: columns, timedelays: [-4, -1, 2] },
    kinetics: { x: measuredDelays, y: [3, 6, 9, 12, 15], time_scale: 'ns' },
  });
  const range = { start: 1, stop: 2, source: 'fixture-abs' };
  const withoutReference = { selection: initial };
  const withReference = { selection: { ...initial, spectral_reference: range } };
  fetchSelection
    .mockResolvedValueOnce(withoutReference)
    .mockResolvedValueOnce(withReference)
    .mockResolvedValueOnce(withoutReference);
  postTreatment.mockResolvedValueOnce(withReference)
    .mockRejectedValueOnce(new Error('Reference could not be cleared'))
    .mockResolvedValueOnce(withoutReference);
  Plotly.react.mockImplementation(async (node) => {
    if (node.classList.contains('imshow-graph')) {
      node._fullLayout = {
        xaxis: { _offset: 62, _length: 200, p2l: (pixel) => 500 + 0.4 * pixel, l2p: (value) => (value - 500) / 0.4 },
        yaxis: { _offset: 12, _length: 200, p2l: (pixel) => 2 - 0.03 * pixel, l2p: (value) => (2 - value) / 0.03 },
      };
    }
  });
  const onReference = jest.fn();
  render(<Workspace config={{ profile: 'VD2', onReference, refetch: true }} />);
  const draw = await screen.findByRole('button', { name: 'Draw pre-pulse window' });

  fireEvent.click(draw);
  expect(screen.getByRole('status')).toHaveTextContent('Drag along the time axis');
  fireEvent.click(screen.getByRole('button', { name: 'Cancel drawing' }));
  expect(screen.queryByRole('status')).not.toBeInTheDocument();

  fireEvent.click(draw);
  const surface = await findRegion('.spectral-reference-draw');
  fireEvent.pointerDown(surface, { ...pointer(162, 195), button: 2 });
  fireEvent.pointerUp(window, pointer(162, 112));
  expect(postTreatment).not.toHaveBeenCalled();
  fireEvent.pointerDown(surface, pointer(162, 195));
  fireEvent.pointerMove(window, pointer(162, 112, 2));
  fireEvent.pointerUp(window, pointer(162, 112, 2));
  expect(screen.queryByText('', { selector: '.spectral-reference-band' })).not.toBeInTheDocument();
  expect(postTreatment).not.toHaveBeenCalled();
  fireEvent.pointerMove(window, pointer(162, 112));
  expect(region('.spectral-reference-band')).toHaveStyle({ top: '112px', width: '200px' });
  fireEvent.pointerCancel(window, pointer(162, 112));
  expect(postTreatment).not.toHaveBeenCalled();

  fireEvent.pointerDown(surface, pointer(162, 195));
  fireEvent.pointerUp(window, pointer(162, 112));
  expect(await screen.findByText('Pre-pulse: -3.5000–-1.0000 ns')).toBeVisible();
  expect(onReference).toHaveBeenLastCalledWith(withReference);

  fireEvent.click(screen.getByRole('button', { name: 'Clear pre-pulse window' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('Reference could not be cleared');
  expect(screen.getByText('Pre-pulse: -3.5000–-1.0000 ns')).toBeVisible();
  expect(onReference).toHaveBeenCalledTimes(1);
  fireEvent.click(screen.getByRole('button', { name: 'Clear pre-pulse window' }));
  await waitFor(() => expect(onReference).toHaveBeenCalledTimes(2));
  expect(await screen.findByRole('button', { name: 'Draw pre-pulse window' })).toBeEnabled();
  expect(screen.queryByText(/Pre-pulse:/)).not.toBeInTheDocument();
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  expect(onReference).toHaveBeenLastCalledWith(withoutReference);
  expect(postTreatment.mock.calls).toEqual([
    [workspace, '/api/treatment/session/config', { spectral_reference: range }],
    [workspace, '/api/treatment/session/config', { spectral_reference: null }],
    [workspace, '/api/treatment/session/config', { spectral_reference: null }],
  ]);
  expect(updateSelectionConfig).not.toHaveBeenCalled();
});

test('omits incompatible time units from kinetics, plots intensity on a separate scale and clears comparison', async () => {
  const incompatible = previewCurve(selection({
    file_info: { ...selection().file_info, file_path: '/fixture/legacy.dat' },
    kinetics: { x: [1, 2], y: [8, 13], time_scale: '??' },
  }));
  const intensity = previewCurve(selection({
    active_data_type: 'I',
    file_info: { ...selection().file_info, file_path: '/fixture/intensity.dat' },
  }));
  render(<Workspace config={{ seedCurves: [incompatible, intensity] }} />);
  await screen.findByText(path);

  const [, traces, layout] = lastPlot('kinetics-plot');
  expect(traces.map(({ name, yaxis }) => [name.split(' · ')[0], yaxis])).toEqual([
    ['measurement.dat', 'y'],
    ['intensity.dat', 'y2'],
  ]);
  expect(layout).toMatchObject({ title: 'Kinetics (1 skipped: time unit)', yaxis2: { title: 'Intensity' } });
  expect(lastPlot('spectrum-plot')[1]).toHaveLength(3);

  fireEvent.click(screen.getByRole('button', { name: 'Clear comparison' }));
  expect(screen.queryByRole('button', { name: /Remove/ })).not.toBeInTheDocument();
  expect(lastPlot('kinetics-plot')[1]).toHaveLength(1);
  expect(lastPlot('spectrum-plot')[1]).toHaveLength(1);
});

test('resizes ready plots and disconnects their observers on unmount', async () => {
  Plotly.react.mockRejectedValueOnce(new Error('Initial draw lost its layout'));
  Plotly.Plots.resize.mockRejectedValueOnce(new Error('Plot is redrawing'));
  const { unmount } = render(<Workspace config={{}} />);
  await screen.findByText(path);
  const plotNodes = ['imshow-graph', 'kinetics-plot', 'spectrum-plot'].map((kind) => lastPlot(kind)[0]);
  const plotObservers = observers.filter(({ target }) => plotNodes.includes(target));
  expect(plotObservers).toHaveLength(3);

  await act(async () => { plotObservers.forEach(({ callback }) => callback()); });
  expect(Plotly.Plots.resize).not.toHaveBeenCalled();
  for (const node of plotNodes) node._fullLayout = {};
  await act(async () => { plotObservers.forEach(({ callback }) => callback()); });
  expect(Plotly.Plots.resize.mock.calls.map(([node]) => node)).toEqual(plotNodes);
  unmount();
  expect(Plotly.purge.mock.calls.map(([node]) => node)).toEqual(plotNodes);
  for (const observer of observers) expect(observer.disconnect).toHaveBeenCalledTimes(1);
});
