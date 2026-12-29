import { renderHook } from '@testing-library/react';
import { fetchWithCsrfToken, fetchWithHardwareApproval } from '../api/csrfRequest';
import { useVd2AcquisitionActions } from '../PumpProbeVD2.useVd2AcquisitionActions';
import { executePlan } from './vd2PlanRunner';
import { planGuard, reconcileRecording } from './vd2PlanRecovery';
import { movePlanStage, reconcilePlanStage } from './VD2TranslationStages';

jest.mock('../api/csrfRequest', () => ({ fetchWithHardwareApproval:jest.fn(), fetchWithCsrfToken:jest.fn() }));
if (!window.crypto) Object.defineProperty(window, 'crypto', {value:require('crypto').webcrypto});

const original = global.fetch;
const plan = {rows:[{name:'Water', kind:'water', mm:18, count:'5', gain:'0'}], share:true};
const axis = {device:'manip/general/DS_OWIS_PS90_IP',axis:2,state:'ON',axis_state:'ON',
  position_mm:0,minimum_mm:0,maximum_mm:50};
const response = data => ({ok:true, json:async () => ({success:true, ...data})});
const stage = fields => response({owis_sample:{...axis,...fields}});
const idle = {acquisition_active:false};
const setup = {values:{operating_mcp_gain:0}};
const current = {job_id:'one', status:'bruit', bruit_job_id:'dark'};
const stopped = {...idle, paired_measurement:{job_id:'one',status:'stopped'}};

function deferred() {
  let resolve;
  const promise = new Promise(done => { resolve = done; });
  return {promise, resolve};
}

function context() {
  const ctx = {
    sampleMap:{},folder:'fixture',measureBruit:true,paired:{mode:'fixed',bruit_frames:10},
    check:jest.fn(),verify:jest.fn(),ask:jest.fn(),move:jest.fn(),row:jest.fn(),
    progress:jest.fn(),update:jest.fn(),guard:planGuard(),
    setStop:fn => { ctx.stop = fn; },
  };
  return ctx;
}

afterEach(() => {
  global.fetch = original;
  localStorage.clear();
  fetchWithHardwareApproval.mockReset();
  fetchWithCsrfToken.mockReset();
  jest.useRealTimers();
});

test('lost feedback retains the unresolved OWIS move and never sends an unscoped Stop or another move', async () => {
  const ctx = context();
  ctx.move = movePlanStage;
  ctx.request = jest.fn(async path => path === 'state' ? setup : idle);
  global.fetch = jest.fn().mockResolvedValueOnce(stage()).mockRejectedValueOnce(new Error('offline drop'));
  fetchWithHardwareApproval.mockResolvedValueOnce(response({result:0}));
  await expect(executePlan(plan, ctx)).rejects.toThrow(/offline drop.*position unconfirmed/);
  expect(ctx.guard.read()).toMatchObject({kind:'stage', target:18, acknowledged:true});
  await expect(ctx.stop()).rejects.toThrow('position unconfirmed');
  await expect(executePlan(plan, ctx)).rejects.toThrow('interrupted plan');
  expect(fetchWithHardwareApproval.mock.calls.map(([url]) => url.split('/').pop())).toEqual(['move_axis']);
  expect(ctx.request.mock.calls.some(([path]) => path.endsWith('start'))).toBe(false);
  global.fetch.mockResolvedValueOnce(stage({axis_state:'MOVING'})).mockResolvedValueOnce(stage())
    .mockResolvedValueOnce(stage({position_mm:18}));
  await expect(reconcilePlanStage(ctx.guard, ctx.guard.read())).rejects.toThrow('not ready');
  await expect(reconcilePlanStage(ctx.guard, ctx.guard.read())).rejects.toThrow('position unconfirmed');
  await reconcilePlanStage(ctx.guard, ctx.guard.read());
  expect(ctx.guard.read()).toBeFalsy();
});

test('an absent move acknowledgement cannot be cleared by an idle reading at the old coordinate', async () => {
  const guard = planGuard();
  global.fetch = jest.fn().mockResolvedValue(stage());
  fetchWithHardwareApproval.mockRejectedValueOnce(new Error('lost reply'));
  await expect(movePlanStage(18, jest.fn(), jest.fn(), undefined, guard)).rejects.toThrow('lost reply');
  await expect(reconcilePlanStage(guard, guard.read())).rejects.toThrow('position unconfirmed');
  expect(fetchWithHardwareApproval).toHaveBeenCalledTimes(1);
});

test('explicit Stop of a current move is issued once, then verified with a new idle reading', async () => {
  const ctx = context();
  ctx.move = movePlanStage;
  ctx.request = jest.fn(async path => path === 'state' ? setup : idle);
  const poll = deferred();
  global.fetch = jest.fn().mockResolvedValueOnce(stage())
    .mockImplementationOnce((_, {signal}) => { poll.resolve(signal); return new Promise(() => {}); })
    .mockResolvedValueOnce(stage({axis_state:'MOVING',position_mm:9}))
    .mockResolvedValueOnce(stage({position_mm:9}));
  fetchWithHardwareApproval.mockResolvedValue(response({result:0}));
  const running = executePlan(plan, ctx).catch(error => error);
  const signal = await poll.promise;
  await Promise.all([ctx.stop(),ctx.stop()]);
  expect(signal.aborted).toBe(true);
  expect((await running).message).toContain('Plan stopped');
  expect(ctx.guard.read()).toBeFalsy();
  expect(fetchWithHardwareApproval.mock.calls.map(([url]) => url.split('/').pop())).toEqual(['move_axis','stop_axis']);
});

test.each(['stop','deadline'])('a hung Bruit response body ends at %s and a late success cannot advance the plan', async cause => {
  jest.useFakeTimers();
  const ctx = context();
  const poll = deferred();
  const stale = deferred();
  const commands = [];
  let started = false, didStop = false;
  fetchWithHardwareApproval.mockImplementation(async (url, options) => {
    const path = url.split('/pump-probe-vd2/')[1];
    if (options.body) commands.push([path, JSON.parse(options.body)]);
    if (path === 'state') return response(setup);
    if (path.endsWith('/start')) { started = true; return response({measurement:current}); }
    if (path === 'protocol/stop') { didStop = true; return response({stop_requested:true}); }
    if (path === 'protocol/state') {
      if (!started) return response(idle);
      if (didStop) return response(stopped);
      return {ok:true, json:() => { poll.resolve(options.signal); return stale.promise; }};
    }
    throw new Error(path);
  });
  const running = executePlan(plan, ctx).catch(error => error);
  const signal = await poll.promise;
  if (cause === 'deadline') jest.advanceTimersByTime(184999);
  expect(signal.aborted).toBe(false);
  if (cause === 'stop') await Promise.all([ctx.stop(), ctx.stop()]);
  else jest.advanceTimersByTime(1);
  expect((await running).message).toContain(cause === 'stop' ? 'Plan stopped' : 'timed out');
  expect(signal.aborted).toBe(true);
  expect(commands).toEqual([
    ['paired/measurement/start', expect.objectContaining({request_id:expect.stringMatching(/^[a-f0-9]{32}$/)})],
    ['protocol/stop',{job_id:'dark'}],
  ]);
  expect(ctx.guard.read()).toBeFalsy();
  const next = ctx.guard.begin('paired');
  stale.resolve({success:true,paired_measurement:{...current,status:'awaiting_faraday',bruit_artifact_id:'old'}});
  await Promise.resolve();
  expect(ctx.guard.read()).toEqual(next);
  expect(ctx.ask).toHaveBeenCalledTimes(1);
  expect(ctx.update).toHaveBeenCalledTimes(1);
  expect(jest.getTimerCount()).toBe(0);
});

test('a successful Stop reply does not clear a job if its independent state read hangs', async () => {
  jest.useFakeTimers();
  const ctx = context();
  const poll = deferred(), confirmation = deferred();
  let started, stopping;
  ctx.request = jest.fn(async (path, body, signal) => {
    if (path === 'state') return setup;
    if (path.endsWith('/start')) { started = true; return {measurement:current}; }
    if (path === 'protocol/stop') { stopping = true; return {success:true}; }
    if (!started) return idle;
    (stopping ? confirmation : poll).resolve(signal);
    return new Promise(() => {});
  });
  const running = executePlan(plan, ctx).catch(error => error);
  const old = await poll.promise;
  const stop = ctx.stop().catch(error => error);
  const fresh = await confirmation.promise;
  expect(old.aborted).toBe(true);
  expect(fresh.aborted).toBe(false);
  jest.advanceTimersByTime(6000);
  expect((await stop).message).toContain('Stop unconfirmed');
  expect((await running).message).toContain('Stop unconfirmed');
  expect(fresh.aborted).toBe(true);
  expect(ctx.guard.read()).toMatchObject({job_id:'one'});
  await reconcileRecording(ctx.guard, ctx.guard.read(), async () => stopped);
  expect(ctx.guard.read()).toBeFalsy();
  expect(ctx.request.mock.calls.filter(([path]) => path.endsWith('/stop'))).toHaveLength(1);
});

test.each(['paired','protocol'])('lost %s start survives reload and blocks all launches until the matching job is terminal', async kind => {
  const ctx = context();
  ctx.guard = planGuard(true);
  let id;
  if (kind === 'protocol') {
    ctx.paired = null;
    ctx.noiseFrames = 10;
    ctx.onRecord = jest.fn(async (_, {beforeStart}) => { id = beforeStart(); throw new Error('reply lost'); });
  }
  const route = kind === 'protocol' ? 'protocol/' : 'paired/measurement/';
  ctx.request = jest.fn(async (path, body) => {
    if (path === 'state') return setup;
    if (path === 'protocol/state') return idle;
    if (path === route + 'start') { id = body.request_id; throw new Error('reply lost'); }
    if (path === route + 'request/' + id) return {status:'pending'};
    throw new Error(path);
  });
  await expect(executePlan(plan, ctx)).rejects.toThrow(/reply lost.*Start unconfirmed/);
  expect(id).toMatch(/^[a-f0-9]{32}$/);
  ctx.guard = planGuard(true);
  expect(ctx.guard.read()).toMatchObject({kind,request_id:id});
  await expect(executePlan(plan, ctx)).rejects.toThrow('interrupted plan');
  const read = jest.fn().mockResolvedValueOnce({status:'unknown'})
    .mockResolvedValueOnce({status:'accepted',job_id:'one'})
    .mockResolvedValueOnce({...idle,job_id:'other',paired_measurement:{job_id:'other',status:'completed'}})
    .mockResolvedValueOnce({...stopped,job_id:'one',status:'completed'});
  await expect(reconcileRecording(ctx.guard, ctx.guard.read(), read)).rejects.toThrow('Start unconfirmed');
  await expect(reconcileRecording(ctx.guard, ctx.guard.read(), read)).rejects.toThrow('job changed');
  await reconcileRecording(ctx.guard, ctx.guard.read(), read);
  expect(ctx.guard.read()).toBeNull();
  expect(read.mock.calls.every(([,body]) => body === undefined)).toBe(true);
  expect(ctx.move).toHaveBeenCalledTimes(1);
  const starts = kind === 'protocol' ? ctx.onRecord.mock.calls
    : ctx.request.mock.calls.filter(([path]) => path.endsWith('/start'));
  expect(starts).toHaveLength(1);
});

test('lost start is reconciled to its own active child before a scoped Stop, with no replay', async () => {
  const ctx = context();
  let started, cancelled;
  ctx.request = jest.fn(async (path, body) => {
    if (path === 'state') return setup;
    if (path.endsWith('/start')) { started = body.request_id; throw new Error('reply lost'); }
    if (path === 'paired/measurement/request/' + started) return {status:'accepted',job_id:'one'};
    if (path === 'protocol/stop') { cancelled = true; return {success:true}; }
    if (path === 'protocol/state') return cancelled ? stopped : started ?
      {job_id:'dark', paired_measurement:{...current,request_id:started}} : idle;
    throw new Error(path);
  });
  await expect(executePlan(plan, ctx)).rejects.toThrow('reply lost');
  expect(ctx.guard.read()).toBeFalsy();
  expect(ctx.request.mock.calls.filter(([,body]) => body).map(([path, body]) => [path, body.job_id]))
    .toEqual([['paired/measurement/start',undefined],['protocol/stop','dark']]);
});

test('missing receipt requires actual idle state and operator verification, even after a Web restart', async () => {
  const guard = planGuard();
  const item = guard.begin('paired');
  const inactive = {...idle, status:'idle', paired:{active:false}, paired_measurement:{status:'idle'}};
  const confirmIdle = jest.fn().mockReturnValueOnce(false).mockReturnValue(true);
  let status = 'pending', state = inactive;
  const read = jest.fn(async path => path === 'protocol/state' ? state : {status});
  const check = () => reconcileRecording(guard, item, read, {confirmIdle});
  await expect(check()).rejects.toThrow('Start unconfirmed');
  status = 'unknown';
  state = {...inactive, acquisition_active:true};
  await expect(check()).rejects.toThrow('Stop unconfirmed');
  expect(confirmIdle).not.toHaveBeenCalled();
  state = inactive;
  await expect(check()).rejects.toThrow('Stop unconfirmed');
  expect(guard.read()).toEqual(item);
  confirmIdle.mockImplementationOnce(() => { status = 'pending'; return true; });
  await expect(check()).rejects.toThrow('Stop unconfirmed');
  expect(guard.read()).toEqual(item);
  status = 'unknown';
  await check();
  expect(guard.read()).toBeFalsy();
  expect(read.mock.calls.every(([,body]) => body === undefined)).toBe(true);
});

test('a superseded accepted request requires a stable idle snapshot and operator confirmation', async () => {
  const guard = planGuard();
  const item = guard.begin('protocol');
  guard.update(item, {job_id:'original'});
  let current = 'later';
  const read = jest.fn(async path => path === 'protocol/state'
    ? {...idle, status:'completed', job_id:current, paired:{active:false}, paired_measurement:{status:'idle'}}
    : {status:'accepted', job_id:'original'});
  const confirmIdle = jest.fn().mockReturnValueOnce(false)
    .mockImplementationOnce(() => { current = 'different'; return true; }).mockReturnValue(true);
  const check = () => reconcileRecording(guard, item, read, {confirmIdle});
  await expect(check()).rejects.toThrow('Stop unconfirmed');
  await expect(check()).rejects.toThrow('Stop unconfirmed');
  expect(guard.read()).toEqual(item);
  await check();
  expect(guard.read()).toBeFalsy();
  expect(read.mock.calls.every(([,body]) => body === undefined)).toBe(true);
});

test('a different active measurement is never stopped after loss of the start reply', async () => {
  const ctx = context();
  let started;
  ctx.request = jest.fn(async (path, body) => {
    if (path === 'state') return setup;
    if (path.endsWith('/start')) { started = body.request_id; throw new Error('reply lost'); }
    if (path === 'paired/measurement/request/' + started) return {status:'accepted',job_id:'one'};
    if (path === 'protocol/state') return started ?
      {job_id:'other-dark', paired_measurement:{...current,job_id:'other',bruit_job_id:'other-dark'}} : idle;
    throw new Error(path);
  });
  await expect(executePlan(plan, ctx)).rejects.toThrow('job changed');
  expect(ctx.guard.read()).toMatchObject({job_id:'one'});
  expect(ctx.request.mock.calls.filter(([,body]) => body).map(([path]) => path))
    .toEqual(['paired/measurement/start']);
});

test('fluorescence tags only the actual start and ignores a late body after Stop', async () => {
  const ui = {phaseClickTimer:{}, protocolAlive:{current:true}, protocolStartActive:{current:false},
    phasePlanAbort:{}, readFailures:{}, protocolSettings:{}, setProtocolStarting:jest.fn(),
    setProtocol:jest.fn(), setProtocolSettings:jest.fn(), setRepeatConflict:jest.fn(), setPreparedPhase:jest.fn()};
  const {result} = renderHook(() => useVd2AcquisitionActions(ui));
  const ctx = context();
  ctx.paired = null;
  ctx.noiseFrames = 10;
  ctx.onRecord = result.current.startProtocolPhase;
  const sent = deferred(), late = deferred();
  fetchWithCsrfToken.mockResolvedValue(response({choices:{record:{token:'reviewed'}}}));
  fetchWithHardwareApproval.mockImplementation(async (url, opts) => ({
    ok:true, json:() => { sent.resolve(opts); return late.promise; },
  }));
  ctx.request = jest.fn(async path => {
    if (path === 'state') return setup;
    if (path === 'protocol/state') return idle;
    if (path.startsWith('protocol/request/')) return {status:'pending'};
    throw new Error(path);
  });
  const running = executePlan(plan, ctx).catch(error => error);
  const options = await sent.promise;
  const id = ctx.guard.read().request_id;
  expect(JSON.parse(fetchWithCsrfToken.mock.calls[0][1].body)).not.toHaveProperty('request_id');
  expect(JSON.parse(options.body)).toMatchObject({destination_token:'reviewed',request_id:id});
  await expect(ctx.stop()).rejects.toThrow('Start unconfirmed');
  expect((await running).message).toContain('Start unconfirmed');
  expect(options.signal.aborted).toBe(true);
  expect(ui.protocolStartActive.current).toBe(false);
  late.resolve({success:true,job_id:'stale'});
  await Promise.resolve();
  expect(ui.setProtocol).not.toHaveBeenCalled();
  expect(ui.setProtocolSettings).not.toHaveBeenCalled();
  expect(fetchWithHardwareApproval).toHaveBeenCalledTimes(1);
  expect(ctx.request.mock.calls.at(-1)[0]).toBe('protocol/request/' + id);
});
