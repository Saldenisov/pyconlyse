import React from 'react';
import { act, fireEvent, render, screen } from '@testing-library/react';
import CamerasClients from './CamerasClients';
import { fetchWithHardwareApproval } from './api/csrfRequest';

jest.mock('./api/csrfRequest', () => ({ fetchWithHardwareApproval: jest.fn() }));
jest.mock('./components/AcquisitionVideo', () => function OfflineVideo() {
  return <h2>Acquisition video</h2>;
});
jest.mock('./components/CameraClient', () => function OfflineCamera({ lockCameraName, hideSelector, panelTitle }) {
  return <section aria-label={panelTitle} data-camera={lockCameraName} data-selector-hidden={hideSelector} />;
});

const originalFetch = global.fetch;
const alpha = { name: 'lab/camera/alpha', class: 'DS_Basler_camera' };
const zeta = { name: 'lab/camera/zeta', model_name: 'Basler acA' };
const offline = { name: 'lab/basler/parked', available: false };
const other = { name: 'lab/camera/streak', class: 'Hamamatsu' };
const reply = (data, status = 200) => ({ ok: status < 400, status, json: async () => data });
const choose = (camera) => screen.getByRole('checkbox', { name: camera.name });
const panel = (camera) => screen.getByRole('region', { name: camera.name });

beforeEach(() => {
  global.fetch = jest.fn();
  fetchWithHardwareApproval.mockReset();
});

afterEach(() => {
  global.fetch = originalFetch;
});

test('lists sorted Basler choices and refreshes loaded panels while preserving surviving selections', async () => {
  let loadInitial;
  global.fetch.mockImplementationOnce(() => new Promise(resolve => { loadInitial = resolve; }));
  global.fetch.mockResolvedValueOnce(reply({ cameras: [
    alpha, { ...zeta, available: false, state: 'OFF', error: 'Controller disconnected' }, other,
  ] }));
  render(<CamerasClients />);

  expect(screen.getByRole('heading', { name: 'Basler Cameras' })).toBeVisible();
  expect(screen.getByRole('heading', { name: 'Acquisition video' })).toBeVisible();
  expect(screen.getByText('Loading camera devices...')).toBeVisible();
  expect(global.fetch).toHaveBeenCalledWith('/api/cameras', { credentials: 'include' });
  loadInitial(reply({ cameras: [zeta, offline, null, other, alpha] }));

  await screen.findByRole('heading', { name: 'Choose Cameras' });
  expect(screen.getAllByRole('checkbox')).toEqual([choose(alpha), choose(zeta)]);
  expect(screen.getByText('lab/basler/parked (UNKNOWN)')).toHaveAttribute('title', 'Not reachable');
  expect(screen.getByRole('button', { name: 'Load Selected (0)' })).toBeDisabled();

  fireEvent.click(choose(zeta));
  fireEvent.click(choose(alpha));
  fireEvent.click(choose(zeta));
  expect(choose(alpha)).toBeChecked();
  expect(choose(zeta)).not.toBeChecked();
  fireEvent.click(screen.getByRole('button', { name: 'Clear' }));
  expect(screen.getByRole('button', { name: 'Load Selected (0)' })).toBeDisabled();
  fireEvent.click(screen.getByRole('button', { name: 'Select All' }));
  fireEvent.click(screen.getByRole('button', { name: 'Load Selected (2)' }));
  const originalPanel = panel(alpha);
  expect(originalPanel).toHaveAttribute('data-camera', alpha.name);
  expect(originalPanel).toHaveAttribute('data-selector-hidden', 'true');
  expect(panel(zeta)).toBeVisible();

  fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));
  expect(await screen.findByText('lab/camera/zeta (OFF)')).toHaveAttribute('title', 'Controller disconnected');
  expect(choose(alpha)).toBeChecked();
  expect(screen.getByRole('button', { name: 'Load Selected (1)' })).toBeEnabled();
  expect(screen.queryByRole('checkbox', { name: zeta.name })).not.toBeInTheDocument();
  expect(screen.queryByRole('region', { name: zeta.name })).not.toBeInTheDocument();
  expect(panel(alpha)).toBeVisible();
  expect(global.fetch).toHaveBeenCalledTimes(2);
  expect(fetchWithHardwareApproval).not.toHaveBeenCalled();
});

test.each([
  [{ cameras: [{ ...offline, state: 'FAULT' }, other] }, 'lab/basler/parked (FAULT)'],
  [{}, null],
])('reports when no Basler cameras can be loaded (%j)', async (payload, offlineLabel) => {
  global.fetch.mockResolvedValue(reply(payload));
  render(<CamerasClients />);

  expect(await screen.findByText(/No .DS_Basler_camera. devices found/)).toBeVisible();
  expect(screen.queryByRole('heading', { name: 'Choose Cameras' })).not.toBeInTheDocument();
  expect(screen.queryAllByRole('listitem').map(item => item.textContent)).toEqual(offlineLabel ? [offlineLabel] : []);
});

test('a failed catalog refresh removes stale controls and shows the HTTP failure', async () => {
  global.fetch.mockResolvedValueOnce(reply({ cameras: [alpha] })).mockResolvedValueOnce(reply({}, 503));
  render(<CamerasClients />);

  fireEvent.click(await screen.findByRole('checkbox', { name: alpha.name }));
  fireEvent.click(screen.getByRole('button', { name: 'Load Selected (1)' }));
  expect(panel(alpha)).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));

  expect(await screen.findByText('Camera list failed (503)')).toBeVisible();
  expect(screen.queryByRole('region', { name: alpha.name })).not.toBeInTheDocument();
  expect(screen.queryByText('Loading camera devices...')).not.toBeInTheDocument();
});

test('initial inventory failure exposes the HTTP status without a camera panel', async () => {
  global.fetch.mockResolvedValue(reply({}, 502));
  render(<CamerasClients />);

  expect(await screen.findByText('Camera list failed (502)')).toBeVisible();
  expect(screen.queryByRole('button', { name: /Load Selected/ })).not.toBeInTheDocument();
});

test('a late inventory response cannot render panels after unmount', async () => {
  let complete;
  global.fetch.mockImplementation(() => new Promise(resolve => { complete = resolve; }));
  const view = render(<CamerasClients />);

  view.unmount();
  await act(async () => complete(reply({ cameras: [alpha] })));

  expect(screen.queryByRole('checkbox')).not.toBeInTheDocument();
  expect(fetchWithHardwareApproval).not.toHaveBeenCalled();
});

test('starts and stops only loaded panels and disables bulk actions until completion', async () => {
  let finishStart;
  global.fetch.mockResolvedValue(reply({ cameras: [alpha, zeta] }));
  fetchWithHardwareApproval.mockImplementationOnce(() => new Promise(resolve => { finishStart = resolve; }))
    .mockResolvedValueOnce(reply({ success: true }));
  render(<CamerasClients />);

  fireEvent.click(await screen.findByRole('checkbox', { name: zeta.name }));
  fireEvent.click(screen.getByRole('button', { name: 'Load Selected (1)' }));
  fireEvent.click(screen.getByRole('button', { name: 'Select All' }));

  const start = screen.getByRole('button', { name: 'Start All Loaded' });
  const stop = screen.getByRole('button', { name: 'Stop All Loaded' });
  fireEvent.click(start);
  expect(start).toBeDisabled();
  expect(stop).toBeDisabled();
  expect(fetchWithHardwareApproval).toHaveBeenCalledTimes(1);

  finishStart(reply({ success: true }));
  expect(await screen.findByText('All 1 loaded cameras started.')).toBeVisible();
  expect(stop).toBeEnabled();
  fireEvent.click(stop);
  expect(await screen.findByText('All 1 loaded cameras stopped.')).toBeVisible();
  expect(fetchWithHardwareApproval.mock.calls).toEqual(['start', 'stop'].map(action => [
    '/api/camera/lab%2Fcamera%2Fzeta/grabbing', {
      method: 'POST', credentials: 'include', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ action }),
    },
  ]));
});

test.each(['Start', 'Stop'])('reports each failure during bulk %s', async (action) => {
  global.fetch.mockResolvedValue(reply({ cameras: [alpha, zeta, offline].map(camera => ({ ...camera, available: true })) }));
  fetchWithHardwareApproval.mockResolvedValueOnce(reply({ success: false, error: 'Busy' }))
    .mockResolvedValueOnce(reply({ success: false }, 503))
    .mockResolvedValueOnce(reply({ success: true }));
  render(<CamerasClients />);

  fireEvent.click(await screen.findByRole('button', { name: 'Select All' }));
  fireEvent.click(screen.getByRole('button', { name: 'Load Selected (3)' }));
  fireEvent.click(screen.getByRole('button', { name: action + ' All Loaded' }));

  expect(await screen.findByText(
    'Bulk ' + action.toLowerCase() + ' finished with errors. lab/basler/parked: Busy; lab/camera/alpha: HTTP 503'
  )).toBeVisible();
  expect(fetchWithHardwareApproval).toHaveBeenCalledTimes(3);
});
