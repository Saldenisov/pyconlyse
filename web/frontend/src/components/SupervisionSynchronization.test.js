import React from 'react';
import { act, render, screen } from '@testing-library/react';
import SupervisionSynchronization from './SupervisionSynchronization';

const snapshot = (overrides = {}) => ({
  schema_version: 1, owner: 'supervision', read_only: true, hardware_acknowledged: false,
  available: true, stale: false, age_seconds: 0, physical_measurements_verified: false,
  source_mode: 'LABVIEW_BRIDGE', source: 'observed_labview_control_memory',
  session_id: 'a'.repeat(32), sequence: 10, selector: -1, pending_selector: false,
  values: Array.from({ length: 16 }, (_, i) => 100 + i),
  ...overrides,
});

const advance = async ms => {
  await act(async () => { jest.advanceTimersByTime(ms); });
};
const status = () => screen.getByRole('status', { name: 'État synchronisation SuperVision' });
const delay = () => screen.getByLabelText('SuperVision ctr0 délai');

beforeEach(() => { jest.useFakeTimers('modern'); });
afterEach(() => { jest.useRealTimers(); });

test('an observation expires on the local clock before the next request', async () => {
  const client = { synchronization: jest.fn().mockResolvedValue(snapshot({ age_seconds: 1.75 })) };
  const view = render(<SupervisionSynchronization client={client} />);
  await advance(0);
  expect(status()).toHaveTextContent('Mémoire récente');
  expect(delay()).toHaveTextContent('100');
  await advance(249);
  expect(status()).toHaveTextContent('Mémoire récente');
  await advance(1);
  expect(status()).toHaveTextContent('Mémoire périmée');
  expect(delay()).toHaveTextContent('—');
  expect(client.synchronization).toHaveBeenCalledTimes(1);
  view.unmount();
  expect(client.synchronization.mock.calls[0][0].aborted).toBe(true);
  await advance(3000);
  expect(client.synchronization).toHaveBeenCalledTimes(1);
});

test('same-session replay cannot refresh the clock and a new session may restart at one', async () => {
  const client = { synchronization: jest.fn()
    .mockResolvedValueOnce(snapshot({ age_seconds: 1.25 }))
    .mockResolvedValueOnce(snapshot())
    .mockResolvedValueOnce(snapshot({ sequence: 9 }))
    .mockResolvedValueOnce(snapshot({ session_id: 'b'.repeat(32), sequence: 1,
      source_mode: 'PYTHON_NATIVE', source: 'last_successful_counter_command_memory',
      pending_selector: true, selector: 2, values: Array(16).fill(17) })) };
  const view = render(<SupervisionSynchronization client={client} />);
  await advance(0);
  expect(screen.getByText(/Contrôles LabVIEW observés/)).toBeVisible();
  await advance(1000);
  expect(status()).toHaveTextContent('Mémoire périmée');
  expect(delay()).toHaveTextContent('—');
  await advance(1000);
  expect(status()).toHaveTextContent('Synchronisation indisponible');
  expect(screen.getByRole('alert')).toHaveTextContent('Séquence SuperVision antérieure');
  await advance(1000);
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  expect(status()).toHaveTextContent('Mémoire récente');
  expect(screen.getByText(/Dernières écritures logicielles réussies/)).toHaveTextContent('modification en attente');
  expect(delay()).toHaveTextContent('17');
  view.unmount();
});

test('disabling a pending read aborts it and prevents a late result from repopulating the counters', async () => {
  let finish;
  const client = { synchronization: jest.fn(() => new Promise(resolve => { finish = resolve; })) };
  const view = render(<SupervisionSynchronization client={client} />);
  expect(status()).toHaveTextContent('En attente');
  view.rerender(<SupervisionSynchronization client={client} enabled={false} />);
  expect(client.synchronization.mock.calls[0][0].aborted).toBe(true);
  await act(async () => { finish(snapshot()); });
  await advance(3000);
  expect(client.synchronization).toHaveBeenCalledTimes(1);
  expect(status()).toHaveTextContent('Synchronisation indisponible');
  expect(delay()).toHaveTextContent('—');
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
});

test.each([
  ['wrong owner', { owner: 'another' }],
  ['inconsistent source', { source: 'last_successful_counter_command_memory' }],
  ['invalid session', { session_id: 'invalid' }],
  ['missing counter', { values: Array(15).fill(0) }],
  ['nonfinite delay', { values: [NaN, ...Array(15).fill(100)] }],
  ['unexpected selector', { selector: 2 }],
  ['unavailable with values', { available: false }],
])('rejects invalid readback with %s', async (_label, overrides) => {
  const client = { synchronization: jest.fn().mockResolvedValue(snapshot(overrides)) };
  render(<SupervisionSynchronization client={client} />);
  await advance(0);
  expect(status()).toHaveTextContent('Synchronisation indisponible');
  expect(screen.getByRole('alert')).toBeVisible();
  expect(delay()).toHaveTextContent('—');
});

test('an explicitly unavailable stale payload hides values and retains its freshness warning', async () => {
  const client = { synchronization: jest.fn().mockResolvedValue(snapshot({
    available: false, stale: true, age_seconds: 3, values: null,
  })) };
  render(<SupervisionSynchronization client={client} />);
  await advance(0);
  expect(status()).toHaveTextContent('Mémoire périmée');
  expect(delay()).toHaveTextContent('—');
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
});
