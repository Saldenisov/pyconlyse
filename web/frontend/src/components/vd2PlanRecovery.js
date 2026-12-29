import { deadlineAfter, planRequest, withinPlanDeadline } from './vd2PlanIO';

export const recoveryKey = 'pyconlyse.vd2.interrupted.v1';
export const recoveryWarning = 'An interrupted plan needs a fresh state check before another measurement.';
const unconfirmed = 'Stop unconfirmed. Check the current VD2 job.';
const terminal = ['stopped', 'cancelled', 'failed', 'completed', 'bruit_required'];

export function planRequestId() {
  return Array.from(window.crypto.getRandomValues(new Uint8Array(16)),
    v => v.toString(16).padStart(2, '0')).join('');
}

// Only a correlation ID and the information needed for a passive recheck
// survive reload. A restored marker never authorizes a hardware command.
export function planGuard(persist = false) {
  let memory;
  function read() {
    if (!persist) return memory;
    try {
      const raw = localStorage.getItem(recoveryKey);
      if (raw === null) return null;
      const item = JSON.parse(raw);
      if (['paired', 'protocol', 'stage'].includes(item.kind)
          && /^[a-f0-9]{32}$/.test(item.request_id)) return item;
    } catch { /* Fail closed if recovery data cannot be read. */ }
    throw new Error('Cannot read the interrupted plan. Check browser storage.');
  }
  function owns(item) {
    return read()?.request_id === item.request_id;
  }
  function save(item) {
    if (persist) localStorage.setItem(recoveryKey, JSON.stringify(item));
    else memory = item;
  }
  return {
    read, owns,
    begin(kind, target) {
      if (read()) throw new Error(recoveryWarning);
      const item = {kind, request_id:planRequestId(), target};
      save(item);
      return item;
    },
    update(item, fields) {
      if (!owns(item)) throw new Error('Plan operation changed. Check VD2.');
      Object.assign(item, fields);
      save(item);
    },
    clear(item) {
      if (!owns(item)) return;
      if (persist) localStorage.removeItem(recoveryKey);
      else memory = null;
    },
  };
}

export const browserPlanGuard = planGuard(true);

function fullyIdle(state) {
  const idle = ['idle', ...terminal];
  return state.acquisition_active === false && state.paired?.active === false
    && idle.includes(state.status) && idle.includes(state.paired_measurement?.status)
    && !state.paired_measurement.close_faraday;
}

function matchingJob(item, state) {
  const job = item.kind === 'paired' ? state.paired_measurement : state;
  if (!item.job_id || job?.job_id !== item.job_id ||
      (job.request_id && job.request_id !== item.request_id))
    throw new Error('VD2 job changed. The interrupted job could not be verified.');
  return job;
}

function stopFor(item, state) {
  const job = matchingJob(item, state);
  if (terminal.includes(job.status)) return null;
  if (item.kind === 'protocol') return ['protocol/stop', {job_id:job.job_id}];
  if (['awaiting_bruit_block', 'awaiting_faraday'].includes(job.status))
    return ['paired/measurement/acknowledge', {job_id:job.job_id, action:'cancel'}];
  if (job.status === 'bruit' && job.bruit_job_id && state.job_id === job.bruit_job_id)
    return ['protocol/stop', {job_id:job.bruit_job_id}];
  if (job.status === 'paired' && job.paired_job_id && state.paired?.job_id === job.paired_job_id)
    return ['paired/stop', {job_id:job.paired_job_id}];
  throw new Error(unconfirmed);
}

// The normal Stop path already knows the scoped command. If the reply to a
// transition was lost, resolve it by ID before choosing any command. Reopening
// the plan only permits GETs. An HTTP acknowledgement alone never clears it.
export async function reconcileRecording(guard, item, transport = planRequest, options = {}) {
  const { stop = false, confirmIdle } = options;
  let { command } = options;
  const end = deadlineAfter(12000);
  const request = (path, body) => withinPlanDeadline(signal => transport(path, body, signal), null,
    Math.min(end, deadlineAfter(6000)), unconfirmed);
  if (!guard.owns(item)) return;
  const route = item.kind === 'paired' ? 'paired/measurement/' : 'protocol/';
  const lookup = () => request(route + 'request/' + item.request_id);
  const verifyIdle = async (state, expected) => {
    // Web may have restarted, or another operator may have finished a later
    // run. Never infer the outcome of an older run from that newer job.
    const reason = expected.status === 'unknown'
      ? 'No matching start receipt.' : 'The interrupted run is no longer the current job.';
    if (!fullyIdle(state) || !guard.owns(item) || !confirmIdle?.(
      reason + ' Verify at the instrument that acquisition has ended and Faraday is closed. '
      + 'Clear the interrupted plan warning? No measurement will start.')) throw new Error(unconfirmed);
    const read = path => withinPlanDeadline(signal => transport(path, undefined, signal), null,
      deadlineAfter(6000), unconfirmed);
    const receipt = await read(route + 'request/' + item.request_id);
    if (receipt.status !== expected.status || receipt.job_id !== expected.job_id) throw new Error(unconfirmed);
    const fresh = await read('protocol/state');
    if (!fullyIdle(fresh) || fresh.job_id !== state.job_id
        || fresh.paired_measurement?.job_id !== state.paired_measurement?.job_id)
      throw new Error(unconfirmed);
    guard.clear(item);
  };
  if (!item.job_id) {
    const reply = await lookup();
    if (reply.status === 'rejected') { guard.clear(item); return; }
    if (!stop && confirmIdle && reply.status === 'unknown') return verifyIdle(await request('protocol/state'), reply);
    if (reply.status !== 'accepted' || !reply.job_id)
      throw new Error('Start unconfirmed. Check request ' + item.request_id + ' again.');
    guard.update(item, {job_id:reply.job_id});
  }
  let state;
  if (stop && !command) {
    state = await request('protocol/state');
    command = stopFor(item, state);
  }
  if (stop && command && guard.owns(item)) {
    try { await request(...command); }
    catch { /* A lost Stop reply must still be followed by an independent read. */ }
    state = null;
  }
  state = state || await request('protocol/state');
  const current = item.kind === 'paired' ? state.paired_measurement : state;
  if (!stop && confirmIdle && current?.job_id !== item.job_id && fullyIdle(state)) {
    const receipt = await lookup();
    if (receipt.status === 'unknown' || (receipt.status === 'accepted' && receipt.job_id === item.job_id))
      return verifyIdle(state, receipt);
  }
  const job = matchingJob(item, state);
  if (!terminal.includes(job.status) || state.acquisition_active !== false || state.paired?.active)
    throw new Error(unconfirmed);
  if (job.close_faraday) throw new Error('Confirm Faraday closure in VD2, then check the plan again.');
  guard.clear(item);
}
