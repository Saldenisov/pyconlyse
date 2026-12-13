import React from 'react';
import { act, render, screen, within } from '@testing-library/react';
import AlignmentPanel from './AlignmentPanel';

jest.mock('../components/ITestPSUClient', () => function OfflineItest({ deviceName, fixedTab, compact }) {
  return <section aria-label={deviceName} data-tab={fixedTab} data-compact={compact} />;
});

const originalFetch = global.fetch;
const response = (payload, ok = true) => ({ ok, json: async () => payload });

beforeEach(() => {
  global.fetch = jest.fn();
});

afterEach(() => {
  global.fetch = originalFetch;
});

test('loads distinct V0 iTest devices from the passive inventory and keeps the monitor visible', async () => {
  let complete;
  global.fetch.mockImplementation(() => new Promise(resolve => { complete = resolve; }));
  render(<AlignmentPanel><h3>Current monitor</h3></AlignmentPanel>);

  const alignment = within(screen.getByRole('region', { name: 'V0 Alignment' }));
  expect(alignment.getByRole('heading', { name: 'iTest · V0' })).toBeVisible();
  expect(alignment.getByRole('heading', { name: 'Current monitor' })).toBeVisible();
  expect(alignment.getByRole('status')).toHaveTextContent('Loading V0 iTest channels');
  expect(global.fetch).toHaveBeenCalledTimes(1);
  expect(global.fetch).toHaveBeenCalledWith(
    '/api/devices?probe_state=0&include_dserver=0',
    { credentials: 'include', signal: expect.any(AbortSignal) }
  );

  complete(response({ devices: [
    { name: 'magnet/itest/upstream' },
    { name: 'magnet/itest/upstream', class: 'DS_ITest_PSU' },
    { name: 'magnet/control/downstream', class: 'DS_ITest_PSU' },
    { name: 'dserver/itest/beamline', class: 'DS_ITest_PSU' },
    { name: 'camera/beamline/view', class: 'Camera' },
  ] }));

  const upstream = await alignment.findByRole('region', { name: 'magnet/itest/upstream' });
  const downstream = alignment.getByRole('region', { name: 'magnet/control/downstream' });
  expect(alignment.getAllByRole('region')).toEqual([upstream, downstream]);
  expect(upstream).toHaveAttribute('data-tab', 'V0');
  expect(downstream).toHaveAttribute('data-tab', 'V0');
  expect(upstream).toHaveAttribute('data-compact', 'true');
  expect(downstream).toHaveAttribute('data-compact', 'true');
  expect(alignment.queryByRole('status')).not.toBeInTheDocument();
});

test('shows an empty inventory without hiding alignment content', async () => {
  global.fetch.mockResolvedValue(response({}));
  render(<AlignmentPanel><h3>Current monitor</h3></AlignmentPanel>);

  expect(await screen.findByText('No iTest device is registered.')).toBeVisible();
  expect(screen.getByRole('heading', { name: 'Current monitor' })).toBeVisible();
  expect(screen.queryByRole('status')).not.toBeInTheDocument();
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
});

test.each([
  [{ error: 'iTest inventory unavailable' }, 'iTest inventory unavailable'],
  [{}, 'Unable to load iTest devices'],
])('shows an inventory error when the HTTP response is unsuccessful (%j)', async (payload, error) => {
  global.fetch.mockResolvedValue(response(payload, false));
  render(<AlignmentPanel />);

  expect(await screen.findByRole('alert')).toHaveTextContent(error);
  expect(screen.queryByRole('status')).not.toBeInTheDocument();
  expect(screen.queryByText('No iTest device is registered.')).not.toBeInTheDocument();
});

test('aborts inventory loading on unmount even when a late response resolves', async () => {
  let complete;
  global.fetch.mockImplementation(() => new Promise(resolve => { complete = resolve; }));
  const view = render(<AlignmentPanel />);
  const signal = global.fetch.mock.calls[0][1].signal;
  const aborted = jest.fn();
  signal.addEventListener('abort', aborted);

  view.unmount();

  expect(signal.aborted).toBe(true);
  expect(aborted).toHaveBeenCalledTimes(1);
  await act(async () => complete(response({ devices: [{ name: 'magnet/itest/late' }] })));
  expect(screen.queryByRole('region', { name: 'magnet/itest/late' })).not.toBeInTheDocument();
});

test('cleans up an aborted request that rejects after unmount', async () => {
  let reject;
  global.fetch.mockImplementation(() => new Promise((_, rejectRequest) => { reject = rejectRequest; }));
  const view = render(<AlignmentPanel />);
  const signal = global.fetch.mock.calls[0][1].signal;

  view.unmount();
  await act(async () => reject(new DOMException('Aborted', 'AbortError')));

  expect(signal.aborted).toBe(true);
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
});
