import { fetchWithHardwareApproval } from '../api/csrfRequest';
import { sampleFields } from './vd2SamplePositions';
import { movePlanStage, verifyPlanStage } from './VD2TranslationStages';
import { canFindPulse, flashSweeps, planReference } from './vd2PlanReference';

const api = '/api/pump-probe-vd2/';
const guided = 'paired/measurement/';
const pause = () => new Promise(resolve => setTimeout(resolve, 600));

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

async function request(path, body) {
  const options = { credentials: 'include', cache: 'no-store' };
  if (body) Object.assign(options, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
  });
  const response = await fetchWithHardwareApproval(api + path, options);
  const data = await response.json();
  if (!response.ok || !data.success) throw new Error(data.error || 'VD2 request failed: ' + path);
  return data;
}

function requireJob(state, id) {
  if (!id || id !== state?.job_id) throw new Error('VD2 job changed. Check the current measurement.');
  if (['failed', 'stopped', 'cancelled', 'bruit_required'].includes(state.status))
    throw new Error(state.error || 'Measurement ' + state.status);
}

async function waitFor(ctx, seconds, inspect) {
  const end = Date.now() + seconds * 1000;
  while (Date.now() < end) {
    ctx.check();
    const data = await ctx.request('protocol/state');
    ctx.check();
    const result = inspect(data);
    if (result) return result;
    await ctx.pause();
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
  const action = async (name, payload) => {
    const data = await ctx.request(guided + name, payload);
    ctx.update?.(data.paired, data.measurement);
    return data.measurement;
  };
  const initial = {...ctx.paired};
  delete initial.sample_voice;
  let job = await action('start', { ...initial, ...body, pair_limit: count, measure_bruit: record,
    bruit_frames: frames, reuse_bruit: reference || 'latest' });
  const job_id = job?.job_id;
  requireJob(job, job_id);
  const cancel = () => action('acknowledge', {job_id, action:'cancel'});
  ctx.setStop(cancel);
  if (job.status === 'awaiting_bruit_block') {
    await ctx.ask('Block light for Bruit', 'Light is blocked');
    ctx.check();
    job = await action('bruit', { job_id, light_blocked: true });
    requireJob(job, job_id);
  }
  if (job.status === 'bruit') {
    const dark = job.bruit_job_id;
    ctx.setStop(() => ctx.request('protocol/stop', {job_id:dark}));
    job = await waitFor(ctx, 180 + frames / 2, state => {
      const current = state.paired_measurement;
      requireJob(current, job_id);
      if (current.status === 'awaiting_faraday') return current;
      if (current.status !== 'bruit' || state.job_id !== dark) throw new Error('Bruit recording changed.');
      ctx.progress('Bruit · ' + (state.frames_recorded || 0) + ' / ' + frames);
      return null;
    });
    ctx.setStop(cancel);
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
  ctx.setStop(() => ctx.request('paired/stop', {job_id:id}));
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
  ctx.setStop(null);
  await ctx.close();
  const closed = await action('acknowledge', {job_id, action:'closed'});
  requireJob(closed, job_id);
  if (closed.close_faraday) throw new Error('Faraday confirmation was not accepted.');
  return saved.bruit_artifact_id;
}

async function fluorescenceRow(ctx, body, count, noiseFrames, reference) {
  let name = body.sample_name;
  const phaseRun = async (phase, frames, reuse) => {
    ctx.check();
    let job;
    await ctx.onRecord(phase, { body:{ output_root:body.output_root, sample_description:body.sample_description,
      ...(body.sample_voice && {sample_voice:body.sample_voice}), phase, run_name:name,
      ...(body.cherenkov_token && {cherenkov_token:body.cherenkov_token, reference_sample:body.sample_name}),
      expected_mcp_gain:body.expected_mcp_gain, frames_per_his:String(frames), reuse_bruit:reuse },
      checkPlan:ctx.check, onAccepted:value => { job = value; } });
    if (!job?.job_id) throw new Error('Recording was not accepted. Check the acquisition status.');
    const noise = phase === 'FLUORESCENCE_BRUIT';
    ctx.setStop(() => ctx.request('protocol/stop', {job_id:job.job_id}));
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

// Only the recipe persists. Each explicit start gets new jobs and a new Bruit cache.
export async function executePlan(plan, options) {
  const ctx = { request, pause, verify:verifyPlanStage, move:movePlanStage, ...options };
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
  await ctx.verify(rows.map(row => row.mm));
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
        status.queue_full) throw new Error('VD2 is busy. Check the acquisition and Faraday.');
    check();
    const sweep = plan.cherenkov ? item.sweep : ctx.values?.time_range;
    if (!plan.cherenkov) await checkSetup(ctx, gain, sweep, true);
    ctx.progress('Moving to ' + item.mm + ' mm');
    sampleMap.setMoving?.(true);
    try {
      await ctx.move(item.mm, check, ctx.setStop);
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
    const verify = async () => { check(); await ctx.verify([item.mm], true); await checkSetup(ctx, gain, sweep); };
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
