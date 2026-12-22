import { fireEvent, render, screen } from '@testing-library/react';
import TopSection, { SelectionHeatmap } from './TopSection';
import { fetchSelection, TREATMENT_AUTH_MESSAGE } from './api/treatmentClient';

jest.mock('./api/treatmentClient', () => ({
  ...jest.requireActual('./api/treatmentClient'),
  fetchSelection: jest.fn(),
}));

jest.mock('plotly.js-dist', () => ({ react: () => Promise.resolve(), purge: jest.fn() }));

function renderBands(cursors, extra = {}) {
  const before = window.PointerEvent;
  const resizeObserver = global.ResizeObserver;
  window.PointerEvent = class extends MouseEvent {
    constructor(name, options) {
      super(name, options);
      this.pointerId = options.pointerId ?? 1;
    }
  };
  global.ResizeObserver = class { observe() {} disconnect() {} };
  const rect = jest.spyOn(HTMLElement.prototype, 'getBoundingClientRect')
    .mockReturnValue({ left: 0, top: 0, width: 318, height: 258 });
  const props = {
    selection: { file_info: { wavelengths_length: 11, timedelays_length: 11 }, cursors },
    onSelectRange: jest.fn(), onPreviewRange: jest.fn(), ...extra,
  };
  const view = render(<SelectionHeatmap fillPanel {...props} />);
  return { ...view, ...props, cleanup: () => {
    view.unmount();
    rect.mockRestore();
    window.PointerEvent = before;
    global.ResizeObserver = resizeObserver;
  } };
}

function releaseBand(element, start, end) {
  fireEvent.pointerDown(element, { button: 0, clientX: start[0], clientY: start[1] });
  fireEvent.pointerMove(window, { clientX: end[0], clientY: end[1] });
  fireEvent.pointerUp(window, { clientX: end[0], clientY: end[1] });
}

test('moves the overlapping bands together from the center and commits once', () => {
  const view = renderBands({ x1: 2, x2: 5, y1: 3, y2: 6 });
  try {
    const center = view.container.querySelector('.selection-region-center');
    releaseBand(center, [132, 122], [172, 102]);
    expect(view.onSelectRange).toHaveBeenCalledTimes(1);
    expect(view.onSelectRange).toHaveBeenCalledWith({ x1: 4, x2: 7, y1: 4, y2: 7 });
  } finally { view.cleanup(); }
});

test('drags one band up to an edge without changing its span or the other axis', () => {
  const view = renderBands({ x1: 2, x2: 5, y1: 3, y2: 6 });
  try {
    const wavelength = view.container.querySelector('.selection-region-x');
    releaseBand(wavelength, [132, 192], [500, 60]);
    expect(view.onSelectRange).toHaveBeenCalledWith({ x1: 7, x2: 10, y1: 3, y2: 6 });
  } finally { view.cleanup(); }
});

test('translates delay coordinates on an uneven scan instead of shifting by row count', () => {
  const delays = [0, 1, 3, 7, 10, 20, 25, 30, 40, 50, 100];
  const view = renderBands(null, { selection: {
    cursors: { x1: 2, x2: 5, y1: 1, y2: 4 }, file_info: { wavelengths_length: 11, timedelays_length: 11 },
    heatmap: { timedelays: delays }, kinetics: { x: delays },
  } });
  try {
    view.container.querySelector('.imshow-graph')._fullLayout = {
      yaxis: { _offset: 12, _length: 200, l2p: value => 200 - 2 * value, p2l: pixel => (200 - pixel) / 2 },
    };
    releaseBand(view.container.querySelector('.selection-region-y'), [242, 201], [242, 161]);
    expect(view.onSelectRange).toHaveBeenCalledWith({ x1: 2, x2: 5, y1: 5, y2: 7 });
  } finally { view.cleanup(); }
});

test('resizes one boundary without a jump and discards a cancelled drag', () => {
  const view = renderBands({ x1: 2, x2: 5, y1: 3, y2: 6 });
  try {
    const leading = view.container.querySelector('.selection-region-handle-x.is-leading');
    releaseBand(leading, [98, 192], [98, 192]);
    expect(view.onSelectRange).not.toHaveBeenCalled();
    releaseBand(leading, [98, 192], [78, 192]);
    expect(view.onSelectRange).toHaveBeenLastCalledWith({ x1: 1, x2: 5, y1: 3, y2: 6 });
    const center = view.container.querySelector('.selection-region-center');
    fireEvent.pointerDown(center, { button: 0, clientX: 122, clientY: 122 });
    fireEvent.pointerMove(window, { clientX: 142, clientY: 102 });
    fireEvent.pointerUp(window, { pointerId: 2, clientX: 142, clientY: 102 });
    expect(view.onSelectRange).toHaveBeenCalledTimes(1);
    fireEvent.pointerCancel(window);
    expect(view.onSelectRange).toHaveBeenCalledTimes(1);
    expect(view.onPreviewRange).toHaveBeenLastCalledWith(null);
  } finally { view.cleanup(); }
});

test('drawing on ABS emits the original time row bounds', () => {
  const onReference = jest.fn();
  const before = window.PointerEvent;
  const resizeObserver = global.ResizeObserver;
  window.PointerEvent = MouseEvent;
  global.ResizeObserver = class {
    observe() {}
    disconnect() {}
  };
  const rect = jest.spyOn(HTMLElement.prototype, 'getBoundingClientRect')
    .mockReturnValue({ left: 0, top: 0, width: 300, height: 262 });
  try {
    const { container } = render(<SelectionHeatmap fillPanel drawingReference onReference={onReference}
      selection={{ file_info: { wavelengths_length: 2, timedelays_length: 101 } }} />);
    fireEvent.pointerDown(container.querySelector('.spectral-reference-draw'), { button: 0, clientY: 196 });
    fireEvent.pointerUp(window, { clientY: 155 });
    expect(onReference).toHaveBeenCalledWith({ start: 10, stop: 30 });
  } finally {
    rect.mockRestore();
    window.PointerEvent = before;
    global.ResizeObserver = resizeObserver;
  }
});

test('explains file assignment when the session has no inputs', async () => {
  fetchSelection.mockRejectedValue(new Error(
    'Assign at least one input file before using selection tools'
  ));
  render(<TopSection />);
  expect(await screen.findByText(
    'Choose a folder or manifest, then assign input files to preview.'
  )).toBeInTheDocument();
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
});

test('keeps authentication failures distinct from an empty selection', async () => {
  fetchSelection.mockRejectedValue(new Error(TREATMENT_AUTH_MESSAGE));
  render(<TopSection />);
  expect(await screen.findByRole('alert')).toHaveTextContent(TREATMENT_AUTH_MESSAGE);
  expect(screen.queryByRole('link', { name: 'Sign in' })).not.toBeInTheDocument();
});
