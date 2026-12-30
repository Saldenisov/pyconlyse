import React from 'react';
import { act, fireEvent, render, renderHook, screen } from '@testing-library/react';
import RecordingBrowser, { useV0CompletionSound } from './RecordingBrowser';
import { pumpProbeRequest } from './shared';

jest.mock('./shared', () => ({ ...jest.requireActual('./shared'), pumpProbeRequest: jest.fn() }));

let play;

beforeEach(() => {
  localStorage.clear();
  pumpProbeRequest.mockReset();
  play = jest.fn().mockResolvedValue(undefined);
  jest.spyOn(window, 'Audio').mockImplementation(() => ({ currentTime: 0, play }));
});

afterEach(() => {
  jest.restoreAllMocks();
  localStorage.clear();
});

test('Real Zero passes are silent and the completed calibration sounds once', () => {
  const { result, rerender } = renderHook(({ run }) => useV0CompletionSound(run), {
    initialProps: { run: null },
  });
  const session = '925c308c4c8c';
  for (const stage of ['coarse', 'refine', 'fine']) {
    const run = { id: stage, sample_name: `water-real-zero-${session}-${stage}` };
    rerender({ run: { ...run, status: 'running' } });
    rerender({ run: { ...run, status: 'completed' } });
  }
  expect(play).not.toHaveBeenCalled();
  act(() => {
    result.current.announce(`real-zero:${session}`);
    result.current.announce(`real-zero:${session}`);
  });
  expect(play).toHaveBeenCalledTimes(1);
});

test('the same run completion in two views only sounds once', () => {
  const input = { run: { id: 'run-id', status: 'running' } };
  const first = renderHook(({ run }) => useV0CompletionSound(run), { initialProps: input });
  const second = renderHook(({ run }) => useV0CompletionSound(run), { initialProps: input });
  const finished = { run: { ...input.run, status: 'completed' } };
  first.rerender(finished);
  second.rerender(finished);
  expect(play).toHaveBeenCalledTimes(1);
});

test('right click shows the qualified maximum without opening or selecting a recording', async () => {
  const dialog = window.HTMLDialogElement.prototype;
  const show = dialog.showModal;
  const close = dialog.close;
  dialog.showModal = function () { this.setAttribute('open', ''); };
  dialog.close = function () { this.removeAttribute('open'); };
  try {
    const path = 'E:/DATA_VD/v0_sample.h5';
    const entries = [{ path, file_name: 'v0_sample.h5', sample_name: 'Water' }];
    pumpProbeRequest.mockImplementation((url) => Promise.resolve(url.includes('/summary?')
      ? { wavelength_nm: [600, 620], delay_ps: [-5, 0], illuminated_nm: [[606, 616]],
          points: 2, cycles: 10, peak: { od: 0.050, wavelength_nm: 610, delay_ps: 0 } }
      : { entries }));
    const onOpen = jest.fn();
    const props = { project: 'E:/DATA_VD', sound: { enabled: true }, onOpen };
    const { rerender } = render(<RecordingBrowser {...props} run={{ status: 'running' }} />);
    const entry = await screen.findByRole('button', { name: /Water/ });
    expect(entry).toHaveAttribute('data-help', expect.stringContaining('when idle'));
    fireEvent.contextMenu(entry);
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();

    rerender(<RecordingBrowser {...props} run={{ status: 'completed' }} />);
    expect(entry).toHaveAttribute('data-help', expect.stringContaining('Shift+F10'));
    fireEvent.contextMenu(entry);
    expect(await screen.findByText('50.00 mOD at 610.00 nm, 0.00 ps')).toBeInTheDocument();
    expect(pumpProbeRequest).toHaveBeenCalledWith(
      `/data/recordings/summary?path=${encodeURIComponent(path)}`, expect.anything());
    expect(onOpen).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Close' }));
  } finally {
    dialog.showModal = show;
    dialog.close = close;
  }
});
