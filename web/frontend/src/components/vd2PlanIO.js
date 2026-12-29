import { fetchWithHardwareApproval } from '../api/csrfRequest';

const api = '/api/pump-probe-vd2/';
export const deadlineAfter = ms => performance.now() + ms;

// Race the entire operation, including response.json(). An adapter that ignores
// AbortSignal must not be able to hold the plan open or publish a late result.
export async function withinPlanDeadline(operation, signal, end = deadlineAfter(30000),
  message = 'VD2 request timed out. Check the current state.') {
  const local = new AbortController();
  const remaining = end - performance.now();
  if (signal?.aborted) throw new Error('Plan stopped.');
  if (remaining <= 0) throw new Error(message);
  let timer, abort;
  const interrupted = new Promise((_, reject) => {
    const fail = reason => {
      reject(new Error(reason));
      local.abort();
    };
    abort = () => fail('Plan stopped.');
    signal?.addEventListener('abort', abort);
    timer = setTimeout(() => fail(message), Math.ceil(remaining));
  });
  try {
    const value = await Promise.race([operation(local.signal), interrupted]);
    if (signal?.aborted) throw new Error('Plan stopped.');
    if (performance.now() >= end) throw new Error(message);
    return value;
  } finally {
    clearTimeout(timer);
    signal?.removeEventListener('abort', abort);
  }
}

export function planPause(signal, ms = 600) {
  return new Promise(resolve => {
    const timer = setTimeout(resolve, ms);
    signal.addEventListener('abort', () => clearTimeout(timer), {once:true});
  });
}

export async function planRequest(path, body, signal) {
  const options = { credentials:'include', cache:'no-store', signal };
  if (body) Object.assign(options, {
    method:'POST', headers:{ 'Content-Type':'application/json' }, body:JSON.stringify(body),
  });
  const response = await fetchWithHardwareApproval(api + path, options);
  const data = await response.json();
  if (!response.ok || !data.success) {
    const error = new Error(data.error || 'VD2 request failed: ' + path);
    error.rejected = response.status >= 400 && response.status < 500 && data.success === false
      && data.code !== 'VD2_START_ALREADY_SEEN';
    throw error;
  }
  return data;
}
