import { deadlineAfter, planPause, planRequest, withinPlanDeadline } from './vd2PlanIO';
import { planGuard, reconcileRecording, recoveryWarning } from './vd2PlanRecovery';
import { sampleFields } from './vd2SamplePositions';
import { movePlanStage, verifyPlanStage } from './VD2TranslationStages';
import { canFindPulse, flashSweeps, planReference } from './vd2PlanReference';

const guided = 'paired/measurement/';

export const bruitMinimum = mode => mode === 'fluorescence' ? 1 : mode === 'precision' ? 8 : 2;
export const validBruitFrames = (count, mode) => /^[1-9]\d*$/.test(count)
  && Number(count) >= bruitMinimum(mode) && Number(count) <= 65535;
export const gainLimit = values => Math.min(63, values?.operating_mcp_gain_max ?? (values?.live_mcp_gain_max || 63));
export const validGain = (gain, limit) => /^\d+$/.test(gain) && Number(gain) <= limit;

async function checkSetup(ctx, gain, sweep, apply = false) {
  ctx.check();
  const state = await ctx.request('state');
  ctx.check();
  // Reuse the gain readback to catch a changed setup before moving or recording.
  const expected = ctx.values || {};
  if ((expected.grating_index != null && state.values?.grating_index !== expected.grating_index)
      || (expected.wavelength_nm != null && state.values?.wavelength_nm !== expected.wavelength_nm)
      || (sweep != null && state.values?.time_range !== sweep))
    throw new Error('VD2 optics or sweep changed. Check the current settings before repeating the plan.');
  if (state.values?.operating_mcp_gain === gain) return;
  if (!apply || state.values?.operating_mcp_gain == null)
    throw new Error('II-Gain ' + gain + ' is not confirmed. Check VD2.');
  ctx.progress('Setting II-Gain ' + gain);
  const result = await ctx.request('parameter/mcp_gain', {value:gain});
  ctx.check();
  if (result.value !== gain || result.values?.operating_mcp_gain !== gain)
    throw new Error('VD2 did not confirm II-Gain ' + gain + '.');
}

function requireJob(state, id) {
  if (!id || id !== state?.job_id) throw new Error('VD2 job changed. Check the current measurement.');
  if (['failed', 'stopped', 'cancelled', 'bruit_required'].includes(state.status))
    throw new Error(state.error || 'Measurement ' + state.status);
}

async function waitFor(ctx, seconds, inspect) {
  const end = deadlineAfter(seconds * 1000);
  while (performance.now() < end) {
    ctx.check();
    const data = await ctx.request('protocol/state', undefined, end);
    ctx.check();
    const result = inspect(data);
    if (result) return result;
    await withinPlanDeadline(ctx.pause, ctx.signal, end, 'Measurement timed out. Check VD2 before continuing.');
  }
  throw new Error('Measurement timed out. Check VD2 before continuing.');
}

// Older Web processes only support "latest" on the guided route. Keep the
// handoff blocked unless that choice is unambiguous and matches the first job.
async function checkSharedBruit(ctx, job, reference) {
  if (!reference || job.bruit_artifact_id === reference) return;
  if (!job.bruit_artifact_id) {
    const project = await ctx.request('protocol/project?' + new URLSearchParams({ output_root:ctx.folder }));
    const completed = (project.bruit_options || []).filter(item => item.status === 'completed')
      .sort((a,b) => (b.completed_at || '').localeCompare(a.completed_at || ''));
    if (completed[0]?.id === reference && completed[0].completed_at &&
        completed[0].completed_at !== completed[1]?.completed_at) return;
  }
  throw new Error('Shared Bruit changed. Verify the project and the Web version.');
}

async function pairedRow(ctx, body, count, frames, reference) {
  const record = frames !== null;
  const item = ctx.guard.begin('paired');
  const stop = command => ctx.setStop(() => reconcileRecording(ctx.guard, item, ctx.transport, {stop:true, command}));
  const action = async (name, payload) => {
    // A lost transition reply may have changed the active sub-job.
    stop();
    let data;
    try { data = await ctx.request(guided + name, payload); }
    catch (error) {
      if (name === 'start' && error.rejected) ctx.guard.clear(item);
      throw error;
    }
    const job = data.measurement;
    if (job?.request_id && job.request_id !== item.request_id)
      throw new Error('VD2 returned a different start request.');
    if (name === 'start' && job?.job_id) ctx.guard.update(item, {job_id:job.job_id});
    if (job?.job_id !== item.job_id) throw new Error('VD2 job changed. Check the current measurement.');
    ctx.update?.(data.paired, job);
    return job;
  };
  const initial = {...ctx.paired};
  delete initial.sample_voice;
  let job = await action('start', { ...initial, ...body, request_id:item.request_id, pair_limit: count, measure_bruit: record,
    bruit_frames: frames, reuse_bruit: reference || 'latest' });
  const job_id = job?.job_id;
  requireJob(job, job_id);
  const cancel = ['paired/measurement/acknowledge', {job_id, action:'cancel'}];
  stop(cancel);
  if (job.status === 'awaiting_bruit_block') {
    await ctx.ask('Block light for Bruit', 'Light is blocked');
    ctx.check();
    job = await action('bruit', { job_id, light_blocked: true });
    requireJob(job, job_id);
  }
  if (job.status === 'bruit') {
    const dark = job.bruit_job_id;
    if (!dark) throw new Error('Missing Bruit job.');
    stop(['protocol/stop', {job_id:dark}]);
    job = await waitFor(ctx, 180 + frames / 2, state => {
      const current = state.paired_measurement;
      requireJob(current, job_id);
      if (current.status === 'awaiting_faraday') return current;
      if (current.status !== 'bruit' || state.job_id !== dark) throw new Error('Bruit recording changed.');
      ctx.progress('Bruit · ' + (state.frames_recorded || 0) + ' / ' + frames);
      return null;
    });
    stop(cancel);
  }
  if (job.status !== 'awaiting_faraday' || (record && !job.bruit_artifact_id))
    throw new Error('Bruit could not be verified.');
  const ref = reference || job.bruit_artifact_id;
  await checkSharedBruit(ctx, job, reference);
  await ctx.open(job.requires_light_block);
  await checkSharedBruit(ctx, job, reference);
  ctx.check();
  const accepted = await action('confirm', { job_id, faraday_open:true,
    ...(job.requires_light_block && {light_restored:true}) });
  requireJob(accepted, job_id);
  const id = accepted.paired_job_id;
  if (!id) throw new Error('Missing ABS/BASE job.');
  stop(['paired/stop', {job_id:id}]);
  const saved = await waitFor(ctx, 180 + count, state => {
    const current = state.paired_measurement;
    const run = state.paired;
    requireJob(current, job_id);
    requireJob(run, id);
    ctx.progress('ABS/BASE · ' + run.pairs_recorded + ' / ' + count + ' pairs');
    if (current.status === 'paired') return null;
    if (current.status !== 'completed' || !current.close_faraday || !current.h5_path ||
        run.status !== 'completed' || !run.bruit_artifact_id || (ref && run.bruit_artifact_id !== ref) ||
        !(run.pairs_recorded > 0) || (initial.mode === 'fixed' && run.pairs_recorded !== count))
      throw new Error('Check the saved ABS/BASE file, pair count and Bruit.');
    return run;
  });
  stop();
  await ctx.close();
  const closed = await action('acknowledge', {job_id, action:'closed'});
  requireJob(closed, job_id);
  if (closed.close_faraday) throw new Error('Faraday confirmation was not accepted.');
  ctx.guard.clear(item);
  ctx.setStop(null);
  return saved.bruit_artifact_id;
}

async function fluorescenceRow(ctx, body, count, noiseFrames, reference) {
  let name = body.sample_name;
  const phaseRun = async (phase, frames, reuse) => {
    ctx.check();
    let job, item;
    const beforeStart = () => {
      ctx.check();
      if (!item) {
        item = ctx.guard.begin('protocol');
        ctx.setStop(() => reconcileRecording(ctx.guard, item, ctx.transport, {stop:true}));
      }
      return item.request_id;
    };
    await withinPlanDeadline(signal => ctx.onRecord(phase, { signal, beforeStart,
      onRejected:() => { if (item) ctx.guard.clear(item); }, body:{ output_root:body.output_root, sample_description:body.sample_description,
      ...(body.sample_voice && {sample_voice:body.sample_voice}), phase, run_name:name,
      ...(body.cherenkov_token && {cherenkov_token:body.cherenkov_token, reference_sample:body.sample_name}),
      expected_mcp_gain:body.expected_mcp_gain, frames_per_his:String(frames), reuse_bruit:reuse },
      checkPlan:ctx.check, onAccepted:value => {
        ctx.check();
        job = value;
        if (job?.job_id) {
          if (!item) beforeStart();
          ctx.guard.update(item, {job_id:job.job_id});
          ctx.setStop(() => reconcileRecording(ctx.guard, item, ctx.transport,
            {stop:true, command:['protocol/stop', {job_id:job.job_id}]}));
        }
      } }), ctx.signal, deadlineAfter(60000));
    ctx.check();
    if (!job?.job_id) throw new Error('Recording was not accepted. Check the acquisition status.');
    const noise = phase === 'FLUORESCENCE_BRUIT';
    const saved = await waitFor(ctx, 180 + frames, state => {
      requireJob(state, job.job_id);
      if (state.phase !== (noise ? 'BRUIT' : 'FLUORESCENCE')) throw new Error('Recording phase changed.');
      ctx.progress((noise ? 'Bruit' : 'Fluorescence') + ' · ' + (state.frames_recorded || 0) + ' / ' + frames);
      if (state.status !== 'completed') return null;
      if (!state.h5_path || state.frame_count !== frames ||
          (noise ? !state.artifact_id : state.bruit_reference !== reuse))
        throw new Error('Check the saved file, frame count and Bruit.');
      return state;
    });
    ctx.guard.clear(item);
    ctx.setStop(null);
    name = saved.sample_name;
    return saved;
  };
  const ref = noiseFrames !== null ? (await phaseRun('FLUORESCENCE_BRUIT', noiseFrames, 'none')).artifact_id : reference;
  if (!ref) throw new Error('No matching fluorescence Bruit.');
  await ctx.open(false);
  await phaseRun('FLUORESCENCE', count, ref);
  await ctx.close();
  return ref;
}

// The controller belongs to this invocation. Recovery gets its own deadlines
// and is never coupled to an aborted poll or to the next invocation.
export async function executePlan(plan, options) {
  const { controller = new AbortController(), request:transport = planRequest, guard = planGuard() } = options;
  const { signal } = controller;
  if (guard.read()) throw new Error(recoveryWarning);
  const check = () => {
    options.check();
    if (signal.aborted) throw new Error('Plan stopped.');
  };
  let stop;
  const setStop = handler => {
    if (signal.aborted) return;
    let result;
    stop = handler && ((operator = true) => {
      if (!result) {
        controller.abort();
        result = Promise.resolve().then(() => handler(operator));
      }
      return result;
    });
    options.setStop(stop);
  };
  const request = async (path, body, end) => {
    check();
    const value = await withinPlanDeadline(local => transport(path, body, local), signal,
      end ?? deadlineAfter(body ? 60000 : 30000),
      end ? 'Measurement timed out. Check VD2 before continuing.' : undefined);
    check();
    return value;
  };
  const cleanup = (path, body) => withinPlanDeadline(local => transport(path, body, local), null, deadlineAfter(10000));
  const ctx = {pause:planPause, verify:verifyPlanStage, move:movePlanStage, ...options,
    transport, request, cleanup, guard, signal, check, setStop};
  try {
    await runRows(plan, ctx);
    check();
  } catch (error) {
    if (stop) {
      try { await stop(false); }
      catch (cause) { throw new Error(error.message + ' · ' + cause.message); }
    }
    throw error;
  }
}

async function runRows(plan, ctx) {
  const { rows, share } = plan;
  const { sampleMap, check, ask } = ctx;
  const references = new Map();
  if (!rows.length || (!share && !ctx.measureBruit)) throw new Error('Review the Bruit settings.');
  const mode = ctx.paired ? ctx.paired.mode : 'fluorescence';
  if (plan.cherenkov && !canFindPulse(ctx.values)) throw new Error('Review flash timing and Kymera first.');
  const noise = rows.map(row => {
    if (plan.cherenkov && (!flashSweeps.includes(row.sweep) || (row.automatic && !ctx.paired)))
      throw new Error('Review the sweep and II-Gain mode for ' + row.name);
    if (!validGain(row.gain, gainLimit(ctx.values))) throw new Error('Invalid II-Gain for ' + row.name);
    if (!ctx.measureBruit) {
      if (!ctx.paired) {
        const gain = Number(row.gain);
        const reference = ctx.referenceForGain ? ctx.referenceForGain(gain, plan.cherenkov ? row.sweep : undefined) : ctx.reference;
        if (!reference) throw new Error('No matching fluorescence Bruit for II-Gain ' + gain);
        return reference;
      }
      return null;
    }
    const count = (share ? plan.sharedFrames : row.bruitFrames) ?? ctx.paired?.bruit_frames ?? ctx.noiseFrames;
    if (!validBruitFrames(count, mode)) throw new Error('Invalid Bruit frame count for ' + row.name);
    return Number(count);
  });
  await ctx.verify(rows.map(row => row.mm), false, ctx.signal);
  check();
  await ask('Close Faraday before moving the sample holder', 'Faraday is closed');
  for (const [index, item] of rows.entries()) {
    check();
    const count = Number(item.count);
    let gain = Number(item.gain);
    ctx.row(index);
    ctx.progress('Checking VD2');
    const status = await ctx.request('protocol/state');
    if (status.acquisition_active !== false || status.paired?.active || status.paired_measurement?.close_faraday ||
        ['awaiting_bruit_block', 'bruit', 'awaiting_faraday', 'paired'].includes(status.paired_measurement?.status) ||
        status.queue_full) throw new Error('VD2 is busy. Check the acquisition and Faraday.');
    check();
    const sweep = plan.cherenkov ? item.sweep : ctx.values?.time_range;
    if (!plan.cherenkov) await checkSetup(ctx, gain, sweep, true);
    ctx.progress('Moving to ' + item.mm + ' mm');
    sampleMap.setMoving?.(true);
    try {
      await ctx.move(item.mm, check, ctx.setStop, ctx.signal, ctx.guard);
    } finally { sampleMap.setMoving?.(false); }
    check();
    const fields = sampleFields(item);
    if (rows.some((r,i) => i !== index && r.name.trim().toLowerCase() === fields.runName.toLowerCase())) {
      const suffix = (plan.cherenkov ? '_' + item.sweep.replace(' ', '') : '')
        + (plan.cherenkov && item.automatic ? '_Auto' : '_G' + gain) + '_' + (index + 1);
      fields.runName = fields.runName.slice(0,120 - suffix.length) + suffix;
    }
    if (!sampleMap.voiceEnabled) fields.sampleVoice = null;
    sampleMap.onSelection?.(sampleMap.folder, fields);
    const trace = plan.cherenkov ? await planReference(ctx, item, fields.runName) : null;
    if (trace) {
      gain = trace.gain;
      await checkSetup(ctx, gain, sweep, true);
    }
    const group = trace ? [trace.time_range, gain, trace.key].join('/') : String(gain);
    const reuse = share && references.get(group);
    const frames = ctx.measureBruit && !reuse ? noise[index] : null;
    const body = {output_root:ctx.folder, sample_name:fields.runName, sample_description:fields.sampleDescription,
      expected_mcp_gain:gain,
      ...(trace && {cherenkov_token:trace.token}),
      ...(trace && ctx.paired && {reference_calibration_key:trace.key, band:{...ctx.paired.band, ...trace.reference}}),
      ...(fields.sampleVoice && {sample_voice:fields.sampleVoice})};
    const verify = async () => { check(); await ctx.verify([item.mm], true, ctx.signal); await checkSetup(ctx, gain, sweep); };
    ctx.open = async blocked => {
      await verify();
      await ask((blocked ? 'Restore light and open' : 'Open') + ' Faraday for ' + item.name,
        blocked ? 'Light restored and Faraday open' : 'Faraday is open');
      await verify();
    };
    ctx.close = async () => {
      check();
      await ask('Close Faraday · ' + item.name + ' saved', 'Faraday is closed');
      check();
    };
    await verify();
    ctx.progress(frames !== null ? 'Preparing Bruit · ' + frames + ' frames' : 'Checking Bruit');
    const run = ctx.paired ? pairedRow : fluorescenceRow;
    const reference = await run(ctx, body, count, frames, reuse || (!ctx.measureBruit && !ctx.paired ? noise[index] : null));
    if (share) references.set(group, reference);
  }
}
