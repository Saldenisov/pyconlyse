import { act, fireEvent, render, screen } from '@testing-library/react';
import { fetchVd2 } from '../PumpProbeVD2.API_BASE';
import VD2DcamReadout from './VD2DcamReadout';

jest.mock('../PumpProbeVD2.API_BASE', () => ({ fetchVd2: jest.fn() }));
jest.mock('./VD2ImageStage', () => ({ children }) => children);

const reply = data => ({ ok: true, json: async () => ({ success: true, ...data }) });
const calls = action => fetchVd2.mock.calls.filter(([url]) => url.endsWith(action));
const advance = async ms => act(async () => { jest.advanceTimersByTime(ms); });
const hanging = (_, { signal }) => new Promise((resolve, reject) => {
  signal.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')), { once: true });
});

beforeEach(() => {
  jest.useFakeTimers();
  fetchVd2.mockReset();
});
afterEach(() => {
  jest.restoreAllMocks();
  jest.useRealTimers();
});

test('a stalled state read cannot stack requests and the next tick recovers', async () => {
  fetchVd2.mockImplementationOnce(hanging).mockResolvedValue(reply({ ready: true, model: 'Recovered' }));
  const { unmount } = render(<VD2DcamReadout />);
  await advance(7500);
  expect(fetchVd2).toHaveBeenCalledTimes(1);
  await advance(500);
  expect(screen.getByRole('alert')).toHaveTextContent('timed out');
  await advance(1000);
  expect(fetchVd2).toHaveBeenCalledTimes(2);
  expect(screen.queryByRole('alert')).toBeNull();
  expect(screen.getByRole('status')).toHaveTextContent('Recovered');
  unmount();
  jest.runAllTicks();
  expect(jest.getTimerCount()).toBe(0);
});

test('an older passive response cannot overwrite the result of a command', async () => {
  let late;
  fetchVd2.mockResolvedValueOnce(reply({ ready: true, owned: true, model: 'Initial' }))
    .mockImplementationOnce(() => new Promise(resolve => { late = resolve; }))
    .mockResolvedValueOnce(reply({}))
    .mockResolvedValueOnce(reply({ owned: false }));
  const { unmount } = render(<VD2DcamReadout />);
  await advance(0);
  await advance(1500);
  await act(async () => fireEvent.click(screen.getByRole('button', { name: 'Unprepare DCAM' })));
  expect(calls('/state')[1][1].signal.aborted).toBe(true);
  await act(async () => late(reply({ ready: true, model: 'Late' })));
  expect(screen.getByRole('status')).toHaveTextContent('DCAM off');
  expect(calls('/unprepare')).toHaveLength(1);
  unmount();
});

test('hidden readout pauses image reads, keeps state and sends no commands', async () => {
  const hidden = jest.spyOn(document, 'hidden', 'get').mockReturnValue(true);
  fetchVd2.mockImplementation((url, options) => url.endsWith('/state')
    ? Promise.resolve(reply({ live: true })) : hanging(url, options));
  const { unmount } = render(<VD2DcamReadout />);
  await advance(0);
  await advance(1500);
  expect(calls('/state')).toHaveLength(2);
  expect(calls('/preview')).toHaveLength(0);
  hidden.mockReturnValue(false);
  await act(async () => document.dispatchEvent(new Event('visibilitychange')));
  expect(calls('/preview')).toHaveLength(1);
  await advance(8000);
  expect(screen.getByRole('alert')).toHaveTextContent('timed out');
  await advance(120);
  expect(calls('/preview')).toHaveLength(2);
  unmount();
  jest.runAllTicks();
  expect(calls('/preview')[1][1].signal.aborted).toBe(true);
  expect(fetchVd2.mock.calls.some(([, options]) => options?.method === 'POST')).toBe(false);
  expect(jest.getTimerCount()).toBe(0);
});
