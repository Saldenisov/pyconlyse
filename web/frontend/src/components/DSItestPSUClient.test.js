import React from 'react';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import io from 'socket.io-client';
import DSItestPSUClient from './DSItestPSUClient';
import { fetchWithHardwareApproval } from '../api/csrfRequest';

jest.mock('socket.io-client', () => jest.fn());
jest.mock('../api/csrfRequest', () => ({ fetchWithHardwareApproval: jest.fn() }));

const originalFetch = global.fetch;

afterEach(() => {
  global.fetch = originalFetch;
  io.mockReset();
  fetchWithHardwareApproval.mockReset();
});

function mockSocket() {
  const handlers = new Map();
  return {
    on: jest.fn((event, callback) => handlers.set(event, callback)),
    emit: jest.fn(),
    disconnect: jest.fn(() => handlers.get('disconnect')()),
    receive: (event, payload) => handlers.get(event)(payload),
  };
}

test('loads slots once per device and uses the active device socket for monitoring', async () => {
  const first = mockSocket();
  const second = mockSocket();
  io.mockReturnValueOnce(first).mockReturnValueOnce(second);
  global.fetch = jest.fn().mockResolvedValue({ ok: true, json: async () => ({ slots: [] }) });

  const view = render(<DSItestPSUClient deviceName="psu-a" />);
  await screen.findByRole('heading', { name: 'DS iTest PSU: psu-a' });
  fireEvent.change(screen.getByRole('combobox'), { target: { value: '0.1' } });
  expect(global.fetch).toHaveBeenCalledTimes(1);
  expect(global.fetch).toHaveBeenLastCalledWith('/api/device/ds_itest_psu/psu-a/slots', expect.objectContaining({ credentials: 'include', signal: expect.any(AbortSignal) }));
  expect(io).toHaveBeenCalledTimes(1);

  act(() => { first.receive('connect'); });
  fireEvent.click(screen.getByRole('button', { name: 'Start Monitoring' }));
  expect(first.emit).toHaveBeenCalledWith('subscribe_device', { device: 'psu-a' });

  view.rerender(<DSItestPSUClient deviceName="psu-b" />);
  await screen.findByRole('heading', { name: 'DS iTest PSU: psu-b' });
  expect(global.fetch).toHaveBeenCalledTimes(2);
  expect(global.fetch).toHaveBeenLastCalledWith('/api/device/ds_itest_psu/psu-b/slots', expect.objectContaining({ credentials: 'include', signal: expect.any(AbortSignal) }));
  expect(io).toHaveBeenCalledTimes(2);
  expect(first.disconnect).toHaveBeenCalledTimes(1);
  expect(screen.getByRole('button', { name: 'Start Monitoring' })).toBeDisabled();

  act(() => { second.receive('connect'); });
  fireEvent.click(screen.getByRole('button', { name: 'Start Monitoring' }));
  expect(second.emit).toHaveBeenCalledWith('subscribe_device', { device: 'psu-b' });
  expect(first.emit).toHaveBeenCalledTimes(1);

  view.unmount();
  expect(second.disconnect).toHaveBeenCalledTimes(1);
});

function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((onResolve, onReject) => { resolve = onResolve; reject = onReject; });
  return { promise, resolve, reject };
}

const slot = (name) => ({ id: 1, name, state: false, current_setpoint: 0, current_measured: 0 });

test('a late initial body cannot end loading for the next device', async () => {
  io.mockReturnValueOnce(mockSocket()).mockReturnValueOnce(mockSocket());
  const oldBody = deferred();
  const activeResponse = deferred();
  const oldResponse = { ok: true, json: jest.fn().mockReturnValue(oldBody.promise) };
  global.fetch = jest.fn().mockResolvedValueOnce(oldResponse).mockReturnValueOnce(activeResponse.promise);

  const view = render(<DSItestPSUClient deviceName="psu-a" />);
  await waitFor(() => expect(oldResponse.json).toHaveBeenCalledTimes(1));
  const [[, oldRequest]] = global.fetch.mock.calls;
  view.rerender(<DSItestPSUClient deviceName="psu-b" />);
  expect(oldRequest.signal.aborted).toBe(true);
  await act(async () => { oldBody.resolve({ slots: [slot('Old slot')] }); });
  expect(screen.getByText('Loading DS iTest PSU...')).toBeInTheDocument();

  await act(async () => { activeResponse.resolve({ ok: true, json: async () => ({ slots: [slot('Active slot')] }) }); });
  expect(screen.getByRole('heading', { name: 'Active slot (ID: 1)' })).toBeInTheDocument();
  expect(screen.queryByRole('heading', { name: 'Old slot (ID: 1)' })).not.toBeInTheDocument();
});

test.each(['slot data', 'read error'])('late Retry %s cannot overwrite the next device', async (outcome) => {
  io.mockReturnValueOnce(mockSocket()).mockReturnValueOnce(mockSocket());
  const retryBody = deferred();
  const retryResponse = { ok: true, json: jest.fn().mockReturnValue(retryBody.promise) };
  global.fetch = jest.fn()
    .mockRejectedValueOnce(new Error('Initial read failed'))
    .mockResolvedValueOnce(retryResponse)
    .mockResolvedValueOnce({ ok: true, json: async () => ({ slots: [slot('Active slot')] }) });

  const view = render(<DSItestPSUClient deviceName="psu-a" />);
  fireEvent.click(await screen.findByRole('button', { name: 'Retry' }));
  await waitFor(() => expect(retryResponse.json).toHaveBeenCalledTimes(1));
  const [, [, retryRequest]] = global.fetch.mock.calls;
  expect(retryRequest.signal.aborted).toBe(false);

  view.rerender(<DSItestPSUClient deviceName="psu-b" />);
  await screen.findByRole('heading', { name: 'Active slot (ID: 1)' });
  expect(retryRequest.signal.aborted).toBe(true);
  await act(async () => {
    if (outcome === 'slot data') retryBody.resolve({ slots: [slot('Old slot')] });
    else retryBody.reject(new Error('Old read failed'));
  });

  expect(screen.getByRole('heading', { name: 'Active slot (ID: 1)' })).toBeInTheDocument();
  expect(screen.queryByRole('heading', { name: 'Old slot (ID: 1)' })).not.toBeInTheDocument();
  expect(screen.queryByText('Old read failed')).not.toBeInTheDocument();
});

test('device switch and unmount cancel delayed current edits', async () => {
  jest.useFakeTimers();
  try {
    io.mockReturnValueOnce(mockSocket()).mockReturnValueOnce(mockSocket());
    global.fetch = jest.fn().mockResolvedValue({ ok: true, json: async () => ({ slots: [slot('Slot')] }) });

    const view = render(<DSItestPSUClient deviceName="psu-a" />);
    fireEvent.change(await screen.findByRole('spinbutton'), { target: { value: '1' } });
    view.rerender(<DSItestPSUClient deviceName="psu-b" />);
    await screen.findByRole('heading', { name: 'DS iTest PSU: psu-b' });
    act(() => { jest.advanceTimersByTime(500); });
    expect(fetchWithHardwareApproval).not.toHaveBeenCalled();

    fireEvent.change(screen.getByRole('spinbutton'), { target: { value: '2' } });
    const [, [, activeRequest]] = global.fetch.mock.calls;
    view.unmount();
    expect(activeRequest.signal.aborted).toBe(true);
    act(() => { jest.advanceTimersByTime(500); });
    expect(fetchWithHardwareApproval).not.toHaveBeenCalled();
  } finally { jest.useRealTimers(); }
});
