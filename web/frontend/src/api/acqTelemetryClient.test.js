import { acqTelemetryClient } from './acqTelemetryClient';

const snapshot = {
  schema_version: 1,
  expected_banks: ['fixture-bank'],
  snapshot: { publications: {} },
};
const contractError = 'Contrat de télémétrie Acquisition incompatible.';
const originalFetch = global.fetch;

beforeEach(() => { global.fetch = jest.fn(); });
afterEach(() => { global.fetch = originalFetch; });

test('returns the standard-bank response using an authenticated uncached GET and the caller signal', async () => {
  const { signal } = new AbortController();
  global.fetch.mockResolvedValue({ ok: true, json: async () => snapshot });

  await expect(acqTelemetryClient.telemetry(signal)).resolves.toBe(snapshot);
  expect(global.fetch.mock.calls).toEqual([
    ['/api/elyse/acquisition/telemetry', {
      method: 'GET', credentials: 'include', cache: 'no-store', signal,
    }],
  ]);
});

test.each([
  ['reports a server rejection', false, { error: 'Lecture indisponible' }, 'Lecture indisponible'],
  ['rejects an unsuccessful status with a valid body', false, snapshot, contractError],
  ['rejects an unknown schema version', true, { ...snapshot, schema_version: 2 }, contractError],
  ['rejects a response without a bank list', true, { ...snapshot, expected_banks: {} }, contractError],
])('%s', async (_title, ok, body, message) => {
  global.fetch.mockResolvedValue({ ok, json: async () => body });

  await expect(acqTelemetryClient.telemetry()).rejects.toThrow(message);
});

test('preserves a fetch cancellation for the caller', async () => {
  const controller = new AbortController();
  const aborted = new DOMException('Request cancelled', 'AbortError');
  global.fetch.mockImplementation((_url, { signal }) => new Promise((_resolve, reject) => {
    signal.addEventListener('abort', () => reject(aborted), { once: true });
  }));

  const pending = acqTelemetryClient.telemetry(controller.signal);
  controller.abort();
  await expect(pending).rejects.toBe(aborted);
});
