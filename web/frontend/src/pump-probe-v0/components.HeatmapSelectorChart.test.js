import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import Plotly from 'plotly.js-dist';
import {
  HeatmapSelectorChart, SettingsPanel, StageControl,
} from './components.HeatmapSelectorChart';
import { MM_PER_PS } from './shared';

const rect = { left: 100, top: 50, width: 400, height: 200 };
const originalFetch = global.fetch;
const originalPointerEvent = window.PointerEvent;
const originalResizeObserver = window.ResizeObserver;

beforeEach(() => {
  global.fetch = jest.fn(() => { throw new Error('Unexpected network request'); });
  window.PointerEvent = class extends MouseEvent {
    constructor(type, options) {
      super(type, options);
      this.pointerId = options.pointerId;
    }
  };
  window.ResizeObserver = jest.fn(callback => ({
    observe: jest.fn(), disconnect: jest.fn(), callback,
  }));
  jest.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockReturnValue(rect);
  jest.spyOn(window, 'requestAnimationFrame').mockReturnValue(1);
  jest.spyOn(Plotly, 'react');
  jest.spyOn(Plotly.Plots, 'resize');
  jest.spyOn(Plotly, 'purge');
});

afterEach(() => {
  jest.restoreAllMocks();
  global.fetch = originalFetch;
  window.PointerEvent = originalPointerEvent;
  window.ResizeObserver = originalResizeObserver;
});

function heatmapAxes() {
  return {
    xaxis: {
      _offset: 10, _length: 200, range: [400, 600],
      l2p: wavelength => wavelength - 400,
      p2l: pixel => 400 + pixel,
    },
    yaxis: {
      _offset: 20, _length: 120, range: [60, -60],
      l2p: delay => 60 - delay,
      p2l: pixel => 60 - pixel,
    },
  };
}

function renderHeatmap(overrides = {}, axes = heatmapAxes()) {
  Plotly.react.mockImplementation(node => {
    node._fullLayout = axes;
    return Promise.resolve(node);
  });
  const props = {
    data: [{ type: 'heatmap', x: [400, 600], y: [-60, 60], z: [[1, 2], [3, 4]] }],
    layout: { xaxis: { range: [400, 600] }, yaxis: { range: [60, -60] } },
    config: { displayModeBar: false },
    className: 'fixture-heatmap',
    wavelengthRange: [440, 480],
    delayRange: [-20, 20],
    onRangesChange: jest.fn(),
    onInteraction: jest.fn(),
    ...overrides,
  };
  const view = render(<HeatmapSelectorChart {...props} />);
  return { props, ...view };
}

function paintPlot() {
  const [measure] = window.requestAnimationFrame.mock.lastCall;
  act(() => measure());
}

async function flushPlot() {
  await act(async () => { await Plotly.react.mock.results.at(-1).value; });
  paintPlot();
}

function selectedBand(axis) {
  return screen.getByText('', { selector: `.pp-selector-region-${axis}` });
}

function pointerAt(wavelength, delay) {
  return {
    button: 0,
    pointerId: 7,
    clientX: rect.left + 10 + wavelength - 400,
    clientY: rect.top + 20 + 60 - delay,
  };
}

test('projects both ranges into Plotly pixels and remeasures the overlay after resize', async () => {
  const addListener = jest.spyOn(window, 'addEventListener');
  const removeListener = jest.spyOn(window, 'removeEventListener');
  const { props, unmount } = renderHeatmap({ onPointerEnter: jest.fn(), onPointerLeave: jest.fn() });
  expect(screen.queryByText('', { selector: '.pp-selector-region-x' })).not.toBeInTheDocument();
  await flushPlot();

  const [node] = Plotly.react.mock.lastCall;
  expect(node).toHaveClass('pp-selector-plot');
  expect(Plotly.react).toHaveBeenCalledWith(node, props.data, props.layout, props.config);
  const x = selectedBand('x');
  const y = selectedBand('y');
  expect(x).toHaveStyle({ left: '50px', top: '20px', width: '40px', height: '120px' });
  expect(y).toHaveStyle({ left: '10px', top: '60px', width: '200px', height: '40px' });
  const shell = screen.getByText('', { selector: '.fixture-heatmap' });
  const observer = window.ResizeObserver.mock.results[0].value;
  expect(observer.observe).toHaveBeenCalledWith(shell);
  fireEvent.mouseEnter(shell);
  fireEvent.mouseLeave(shell);
  expect(props.onPointerEnter).toHaveBeenCalledTimes(1);
  expect(props.onPointerLeave).toHaveBeenCalledTimes(1);

  node._fullLayout.xaxis._offset = 30;
  node._fullLayout.yaxis._length = 140;
  observer.callback();
  paintPlot();
  expect(Plotly.Plots.resize).toHaveBeenCalledWith(node);
  expect(x).toHaveStyle({ left: '70px', height: '140px' });
  expect(y).toHaveStyle({ left: '30px' });

  const dragListeners = ['pointermove', 'pointerup', 'pointercancel'].map(event => (
    addListener.mock.calls.filter(([name]) => name === event).at(-1)
  ));
  fireEvent.pointerDown(x, pointerAt(460, 0));
  unmount();
  dragListeners.forEach(([event, listener]) => {
    expect(removeListener).toHaveBeenCalledWith(event, listener);
  });
  fireEvent.pointerMove(window, pointerAt(520, 0));
  expect(props.onRangesChange).not.toHaveBeenCalled();
  expect(observer.disconnect).toHaveBeenCalledTimes(1);
  expect(Plotly.purge).toHaveBeenCalledWith(node);
});

test('plots updated data, uses bounded fallback dimensions, and keeps zero-width bands draggable', async () => {
  const axes = heatmapAxes();
  axes.xaxis._offset = NaN;
  axes.xaxis._length = NaN;
  axes.yaxis._offset = NaN;
  axes.yaxis._length = NaN;
  const { props, rerender } = renderHeatmap({}, axes);
  await flushPlot();

  const data = [{ ...props.data[0], z: [[4, 3], [2, 1]] }];
  rerender(<HeatmapSelectorChart {...props} data={data} wavelengthRange={[440, 440]} delayRange={[0, 0]} />);
  await flushPlot();

  expect(Plotly.react).toHaveBeenLastCalledWith(expect.any(HTMLElement), data, props.layout, props.config);
  expect(selectedBand('x')).toHaveStyle({ left: '104px', top: '20px', width: '4px', height: '132px' });
  expect(selectedBand('y')).toHaveStyle({ left: '64px', top: '80px', width: '258px', height: '4px' });

  HTMLElement.prototype.getBoundingClientRect.mockReturnValue({ ...rect, width: 1, height: 1 });
  window.ResizeObserver.mock.results[0].value.callback();
  paintPlot();
  expect(selectedBand('x')).toHaveStyle({ height: '1px' });
  expect(selectedBand('y')).toHaveStyle({ width: '1px' });

  rerender(<HeatmapSelectorChart {...props} data={data} wavelengthRange={null} />);
  expect(screen.queryByText('', { selector: '.pp-selector-region-x' })).not.toBeInTheDocument();
  expect(screen.queryByText('', { selector: '.pp-selector-region-y' })).not.toBeInTheDocument();
});

test('keeps selection hidden until Plotly provides layout and tolerates drawing or purge failure', async () => {
  Plotly.react.mockRejectedValueOnce(new Error('Plotly could not draw'));
  Plotly.purge.mockImplementationOnce(() => { throw new Error('Plotly already disposed'); });
  const { props, rerender, unmount } = renderHeatmap();
  await act(async () => { await Plotly.react.mock.results[0].value.catch(() => undefined); });
  expect(window.requestAnimationFrame).not.toHaveBeenCalled();
  expect(screen.queryByText('', { selector: '.pp-selector-region-x' })).not.toBeInTheDocument();

  Plotly.react.mockResolvedValueOnce(undefined);
  rerender(<HeatmapSelectorChart {...props} config={{ displayModeBar: true }} />);
  await flushPlot();
  expect(screen.queryByText('', { selector: '.pp-selector-region-y' })).not.toBeInTheDocument();
  const observer = window.ResizeObserver.mock.results[0].value;
  unmount();
  expect(observer.disconnect).toHaveBeenCalledTimes(1);
  expect(Plotly.purge).toHaveBeenCalledTimes(1);
});

test.each([
  ['x band clamps left', 'x', 'move', [460, 0], [300, 0], [400, 440], [-20, 20]],
  ['x band clamps right', 'x', 'move', [460, 0], [700, 0], [560, 600], [-20, 20]],
  ['x start enforces minimum width', 'x', 'start', [440, 0], [480, 0], [480, 481], [-20, 20]],
  ['x end normalizes crossed handles', 'x', 'end', [480, 0], [425, 0], [425, 440], [-20, 20]],
  ['y band clamps to the upper delay', 'y', 'move', [460, 0], [460, 50], [440, 480], [20, 60]],
  ['y start respects the inverted delay axis', 'y', 'start', [460, -20], [460, -35], [440, 480], [-35, 20]],
  ['y end can shrink the delay range', 'y', 'end', [460, 20], [460, 5], [440, 480], [-20, 5]],
])('%s', async (_title, axis, mode, start, end, wavelengths, delays) => {
  const { props } = renderHeatmap();
  await flushPlot();
  const band = selectedBand(axis);
  const target = mode === 'move' ? band : within(band).getByText('', { selector: `.pp-selector-handle-${mode}` });
  target.setPointerCapture = jest.fn();

  fireEvent.pointerDown(target, pointerAt(...start));
  fireEvent.pointerMove(window, pointerAt(...end));

  expect(target.setPointerCapture).toHaveBeenCalledWith(7);
  expect(props.onRangesChange).toHaveBeenCalledTimes(1);
  expect(props.onRangesChange).toHaveBeenCalledWith(wavelengths, delays);
  expect(props.onInteraction).toHaveBeenCalledTimes(2);
});

test.each(['pointerUp', 'pointerCancel'])('%s ends the drag and ignores later window movement', async finish => {
  const { props } = renderHeatmap();
  await flushPlot();
  const band = selectedBand('x');
  fireEvent.pointerMove(window, pointerAt(470, 0));
  fireEvent.pointerDown(band, { ...pointerAt(460, 0), button: 2 });
  fireEvent.pointerMove(window, pointerAt(470, 0));
  expect(props.onInteraction).not.toHaveBeenCalled();
  expect(props.onRangesChange).not.toHaveBeenCalled();

  fireEvent.pointerDown(band, pointerAt(460, 0));
  fireEvent.pointerMove(window, pointerAt(470, 0));
  fireEvent[finish](window, pointerAt(470, 0));
  fireEvent.pointerMove(window, pointerAt(480, 0));
  expect(props.onRangesChange).toHaveBeenCalledTimes(1);
  expect(props.onRangesChange).toHaveBeenCalledWith([450, 490], [-20, 20]);
});

test('takes each drag delta from its grab point across controlled updates', async () => {
  const { props, rerender } = renderHeatmap();
  await flushPlot();
  fireEvent.pointerDown(selectedBand('x'), pointerAt(465, 0));
  fireEvent.pointerMove(window, pointerAt(475, 0));
  expect(props.onRangesChange).toHaveBeenLastCalledWith([450, 490], [-20, 20]);

  rerender(<HeatmapSelectorChart {...props} wavelengthRange={[450, 490]} delayRange={[-30, 30]} />);
  fireEvent.pointerMove(window, pointerAt(480, 0));
  expect(props.onRangesChange).toHaveBeenCalledTimes(2);
  expect(props.onRangesChange).toHaveBeenLastCalledWith([455, 495], [-30, 30]);
});

test('normalizes ranges before axis limits arrive and stops updating if projection becomes unavailable', async () => {
  const axes = heatmapAxes();
  axes.xaxis.range = undefined;
  const { props } = renderHeatmap({}, axes);
  await flushPlot();
  const start = within(selectedBand('x')).getByText('', { selector: '.pp-selector-handle-start' });

  fireEvent.pointerDown(start, pointerAt(440, 0));
  fireEvent.pointerMove(window, pointerAt(500, 0));
  expect(props.onRangesChange).toHaveBeenCalledWith([480, 500], [-20, 20]);
  axes.xaxis.p2l = undefined;
  fireEvent.pointerMove(window, pointerAt(510, 0));
  expect(props.onRangesChange).toHaveBeenCalledTimes(1);
  fireEvent.pointerUp(window);
  props.onInteraction.mockClear();
  fireEvent.pointerDown(start, pointerAt(440, 0));
  expect(props.onInteraction).not.toHaveBeenCalled();
});

test('keeps both selectors inert at the origin if Plotly omits axis converters', async () => {
  const { props } = renderHeatmap({ className: undefined }, { xaxis: {}, yaxis: {} });
  await flushPlot();
  expect(selectedBand('x')).toHaveStyle({ left: '0px', width: '4px' });
  expect(selectedBand('y')).toHaveStyle({ top: '0px', height: '4px' });
  fireEvent.pointerDown(selectedBand('y'), pointerAt(460, 0));
  fireEvent.pointerMove(window, pointerAt(460, 20));
  expect(props.onInteraction).not.toHaveBeenCalled();
  expect(props.onRangesChange).not.toHaveBeenCalled();
});

function renderStage(overrides = {}) {
  const props = {
    positionMm: -420,
    setPositionMm: -420,
    stepPs: 2,
    zeroMm: -100,
    onPositionChange: jest.fn(),
    onStop: jest.fn(),
    onStepChange: jest.fn(),
    onZeroChange: jest.fn(),
    onOpenConfig: jest.fn(),
    ...overrides,
  };
  const view = render(<StageControl {...props} />);
  return { props, ...view };
}

test('stages signed steps and typed positions until accepted, and rejects pending drafts', () => {
  const { props, rerender } = renderStage();
  const field = screen.getByRole('textbox', { name: 'DL, set/real mm' });
  const accept = screen.getByRole('button', { name: 'Accept' });
  const reject = screen.getByRole('button', { name: 'Reject' });
  expect(field).toHaveValue('-420,00/-420,00');
  expect(accept).toBeDisabled();
  expect(reject).toBeDisabled();
  expect(screen.getByRole('button', { name: 'Stop DL' })).toBeDisabled();

  fireEvent.click(screen.getByRole('button', { name: 'Move -' }));
  expect(field).toHaveValue('-419,85/-420,00');
  expect(props.onPositionChange).not.toHaveBeenCalled();
  rerender(<StageControl {...props} positionMm={-419.5} setPositionMm={-416} />);
  expect(field).toHaveValue('-419,85/-419,50');
  fireEvent.click(reject);
  expect(field).toHaveValue('-416,00/-419,50');
  expect(accept).toBeDisabled();

  fireEvent.click(screen.getByRole('button', { name: 'Move +' }));
  fireEvent.click(accept);
  expect(props.onPositionChange).toHaveBeenCalledWith(-416 - 2 * MM_PER_PS);
  expect(accept).toBeDisabled();

  fireEvent.change(field, { target: { value: 'not a position' } });
  expect(accept).toBeDisabled();
  fireEvent.change(field, { target: { value: '999,25/-419,50' } });
  expect(field).toHaveValue('100,00/-419,50');
  fireEvent.click(accept);
  expect(props.onPositionChange.mock.calls).toEqual([[-416 - 2 * MM_PER_PS], [100]]);
});

test.each([
  ['horizontal', 200, 80, '-650,00', '-900,00', -900, 'left', '25%', 'pointerUp'],
  ['vertical', 200, 100, '-150,00', '100,00', 100, 'top', '25%', 'pointerCancel'],
])('%s stage drag tracks rail geometry and clamps a pending position', (
  orientation, clientX, clientY, quarterPosition, boundDraft, bound, property, offset, finish
) => {
  const { props } = renderStage({ orientation });
  const rail = screen.getByText('', { selector: '.pp-stage-rail' });
  const carriage = within(rail).getByText('', { selector: '.pp-stage-carriage' });
  const field = screen.getByRole('textbox', { name: 'DL, set/real mm' });
  fireEvent.pointerDown(carriage, { button: 2, clientX, clientY });
  fireEvent.pointerMove(rail, { clientX: -500, clientY: -500 });
  expect(field).toHaveValue('-420,00/-420,00');

  carriage.setPointerCapture = jest.fn();
  fireEvent.pointerDown(carriage, { button: 0, pointerId: 7, clientX, clientY });
  expect(carriage.setPointerCapture).toHaveBeenCalledWith(7);
  expect(field).toHaveValue(`${quarterPosition}/-420,00`);
  expect(carriage).toHaveStyle({ [property]: offset });
  fireEvent.pointerMove(carriage, { clientX: -500, clientY: -500 });
  expect(field).toHaveValue(`${boundDraft}/-420,00`);
  fireEvent[finish](rail);
  fireEvent.pointerMove(rail, { clientX: 1000, clientY: 1000 });
  expect(field).toHaveValue(`${boundDraft}/-420,00`);
  expect(props.onPositionChange).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: 'Accept' }));
  expect(props.onPositionChange).toHaveBeenCalledWith(bound);
});

test('stop resets a moving stage to its measured readback and context menus open stage settings once', () => {
  const { props } = renderStage({ positionMm: -421, setPositionMm: -420 });
  const stage = screen.getByRole('region', { name: 'Delay line' });
  fireEvent.click(within(stage).getByRole('button', { name: 'Stop DL' }));
  expect(within(stage).getByRole('textbox', { name: 'DL, set/real mm' })).toHaveValue('-421,00/-421,00');
  expect(props.onStop).toHaveBeenCalledTimes(1);
  expect(props.onPositionChange).not.toHaveBeenCalled();

  fireEvent.change(within(stage).getByRole('spinbutton', { name: 'step, ps' }), { target: { value: '0.5' } });
  fireEvent.change(within(stage).getByRole('spinbutton', { name: 'zero, mm' }), { target: { value: '' } });
  expect(props.onStepChange).toHaveBeenCalledWith(0.5);
  expect(props.onZeroChange).toHaveBeenCalledWith(0);

  fireEvent.contextMenu(within(stage).getByText('Delay line'));
  expect(props.onOpenConfig.mock.calls).toEqual([['delayLine']]);
  fireEvent.contextMenu(stage);
  expect(props.onOpenConfig.mock.calls).toEqual([['delayLine'], ['delayLine']]);
  expect(global.fetch).not.toHaveBeenCalled();
});

function renderSettings(overrides = {}) {
  const props = {
    settings: {
      scanStartPs: -2, delayStepPs: 0.125, pointCount: 20,
      realZeroPs: 0.5, pulsesPerPoint: 5, delayMode: 'generated',
    },
    hardwareConfig: { controlMode: 'emulator' },
    delayStats: { kineticPs: 2.125, totalPs: 3.375 },
    delayPreviewData: [{ type: 'scatter', x: [0, 1], y: [0.5, 0.625] }],
    delayPreviewLayout: { title: 'Delay preview' },
    delayPreviewConfig: { displayModeBar: false },
    onSettingChange: jest.fn(),
    onHardwareModeChange: jest.fn(),
    onDelayPointsLoad: jest.fn(),
    onConfigLoad: jest.fn(),
    onConfigSave: jest.fn(),
    ...overrides,
  };
  const view = render(<SettingsPanel {...props} />);
  return { props, ...view };
}

test('scan settings coerce numeric edits and keep custom delays separate from generated steps', () => {
  const { props, rerender } = renderSettings({ runControls: <button>Run scan</button> });
  expect(screen.getByRole('button', { name: 'Run scan' })).toBeInTheDocument();
  expect(screen.getByText('2.125')).toBeInTheDocument();
  expect(screen.getByText('3.375')).toBeInTheDocument();
  expect(screen.getByText('generated')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Generated' })).toBeDisabled();

  const edits = [
    ['OZ, ps', '-4.25'], ['step, ps', ''], ['# points', '401'],
    ['# points', '1'], ['Real zero, ps', '1.625'], ['Pulses / point', ''],
    ['OZ, ps', ''], ['# points', ''], ['Real zero, ps', ''],
  ];
  for (const [name, value] of edits) {
    fireEvent.change(screen.getByRole('spinbutton', { name }), { target: { value } });
  }
  expect(props.onSettingChange.mock.calls).toEqual([
    ['scanStartPs', -4.25], ['delayStepPs', 0], ['pointCount', 400],
    ['pointCount', 2], ['realZeroPs', 1.625], ['pulsesPerPoint', 1],
    ['scanStartPs', 0], ['pointCount', 2], ['realZeroPs', 0],
  ]);
  fireEvent.change(screen.getByRole('combobox', { name: 'control' }), { target: { value: 'tango' } });
  expect(props.onHardwareModeChange).toHaveBeenCalledWith('tango');

  rerender(<SettingsPanel {...props} settings={{ ...props.settings, delayMode: 'custom' }} />);
  expect(screen.getByText('custom')).toBeInTheDocument();
  expect(screen.getByRole('spinbutton', { name: 'step, ps' })).toBeDisabled();
  expect(screen.getByRole('spinbutton', { name: '# points' })).toBeDisabled();
  const generated = screen.getByRole('button', { name: 'Generated' });
  expect(generated).toBeEnabled();
  fireEvent.click(generated);
  expect(props.onSettingChange).toHaveBeenLastCalledWith('delayPointsPs', null);
  expect(global.fetch).not.toHaveBeenCalled();
});

test('delay and config upload buttons select their own files and route file text to the right callbacks', async () => {
  const { props } = renderSettings();
  const panel = screen.getByRole('region', { name: 'Scan settings' });
  const delayInput = within(panel).getByText('', { selector: 'input[accept=".txt,.dat,.csv"]' });
  const configInput = within(panel).getByText('', { selector: 'input[accept=".json,.txt"]' });
  const delayClick = jest.spyOn(delayInput, 'click');
  const configClick = jest.spyOn(configInput, 'click');

  fireEvent.click(within(panel).getByRole('button', { name: 'Load delays TXT' }));
  expect(delayClick).toHaveBeenCalledTimes(1);
  expect(configClick).not.toHaveBeenCalled();
  fireEvent.click(within(panel).getByRole('button', { name: 'Load config' }));
  expect(configClick).toHaveBeenCalledTimes(1);
  fireEvent.change(delayInput, { target: { files: [] } });
  expect(props.onDelayPointsLoad).not.toHaveBeenCalled();

  const delays = { name: 'delays.txt', text: jest.fn().mockResolvedValue('0.5\n0.625') };
  const config = { name: 'scan.json', text: jest.fn().mockResolvedValue('{"pointCount":20}') };
  fireEvent.change(delayInput, { target: { files: [delays] } });
  fireEvent.change(configInput, { target: { files: [config] } });
  await waitFor(() => expect(props.onDelayPointsLoad).toHaveBeenCalledWith('0.5\n0.625'));
  await waitFor(() => expect(props.onConfigLoad).toHaveBeenCalledWith('{"pointCount":20}'));
  expect(delayInput).toHaveValue('');
  expect(configInput).toHaveValue('');
  fireEvent.click(within(panel).getByRole('button', { name: 'Save config' }));
  expect(props.onConfigSave).toHaveBeenCalledTimes(1);
});

test('delay preview sends plotting inputs only while expanded and releases the plot on collapse', async () => {
  const { props } = renderSettings();
  const toggle = screen.getByText('Delay preview');
  expect(Plotly.react).not.toHaveBeenCalled();

  fireEvent.click(toggle);
  const preview = await screen.findByText('', { selector: '.pp-plot-delay-preview' });
  expect(Plotly.react).toHaveBeenCalledWith(
    preview, props.delayPreviewData, props.delayPreviewLayout, props.delayPreviewConfig
  );
  fireEvent.click(toggle);
  await waitFor(() => expect(preview).not.toBeInTheDocument());
  expect(Plotly.purge).toHaveBeenCalledWith(preview);
});
