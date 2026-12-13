import { fireEvent, render, screen } from '@testing-library/react';
import DeviceBrowser from './DeviceBrowser';

jest.mock('./DeviceControl', () => ({ deviceName, deviceType }) => <output>{deviceType} {deviceName}</output>);
jest.mock('./CameraClient', () => ({ initialCamera }) => <output>camera {initialCamera}</output>);
jest.mock('./DSNetioPDUClient', () => ({ deviceNames }) => <output>netio {deviceNames.join()}</output>);
jest.mock('./DSStandaMotorsClient', () => ({ motorOverride }) => <output>motor {motorOverride.join()}</output>);
jest.mock('./LaserPointingController', () => ({ deviceName }) => <output>pointing {deviceName}</output>);
jest.mock('./ITestPSUClient', () => ({ deviceName }) => <output>power {deviceName}</output>);

const originalFetch = global.fetch;
const catalog = devices => ({ ok: true, json: async () => ({ devices }) });

afterEach(() => {
  global.fetch = originalFetch;
  jest.restoreAllMocks();
});

test.each([
  ['camera', 'Camera Client', 'camera'],
  ['netio', 'NETIO PDU', 'netio'],
  ['motor', 'Motor Client', 'motor'],
  ['laserpointing', 'Laser Pointing Controller', 'pointing'],
  ['itest', 'iTest PSU', 'power'],
  ['unknown', 'Generic Control', 'generic'],
])('routes a selected %s to the matching client and allows generic inspection', async (family, label, prefix) => {
  const name = 'example/' + family;
  global.fetch = jest.fn().mockResolvedValue(catalog([{ name, available: true, state: 'ON' }]));
  render(<DeviceBrowser />);
  expect(screen.getByText('Loading devices...')).toBeVisible();
  fireEvent.click(await screen.findByText(name));
  expect(screen.getByRole('status')).toHaveTextContent(prefix + ' ' + name);
  expect(screen.getByRole('combobox')).toHaveDisplayValue(label);
  fireEvent.change(screen.getByRole('combobox'), { target: { value: 'generic' } });
  expect(screen.getByRole('status')).toHaveTextContent('generic ' + name);
  expect(global.fetch.mock.calls).toEqual([['/api/devices?probe_state=0&include_dserver=0', { credentials: 'include' }]]);
});

test('retry clears a catalog error, and filters search class or server without probing devices', async () => {
  const report = jest.spyOn(console, 'error').mockImplementation(() => {});
  global.fetch = jest.fn()
    .mockResolvedValueOnce({ ok: false, status: 503, statusText: 'Unavailable' })
    .mockResolvedValueOnce(catalog([
      { name: 'station/one', class: 'Sensor', server: 'Host-A', available: true, state: 'FAULT' },
      { name: 'station/two', class: 'Reader', server: 'Host-B', available: false },
      { name: 'station/three', available: true },
    ])).mockResolvedValueOnce(catalog(undefined));

  render(<DeviceBrowser />);
  expect(await screen.findByText('Error: HTTP 503: Unavailable')).toBeVisible();
  expect(report).toHaveBeenCalledWith('Error fetching devices:', expect.any(Error));
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
  expect(await screen.findByText('Available Devices (2)')).toBeVisible();
  expect(screen.queryByText(/Error: HTTP/)).not.toBeInTheDocument();
  fireEvent.click(screen.getByText('station/two'));
  expect(screen.getByText('Select a device to control')).toBeVisible();

  const filter = screen.getByPlaceholderText('Filter devices...');
  fireEvent.change(filter, { target: { value: 'READER' } });
  expect(screen.getByText('Unavailable Devices (1)')).toBeVisible();
  expect(screen.getByText('Available Devices (0)')).toBeVisible();
  fireEvent.change(filter, { target: { value: 'host-a' } });
  expect(screen.getByText('Available Devices (1)')).toBeVisible();
  expect(screen.queryByText('station/two')).not.toBeInTheDocument();
  expect(global.fetch).toHaveBeenCalledTimes(2);
  fireEvent.click(screen.getByRole('button', { name: /Refresh/ }));
  expect(await screen.findByText('Available Devices (0)')).toBeVisible();
  expect(global.fetch).toHaveBeenCalledTimes(3);
});
