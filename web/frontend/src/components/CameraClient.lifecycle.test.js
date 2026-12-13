import React from 'react';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { fetchWithHardwareApproval } from '../api/csrfRequest';
import CameraClient from './CameraClient';

jest.mock('../api/csrfRequest', () => ({ fetchWithHardwareApproval: jest.fn() }));

const originalFetch = global.fetch;
const first = 'test/camera/first';
const second = 'test/camera/second';
const devices = [
  { name: first, friendly_name: 'First camera', state: 'ON' },
  { name: second, state: 'ON' },
];
const sensor = {
  state: 'ON',
  camera_model_name: 'Basler test',
  camera_serial_number: 'OFFLINE-42',
  framerate: 23.125,
  isgrabbing: ' OFF ',
  exposure_time: 125,
  exposure_min: 5,
  exposure_max: 10000,
  gain: 7,
  gain_min: 0,
  gain_max: 15,
  width: 640,
  width_min: 16,
  width_max: 1024,
  height: 480,
  height_min: 8,
  height_max: 768,
  offsetX: 2,
  offsetY: 3,
};
const frame = { success: true, image: [[10, 11], [20, 21], [30, 31]], cg_position: { X: 2, Y: 3 } };
const reply = (data) => ({ ok: true, json: async () => data });
const endpoint = (device, action) => '/api/camera/' + encodeURIComponent(device) + '/' + action;

function backend() {
  const simulated = {
    devices,
    info: {
      [first]: { ...sensor },
      [second]: { ...sensor, camera_model_name: 'Basler second', camera_serial_number: 'OFFLINE-43' },
    },
    grabbing: jest.fn(camera => ({ success: true, grabbing: simulated.info[camera].isgrabbing })),
    image: jest.fn(() => frame),
  };
  global.fetch = jest.fn(async url => {
    if (url === '/api/cameras') return reply({ success: true, cameras: simulated.devices });
    const [, encodedDevice, action] = /^\/api\/camera\/([^/]+)\/([^/]+)$/.exec(url);
    const device = decodeURIComponent(encodedDevice);
    if (action === 'info') return reply({ success: true, camera_info: simulated.info[device] });
    return reply(simulated[action](device));
  });
  return simulated;
}

function drawing() {
  const pixels = { data: new Uint8ClampedArray(8) };
  const ctx = {
    createImageData: jest.fn(() => pixels),
    putImageData: jest.fn(),
    beginPath: jest.fn(),
    arc: jest.fn(),
    stroke: jest.fn(),
    moveTo: jest.fn(),
    lineTo: jest.fn(),
    clearRect: jest.fn(),
  };
  jest.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(ctx);
  return { ctx, pixels };
}

beforeEach(() => {
  fetchWithHardwareApproval.mockReset();
});

afterEach(() => {
  global.fetch = originalFetch;
  jest.useRealTimers();
  jest.restoreAllMocks();
});

test('selects the preferred camera, clears its preview on selection changes, and stops reads on unmount', async () => {
  jest.useFakeTimers();
  const simulated = backend();
  simulated.info[second].isgrabbing = 'Running';
  const { ctx } = drawing();
  const view = render(<CameraClient initialCamera={second} />);

  expect(await screen.findByText('Basler second')).toBeVisible();
  expect(screen.getByRole('combobox')).toHaveValue(second);
  expect(screen.getByRole('option', { name: 'First camera (ON)' })).toBeVisible();
  expect(screen.getByRole('option', { name: second + ' (ON)' })).toBeVisible();
  expect(screen.getByText('Waiting for image...')).toBeVisible();

  await act(async () => { jest.advanceTimersByTime(1000); });
  expect(screen.getByRole('heading', { name: 'Center of Gravity' })).toBeVisible();
  expect(ctx.putImageData).toHaveBeenCalledTimes(1);

  fireEvent.change(screen.getByRole('combobox'), { target: { value: first } });
  expect(await screen.findByText('OFFLINE-42')).toBeVisible();
  expect(screen.getByText('23.13 fps')).toBeVisible();
  expect(screen.getByText('Start grabbing to see preview')).toBeVisible();
  expect(screen.queryByRole('heading', { name: 'Center of Gravity' })).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Software Trigger' })).toBeDisabled();

  global.fetch.mockClear();
  await act(async () => { jest.advanceTimersByTime(1000); });
  expect(global.fetch).toHaveBeenCalledWith(endpoint(first, 'info'));
  expect(global.fetch).not.toHaveBeenCalledWith(endpoint(second, 'info'));
  expect(global.fetch).not.toHaveBeenCalledWith(endpoint(first, 'image'));

  view.unmount();
  global.fetch.mockClear();
  await act(async () => { jest.advanceTimersByTime(3000); });
  expect(global.fetch).not.toHaveBeenCalled();
  expect(fetchWithHardwareApproval).not.toHaveBeenCalled();
});

test('a locked panel renders its camera without allowing selection and reports missing inventory', async () => {
  backend();
  const view = render(<CameraClient lockCameraName={second} hideSelector panelTitle="Locked camera" />);
  expect(screen.getByRole('heading', { name: 'Locked camera' })).toBeVisible();
  expect(await screen.findByText('Basler second')).toBeVisible();
  expect(screen.queryByRole('combobox')).not.toBeInTheDocument();

  view.rerender(<CameraClient lockCameraName="test/camera/missing" />);
  expect(await screen.findByText('Locked camera test/camera/missing is not available')).toBeVisible();
  expect(screen.getByRole('combobox')).toBeDisabled();
  expect(global.fetch).not.toHaveBeenCalledWith(endpoint('test/camera/missing', 'info'));
});

test('reports and dismisses a failed camera list request', async () => {
  global.fetch = jest.fn().mockRejectedValue(new Error('Inventory unavailable'));
  render(<CameraClient hideSelector />);

  expect(await screen.findByText('Failed to load cameras: Inventory unavailable')).toBeVisible();
  expect(screen.getByText('No camera selected')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: '×' }));
  expect(screen.queryByText('Failed to load cameras: Inventory unavailable')).not.toBeInTheDocument();
  expect(fetchWithHardwareApproval).not.toHaveBeenCalled();
});

test('waits for start readback, reconstructs the synthetic RGB frame, triggers and clears on confirmed stop', async () => {
  jest.useFakeTimers();
  const simulated = backend();
  const { ctx, pixels } = drawing();
  simulated.grabbing.mockImplementationOnce(() => { throw new Error('Temporary read failure'); });
  fetchWithHardwareApproval.mockImplementation(async (url, options) => {
    if (url === endpoint(first, 'grabbing')) {
      simulated.info[first].isgrabbing = JSON.parse(options.body).action === 'start' ? 1 : false;
    }
    return reply({ success: true });
  });
  render(<CameraClient />);

  fireEvent.click(await screen.findByRole('button', { name: 'Start Grabbing' }));
  expect(screen.getByRole('button', { name: 'Start Grabbing' })).toBeDisabled();
  expect(screen.getByRole('button', { name: 'Software Trigger' })).toBeDisabled();
  expect(await screen.findByRole('button', { name: 'Stop Grabbing' })).toBeEnabled();

  expect(await screen.findByText('X: 2, Y: 3')).toBeVisible();
  expect(ctx.createImageData).toHaveBeenCalledWith(2, 1);
  expect(Array.from(pixels.data)).toEqual([10, 20, 30, 255, 11, 21, 31, 255]);
  expect(ctx.putImageData).toHaveBeenCalledWith(pixels, 0, 0);
  expect(ctx.arc).toHaveBeenCalledWith(2, 3, 10, 0, 2 * Math.PI);
  expect(ctx.moveTo.mock.calls).toEqual([[-13, 3], [2, -12]]);
  expect(ctx.lineTo.mock.calls).toEqual([[17, 3], [2, 18]]);

  fireEvent.click(screen.getByRole('button', { name: 'Software Trigger' }));
  await waitFor(() => expect(screen.getByRole('button', { name: 'Stop Grabbing' })).toBeEnabled());
  fireEvent.click(screen.getByRole('button', { name: 'Stop Grabbing' }));
  expect(await screen.findByText('Start grabbing to see preview')).toBeVisible();
  expect(screen.queryByRole('heading', { name: 'Center of Gravity' })).not.toBeInTheDocument();
  expect(ctx.clearRect).toHaveBeenCalledWith(0, 0, 2, 1);
  expect(fetchWithHardwareApproval.mock.calls).toEqual([
    [endpoint(first, 'grabbing'), {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action: 'start' }),
    }],
    [endpoint(first, 'trigger'), { method: 'POST', headers: { 'Content-Type': 'application/json' } }],
    [endpoint(first, 'grabbing'), {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action: 'stop' }),
    }],
  ]);
});

test.each([
  ['Start Grabbing', false, 'Start command sent, but camera still reports grabbing OFF.'],
  ['Stop Grabbing', true, 'Stop command sent, but camera still reports grabbing ON.'],
])('reports when %s is acknowledged but the camera never confirms the new state', async (action, initialState, error) => {
  jest.useFakeTimers();
  const simulated = backend();
  simulated.info[first].isgrabbing = initialState ? 'yes' : 'no';
  simulated.image.mockReturnValue({ success: false });
  fetchWithHardwareApproval.mockResolvedValue(reply({ success: true }));
  render(<CameraClient />);

  fireEvent.click(await screen.findByRole('button', { name: action }));

  expect(await screen.findByText(error, {}, { timeout: 3500 })).toBeVisible();
  expect(simulated.grabbing).toHaveBeenCalledTimes(6);
  expect(screen.getByRole('button', { name: action })).toBeEnabled();
});

test('uses the acknowledged start state when no grabbing polls return a usable readback', async () => {
  jest.useFakeTimers();
  const simulated = backend();
  simulated.grabbing.mockImplementation(() => {
    if (simulated.grabbing.mock.calls.length === 6) simulated.info[first].isgrabbing = true;
    return { success: false };
  });
  simulated.image.mockReturnValue({ success: false });
  fetchWithHardwareApproval.mockResolvedValue(reply({ success: true }));
  render(<CameraClient />);

  fireEvent.click(await screen.findByRole('button', { name: 'Start Grabbing' }));
  expect(await screen.findByRole('button', { name: 'Stop Grabbing' }, { timeout: 3500 })).toBeEnabled();
  expect(simulated.grabbing).toHaveBeenCalledTimes(6);
  expect(simulated.image).toHaveBeenCalledWith(first);
});

test.each([
  ['Start Grabbing', 'start grabbing', false],
  ['Stop Grabbing', 'stop grabbing', true],
  ['Software Trigger', 'trigger', true],
])('%s surfaces a rejected or unavailable command and re-enables controls', async (buttonName, action, grabbing) => {
  const simulated = backend();
  simulated.info[first].isgrabbing = grabbing;
  fetchWithHardwareApproval
    .mockResolvedValueOnce(reply({ success: false, error: 'Camera busy' }))
    .mockRejectedValueOnce(new Error('Transport lost'));
  render(<CameraClient />);

  const command = await screen.findByRole('button', { name: buttonName });
  fireEvent.click(command);
  expect(await screen.findByText('Camera busy')).toBeVisible();
  expect(command).toBeEnabled();

  fireEvent.click(command);
  expect(await screen.findByText('Failed to ' + action + ': Transport lost')).toBeVisible();
  expect(command).toBeEnabled();
  expect(simulated.grabbing).not.toHaveBeenCalled();
});

test.each([
  [0, 'exposure_time', 125, 251.5],
  [1, 'gain', 7, 9.5],
  [2, 'width', 640, 320],
  [3, 'height', 480, 240],
])('parameter %s sends one numeric %s update on blur and reloads readback', async (index, parameter, initial, requested) => {
  const simulated = backend();
  fetchWithHardwareApproval.mockImplementation(async (_url, options) => {
    Object.assign(simulated.info[first], JSON.parse(options.body));
    return reply({ success: true });
  });
  render(<CameraClient />);
  await screen.findByRole('heading', { name: 'Camera Controls' });
  const field = screen.getAllByRole('spinbutton')[index];
  expect(field).toHaveValue(initial);

  fireEvent.change(field, { target: { value: String(requested) } });
  expect(field).toHaveValue(requested);
  expect(fetchWithHardwareApproval).not.toHaveBeenCalled();
  fireEvent.blur(field);

  await waitFor(() => expect(global.fetch.mock.calls.filter(([url]) => url === endpoint(first, 'info'))).toHaveLength(2));
  expect(fetchWithHardwareApproval).toHaveBeenCalledWith(endpoint(first, 'parameters'), {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ [parameter]: requested }),
  });
  expect(field).toHaveValue(requested);
});

test('shows rejected parameter changes and transport failures without reporting success', async () => {
  backend();
  fetchWithHardwareApproval.mockResolvedValueOnce(reply({ success: false, error: 'Gain is locked' }))
    .mockRejectedValueOnce(new Error('Parameter transport lost'));
  render(<CameraClient />);
  await screen.findByRole('heading', { name: 'Camera Controls' });
  const gain = screen.getAllByRole('spinbutton')[1];

  fireEvent.change(gain, { target: { value: '8' } });
  fireEvent.blur(gain);
  expect(await screen.findByText('Gain is locked')).toBeVisible();
  fireEvent.change(gain, { target: { value: '10' } });
  fireEvent.blur(gain);
  expect(await screen.findByText('Failed to set parameter: Parameter transport lost')).toBeVisible();
  expect(global.fetch.mock.calls.filter(([url]) => url === endpoint(first, 'info'))).toHaveLength(1);
});

test('logs a failed info read and recovers at the next poll without assuming a missing grabbing status', async () => {
  jest.useFakeTimers();
  const simulated = backend();
  simulated.info[first].isgrabbing = null;
  const actualFetch = global.fetch.getMockImplementation();
  const readError = new Error('Read timed out');
  const log = jest.spyOn(console, 'error').mockImplementation(() => {});
  global.fetch.mockImplementation(url => {
    if (url === endpoint(first, 'info') && !log.mock.calls.length) return Promise.reject(readError);
    return actualFetch(url);
  });
  render(<CameraClient />);

  await waitFor(() => expect(log).toHaveBeenCalledWith('Failed to load camera info:', readError));
  expect(screen.queryByRole('heading', { name: 'Camera Controls' })).not.toBeInTheDocument();
  await act(async () => { jest.advanceTimersByTime(1000); });

  expect(await screen.findByText('OFFLINE-42')).toBeVisible();
  expect(screen.getByRole('button', { name: 'Software Trigger' })).toBeDisabled();
  expect(log).toHaveBeenCalledTimes(1);
});

test('keeps waiting after a failed frame and draws a later image without a centroid', async () => {
  jest.useFakeTimers();
  const simulated = backend();
  simulated.info[first].isgrabbing = true;
  const imageError = new Error('Frame read timed out');
  const log = jest.spyOn(console, 'error').mockImplementation(() => {});
  simulated.image.mockImplementationOnce(() => { throw imageError; })
    .mockReturnValue({ ...frame, cg_position: null });
  const { ctx } = drawing();
  render(<CameraClient />);
  expect(await screen.findByText('Waiting for image...')).toBeVisible();

  await act(async () => { jest.advanceTimersByTime(1000); });
  expect(log).toHaveBeenCalledTimes(1);
  expect(log).toHaveBeenCalledWith('Failed to load image:', imageError);
  expect(ctx.putImageData).not.toHaveBeenCalled();
  expect(screen.getByText('Waiting for image...')).toBeVisible();

  await act(async () => { jest.advanceTimersByTime(1000); });
  expect(ctx.putImageData).toHaveBeenCalledTimes(1);
  expect(ctx.arc).not.toHaveBeenCalled();
  expect(screen.queryByText('Waiting for image...')).not.toBeInTheDocument();
});

test('ignores a frame that finishes after the preview has unmounted', async () => {
  jest.useFakeTimers();
  const simulated = backend();
  simulated.info[first].isgrabbing = true;
  let finishFrame;
  simulated.image.mockImplementation(() => new Promise(resolve => { finishFrame = resolve; }));
  const { ctx } = drawing();
  const view = render(<CameraClient />);
  expect(await screen.findByText('Waiting for image...')).toBeVisible();

  await act(async () => { jest.advanceTimersByTime(1000); });
  expect(simulated.image).toHaveBeenCalledTimes(1);
  view.unmount();
  await act(async () => finishFrame(frame));

  expect(ctx.putImageData).not.toHaveBeenCalled();
});
