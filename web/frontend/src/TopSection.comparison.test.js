import React, { useState } from 'react';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import Plotly from 'plotly.js-dist';
import { TreatmentContext } from './DataWindowVD2';
import { fetchSelection, updateSelectionConfig } from './api/treatmentClient';
import TopSection from './TopSection';
import TreatmentPreviewPlots from './TreatmentPreviewPlots';
import { convertPreviewTime, previewCurve } from './treatmentPreviewCurves';

jest.mock('./DataWindowVD2', () => ({ TreatmentContext: require('react').createContext() }));
jest.mock('./api/treatmentClient', () => ({ fetchSelection: jest.fn(), updateSelectionConfig: jest.fn() }));
jest.mock('plotly.js-dist', () => ({ react: jest.fn(), purge: jest.fn() }));

function selection(file, delay, unit, value) {
  return { selection: {
    active_data_type: 'DAT', assigned_data_types: ['DAT'], map_index: 0,
    file_info: { file_path: file, number_maps: 1, wavelengths_length: 1, timedelays_length: 1 },
    cursors: { x1: 0, x2: 1, y1: 0, y2: 1, x1_value: 620, x2_value: 620, y1_value: delay, y2_value: delay },
    heatmap: { z: [[value]], wavelengths: [620], timedelays: [delay] },
    kinetics: { x: [delay], y: [value], time_scale: unit },
    spectrum: { x: [620], y: [value] },
  } };
}

test('keeps unitless legacy DAT coordinates but does not mix them with calibrated delays', () => {
  expect(convertPreviewTime([0.5, 0.6], '??', '')).toEqual([0.5, 0.6]);
  expect(convertPreviewTime([0.5, 0.6], '??', 'ns')).toBeNull();
});

test('adds and removes kinetics and spectra independently across files', async () => {
  const originalResizeObserver = global.ResizeObserver;
  global.ResizeObserver = class { observe() {} disconnect() {} };
  try {
    Plotly.react.mockResolvedValue(undefined);
    fetchSelection
      .mockResolvedValueOnce(selection('E:\\test\\first.dat', 2, 'ns', 0.2))
      .mockResolvedValueOnce(selection('E:\\test\\second.dat', 0.002, 'µs', 0.3));
    function Workspace() {
      const [comparisonCurves, setComparisonCurves] = useState({ kinetics: [], spectrum: [] });
      const [selectionRefreshToken, refresh] = useState(0);
      return <TreatmentContext.Provider value={{ comparisonCurves, setComparisonCurves, selectionRefreshToken }}>
        <button onClick={() => refresh(1)}>Open second file</button>
        <TopSection />
      </TreatmentContext.Provider>;
    }
    render(<Workspace />);
    fireEvent.click(await screen.findByRole('button', { name: 'Add kinetics' }));
    expect(screen.getByRole('button', { name: 'Add kinetics' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Add spectrum' })).toBeEnabled();
    expect(screen.queryByRole('button', { name: /Remove spectrum/ })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Add spectrum' }));
    fireEvent.click(screen.getByRole('checkbox', { name: 'Lock ranges' }));
    fireEvent.click(screen.getByRole('button', { name: 'Open second file' }));
    expect(fetchSelection).toHaveBeenLastCalledWith('', {
      wavelength_nm: [620, 620], delay: [2, 2], time_unit: 'ns',
    });

    await waitFor(() => {
      const plot = (name) => Plotly.react.mock.calls.filter(([node]) => node.classList.contains(name)).pop()?.[1];
      for (const [name, expectedX] of [['kinetics-plot', 0.002], ['spectrum-plot', 620]]) {
        const traces = plot(name);
        expect(traces).toHaveLength(2);
        expect(traces[1].name).toContain('first.dat');
        expect(traces[1].x[0]).toBeCloseTo(expectedX, 8);
        expect(traces[1].y).toEqual([0.2]);
      }
    });
    fireEvent.click(screen.getByRole('button', { name: /Remove kinetics · first.dat/ }));
    await waitFor(() => {
      const [, traces] = Plotly.react.mock.calls.filter(([node]) => node.classList.contains('kinetics-plot')).pop();
      expect(traces).toHaveLength(1);
      expect(traces[0].name).toContain('second.dat');
    });
    const spectrum = () => Plotly.react.mock.calls.filter(([node]) => node.classList.contains('spectrum-plot')).pop()[1];
    expect(spectrum()).toHaveLength(2);
    fireEvent.click(screen.getByRole('button', { name: /Remove spectrum · first.dat/ }));
    await waitFor(() => expect(spectrum()).toHaveLength(1));
  } finally {
    global.ResizeObserver = originalResizeObserver;
  }
});

test('refreshes after Apply without replacing buttons or purging the plots', async () => {
  const originalResizeObserver = global.ResizeObserver;
  global.ResizeObserver = class { observe() {} disconnect() {} };
  try {
    Plotly.react.mockClear().mockResolvedValue(undefined);
    Plotly.purge.mockClear();
    let finishRefresh;
    const refreshResult = new Promise((resolve) => { finishRefresh = resolve; });
    fetchSelection.mockReset()
      .mockResolvedValueOnce(selection('before.dat', 2, 'ns', 0.2))
      .mockReturnValueOnce(refreshResult);
    let finishSave;
    updateSelectionConfig.mockReturnValueOnce(new Promise((resolve) => { finishSave = resolve; }));

    function Workspace() {
      const [comparisonCurves, setComparisonCurves] = useState({ kinetics: [], spectrum: [] });
      const [selectionRefreshToken, refresh] = useState(0);
      return <TreatmentContext.Provider value={{
        comparisonCurves,
        setComparisonCurves,
        selectionRefreshToken,
        requestSelectionRefresh: () => refresh((previous) => previous + 1),
      }}>
        <TopSection />
      </TreatmentContext.Provider>;
    }

    const { container } = render(<Workspace />);
    const apply = await screen.findByRole('button', { name: 'Apply' });
    const add = screen.getByRole('button', { name: 'Add kinetics' });
    const heatmap = container.querySelector('.imshow-graph');
    const kinetics = container.querySelector('.kinetics-plot');
    const spectrum = container.querySelector('.spectrum-plot');
    const plotsBefore = Plotly.react.mock.calls.length;

    fireEvent.click(apply);
    expect(screen.getByRole('button', { name: 'Apply' })).toBe(apply);
    expect(apply).toBeDisabled();
    expect(fetchSelection).toHaveBeenCalledTimes(1);

    await act(async () => finishSave());
    expect(fetchSelection).toHaveBeenCalledTimes(2);

    expect(screen.getByRole('button', { name: 'Apply' })).toBe(apply);
    expect(screen.getByRole('button', { name: 'Add kinetics' })).toBe(add);
    expect(add).toBeDisabled();
    expect(screen.getByText('before.dat')).toBeVisible();
    expect(Plotly.react).toHaveBeenCalledTimes(plotsBefore);

    await act(async () => finishRefresh(selection('after.dat', 2, 'ns', 0.3)));
    expect(screen.getByText('after.dat')).toBeVisible();
    expect(screen.getByRole('button', { name: 'Apply' })).toBe(apply);
    expect(screen.getByRole('button', { name: 'Add kinetics' })).toBe(add);
    expect(add).toBeEnabled();
    expect(container.querySelector('.imshow-graph')).toBe(heatmap);
    expect(container.querySelector('.kinetics-plot')).toBe(kinetics);
    expect(container.querySelector('.spectrum-plot')).toBe(spectrum);
    expect(Plotly.purge).not.toHaveBeenCalled();
    expect(Plotly.react.mock.calls.findLast(([node]) => node === kinetics)[1][0].y).toEqual([0.3]);
  } finally {
    global.ResizeObserver = originalResizeObserver;
  }
});

test('opens two independent plot windows and keeps dragged labels across data updates', async () => {
  const originalResizeObserver = global.ResizeObserver;
  global.ResizeObserver = class { observe() {} disconnect() {} };
  const originalPointerEvent = window.PointerEvent;
  window.PointerEvent = MouseEvent;
  const handlers = new Map();
  Plotly.react.mockClear().mockImplementation((node) => {
    node.on = (event, listener) => handlers.set(node, listener);
    node.removeListener = () => handlers.delete(node);
    return Promise.resolve();
  });
  const a = previewCurve(selection('sample-a.dat', 2, 'ns', 0.2).selection);
  const b = previewCurve(selection('sample-b.dat', 2, 'ns', 0.4).selection);
  const comparisons = { kinetics: [b], spectrum: [b] };
  try {
    const { container, rerender } = render(<TreatmentPreviewPlots active={a} comparisons={comparisons} />);
    fireEvent.doubleClick(container.querySelector('.kinetics-plot'));
    fireEvent.click(screen.getByRole('button', { name: 'Open Spectrum' }));
    const kinetics = screen.getByRole('dialog', { name: 'Kinetics' });
    const spectrum = screen.getByRole('dialog', { name: 'Spectrum' });
    const titleBar = kinetics.querySelector('header');
    fireEvent.pointerDown(titleBar, { button: 0, clientX: 10, clientY: 10 });
    fireEvent.pointerMove(titleBar, { clientX: 130, clientY: 90 });
    fireEvent.pointerUp(titleBar);
    expect(kinetics).toHaveStyle({ left: '120px', top: '80px' });
    const plotNode = kinetics.querySelector('.kinetics-plot');
    const chart = () => Plotly.react.mock.calls.findLast(([node]) => node === plotNode);
    expect(chart()[3].edits.annotationPosition).toBe(true);
    expect(chart()[2].annotations.map((label) => label.text)).toEqual([
      expect.stringContaining('sample-a.dat'), expect.stringContaining('sample-b.dat'),
    ]);
    await waitFor(() => expect(handlers.has(plotNode)).toBe(true));
    handlers.get(plotNode)({ 'annotations[1].x': 0.37, 'annotations[1].y': 0.61 });
    rerender(<TreatmentPreviewPlots active={{ ...a }} comparisons={comparisons} />);
    expect(chart()[2].annotations[1]).toMatchObject({ x: 0.37, y: 0.61 });

    fireEvent.click(within(kinetics).getByRole('button', { name: 'Minimize' }));
    expect(plotNode).not.toBeVisible();
    fireEvent.click(within(kinetics).getByRole('button', { name: 'Restore' }));
    expect(plotNode).toBeVisible();
    fireEvent.click(within(kinetics).getByRole('button', { name: 'Close Kinetics' }));
    expect(kinetics).not.toBeVisible();
    expect(spectrum).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Open Kinetics' }));
    expect(screen.getByRole('dialog', { name: 'Kinetics' })).toBe(kinetics);
  } finally {
    window.PointerEvent = originalPointerEvent;
    global.ResizeObserver = originalResizeObserver;
  }
});
