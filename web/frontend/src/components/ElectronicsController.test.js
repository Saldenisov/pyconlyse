import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { fetchWithHardwareApproval } from '../api/csrfRequest';
import ElectronicsController from './ElectronicsController';

jest.mock('../api/csrfRequest', () => ({ fetchWithHardwareApproval: jest.fn() }));

const originalFetch = global.fetch;
const keysight = { name: 'synthetic/generator/key', class: 'DS_KEYSIGHT' };
const delayGenerator = { name: 'synthetic/timing/dg645', class: 'DelayGenerator' };
const pdu = 'synthetic/power/pdu';

const keyValues = {
  idn: 'Synthetic Keysight identity',
  hardware_connection_state: 'connected',
  initialization_state: 'configured',
  hardware_lifecycle_status: 'Configuration verified',
  waveform: 'SIN',
  frequency_hz: 100,
  amplitude_vpp: 2,
  offset_v: 0.1,
  output_enabled: 0,
  burst_enabled: 0,
};
const delayValues = {
  idn: 'Synthetic DG645 identity',
  active_backend: 'fixture-backend',
  trigger_source: 0,
  trigger_rate_hz: 5,
  burst_enabled: 1,
  burst_count: 4,
  burst_period_s: 0.02,
  delays_json: JSON.stringify({ A: 'T0 + 1e-6 s' }),
};
const powerProperties = {
  power_dependency_device: [pdu],
  power_dependency_output_id: ['3'],
  friendly_name: ['Synthetic delay generator'],
  driver_backend: ['configured backend'],
};

const json = (payload, ok = true) => ({ ok, json: async () => payload });
const devicePath = (name, suffix) => '/api/device/' + encodeURIComponent(name) + '/' + suffix;

function mount(device) {
  return render(
    <MemoryRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
      <ElectronicsController device={device} />
    </MemoryRouter>
  );
}

function readbacks(device, overrides = {}) {
  const snapshot = {
    state: 'ON',
    status: 'Synthetic status',
    properties: {},
    values: { ...keyValues },
    outputs: { ids: [7, 3], states: [0, 1], names: ['Other output', 'Instrument'] },
    replies: {},
    ...overrides,
  };
  global.fetch.mockImplementation(async (url, options) => {
    if (options?.method || options?.credentials !== 'include') {
      throw new Error('Unexpected non-read request');
    }
    const pduPrefix = devicePath(pdu, 'attribute/');
    if (url.startsWith(pduPrefix)) {
      const field = url.slice(pduPrefix.length);
      return snapshot.replies['pdu/' + field] || json({ value: snapshot.outputs[field] });
    }
    const prefix = devicePath(device.name, '');
    if (!url.startsWith(prefix)) throw new Error('Unexpected device read');
    const endpoint = url.slice(prefix.length);
    if (snapshot.replies[endpoint]) return snapshot.replies[endpoint];
    if (endpoint === 'summary') return json({ device_info: { state: snapshot.state, status: snapshot.status } });
    if (endpoint === 'properties') return json(snapshot.properties);
    if (!endpoint.startsWith('attribute/')) throw new Error('Unexpected device read');
    const key = decodeURIComponent(endpoint.slice('attribute/'.length));
    return json({ value: snapshot.values[key] });
  });
  return snapshot;
}

function expectMutation(device, endpoint, body) {
  expect(fetchWithHardwareApproval).toHaveBeenLastCalledWith(devicePath(device.name, endpoint), {
    method: 'POST',
    credentials: 'include',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
}

beforeEach(() => {
  global.fetch = jest.fn();
  fetchWithHardwareApproval.mockReset();
  fetchWithHardwareApproval.mockRejectedValue(new Error('Unscripted fixture mutation'));
});

afterEach(() => {
  global.fetch = originalFetch;
  jest.useRealTimers();
});

test('powered-off DG645 stays passive and skips identity and control reads', async () => {
  readbacks(delayGenerator, {
    state: 'OFF',
    properties: powerProperties,
    values: { ...delayValues, active_backend: undefined },
    outputs: { ids: [7, 3], states: [1, 0], names: ['Other output', 'DG645'] },
  });
  mount(delayGenerator);

  expect(await screen.findByText('Readback refreshed.')).toBeVisible();
  expect(screen.getByText('POWER OFF')).toBeVisible();
  expect(screen.getByText('OFF · output 3')).toBeVisible();
  expect(screen.getByText('Synthetic delay generator')).toBeVisible();
  expect(screen.getByText('configured backend')).toBeVisible();
  expect(screen.getByRole('link', { name: 'Open PDU controls' })).toHaveAttribute('href', '/pdu-clients');
  expect(screen.getByRole('button', { name: 'Initialize device' })).toBeDisabled();
  expect(screen.getByRole('combobox', { name: 'Trigger source' })).toBeDisabled();
  expect(screen.getByRole('button', { name: 'Set delay' })).toBeDisabled();
  expect(global.fetch).toHaveBeenCalledWith(devicePath(pdu, 'attribute/ids'), { credentials: 'include' });
  expect(global.fetch).not.toHaveBeenCalledWith(devicePath(delayGenerator.name, 'attribute/idn'), expect.anything());
  expect(global.fetch).not.toHaveBeenCalledWith(devicePath(delayGenerator.name, 'attribute/delays_json'), expect.anything());
  expect(fetchWithHardwareApproval).not.toHaveBeenCalled();
});

test.each([
  { label: 'missing output', outputs: { ids: [7], states: [1], names: ['Other'] }, replies: {} },
  {
    label: 'PDU read failure',
    outputs: { ids: [3], states: [1], names: ['DG645'] },
    replies: { 'pdu/states': json({ error: 'PDU transport unavailable' }, false) },
  },
])('DG645 shows unknown dependency state after $label without enabling initialization', async ({ outputs, replies }) => {
  readbacks(delayGenerator, { state: 'FAULT', properties: powerProperties, outputs, replies, values: delayValues });
  mount(delayGenerator);

  expect(await screen.findByText('Readback refreshed.')).toBeVisible();
  expect(screen.getByText('unknown · output 3')).toBeVisible();
  expect(screen.getByText('FAULT')).toBeVisible();
  expect(screen.getByText('Synthetic DG645 identity')).toBeVisible();
  expect(screen.getByRole('button', { name: 'Initialize device' })).toBeDisabled();
  expect(global.fetch).not.toHaveBeenCalledWith(devicePath(delayGenerator.name, 'attribute/trigger_source'), expect.anything());
  expect(fetchWithHardwareApproval).not.toHaveBeenCalled();
});

test('initialized DG645 renders delay readback and dispatches numeric controls and a relative delay', async () => {
  readbacks(delayGenerator, { properties: {
    ...powerProperties, power_dependency_output_id: 3, power_dependency_device: pdu,
  }, values: { ...delayValues } });
  fetchWithHardwareApproval
    .mockResolvedValueOnce(json({ value: 2 }))
    .mockResolvedValueOnce(json({ value: 0 }))
    .mockResolvedValueOnce(json({ result: 'accepted' }));
  mount(delayGenerator);

  expect(await screen.findByText('T0 + 1e-6 s')).toBeVisible();
  expect(screen.getByText('ON · output 3')).toBeVisible();
  expect(screen.getByText('fixture-backend')).toBeVisible();

  fireEvent.change(screen.getByRole('combobox', { name: 'Trigger source' }), { target: { value: '2' } });
  fireEvent.click(screen.getAllByRole('button', { name: 'Set', exact: true })[0]);
  expect(await screen.findByText('Set Trigger source applied; readback 2.')).toBeVisible();
  expectMutation(delayGenerator, 'attribute/trigger_source', { value: 2 });

  fireEvent.click(screen.getByRole('button', { name: 'Disable', exact: true }));
  expect(await screen.findByText('Burst mode applied; readback 0.')).toBeVisible();
  expectMutation(delayGenerator, 'attribute/burst_enabled', { value: 0 });

  fireEvent.change(screen.getByRole('combobox', { name: 'Channel' }), { target: { value: 'D' } });
  fireEvent.change(screen.getByRole('combobox', { name: 'Reference' }), { target: { value: 'B' } });
  fireEvent.change(screen.getByRole('spinbutton', { name: 'Delay (s)' }), { target: { value: '0.0000025' } });
  fireEvent.click(screen.getByRole('button', { name: 'Set delay' }));

  expect(await screen.findByText('Set delay D: accepted')).toBeVisible();
  await waitFor(() => expect(screen.getByRole('button', { name: 'Set delay' })).toBeEnabled());
  expectMutation(delayGenerator, 'command/set_delay', { args: 'D,B,0.0000025' });
});

test('missing DG645 table shows the compatibility note and malformed table preserves other controls', async () => {
  const snapshot = readbacks(delayGenerator, { properties: powerProperties, values: { ...delayValues, delays_json: '' } });
  mount(delayGenerator);

  expect(await screen.findByText(/enable the passive A–H delay readback table/)).toBeVisible();
  snapshot.values.delays_json = '{invalid';
  snapshot.values.trigger_rate_hz = 17;
  fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));

  await waitFor(() => expect(screen.getByRole('spinbutton', { name: 'Internal rate (Hz)' })).toHaveValue(17));
  expect(screen.getByRole('spinbutton', { name: 'Internal rate (Hz)' })).toBeEnabled();
  expect(screen.queryByText('T0 + 1e-6 s')).not.toBeInTheDocument();
  expect(screen.queryByText(/enable the passive A–H delay readback table/)).not.toBeInTheDocument();
  expect(fetchWithHardwareApproval).not.toHaveBeenCalled();
});

test('Keysight locks writes before initialization and after release', async () => {
  const snapshot = readbacks(keysight, { state: 'OFF' });
  let finishInitialization;
  fetchWithHardwareApproval
    .mockImplementationOnce(() => new Promise(resolve => { finishInitialization = resolve; }))
    .mockImplementationOnce(async () => {
      snapshot.state = 'OFF';
      return json({ result: null });
    });
  mount(keysight);

  expect(await screen.findByText('Readback refreshed.')).toBeVisible();
  expect(screen.getByText('Configuration verified')).toBeVisible();
  expect(screen.getByRole('button', { name: 'Turn on' })).toBeDisabled();
  const initialize = screen.getByRole('button', { name: 'Initialize device' });
  fireEvent.click(initialize);
  expect(initialize).toBeDisabled();
  expect(screen.getByText('Initialize device…')).toBeVisible();
  expectMutation(keysight, 'command/turn_on', {});

  snapshot.state = 'ON';
  finishInitialization(json({ result: null }));
  expect(await screen.findByText('Initialize device completed.')).toBeVisible();
  await waitFor(() => expect(screen.getByRole('button', { name: 'Turn on' })).toBeEnabled());

  fireEvent.click(screen.getByRole('button', { name: 'Release device' }));
  expect(await screen.findByText('Release device completed.')).toBeVisible();
  expect(screen.getByRole('button', { name: 'Turn on' })).toBeDisabled();
  expect(screen.getByRole('button', { name: 'Release device' })).toBeDisabled();
  expectMutation(keysight, 'command/turn_off', {});
});

test('Keysight writes local values and displays authoritative readback', async () => {
  readbacks(keysight);
  fetchWithHardwareApproval
    .mockResolvedValueOnce(json({ value: 1 }))
    .mockResolvedValueOnce(json({ value: 0 }))
    .mockResolvedValueOnce(json({ value: 'SQU' }))
    .mockResolvedValueOnce(json({ value: 124.8 }))
    .mockResolvedValueOnce(json({ value: 1 }))
    .mockResolvedValueOnce(json({ value: 0 }));
  mount(keysight);

  expect(await screen.findByText('Readback refreshed.')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Turn on' }));
  expect(await screen.findByText('Output applied; readback 1.')).toBeVisible();
  expectMutation(keysight, 'attribute/output_enabled', { value: 1 });

  fireEvent.click(screen.getByRole('button', { name: 'Turn off' }));
  expect(await screen.findByText('Output applied; readback 0.')).toBeVisible();
  expectMutation(keysight, 'attribute/output_enabled', { value: 0 });

  fireEvent.change(screen.getByRole('combobox', { name: 'Function' }), { target: { value: 'SQU' } });
  fireEvent.click(screen.getAllByRole('button', { name: 'Set', exact: true })[0]);
  expect(await screen.findByText('Set Function applied; readback SQU.')).toBeVisible();
  expectMutation(keysight, 'attribute/waveform', { value: 'SQU' });

  fireEvent.change(screen.getByRole('spinbutton', { name: 'Frequency (Hz)' }), { target: { value: '125' } });
  fireEvent.click(screen.getAllByRole('button', { name: 'Set', exact: true })[1]);
  expect(await screen.findByText('Set Frequency (Hz) applied; readback 124.8.')).toBeVisible();
  expect(screen.getByRole('spinbutton', { name: 'Frequency (Hz)' })).toHaveValue(124.8);
  expectMutation(keysight, 'attribute/frequency_hz', { value: 125 });

  fireEvent.click(screen.getByRole('button', { name: 'Enable', exact: true }));
  expect(await screen.findByText('Burst mode applied; readback 1.')).toBeVisible();
  expectMutation(keysight, 'attribute/burst_enabled', { value: 1 });
  fireEvent.click(screen.getByRole('button', { name: 'Disable', exact: true }));
  expect(await screen.findByText('Burst mode applied; readback 0.')).toBeVisible();
  expectMutation(keysight, 'attribute/burst_enabled', { value: 0 });
});

test('invalid HTTP and control replies leave readbacks intact and permit retry', async () => {
  const snapshot = readbacks(keysight, { replies: { summary: { ok: false, json: async () => { throw new Error('Invalid JSON'); } } } });
  mount(keysight);

  expect(await screen.findByText('Device summary failed')).toBeVisible();
  expect(screen.getByRole('button', { name: 'Turn on' })).toBeDisabled();
  delete snapshot.replies.summary;
  snapshot.replies['attribute/offset_v'] = json({ success: false, error: 'Attribute retired' });
  fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));
  expect(await screen.findByText('Readback refreshed.')).toBeVisible();
  expect(screen.queryByText('Device summary failed')).not.toBeInTheDocument();
  expect(screen.getByRole('spinbutton', { name: 'Offset (V)' })).toHaveValue(null);

  fetchWithHardwareApproval
    .mockResolvedValueOnce(json({ success: false, error: 'Approval rejected by fixture' }))
    .mockResolvedValueOnce(json({}, false));
  const output = screen.getByRole('button', { name: 'Turn on' });
  fireEvent.click(output);
  expect(await screen.findByText('Approval rejected by fixture')).toBeVisible();
  expect(output).toBeEnabled();
  fireEvent.click(screen.getByRole('button', { name: 'Release device' }));
  expect(await screen.findByText('Release device failed')).toBeVisible();
  expect(screen.getByRole('button', { name: 'Release device' })).toBeEnabled();
  expect(screen.getByRole('button', { name: 'Turn on' })).toBeEnabled();
});

test('quiet polling updates readback without overwriting draft and stops on unmount', async () => {
  jest.useFakeTimers();
  const snapshot = readbacks(keysight);
  const { unmount } = mount(keysight);

  expect(await screen.findByText('Readback refreshed.')).toBeVisible();
  fireEvent.change(screen.getByRole('spinbutton', { name: 'Frequency (Hz)' }), { target: { value: '125' } });
  snapshot.values.frequency_hz = 90;
  snapshot.state = 'RUNNING';
  await act(async () => { jest.advanceTimersByTime(5000); });

  expect(screen.getByText('RUNNING')).toBeVisible();
  expect(screen.getByText('Readback: 90')).toBeVisible();
  expect(screen.getByRole('spinbutton', { name: 'Frequency (Hz)' })).toHaveValue(125);
  expect(screen.getByRole('spinbutton', { name: 'Frequency (Hz)' })).toBeDisabled();
  snapshot.replies.summary = json({ error: 'Transient polling failure' }, false);
  await act(async () => { jest.advanceTimersByTime(5000); });
  expect(screen.queryByText('Transient polling failure')).not.toBeInTheDocument();
  expect(screen.getByText('Readback: 90')).toBeVisible();

  const readsBeforeUnmount = global.fetch.mock.calls.length;
  unmount();
  await act(async () => { jest.advanceTimersByTime(10000); });
  expect(global.fetch).toHaveBeenCalledTimes(readsBeforeUnmount);
  expect(fetchWithHardwareApproval).not.toHaveBeenCalled();
});
