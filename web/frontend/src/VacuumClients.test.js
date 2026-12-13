import { act, fireEvent, render, screen, within } from '@testing-library/react';
import Plotly from 'plotly.js-dist';
import VacuumClients from './VacuumClients';

const discovery = '/api/psp/devices?probe_state=1';
const first = 'test/general/PSP A';
const second = 'test/general/PSP B';
const pressure = 'vacuum/pressure/measurement';
const reference = 'vacuum/reference/measurement';
const bad = 'vacuum/malformed/measurement';
const now = new Date('2026-02-11T08:00:00Z');
const originalFetch = global.fetch;

const response = (payload, status = 200) => ({ ok: status < 400, status, json: async () => payload });
const deviceList = [{ name: first, state: 'ON' }, { name: second }];
const history = (overrides = {}) => ({
  success: true,
  sample_count: 7,
  series: {
    [reference]: [{ value: 0.0002, ts: 5 }],
    [pressure]: [
      { value: -0.00005, ts: 5, recv_ts: 10 },
      { value: 0, ts: 13, recv_ts: 0 },
      { value: 'bad', ts: 14 },
      { value: 0.0002, ts: -1 },
    ],
    [bad]: 'not a series',
    'vacuum/pressure/state': [{ value: 1, ts: 5 }],
  },
  latest_by_channel: {
    [reference]: { value: 'not numeric', ts: NaN },
    [pressure]: { value: -0.00005, recv_ts: 10 },
  },
  ...overrides,
});

function routeFetch(devices, readings) {
  global.fetch.mockImplementation(url => {
    if (url === discovery) return devices();
    if (url.includes('/group/vacuum/history?')) return readings();
    throw new Error(`Unexpected request: ${url}`);
  });
}

function historyRequests() {
  return global.fetch.mock.calls.filter(([url]) => url.includes('/group/vacuum/history?'));
}

function historyUrl(device, seconds) {
  return `/api/psp/device/${encodeURIComponent(device)}/group/vacuum/history?seconds=${seconds}&limit=4000`;
}

async function settleRequests() {
  await act(async () => { await Promise.allSettled(global.fetch.mock.results.map(({ value }) => value)); });
}

async function advance(ms) {
  await act(async () => { jest.advanceTimersByTime(ms); });
}

beforeEach(() => {
  jest.useFakeTimers();
  jest.setSystemTime(now);
  global.fetch = jest.fn();
  routeFetch(() => Promise.resolve(response({ devices: deviceList })), () => Promise.resolve(response(history())));
  jest.spyOn(Plotly, 'react');
});

afterEach(() => {
  jest.restoreAllMocks();
  jest.useRealTimers();
  global.fetch = originalFetch;
});

test('discovers devices on mount, keeps a valid selection during refresh, and only loads history on request', async () => {
  let completeDiscovery;
  const pending = new Promise(resolve => { completeDiscovery = resolve; });
  global.fetch.mockReturnValueOnce(pending);
  render(<VacuumClients />);
  expect(screen.getByRole('heading', { name: 'Vacuum Real-time Monitoring' })).toBeVisible();
  const refresh = screen.getByRole('button', { name: 'Refresh Devices' });
  const load = screen.getByRole('button', { name: 'Load Vacuum' });
  const select = screen.getByRole('combobox');
  expect(refresh).toBeDisabled();
  expect(select).toBeDisabled();
  expect(load).toBeDisabled();

  await act(async () => { completeDiscovery(response({ devices: deviceList })); });
  expect(global.fetch).toHaveBeenCalledWith(discovery, { credentials: 'include' });
  expect(select).toHaveValue(first);
  expect(screen.getByRole('option', { name: `${second} (UNKNOWN)` })).toBeInTheDocument();
  fireEvent.change(select, { target: { value: second } });
  fireEvent.click(refresh);
  await settleRequests();
  expect(select).toHaveValue(second);
  expect(historyRequests()).toHaveLength(0);

  fireEvent.click(load);
  await settleRequests();
  expect(screen.getByText(second, { selector: '.vacuum-meta span' })).toBeInTheDocument();
  expect(historyRequests()).toContainEqual([historyUrl(second, 4), { credentials: 'include' }]);
  expect(historyRequests().every(([url]) => url.includes(encodeURIComponent(second)))).toBe(true);

  const requestsBeforeRefresh = historyRequests().length;
  global.fetch.mockResolvedValueOnce(response({ devices: [{ name: first, state: 'ON' }] }));
  fireEvent.click(refresh);
  await settleRequests();
  expect(select).toHaveValue(first);
  expect(screen.getByText(second, { selector: '.vacuum-meta span' })).toBeVisible();
  expect(historyRequests()).toHaveLength(requestsBeforeRefresh);
});

test('covers discovery HTTP errors, empty inventories, and recovery after a manual refresh', async () => {
  global.fetch.mockResolvedValueOnce(response({}, 503))
    .mockResolvedValueOnce(response({ devices: null }))
    .mockResolvedValueOnce(response({ devices: deviceList }));
  render(<VacuumClients />);
  expect(await screen.findByText('PSP devices request failed (503)')).toBeVisible();
  expect(screen.getByText(/No `DS_PSP` devices found/)).toBeVisible();
  expect(screen.getByRole('button', { name: 'Load Vacuum' })).toBeDisabled();
  const refresh = screen.getByRole('button', { name: 'Refresh Devices' });
  fireEvent.click(refresh);
  await settleRequests();
  expect(screen.queryByText('PSP devices request failed (503)')).not.toBeInTheDocument();
  expect(screen.getByRole('combobox')).toBeDisabled();
  fireEvent.click(refresh);
  expect(await screen.findByRole('option', { name: `${first} (ON)` })).toBeInTheDocument();
  expect(screen.queryByText(/No `DS_PSP` devices found/)).not.toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Load Vacuum' })).toBeEnabled();
});

test('plots sorted measurement traces with finite log magnitudes and renders latest valid values', async () => {
  render(<VacuumClients />);
  await screen.findByRole('option', { name: `${first} (ON)` });
  const started = new Date();
  fireEvent.click(screen.getByRole('button', { name: 'Load Vacuum' }));
  const row = await screen.findByRole('row', { name: new RegExp(pressure) });
  expect(within(row).getByText('5.000000e-5')).toBeVisible();
  const missing = screen.getByRole('row', { name: new RegExp(reference) });
  expect(within(missing).getAllByText('n/a')).toHaveLength(2);
  expect(screen.getByText('7', { selector: '.vacuum-meta span' })).toBeVisible();

  const [node, traces, layout, config] = Plotly.react.mock.lastCall;
  expect(node).toHaveClass('vacuum-plot');
  expect(traces.map(trace => trace.name)).toEqual([bad, pressure, reference]);
  expect(traces[0]).toMatchObject({ mode: 'markers', x: [], y: [], customdata: [] });
  expect(traces[1]).toMatchObject({
    mode: 'lines+markers',
    x: [new Date(10000), new Date(13000)],
    y: [0.00005, 1e-12],
    customdata: [[-0.00005], [0]],
  });
  expect(traces[2]).toMatchObject({ mode: 'markers', x: [new Date(5000)], y: [0.0002] });
  expect(layout.yaxis).toMatchObject({ type: 'log', range: [-10, -2] });
  expect(layout.xaxis).toMatchObject({ type: 'date', range: [started, new Date(started.getTime() + 1800000)] });
  expect(config).toMatchObject({ responsive: true, displaylogo: false });

  const showPressure = screen.getByRole('checkbox', { name: pressure });
  fireEvent.click(showPressure);
  expect(screen.queryByRole('row', { name: new RegExp(pressure) })).not.toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: 'Refresh Data' }));
  await settleRequests();
  expect(showPressure).not.toBeChecked();
  expect(Plotly.react.mock.lastCall[1].map(trace => trace.name)).toEqual([bad, reference]);
  fireEvent.click(showPressure);
  expect(screen.getByRole('row', { name: new RegExp(pressure) })).toBeVisible();
});

test('polling obeys the minimum interval, suspends when switched off, and stops on unmount', async () => {
  const { unmount } = render(<VacuumClients />);
  await screen.findByRole('option', { name: `${first} (ON)` });
  fireEvent.click(screen.getByRole('button', { name: 'Load Vacuum' }));
  await settleRequests();
  const polling = screen.getByRole('checkbox', { name: 'Auto refresh' });
  const period = screen.getByRole('spinbutton', { name: 'every s' });
  expect(polling).toBeChecked();
  expect(period).toHaveValue(2);

  fireEvent.change(period, { target: { value: '0.1' } });
  await settleRequests();
  const before = historyRequests().length;
  await advance(499);
  expect(historyRequests()).toHaveLength(before);
  await advance(1);
  expect(historyRequests()).toHaveLength(before + 1);

  fireEvent.click(polling);
  await settleRequests();
  const paused = historyRequests().length;
  await advance(5000);
  expect(historyRequests()).toHaveLength(paused);
  fireEvent.click(screen.getByRole('button', { name: 'Refresh Data' }));
  await settleRequests();
  expect(historyRequests()).toHaveLength(paused + 1);

  fireEvent.click(polling);
  await settleRequests();
  const active = historyRequests().length;
  await advance(500);
  expect(historyRequests()).toHaveLength(active + 1);
  unmount();
  await advance(10000);
  expect(historyRequests()).toHaveLength(active + 1);
});

test('window changes replot and use a rolling history after the selected period elapses', async () => {
  render(<VacuumClients />);
  await screen.findByRole('option', { name: `${first} (ON)` });
  const started = new Date();
  fireEvent.click(screen.getByRole('button', { name: 'Load Vacuum' }));
  await settleRequests();
  fireEvent.click(screen.getByRole('checkbox', { name: 'Auto refresh' }));
  await settleRequests();
  fireEvent.change(screen.getByRole('spinbutton', { name: 'window min' }), { target: { value: '5' } });
  await settleRequests();
  expect(Plotly.react.mock.lastCall[2]).toMatchObject({
    title: 'Vacuum signals (5 min window)',
    xaxis: { range: [started, new Date(started.getTime() + 300000)] },
  });

  jest.setSystemTime(new Date(started.getTime() + 420000));
  fireEvent.click(screen.getByRole('button', { name: 'Refresh Data' }));
  await settleRequests();
  expect(historyRequests().at(-1)).toEqual([historyUrl(first, 303), { credentials: 'include' }]);
  expect(Plotly.react.mock.lastCall[2].xaxis.range).toEqual([
    new Date(started.getTime() + 120000), new Date(started.getTime() + 420000),
  ]);
});

test.each([
  [200, { success: false, error: 'History snapshot is stale' }, 'History snapshot is stale'],
  [502, { success: false }, 'PSP history failed (502)'],
])('keeps prior measurements visible on data failure (HTTP %s) and clears the error after retry', async (status, payload, message) => {
  render(<VacuumClients />);
  await screen.findByRole('option', { name: `${first} (ON)` });
  fireEvent.click(screen.getByRole('button', { name: 'Load Vacuum' }));
  await screen.findByRole('row', { name: new RegExp(pressure) });

  let completeHistory;
  global.fetch.mockReturnValueOnce(new Promise(resolve => { completeHistory = resolve; }));
  const refresh = screen.getByRole('button', { name: 'Refresh Data' });
  fireEvent.click(refresh);
  expect(refresh).toBeDisabled();
  await act(async () => { completeHistory(response(payload, status)); });
  expect(screen.getByText(message)).toBeVisible();
  expect(screen.getByRole('row', { name: new RegExp(pressure) })).toBeVisible();
  expect(refresh).toBeEnabled();

  global.fetch.mockResolvedValueOnce(response({ success: true, series: null, latest_by_channel: null }));
  fireEvent.click(refresh);
  expect(await screen.findByText('No vacuum channels yet.')).toBeVisible();
  expect(screen.getByRole('row', { name: 'No values yet.' })).toBeVisible();
  expect(screen.queryByText(message)).not.toBeInTheDocument();
});

test('keeps the user zoom across new data and releases the plot when leaving the page', async () => {
  const on = jest.fn();
  const removeListener = jest.fn();
  jest.spyOn(Plotly, 'purge');
  Plotly.react.mockImplementation(node => {
    node.on = on;
    node.removeListener = removeListener;
    return Promise.resolve(node);
  });

  const { unmount } = render(<VacuumClients />);
  await screen.findByRole('option', { name: `${first} (ON)` });
  expect(Plotly.react).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: 'Load Vacuum' }));
  await settleRequests();
  expect(on).toHaveBeenCalledTimes(1);
  const [[event, relayout]] = on.mock.calls;
  const [[node, , initialLayout]] = Plotly.react.mock.calls;
  expect(event).toBe('plotly_relayout');
  relayout({ 'yaxis.range[0]': -8, 'yaxis.range[1]': -4 });
  relayout(null);
  relayout({ 'yaxis.range[0]': -7 });
  await advance(2000);
  expect(Plotly.react.mock.lastCall[2].yaxis.range).toEqual([-8, -4]);
  relayout({ 'yaxis.autorange': true });
  await advance(2000);
  expect(Plotly.react.mock.lastCall[2].yaxis.range).toEqual(initialLayout.yaxis.range);
  expect(on).toHaveBeenCalledTimes(1);
  expect(Plotly.purge).not.toHaveBeenCalled();
  unmount();
  expect(removeListener).toHaveBeenCalledWith(event, relayout);
  expect(Plotly.purge).toHaveBeenCalledTimes(1);
  expect(Plotly.purge).toHaveBeenCalledWith(node);
});
