import workspace from './elyseSupervisionWorkspace.json';
import {planShared,savedShared,checkShared,restoreShared,sharedChanged,needsMode} from './vd2SharedAlignment';

function fixture(focus,phase) {
  const snapshot={elyse:[],elyse_shared:true,elyse_channels:workspace.lines.direct.rows.slice(1,3).map((row,i)=>({
    id:row.index,uid:row.uid,line:'direct',unit:row.unit,name:row.label,consigne:{quality:'FRESH',value:i?phase:focus},
    lecture:{quality:'FRESH',value:i?66.01:49.9}
  }))};
  const publications={};
  for (const [bank,value] of [['C7NI6703',50],['C8NI6703',160]]) {
    const data=Array(10).fill(0);
    data[5]=value;
    publications[bank]={data,age_seconds:.1,stale:false,error:{status:false,code:0},
      lv_type:{type:'Cluster',name:bank,fields:data.map(()=>({type:'DBL'}))}};
  }
  const telemetry=jest.fn(async()=>({server_state:'ON',snapshot:{publications}}));
  const calls=[];
  const sequence=jest.fn(async([operation],session,guard)=>{
    if(!session)return 's';
    guard();
    calls.push(operation);
    const [,line,id,action]=operation.split('.');
    expect(line).toBe('direct');
    const bank=id==='1'?'C7NI6703':'C8NI6703';
    const step=id==='1'?.1:1;
    publications[bank].data[5]+=(action.startsWith('increase')?1:-1)*step*(action.endsWith('large')?(id==='1'?10:5):1);
  });
  const restore=plan=>restoreShared({plan,telemetry,sequence,session:'s',checkpoint:jest.fn(),report:jest.fn()});
  return {snapshot,telemetry,calls,publications,restore};
}
test('legacy points never assign implicit zeros to shared controls',async()=>{
  const rig=fixture(0,0);
  expect(await planShared({elyse:[]},rig.telemetry)).toEqual([]);
  expect(rig.telemetry).not.toHaveBeenCalled();
  expect(savedShared(rig.snapshot)).toEqual([0,0]);
  rig.snapshot.elyse_channels[1].consigne.quality='STALE';
  expect(()=>savedShared(rig.snapshot)).toThrow(/Phase HF/);
});
test('before zero restores Focale only even if phase is unavailable',async()=>{
  const rig=fixture(51,66);
  rig.snapshot.elyse_shared=false;
  expect(savedShared(rig.snapshot)).toEqual([]);
  rig.snapshot.elyse_focale_only=true;
  rig.snapshot.elyse_channels[1].consigne.quality='STALE';
  delete rig.publications.C8NI6703;
  const plan=await planShared(rig.snapshot,rig.telemetry);
  expect(plan.map(item=>item.target)).toEqual([51]);
  await rig.restore(plan);
  expect(rig.calls.length).toBeGreaterThan(0);
  expect(rig.calls.every(op=>op.startsWith('magnets.direct.1.'))).toBe(true);
});
test('shared values use stable IDs and setpoints rather than sensor readings',async()=>{
  const rig=fixture(50,160);
  const plan=await planShared(rig.snapshot,rig.telemetry);
  expect(sharedChanged(plan)).toBe(false);
  await rig.restore(plan);
  expect(rig.calls).toEqual([]);
  expect(()=>checkShared(plan,[50,162])).toThrow('changed');
  rig.snapshot.elyse_channels[1].line='deviated';
  expect(()=>savedShared(rig.snapshot)).toThrow('Phase');
});
test('fine phase correction requires explicit VI mode and verifies readback after each step',async()=>{
  const rig=fixture(50,162);
  const plan=await planShared(rig.snapshot,rig.telemetry);
  expect(needsMode(plan)).toBe(true);
  await expect(rig.restore(plan)).rejects.toThrow('X1/X10');
  expect(rig.calls).toEqual([]);
  plan[1].mode=1;
  await rig.restore(plan);
  expect(rig.calls).toEqual(['magnets.direct.2.increase','magnets.direct.2.increase']);
  expect(rig.publications.C8NI6703.data[5]).toBe(162);
});
test('a change on the other channel stops restore before the next write',async()=>{
  const rig=fixture(49,155);
  const plan=await planShared(rig.snapshot,rig.telemetry);
  rig.publications.C8NI6703.data[5]=159;
  await expect(rig.restore(plan)).rejects.toThrow(/changed outside/);
  expect(rig.calls).toEqual([]);
});
