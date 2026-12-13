import { act, render, screen } from '@testing-library/react';
import Tango from './Tango';

const originalFetch = global.fetch;
const response = data => ({ ok: true, json: async () => data });

beforeEach(() => {
  jest.useFakeTimers();
  global.fetch = jest.fn();
});

afterEach(() => {
  jest.useRealTimers();
  global.fetch = originalFetch;
});

test('polls every two seconds, clears stale starters on failure and recovers on the next read', async () => {
  global.fetch.mockResolvedValueOnce(response({
    mysql_status: true,
    tango_statuses: [
      ['station A', 'host', 'ON'], ['station B', 'host', 'STANDBY'],
      ['station C', 'host', 'MOVING'], ['station D', 'host', 'FAULT', 17],
      ['station E', 'host', null, 2],
    ],
  })).mockResolvedValueOnce({ ok: false, status: 503, statusText: 'Unavailable' })
    .mockResolvedValueOnce(response({ mysql_status: false, mysql_downtime_seconds: 24 }));
  const { unmount } = render(<Tango />);
  expect(screen.getByText('Loading...')).toBeVisible();
  expect(await screen.findByText('Tango DB is running')).toBeVisible();
  for (const label of ['ON', 'STANDBY', 'MOVING', 'Down for 17 seconds (FAULT)', 'Down for 2 seconds (DOWN)']) {
    expect(screen.getByText(label)).toBeVisible();
  }

  await act(async () => { jest.advanceTimersByTime(2000); });
  expect(screen.getByText(/HTTP 503: Unavailable/)).toBeVisible();
  expect(screen.queryByText('station A (host)')).not.toBeInTheDocument();
  expect(screen.getByText('No starter devices reported.')).toBeVisible();
  await act(async () => { jest.advanceTimersByTime(2000); });
  expect(screen.queryByText('Connection error:')).not.toBeInTheDocument();
  expect(screen.getByText('Down for 24 seconds')).toBeVisible();

  unmount();
  jest.advanceTimersByTime(4000);
  expect(global.fetch.mock.calls).toEqual(Array(3).fill(['/api/tango_status']));
});

test.each(['success', 'failure'])('unmount stops the timer while a late %s settles', async outcome => {
  let complete;
  global.fetch.mockImplementationOnce(() => new Promise(resolve => { complete = resolve; }));
  const { unmount } = render(<Tango />);
  unmount();
  await act(async () => {
    complete(outcome === 'success' ? response({ mysql_status: true }) : { ok: false, status: 500 });
  });
  jest.advanceTimersByTime(4000);
  expect(global.fetch).toHaveBeenCalledTimes(1);
  expect(jest.getTimerCount()).toBe(0);
});
