import { act, fireEvent, render, screen } from '@testing-library/react';
import VD2PrepareChoice from './VD2PrepareChoice';

const originalFetch = global.fetch;
const saved = {
  id: 'snapshot-7', created_at: '2026-03-20T08:30:00Z',
  settings: { time_range: '1 us', streak_mode: 'Focus' },
};
const response = options => ({ ok: true, json: async () => ({ success: true, options }) });
const confirm = () => screen.getByRole('button', { name: 'Prepare VD2' });

beforeEach(() => {
  global.fetch = jest.fn();
});

afterEach(() => {
  global.fetch = originalFetch;
  jest.useRealTimers();
});

test('defaults to the saved camera, confines keyboard focus and restores the opener', async () => {
  const onCancel = jest.fn();
  const onConfirm = jest.fn();
  global.fetch.mockResolvedValue(response({ previous: saved, point: { ...saved, id: 'point-3' } }));
  render(<button type="button">Open dialog</button>);
  const launch = screen.getByRole('button', { name: 'Open dialog' });
  launch.focus();
  const { unmount } = render(<VD2PrepareChoice onCancel={onCancel} onConfirm={onConfirm} />);
  const cancel = screen.getByRole('button', { name: 'Cancel' });
  expect(cancel).toHaveFocus();
  expect(screen.getByRole('status')).toHaveTextContent('Reading saved');
  expect(confirm()).toBeDisabled();
  const first = await screen.findByRole('radio', { name: /Previous camera configuration.*1 us/ });
  expect(first).toBeChecked();
  expect(screen.queryByRole('radio', { name: /Dark checkout/ })).not.toBeInTheDocument();
  first.focus();
  fireEvent.keyDown(first, { key: 'Tab', shiftKey: true });
  expect(confirm()).toHaveFocus();
  fireEvent.keyDown(confirm(), { key: 'Tab' });
  expect(screen.getByRole('radio', { name: /Previous camera configuration/ })).toHaveFocus();
  fireEvent.keyDown(cancel, { key: 'Escape' });
  fireEvent.click(cancel);
  expect(onCancel).toHaveBeenCalledTimes(2);
  expect(onConfirm).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('radio', { name: /Previous measurement point/ }));
  fireEvent.click(confirm());
  expect(onConfirm).toHaveBeenCalledWith({ restore_mode: 'point', restore_id: 'point-3' });
  expect(global.fetch).toHaveBeenCalledTimes(1);
  unmount();
  expect(launch).toHaveFocus();
});

test('without snapshots, alignment and the explicitly offered dark choice use no restore ID', async () => {
  const onConfirm = jest.fn();
  global.fetch.mockResolvedValue(response({ dark_checkout_available: true }));
  render(<VD2PrepareChoice onConfirm={onConfirm} />);
  const dark = await screen.findByRole('radio', { name: /Dark checkout/ });
  expect(screen.getByRole('radio', { name: /Return to Alignment/ })).toBeChecked();
  expect(screen.getByRole('radio', { name: /Previous measurement point/ })).toBeDisabled();
  fireEvent.click(confirm());
  fireEvent.click(dark);
  fireEvent.click(confirm());
  expect(onConfirm.mock.calls).toEqual([
    [{ restore_mode: 'alignment', restore_id: null }], [{ restore_mode: 'dark', restore_id: null }],
  ]);
});

test.each([
  [{ status: 404 }, 'Saved camera configurations require a Web update.'],
  [{ ok: false, json: async () => ({ error: 'Snapshot unavailable' }) }, 'Snapshot unavailable'],
  [{ ok: true, json: async () => ({ success: true }) }, 'Saved camera configurations require a Web update.'],
])('unavailable options leave only standard preparation enabled %#', async (reply, message) => {
  const onConfirm = jest.fn();
  global.fetch.mockResolvedValue(reply);
  render(<VD2PrepareChoice onConfirm={onConfirm} />);
  expect(await screen.findByRole('alert')).toHaveTextContent(message);
  expect(screen.getByRole('radio', { name: /Standard preparation/ })).toBeChecked();
  expect(screen.getByRole('radio', { name: /Return to Alignment/ })).toBeDisabled();
  expect(onConfirm).not.toHaveBeenCalled();
  fireEvent.click(confirm());
  expect(onConfirm.mock.calls).toEqual([[undefined]]);
});

test('an eight-second timeout cancels only the pending options read', async () => {
  jest.useFakeTimers();
  global.fetch.mockImplementation((_url, { signal }) => new Promise((_resolve, reject) => {
    signal.addEventListener('abort', () => reject(new DOMException('Canceled', 'AbortError')));
  }));
  const onConfirm = jest.fn();
  const { unmount } = render(<VD2PrepareChoice onConfirm={onConfirm} />);
  const [[url, options]] = global.fetch.mock.calls;
  expect(url).toBe('/api/pump-probe-vd2/recovery/options');
  expect(options.credentials).toBe('include');
  act(() => jest.advanceTimersByTime(7999));
  expect(options.signal.aborted).toBe(false);
  await act(async () => { jest.advanceTimersByTime(1); });
  expect(options.signal.aborted).toBe(true);
  expect(screen.getByRole('alert')).toHaveTextContent('Saved camera configurations timed out.');
  expect(onConfirm).not.toHaveBeenCalled();
  unmount();
  jest.runAllTicks();
  expect(jest.getTimerCount()).toBe(0);
});

test('closing the modal aborts the request even if the response still arrives', async () => {
  jest.useFakeTimers();
  let complete;
  global.fetch.mockImplementation(() => new Promise(resolve => { complete = resolve; }));
  const onConfirm = jest.fn();
  const { unmount } = render(<VD2PrepareChoice onConfirm={onConfirm} />);
  expect(jest.getTimerCount()).toBe(1);
  unmount();
  expect(jest.getTimerCount()).toBe(0);
  expect(global.fetch.mock.calls[0][1].signal.aborted).toBe(true);
  await act(async () => complete(response({ previous: saved })));
  expect(onConfirm).not.toHaveBeenCalled();
  expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
});
