import {
  clearHardwareApprovalNonce, fetchWithCsrfToken, fetchWithHardwareApproval,
  getHardwareApprovalNonce, HARDWARE_APPROVAL_CONCURRENCY_ERROR,
  isHardwareApprovalConcurrencyError, setHardwareApprovalNonce, withCsrfToken,
} from './csrfRequest';
import { downloadSkanaResult, fetchSkanaDataset, fetchSkanaJob, fetchTreatmentSession } from './treatmentClient';

const originalFetch = global.fetch;
const nonce = 'b'.repeat(64);

beforeEach(() => {
  global.fetch = jest.fn().mockResolvedValue({ ok: true, json: async () => ({ success: true }) });
});

afterEach(() => {
  global.fetch = originalFetch;
  document.cookie = 'csrf_access_token=; Max-Age=0; path=/';
  clearHardwareApprovalNonce();
  jest.useRealTimers();
});

test('default requests do not spend a pending approval or send it with a read', async () => {
  setHardwareApprovalNonce(nonce);
  document.cookie = 'csrf_access_token=token; path=/';
  expect(withCsrfToken('/api/read')).toEqual({});
  await fetchWithCsrfToken('/api/read');
  await fetchWithHardwareApproval('/api/read');
  expect(global.fetch.mock.calls).toEqual([['/api/read', {}], ['/api/read', {}]]);
  expect(getHardwareApprovalNonce()).toBe(nonce);
});

test('plain transport removes supplied approval without changing input and ignores an empty cookie', async () => {
  document.cookie = 'csrf_access_token=; path=/';
  const original = { 'X-pyconlyse-hardware-approval': nonce, Accept: 'application/json' };
  const request = { method: 'POST', headers: original };
  await fetchWithCsrfToken('/api/example', request);
  expect(global.fetch).toHaveBeenCalledWith('/api/example', {
    method: 'POST', headers: { Accept: 'application/json' },
  });
  expect(original['X-pyconlyse-hardware-approval']).toBe(nonce);
});

test('simultaneous approval rejection remains distinguishable from ordinary transport errors', async () => {
  setHardwareApprovalNonce(nonce);
  const responses = await Promise.allSettled([
    fetchWithHardwareApproval('/api/first', { method: 'POST' }),
    fetchWithHardwareApproval('/api/second', { method: 'POST' }),
  ]);
  expect(responses.map(r => r.status)).toEqual(['rejected', 'rejected']);
  expect(responses.map(r => isHardwareApprovalConcurrencyError(r.reason))).toEqual([true, true]);
  expect(responses[0].reason.message).toBe(HARDWARE_APPROVAL_CONCURRENCY_ERROR);
  expect(isHardwareApprovalConcurrencyError(null)).toBe(false);
  expect(isHardwareApprovalConcurrencyError(new Error('offline'))).toBe(false);
  expect(global.fetch).not.toHaveBeenCalled();
});

test('treatment preserves a non-network parsing error raised by the transport', async () => {
  const failure = new TypeError('unsupported option');
  global.fetch.mockRejectedValueOnce(failure);
  await expect(fetchTreatmentSession('s')).rejects.toBe(failure);
  expect(global.fetch).toHaveBeenCalledTimes(1);
});

test('SK-Ana defaults to the OD dataset and the JSON export of the selected job', async () => {
  const blob = new Blob(['{}'], { type: 'application/json' });
  await fetchSkanaDataset('session');
  global.fetch.mockResolvedValueOnce({ ok: true, blob: async () => blob });
  await expect(downloadSkanaResult('session', 'group/one')).resolves.toBe(blob);
  expect(global.fetch.mock.calls.map(([url]) => url)).toEqual([
    '/api/treatment/skana/dataset?source=od',
    '/api/treatment/skana/jobs/group%2Fone/export?format=json',
  ]);
});

test('SK-Ana timeout aborts only the read and advises checking the job before a retry', async () => {
  jest.useFakeTimers();
  const external = new AbortController();
  global.fetch.mockImplementationOnce((_url, { signal }) => new Promise((_resolve, reject) => {
    signal.addEventListener('abort', () => reject(new DOMException('Canceled', 'AbortError')));
  }));
  const pending = fetchSkanaJob('s', 'job', external.signal);
  const [[, options]] = global.fetch.mock.calls;
  jest.advanceTimersByTime(29999);
  expect(options.signal.aborted).toBe(false);
  jest.advanceTimersByTime(1);
  await expect(pending).rejects.toThrow('SK-Ana request timed out after 30 seconds. Check job status');
  expect(options.signal.aborted).toBe(true);
  expect(external.signal.aborted).toBe(false);
  expect(global.fetch).toHaveBeenCalledTimes(1);
  expect(jest.getTimerCount()).toBe(0);
});
