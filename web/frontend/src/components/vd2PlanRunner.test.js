import { executePlan } from './vd2PlanRunner';

const rows = [
  {name:'Water', kind:'water', mm:4, path:'10', count:'200',gain:'0'},
  {name:'Test', kind:'sample', mm:22, path:'5', count:'300',gain:'0'},
];
function scenario() {
  const events = [];
  let active;
  const jobs = [];
  let sequence = 0;
  let gain = 0;
  const ctx = {
    sampleMap:{folder:'project'}, folder:'project', measureBruit:true, noiseFrames:'100',
    check:jest.fn(), row:jest.fn(), progress:jest.fn(), setStop:jest.fn(), pause:jest.fn(),
    verify:jest.fn(), move:async mm => events.push(mm), ask:async (_,label) => events.push(label),
    onRecord:async (phase,{body,onAccepted}) => {
      jobs.push(body);
      const noise = phase === 'FLUORESCENCE_BRUIT';
      const job = {job_id:++sequence, sample_name:body.run_name, phase:noise?'BRUIT':'FLUORESCENCE'};
      onAccepted(job);
      active = {...job,acquisition_active:false,status:'completed',h5_path:'saved',frame_count:Number(body.frames_per_his),
        artifact_id:'dark' + sequence, bruit_reference:body.reuse_bruit};
    },
    request:jest.fn(async (path,body) => {
      if (path === 'state') return {values:{operating_mcp_gain:gain}};
      if (path === 'parameter/mcp_gain') {
        gain = body.value;
        return {value:gain,values:{operating_mcp_gain:gain}};
      }
      if (path === 'protocol/state') return active || {acquisition_active:false};
      if (path.endsWith('/start')) {
        jobs.push(body);
        const job = {job_id:++sequence, status:'awaiting_faraday',
          bruit_artifact_id:body.measure_bruit ? 'dark' + sequence : body.reuse_bruit};
        active = {paired_measurement:job};
        return {measurement:body.measure_bruit ? {...job,status:'bruit',bruit_job_id:'dark'} : job};
      }
      if (path.endsWith('/confirm')) {
        const job = {...active.paired_measurement,status:'paired',paired_job_id:'pairs'};
        active = {paired_measurement:{...job,status:'completed',h5_path:'saved',close_faraday:true},
          paired:{status:'completed',job_id:'pairs',pairs_recorded:jobs.at(-1).pair_limit,
            bruit_artifact_id:job.bruit_artifact_id}};
        return {measurement:job};
      }
      if (path.endsWith('/acknowledge')) {
        active = null;
        return {measurement:{job_id:body.job_id,status:'completed',close_faraday:false}};
      }
      throw new Error('Unexpected request ' + path);
    }),
  };
  return {ctx,events,jobs};
}

test('10 Hz pins one Bruit and waits for manual Faraday closure before each move', async () => {
  const {ctx,events,jobs} = scenario();
  ctx.paired = {mode:'fixed',bruit_frames:100,reference_calibration_key:'cal',sample_voice:{data:'unrelated'}};
  await executePlan({rows,share:true},ctx);
  expect(events).toEqual(['Faraday is closed',4,'Faraday is open','Faraday is closed',22,'Faraday is open','Faraday is closed']);
  expect(jobs[0]).toMatchObject({sample_name:'Water',measure_bruit:true,pair_limit:200,reference_calibration_key:'cal'});
  expect(jobs[1]).toMatchObject({sample_name:'Test',measure_bruit:false,reuse_bruit:'dark1',pair_limit:300});
  expect(jobs[1].sample_voice).toBeUndefined();
});

test('an older server must still show the same latest Bruit before an operator opens Faraday', async () => {
  const {ctx,events} = scenario();
  ctx.paired = {mode:'fixed',bruit_frames:100};
  const send = ctx.request;
  ctx.request = async (path, body) => {
    if (path.startsWith('protocol/project?')) return {bruit_options:[{id:'other',status:'completed',completed_at:'now'}]};
    const data = await send(path,body);
    if (path.endsWith('/start') && !body.measure_bruit) delete data.measurement.bruit_artifact_id;
    return data;
  };
  await expect(executePlan({rows,share:true},ctx)).rejects.toThrow('Shared Bruit changed');
  expect(events.filter(e=>e==='Faraday is open')).toHaveLength(1);
});

test.each([true,false])('fluorescence per-row integrations, share=%s', async share => {
  const {ctx,jobs} = scenario();
  await executePlan({rows,share},ctx);
  expect(jobs.filter(j=>j.phase==='FLUORESCENCE_BRUIT')).toHaveLength(share ? 1 : 2);
  expect(jobs.filter(j=>j.phase==='FLUORESCENCE').map(j=>[j.run_name,j.frames_per_his,j.reuse_bruit]))
    .toEqual([['Water','200','dark1'],['Test','300',share?'dark1':'dark3']]);
});

test('project Bruit bypasses all new dark captures', async () => {
  const {ctx,jobs} = scenario();
  await executePlan({rows,share:true},{...ctx,measureBruit:false,reference:'existing'});
  expect(jobs.map(j=>j.reuse_bruit)).toEqual(['existing','existing']);
});

test.each([true,false])('repeat rows 0,10,0 pin two distinct dark references, paired=%s', async paired => {
  const {ctx,jobs} = scenario();
  if (paired) ctx.paired = {mode:'fixed',bruit_frames:100};
  await executePlan({share:true,sharedFrames:'110',rows:[rows[0],{...rows[0],gain:'10'},rows[1]]},ctx);
  const captures = paired ? jobs : jobs.filter(j=>j.phase==='FLUORESCENCE');
  expect(captures.map(j=>j.expected_mcp_gain)).toEqual([0,10,0]);
  expect(captures.map(j=>j.sample_name ?? j.run_name)).toEqual(['Water_G0_1','Water_G10_2','Test']);
  expect(captures[2].reuse_bruit).toBe('dark1');
  if (paired) expect(jobs.map(j=>j.bruit_frames)).toEqual([110,110,null]);
  else expect(captures.map(j=>j.reuse_bruit)).toEqual(['dark1','dark3','dark1']);
});

test('a rejected or stale gain readback blocks recording', async () => {
  const {ctx,jobs} = scenario();
  const send = ctx.request;
  ctx.request = (path,body) => path === 'parameter/mcp_gain'
    ? {value:10,values:{operating_mcp_gain:0}} : send(path,body);
  await expect(executePlan({share:true,rows:[{...rows[0],gain:'10'}]},ctx)).rejects.toThrow('confirm II-Gain');
  expect(jobs).toHaveLength(0);
});

test.each([true,false])('plan sends shared or sample-specific counts to both acquisition paths, share=%s', async share => {
  const plan = {share, sharedFrames:'180', rows:rows.map((row,i) => ({...row,bruitFrames:String(120+i*40)}))};
  const paired = scenario();
  paired.ctx.paired = {mode:'fixed',bruit_frames:99,photodiode_mode:'auto'};
  await executePlan(plan, paired.ctx);
  expect(paired.jobs.map(j=>j.bruit_frames)).toEqual(share ? [180,null] : [120,160]);
  expect(paired.jobs.map(j=>j.photodiode_mode)).toEqual(['auto','auto']);
  const fluorescence = scenario();
  await executePlan(plan, fluorescence.ctx);
  expect(fluorescence.jobs.filter(j=>j.phase==='FLUORESCENCE_BRUIT').map(j=>j.frames_per_his))
    .toEqual(share ? ['180'] : ['120','160']);
});

test.each(['7','65536','8.5',''])('bad precision Bruit count %s in row two blocks every move', async count => {
  const {ctx,events} = scenario();
  ctx.paired = {mode:'precision',bruit_frames:100};
  await expect(executePlan({share:false, rows:[rows[0],{...rows[1],bruitFrames:count}]},ctx))
    .rejects.toThrow('Invalid Bruit frame count for Test');
  expect(events).toHaveLength(0);
  expect(ctx.verify).not.toHaveBeenCalled();
});

test('stage disagreement prevents the first recording', async () => {
  const {ctx,jobs} = scenario();
  ctx.verify.mockResolvedValueOnce(4).mockRejectedValueOnce(new Error('Position changed'));
  await expect(executePlan({rows,share:true},ctx)).rejects.toThrow('Position changed');
  expect(jobs).toHaveLength(0);
});

test('never advances if closure is declined or a job is replaced', async () => {
  const {ctx,events} = scenario();
  ctx.ask = async (_,label) => { if (label === 'Faraday is closed' && events.length) throw new Error('cancel'); };
  await expect(executePlan({rows,share:true},ctx)).rejects.toThrow('cancel');
  expect(events).toEqual([4]);
  ctx.ask = jest.fn();
  const original = ctx.request;
  ctx.request = (path, body) => path === 'protocol/state' ? {acquisition_active:false,job_id:'other'} : original(path,body);
  await expect(executePlan({rows,share:true},ctx)).rejects.toThrow('job changed');
  expect(events).toEqual([4,4]);
});
