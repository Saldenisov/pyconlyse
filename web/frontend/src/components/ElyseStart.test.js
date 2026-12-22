import {fireEvent, render, screen, waitFor} from '@testing-library/react';
import ElyseStart from './ElyseStart';
import {elyseSupervisionClient as client} from '../api/elyseSupervisionClient';
import {checkStartupStep, startupSnapshot, startupStages} from '../elyseStartup';

function frame(count, sequence=3) {
  const bank = (name, size) => ({session_id:'one', sequence, age_seconds:0.1, stale:false,
    error:{status:false,code:0},data:Array(size).fill(false),
    lv_type:{type:'Cluster',name,fields:Array(size).fill({type:'Boolean'})}});
  const publications = {EPS:bank('EPS',77), C3_IN_DIO96:bank('C3_IN_DIO96',56), C4_IN_DIO96:bank('C4_IN_DIO96',64)};
  startupStages.slice(0,count).forEach(([, ,on])=>{ publications.EPS.data[on]=true; });
  publications.C4_IN_DIO96.data[48]=true;
  return {server_state:'ON',snapshot:{publications}};
}
const status = payload=>startupSnapshot({payload});
test('only the next stage is offered and startup ends with the relay',()=>{
  expect(startupStages.map(row=>row[1])).toEqual(['modulator.general.start','cooling.start',
    'chauffage.start','prema.start','focales.start','relays_ht.start']);
  startupStages.forEach((_,i)=>expect(status(frame(i)).next).toBe(i));
  expect(status(frame(6)).next).toBeUndefined();
});
test.each([0,6])('red 220 V input %s blocks heating and all later stages',index=>{
  for (const n of [2,3,4,5]) {
    const data=frame(n);
    data.snapshot.publications.C3_IN_DIO96.data[index]=true;
    expect(status(data).next).toBeUndefined();
  }
});
test('Fin Tempo is required for the relay even after all five stages report on',()=>{
  const data=frame(5);
  data.snapshot.publications.C4_IN_DIO96.data[18]=true;
  expect(status(data).next).toBeUndefined();
  expect(status(data).reason).toMatch(/Fin Tempo/);
});
test.each([
  b=>{b.EPS.data[52]=true;},b=>{b.EPS.data[45]=true;}, b=>{b.C4_IN_DIO96.data[48]=false;},
  b=>{b.EPS.data[8]=false;},b=>{b.EPS.data[11]=true;},b=>{b.C3_IN_DIO96.stale=true;},
  b=>{b.C4_IN_DIO96.session_id='another';},b=>{b.C3_IN_DIO96.sequence--;},
  b=>{b.EPS.age_seconds=2;},b=>{b.C4_IN_DIO96.data[18]=0;},
])('inconsistent, active HT or stale input blocks dispatch %#',change=>{
  const data=frame(5);
  change(data.snapshot.publications);
  expect(status(data).next).toBeUndefined();
});
test('each confirmation needs a later publication in the same session and no shutdown',()=>{
  const earlier=status(frame(2,1)), later=status(frame(2,2));
  const idle={status:'idle'};
  expect(()=>checkStartupStep(earlier,later,idle)).not.toThrow();
  expect(()=>checkStartupStep(earlier,later,{status:'running'})).toThrow();
  for (const changed of [earlier, {...later,session:'other'},status(frame(3,3))]) {
    expect(()=>checkStartupStep(earlier,changed,idle)).toThrow();
  }
});

const originalFetch=global.fetch;
beforeAll(()=>{
  Object.defineProperty(window,'crypto',{configurable:true,value:{getRandomValues:buffer=>buffer.fill(15)}});
  HTMLDialogElement.prototype.showModal=function(){this.setAttribute('open','');};
  HTMLDialogElement.prototype.close=function(){this.removeAttribute('open');};
});
afterAll(()=>{
  delete HTMLDialogElement.prototype.showModal;
  delete HTMLDialogElement.prototype.close;
});
afterEach(()=>{jest.restoreAllMocks();global.fetch=originalFetch;sessionStorage.clear();});

test('older Web server cannot start or dispatch when the stop status route is missing',async()=>{
  global.fetch=jest.fn(async()=>({ok:false,status:404}));
  jest.spyOn(client,'telemetry').mockResolvedValue(frame(0));
  jest.spyOn(client,'controlState').mockResolvedValue({commands:[]});
  const command=jest.spyOn(client,'command');
  render(<ElyseStart onClose={jest.fn()}/>);
  await screen.findByText(/Restart Web/);
  expect(screen.queryByText('Review GENERAL')).toBeNull();
  expect(command).not.toHaveBeenCalled();
});

test.each([false,true])('confirm sends at most one command and rechecks the timer (timer changed %s)', async blocked=>{
  let seq=0,changed=false;
  global.fetch=jest.fn(async()=>({ok:true,json:async()=>({status:'idle'})}));
  jest.spyOn(client,'telemetry').mockImplementation(async()=>{
    const data=frame(5,++seq);
    data.snapshot.publications.C4_IN_DIO96.data[18]=changed;
    return data;
  });
  jest.spyOn(client,'controlState').mockResolvedValue({
    source_mode:'LABVIEW_VI',source_selected:true,fresh:true,session_id:'a'.repeat(32),revision:1,
    supervision_access:{unlocked:true},capabilities:{'relays_ht.start':{enabled:true}},commands:[],
  });
  const command=jest.spyOn(client,'command').mockResolvedValue({receipt:{outcome:'DISPATCHED'}});
  render(<ElyseStart onClose={jest.fn()}/>);
  const review=await screen.findByText('Review RELAIS HT');
  await waitFor(()=>expect(review).toBeEnabled());
  fireEvent.click(review);
  const confirm=screen.getByText('Confirm RELAIS HT');
  await waitFor(()=>expect(confirm).toBeEnabled(),{timeout:2500});
  expect(command).not.toHaveBeenCalled();
  changed=blocked;
  fireEvent.click(confirm);
  if (blocked) {
    await screen.findByText(/Telemetry stalled or conditions changed/);
    expect(command).not.toHaveBeenCalled();
  } else {
    await screen.findByText(/Waiting for SuperVision confirmation/);
    expect(command).toHaveBeenCalledTimes(1);
    expect(command).toHaveBeenCalledWith(expect.objectContaining({operation:'relays_ht.start'}));
    expect(screen.queryByText('Review RELAIS HT')).toBeNull();
  }
});
