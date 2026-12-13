import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import VD2DcamReadout from './VD2DcamReadout';
import { drawPreview, fetchVd2 } from '../PumpProbeVD2.API_BASE';
import { startPreviewPolling } from '../vd2PreviewPolling';

jest.mock('../PumpProbeVD2.API_BASE', () => ({ fetchVd2: jest.fn(), drawPreview: jest.fn() }));
jest.mock('../vd2PreviewPolling', () => ({ startPreviewPolling: jest.fn() }));

const base = '/api/pump-probe-vd2/dcam';
const response = (data = {}) => ({ ok: true, json: async () => ({ success: true, ...data }) });
const ready = { ready: true, owned: true, model: 'Simulated sensor' };
const button = name => screen.getByRole('button', { name });

beforeEach(() => {
  jest.useFakeTimers();
  jest.resetAllMocks();
  startPreviewPolling.mockReturnValue(jest.fn());
});
afterEach(() => jest.useRealTimers());

test('ownership, running state and recorded frame count come from server responses', async () => {
  fetchVd2.mockResolvedValueOnce(response({ owned: false }))
    .mockResolvedValueOnce(response())
    .mockResolvedValueOnce(response({ owned: true, operation: { status: 'running', phase: 'Waiting for sensor' } }))
    .mockResolvedValueOnce(response(ready))
    .mockResolvedValueOnce(response({ shape: [200, 8, 8], output: 'test.h5' }))
    .mockResolvedValueOnce(response(ready))
    .mockResolvedValueOnce(response())
    .mockResolvedValueOnce(response({ owned: false }));

  render(<VD2DcamReadout />);
  await waitFor(() => expect(button('Prepare DCAM')).toBeEnabled());
  fireEvent.click(button('Prepare DCAM'));
  expect(await screen.findByText('Waiting for sensor')).toBeVisible();
  expect(button('Record dark blank')).toBeDisabled();
  await act(async () => { jest.advanceTimersByTime(1500); });
  expect(screen.getByText('Simulated sensor')).toBeVisible();
  expect(button('Prepare DCAM')).toBeDisabled();
  fireEvent.click(button('Record dark blank'));
  expect(button('Record dark blank')).toBeDisabled();
  expect(await screen.findByText('Saved 200 raw frames · test.h5')).toBeVisible();
  await waitFor(() => expect(button('Unprepare DCAM')).toBeEnabled());
  fireEvent.click(button('Unprepare DCAM'));
  expect(await screen.findByText('DCAM off')).toBeVisible();
  expect(fetchVd2.mock.calls.filter(([, options]) => options.method)).toEqual(
    ['/prepare', '/blank', '/unprepare'].map(action => [base + action, { method: 'POST', credentials: 'include' }])
  );
  expect(startPreviewPolling).not.toHaveBeenCalled();
});

test('preview freshness requires a new drawable frame and polling ends on Live Off', async () => {
  const stop = jest.fn();
  startPreviewPolling.mockReturnValue(stop);
  let live = false;
  let frame = { received_at: '1' };
  fetchVd2.mockImplementation(async url => {
    if (url === base + '/live') live = true;
    if (url === base + '/stop') live = false;
    if (url === base + '/preview') return response({ frame });
    return response({ ...ready, live });
  });
  const { unmount } = render(<VD2DcamReadout />);
  await screen.findByText(ready.model);
  fireEvent.click(button('Live On'));
  await screen.findByText('Waiting for a new frame');
  expect(startPreviewPolling).toHaveBeenCalledWith(expect.any(Function), 120);
  const [[poll]] = startPreviewPolling.mock.calls;
  drawPreview.mockReturnValueOnce(false).mockReturnValue(true);
  await act(async () => { await poll(); });
  expect(screen.getByRole('status')).toHaveTextContent('Waiting for a new frame');
  await act(async () => { await poll(); });
  expect(screen.getByRole('status')).toHaveTextContent('DCAM Live');
  expect(drawPreview).toHaveBeenCalledWith(screen.getByLabelText('DCAM sensor preview'), frame, 'grayscale', 0, 255);
  await act(async () => { jest.advanceTimersByTime(2000); await poll(); });
  expect(screen.getByRole('status')).toHaveTextContent('Waiting for a new frame');
  expect(drawPreview).toHaveBeenCalledTimes(2);
  fetchVd2.mockResolvedValueOnce({ ok: false, json: async () => ({ error: 'Frame missing' }) });
  await act(async () => { await poll(); });
  expect(screen.getByRole('alert')).toHaveTextContent('Frame missing');
  frame = { received_at: '2' };
  await act(async () => { await poll(); });
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  expect(screen.getByRole('status')).toHaveTextContent('DCAM Live');
  const signal = fetchVd2.mock.calls.find(([url]) => url.endsWith('/preview'))[1].signal;
  fireEvent.click(button('Live Off'));
  await screen.findByText(ready.model);
  expect(stop).toHaveBeenCalledTimes(1);
  expect(signal.aborted).toBe(true);
  unmount();
  expect(jest.getTimerCount()).toBe(0);
});

test('a late read after disposal cannot draw another frame', async () => {
  let complete;
  fetchVd2.mockResolvedValueOnce(response({ ...ready, live: true }))
    .mockImplementationOnce(() => new Promise(resolve => { complete = resolve; }));
  const { unmount } = render(<VD2DcamReadout />);
  await screen.findByText('Waiting for a new frame');
  const [[poll]] = startPreviewPolling.mock.calls;
  const pending = poll();
  unmount();
  complete(response({ frame: { received_at: 'late' } }));
  await pending;
  expect(drawPreview).not.toHaveBeenCalled();
});

test('connection and operation failures remain explicit while ownership is retained', async () => {
  fetchVd2.mockRejectedValueOnce(new Error('Read failed'))
    .mockResolvedValueOnce(response({ owned: true }))
    .mockResolvedValueOnce(response({ success: false }))
    .mockResolvedValueOnce(response())
    .mockResolvedValueOnce(response({ owned: true, operation: { error: 'Release unconfirmed' } }));

  render(<VD2DcamReadout />);
  expect(await screen.findByRole('alert')).toHaveTextContent('Read failed');
  await act(async () => { jest.advanceTimersByTime(1500); });
  expect(screen.getByRole('status')).toHaveTextContent('DCAM ownership retained');
  fireEvent.click(button('Unprepare DCAM'));
  expect(await screen.findByText('DCAM request failed')).toBeVisible();
  fireEvent.click(button('Unprepare DCAM'));
  expect(await screen.findByText('Release unconfirmed')).toBeVisible();
  expect(button('Prepare DCAM')).toBeDisabled();
});
