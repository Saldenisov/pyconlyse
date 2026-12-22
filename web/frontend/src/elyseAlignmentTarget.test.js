import {followElyseTarget, targetLimits, validateTarget} from './elyseAlignmentTarget';
import workspace from './elyseSupervisionWorkspace.json';

function rig(line = 'deviated', index = 0, mode = 1) {
  const row = {...workspace.lines[line].rows[index],commandLine:line};
  const {bank,index:channel} = row.consigne;
  const data = Array(10).fill(0);
  const record = {data,age_seconds:0.1,stale:false,error:{status:false,code:0},
    lv_type:{type:'Cluster',name:bank,fields:data.map(() => ({type:'DBL'}))}};
  const read = jest.fn(async () => ({server_state:'ON',snapshot:{publications:{[bank]:record}}}));
  const change = value => {data[channel] = value;};
  const moves = [];
  let time = 0;
  const axis = targetLimits(row);
  const button = jest.fn(op => {
    if (op.endsWith('.range')) {mode = mode === 10 ? 1 : 10; return;}
    const sign = op.includes('increase') ? 1 : -1;
    const step = op.endsWith('_large') ? axis.step * mode : mode === 10 ? axis.step : axis.small;
    change(data[channel]+sign*step);
  });
  const sequence = jest.fn(async (ops, session, guard) => {
    if (!session) return 'session1';
    guard();
    expect(session).toBe('session1');
    expect(ops).toHaveLength(1);
    moves.push(ops[0]);
    button(ops[0]);
  });
  const run = (goal, overrides) => followElyseTarget({row, start:data[channel], target:()=>goal,
    sequence,telemetry:read,checkpoint:jest.fn(),progress:jest.fn(),now:()=>time,sleep:async ms=>{time+=ms;},...overrides});
  return {run,row,read,button,moves,change,record};
}

test.each([['deviated',0,1,0.3],['deviated',5,10,-0.2],['direct',5,1,-0.22],
  ['direct',1,10,2],['direct',2,1,10]])('converges on %s.%s using only native arrows in X%s',async (line,index,mode,value) => {
  const sim = rig(line,index,mode);
  expect(await sim.run(value)).toBeCloseTo(value);
  expect(sim.moves.every(op => op.startsWith('magnets.'+line+'.'+index+'.') && /\.(increase|decrease)(_large)?$/.test(op))).toBe(true);
  expect(sim.moves[0]).not.toMatch(/_large/);
});

test('new wheel direction replaces the old destination, cancellation blocks the next click',async () => {
  const sim=rig('direct',6,10);
  let goal=0.5;
  await sim.run(goal,{target:()=>goal,progress:()=>{goal=0;}});
  expect(sim.moves).toEqual(['magnets.direct.6.increase','magnets.direct.6.decrease']);
  let stopped=false;
  await expect(sim.run(-0.3,{progress:()=>{stopped=true;},checkpoint:()=>{if(stopped)throw new Error('stop');}})).rejects.toThrow('stop');
  expect(sim.moves).toHaveLength(3);
});

test('no blind small moves, retries, or writes on stale telemetry or external changes',async () => {
  const sim=rig();
  await expect(sim.run(0.01)).rejects.toThrow('X1/X10');
  sim.record.stale=true;
  await expect(sim.run(0.1)).rejects.toThrow('fresh');
  sim.record.stale=false;
  await expect(sim.run(0.1,{start:1})).rejects.toThrow('elsewhere');
  expect(sim.moves).toHaveLength(0);
  sim.button.mockImplementation(()=>{});
  await expect(sim.run(0.4)).rejects.toThrow('not confirmed');
  expect(sim.moves).toHaveLength(1);
  expect(()=>validateTarget(rig('direct',2).row,181)).toThrow();
  expect(()=>validateTarget(rig('deviated',5).row,-5.1)).toThrow();
});

test('unexpected step stops without an opposite correction',async () => {
  const sim=rig();
  sim.button.mockImplementation(()=>sim.change(1));
  await expect(sim.run(0.4)).rejects.toThrow('Unexpected');
  expect(sim.moves).toHaveLength(1);
});

test('X1 confirmation is session-specific and an unexpected X10 step halts the sequence',async () => {
  const sim=rig('deviated',0,10);
  await expect(sim.run(0.05,{range:{session:'old-session',mode:1,at:0}})).rejects.toThrow('X1/X10');
  expect(sim.moves).toHaveLength(0);
  await expect(sim.run(0.05,{range:{session:'session1',mode:1,at:0}})).rejects.toThrow('Unexpected');
  expect(sim.moves).toEqual(['magnets.deviated.0.increase']);
});

test.each([[1,1],[1,10],[2,1],[2,10]])('Focale and phase reach the default step from either range: row %s X%s',async (index,mode)=>{
  const sim=rig('direct',index,mode);
  sim.change(index === 1 ? 4.02455846426619e-15 : 161);
  const goal = index === 1 ? 1 : 166;
  expect(await sim.run(goal)).toBeCloseTo(goal);
  expect(sim.moves.some(op=>op.endsWith('range'))).toBe(false);
});

test.each([[1,1.2],[2,6]])('selects X1 once for a fine remainder on direct.%s',async(index,goal)=>{
  const sim=rig('direct',index,10);
  expect(await sim.run(goal)).toBeCloseTo(goal);
  expect(sim.moves[1]).toBe('magnets.direct.'+index+'.range');
  expect(sim.moves.filter(op=>op.endsWith('range'))).toHaveLength(1);
  expect(sim.moves[2]).toBe('magnets.direct.'+index+'.increase');
});

test('a confirmed five-degree step allows a subsequent one-degree step without a probe',async()=>{
  const sim=rig('direct',2,10);
  let range;
  await sim.run(5,{onRange:value=>{range=value;}});
  await expect(sim.run(4,{range:{...range,at:0}})).rejects.toThrow('X1/X10');
  expect(await sim.run(4,{range})).toBe(4);
  expect(sim.moves).toEqual(['magnets.direct.2.increase','magnets.direct.2.range','magnets.direct.2.decrease']);
});

test('a range toggle is never retried and an unconfirmed step stops the sequence',async()=>{
  const sim=rig('direct',1,10);
  sim.button.mockImplementationOnce(()=>{});
  await expect(sim.run(0.5,{range:{session:'session1',mode:10,at:0}})).rejects.toThrow('Unexpected');
  expect(sim.moves).toEqual(['magnets.direct.1.range','magnets.direct.1.increase']);
});

test('rechecks the latest target at dispatch, even if it changes during preflight', async () => {
  const sim=rig('deviated',0,10);
  let goal=0.1;
  const dispatched=[];
  await sim.run(goal,{target:()=>goal,sequence:async (ops,session,guard)=>{
    if (!session) return 'session';
    goal=0;
    guard();
    dispatched.push(ops[0]);
  }});
  expect(dispatched).toEqual([]);
});

test('wheel destinations do not replace the physical SuperVision click increments',()=>{
  expect(targetLimits(rig('direct',1).row)).toMatchObject({wheel:5,step:1,small:0.1});
  expect(targetLimits(rig('direct',2).row)).toMatchObject({wheel:5,step:5,small:1});
  for(const row of [rig('direct',5).row,rig('deviated',0).row]){
    expect(targetLimits(row)).toMatchObject({wheel:1,step:0.1,small:0.01});
  }
});

test('queued row refuses a new SuperVision session before the first event', async()=>{
  const sim=rig();
  await expect(sim.run(1,{expectedSession:'older'})).rejects.toThrow('session changed');
  expect(sim.moves).toHaveLength(0);
});
