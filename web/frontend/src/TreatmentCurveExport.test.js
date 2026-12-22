import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import Plotly from 'plotly.js-dist';
import TreatmentPreviewPlots from './TreatmentPreviewPlots';

jest.mock('plotly.js-dist', () => ({ react: jest.fn(), purge: jest.fn() }));

const originalObserver = global.ResizeObserver;
const clipboard = Object.getOwnPropertyDescriptor(navigator, 'clipboard');
const originalCopy = document.execCommand;
const writeText = jest.fn();
const active = {
  label: 'Current.dat', unit: 'OD', seriesIds: { kinetics: 'k', spectrum: 's' },
  ranges: { kinetics: '590–610 nm', spectrum: '1–3 ns' },
  kinetics: { x: [1, 2, 3], y: [-0.01, 0, NaN], time_scale: 'ns' },
  spectrum: { x: [590, 610], y: [0.01, 0.02] },
};
const saved = {
  ...active, label: 'Old.dat', unit: 'Intensity', seriesIds: { kinetics: 'old', spectrum: 'past' },
  kinetics: { x: [1000, 2000], y: [325, 400], time_scale: 'ps' },
};

beforeEach(() => {
  global.ResizeObserver = class { observe() {} disconnect() {} };
  Plotly.react.mockResolvedValue(undefined);
  Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText } });
  writeText.mockReset().mockResolvedValue(undefined);
});
afterEach(() => {
  global.ResizeObserver = originalObserver;
  if (clipboard) Object.defineProperty(navigator, 'clipboard', clipboard);
  else delete navigator.clipboard;
  document.execCommand = originalCopy;
  jest.restoreAllMocks();
});

async function copy() {
  fireEvent.click(screen.getByText('Copy to clipboard'));
  await screen.findByText('Copied to clipboard.');
  return writeText.mock.calls[writeText.mock.calls.length - 1][0];
}

test('right-click exports plotted kinetics with separate XY axes, units and blanks', async () => {
  const unknown = { ...saved, kinetics: { ...saved.kinetics, time_scale: '?' } };
  render(<TreatmentPreviewPlots active={active} comparisons={{ kinetics: [saved, unknown], spectrum: [] }} />);
  const plot = screen.getByLabelText('Kinetics plot');
  fireEvent.contextMenu(plot);
  const [header, ...data] = (await copy()).split('\r\n');
  expect(header.split('\t')).toHaveLength(4);
  expect(header).toContain('590–610 nm · Time Delay, ns');
  expect(header).toContain(' · OD');
  expect(header).toContain('Old.dat · 590–610 nm · Intensity');
  expect(data).toEqual(['1\t-0.01\t1\t325', '2\t0\t2\t400', '3\t\t\t', '']);
  fireEvent.keyDown(screen.getByLabelText('Curves'), { key: 'Escape' });
  expect(plot).toHaveFocus();
  expect(screen.queryByRole('dialog')).toBeNull();
});

test('saved curves use the frozen data even when the current series has the same ID', async () => {
  const earlier = { ...active, kinetics: { ...active.kinetics, y: [5, 6, 7] } };
  render(<TreatmentPreviewPlots active={active} comparisons={{ kinetics: [saved, earlier], spectrum: [] }} />);
  fireEvent.keyDown(screen.getByLabelText('Kinetics plot'), { key: 'F10', shiftKey: true });
  const select = value => fireEvent.change(screen.getByLabelText('Curves'), { target: { value } });
  select('latest');
  expect(await copy()).toContain('\r\n1\t5\r\n2\t6\r\n3\t7\r\n');
  select('saved');
  expect(await copy()).toContain('\r\n1\t325\t1\t5\r\n');
  select('current');
  expect(await copy()).toContain('\r\n1\t-0.01\r\n');
});

test('expanded spectrum downloads the same TSV and closes on outside click', async () => {
  const create = URL.createObjectURL;
  const revoke = URL.revokeObjectURL;
  URL.createObjectURL = jest.fn(() => 'blob:test');
  URL.revokeObjectURL = jest.fn();
  const click = jest.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
  try {
    render(<TreatmentPreviewPlots active={active} comparisons={{ kinetics: [], spectrum: [] }} />);
    fireEvent.click(screen.getByLabelText('Open Spectrum'));
    fireEvent.contextMenu(within(screen.getByRole('dialog', { name: 'Spectrum' })).getByLabelText('Spectrum plot'));
    const table = await copy();
    expect(table).toContain('1–3 ns · Wavelength, nm');
    expect(table).toContain('\r\n590\t0.01\r\n610\t0.02\r\n');
    fireEvent.click(screen.getByText('Export to file (.tsv)'));
    expect(click.mock.instances[0].download).toBe('spectrum.tsv');
    const file = URL.createObjectURL.mock.calls[0][0];
    const reader = new FileReader();
    reader.readAsText(file);
    await waitFor(() => expect(reader.result).toBe(table));
    fireEvent.pointerDown(document.body);
    expect(screen.queryByLabelText('Export Spectrum')).toBeNull();
    await waitFor(() => expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:test'), { timeout: 2000 });
  } finally {
    URL.createObjectURL = create;
    URL.revokeObjectURL = revoke;
  }
});

test('denied clipboard selects the complete table for manual copy', async () => {
  writeText.mockRejectedValueOnce(new Error('blocked'));
  document.execCommand = jest.fn(() => false);
  render(<TreatmentPreviewPlots active={active} comparisons={{ kinetics: [], spectrum: [] }} />);
  fireEvent.contextMenu(screen.getByLabelText('Spectrum plot'));
  fireEvent.click(screen.getByText('Copy to clipboard'));
  const area = await screen.findByLabelText('Exported tab-separated data');
  expect(area.selectionEnd).toBe(area.value.length);
  expect(area.value).toContain('590\t0.01');
});
