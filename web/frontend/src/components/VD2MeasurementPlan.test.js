import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import VD2PairedCapture from './VD2PairedCapture';
import { Vd2PhaseProtocol, fetchVd2 } from '../PumpProbeVD2.API_BASE';
import { confirmExperimentFolder } from '../experimentFolders';
import * as positions from './vd2SamplePositions';
import * as runner from './vd2PlanRunner';
import { recoveryKey } from './vd2PlanRecovery';

jest.mock('../PumpProbeVD2.API_BASE', () => ({
  ...jest.requireActual('../PumpProbeVD2.API_BASE'), fetchVd2: jest.fn(),
}));
jest.mock('../experimentFolders', () => ({confirmExperimentFolder: jest.fn()}));

const folder = 'E:/VD2/test';
const values = {operating_mcp_gain:5, time_range:'1 us', grating_index:1, wavelength_nm:500};
const command = () => screen.getByRole('button', {name:'Do Measurement'});
const planItem = () => screen.getByRole('menuitem', {name:'Start measurement according to plan'});
const settings = {runName:'Single', outputRoot:folder, framesPerHis:'20'};
const map = {folder, account:{username:'test'}};
const paired = (optics = values, config = {}) => <VD2PairedCapture available directTango cameraIdle
  mode="fixed" sampleMap={map} settings={settings} instrumentSettings={{values:optics}}
  correction={{}} correctionRange={{band:{center_nm:510,half_width_nm:60,monitor_rows:30}}}
  referenceConfirmed referenceCalibrationKey={'a'.repeat(64)} onUpdate={jest.fn()} {...config} />;
let execute, layout;

beforeEach(() => {
  localStorage.clear();
  layout = jest.spyOn(positions,'layoutStore').mockResolvedValue({...positions.newLayout(),slots:[
    {...positions.slot('sample'),name:'A',description:'Original text',voice:{data:'YWJjZA==',mime:'audio/webm',transcript:'Original voice'}},
  ]});
  execute = jest.spyOn(runner,'executePlan').mockResolvedValue(undefined);
  confirmExperimentFolder.mockImplementation(async (_, path) => path);
  fetchVd2.mockResolvedValue({ok:true,json:async () => ({success:true})});
});
afterEach(() => jest.restoreAllMocks());

async function apply(label = 'Pairs') {
  fireEvent.click(screen.getByText('Plan Measurement'));
  fireEvent.change(await screen.findByLabelText(label + ' for A'), {target:{value:'71'}});
  expect(screen.getByText('VD2 · measurement plan').closest('details')).not.toHaveAttribute('open');
  fireEvent.click(screen.getByText('Apply plan'));
  expect(screen.getByText('Plan Measurement (1)')).toBeInTheDocument();
}
async function runPlan() {
  fireEvent.contextMenu(command());
  fireEvent.click(planItem());
  await screen.findByText('Plan complete');
  fireEvent.click(screen.getByText('Done'));
}

test('standalone never consumes the saved plan, even when the plan has independent Bruit settings', async () => {
  render(paired());
  fireEvent.contextMenu(command());
  expect(planItem()).toBeDisabled();
  fireEvent.keyDown(screen.getByRole('menuitem',{name:'Plan Measurement'}), {key:'Escape'});
  await apply();
  fireEvent.click(screen.getByLabelText('Measure Bruit'));
  fireEvent.click(command());
  await waitFor(() => expect(fetchVd2).toHaveBeenCalledTimes(1));
  expect(JSON.parse(fetchVd2.mock.calls[0][1].body)).toMatchObject({
    sample_name:'Single', pair_limit:200, measure_bruit:false, bruit_frames:null,
  });
  expect(execute).not.toHaveBeenCalled();
  await runPlan();
  expect(execute).toHaveBeenCalledWith(expect.objectContaining({sharedFrames:'20'}),
    expect.objectContaining({measureBruit:true}));
});

test('completed plan survives remount and repeats with current optics, holder notes and reference', async () => {
  const view = render(paired());
  await apply();
  await runPlan();
  expect(execute).toHaveBeenCalledTimes(1);
  view.unmount();
  expect(JSON.stringify(localStorage)).not.toMatch(/Original text|Original voice|YWJjZA/);
  layout.mockResolvedValue({...positions.newLayout(),slots:[
    {...positions.slot('sample'),name:'A',description:'Updated text',voice:{data:'MTIzNA==',mime:'audio/webm',transcript:'Updated voice'}},
  ]});
  const optics = {...values, grating_index:3, wavelength_nm:630, time_range:'50 us'};
  const {unmount} = render(paired(optics, {referenceCalibrationKey:'b'.repeat(64)}));
  expect(screen.getByText('Plan Measurement (1)')).toBeInTheDocument();
  expect(execute).toHaveBeenCalledTimes(1);
  fireEvent.contextMenu(command());
  expect(screen.getByText(/50 µs · Grating 3 · 630.00 nm/)).toBeVisible();
  fireEvent.click(planItem());
  await screen.findByText('Plan complete');
  expect(execute).toHaveBeenCalledTimes(2);
  const [recipe, ctx] = execute.mock.calls[1];
  expect(ctx.values).toEqual(optics);
  expect(ctx.paired.reference_calibration_key).toBe('b'.repeat(64));
  expect(recipe.rows[0]).toMatchObject({name:'A',count:'71',gain:'5',sweep:'50 us',description:'Updated text'});
  fireEvent.click(screen.getByText('Done'));
  fireEvent.click(screen.getByText('Plan Measurement (1)'));
  fireEvent.click(await screen.findByText('Clear plan'));
  unmount();
  render(paired());
  expect(screen.getByText('Plan Measurement')).toBeInTheDocument();
  expect(screen.queryByText('Plan Measurement (1)')).toBeNull();
});

test('a saved plan is scoped to the account, folder and mode and remains after rejection', async () => {
  const view = render(paired());
  await apply();
  for (const override of [{mode:'precision'}, {sampleMap:{...map, folder:'E:/other'}},
    {sampleMap:{...map,account:{username:'another'}}}]) {
    view.rerender(paired(values, override));
    expect(screen.getByText('Plan Measurement')).toBeInTheDocument();
  }
  view.rerender(paired(values, {referenceConfirmed:false}));
  fireEvent.contextMenu(command());
  expect(planItem()).toBeDisabled();
  fireEvent.keyDown(screen.getByRole('menuitem',{name:'Edit plan'}), {key:'Escape'});
  view.rerender(paired());
  layout.mockResolvedValue({...positions.newLayout(),slots:[positions.slot('water')]});
  fireEvent.contextMenu(command());
  fireEvent.click(planItem());
  await screen.findByText(/Holder layout changed/);
  expect(execute).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText('Done'));
  expect(screen.getByText('Plan Measurement (1)')).toBeInTheDocument();
});

test('fluorescence has separate single and planned actions with keyboard access', async () => {
  const onRecord = jest.fn();
  render(<Vd2PhaseProtocol settings={settings} protocol={{status:'idle',fluorescence_available:true}}
    onChange={jest.fn()} fluorescence={{ready:true,sampleMap:map,values,onRecord,panels:()=>null}} />);
  fireEvent.click(screen.getByText('Before measurement'));
  expect(screen.getByText('5 Hz · fluorescence')).toBeVisible();
  expect(screen.getByText(/New · 100 dark frames/)).toBeVisible();
  expect(onRecord).not.toHaveBeenCalled();
  await apply('Integrations');
  fireEvent.click(command());
  expect(onRecord).toHaveBeenCalledWith('FLUORESCENCE_BRUIT', expect.objectContaining({frames:'100'}));
  expect(execute).not.toHaveBeenCalled();
  fireEvent.keyDown(command(),{key:'F10',shiftKey:true});
  expect(planItem()).toHaveFocus();
  fireEvent.keyDown(planItem(),{key:'ArrowDown'});
  expect(screen.getByRole('menuitem',{name:'Edit plan'})).toHaveFocus();
  fireEvent.keyDown(screen.getByRole('menuitem',{name:'Edit plan'}),{key:'ArrowUp'});
  expect(planItem()).toHaveFocus();
  fireEvent.click(planItem());
  await screen.findByText('Plan complete');
  expect(execute.mock.calls[0][0].rows[0]).toMatchObject({name:'A',count:'71'});
  expect(execute.mock.calls[0][1].paired).toBeUndefined();
  expect(onRecord).toHaveBeenCalledTimes(1);
});

test('default Cherenkov sweep follows the instrument on repeat, explicit row overrides stay fixed', async () => {
  const pulse = {...values, plan_sample_reference:true, operating_mcp_gain_max:30};
  const view = render(paired(pulse, {referenceConfirmed:false}));
  fireEvent.click(screen.getByText('Plan Measurement'));
  fireEvent.click(await screen.findByLabelText('Duplicate A'));
  fireEvent.change(screen.getAllByLabelText('Sweep for A')[1],{target:{value:'5 us'}});
  fireEvent.click(screen.getByText('Apply plan'));
  await runPlan();
  view.rerender(paired({...pulse,time_range:'2 us',grating_index:2,wavelength_nm:610},
    {referenceConfirmed:false}));
  await runPlan();
  expect(execute.mock.calls.map(([p]) => p.rows.map(r => r.sweep))).toEqual([['1 us','5 us'],['2 us','5 us']]);
  expect(execute.mock.calls[1][1].values.wavelength_nm).toBe(610);
  view.rerender(paired({...pulse,time_range:'50 us'}));
  fireEvent.contextMenu(command());
  expect(planItem()).toBeDisabled();
  expect(screen.getByRole('menuitem',{name:'Edit plan'})).toBeEnabled();
});

test('changing optics at the first confirmation interrupts the run without deleting the plan', async () => {
  execute.mockImplementationOnce(async (recipe, ctx) => {
    await ctx.ask('Check setup', 'Continue');
    ctx.check();
  });
  const view = render(paired());
  await apply();
  fireEvent.contextMenu(command());
  fireEvent.click(planItem());
  await screen.findByText('Continue');
  view.rerender(paired({...values,grating_index:2}));
  fireEvent.click(screen.getByText('Continue'));
  await screen.findByText(/Settings changed. Review the plan/);
  fireEvent.click(screen.getByText('Done'));
  view.unmount();
  render(paired({...values,grating_index:2}));
  expect(screen.getByText('Plan Measurement (1)')).toBeInTheDocument();
  expect(execute).toHaveBeenCalledTimes(1);
});

test('unreadable saved data never starts a plan or prevents a standalone recording', async () => {
  const view = render(paired());
  await apply();
  view.unmount();
  const storageKey = Object.keys(localStorage).find(key=>key.startsWith('pyconlyse.vd2.plan.'));
  const saved = JSON.parse(localStorage.getItem(storageKey));
  saved.rows[0].count = '-5';
  localStorage.setItem(storageKey, JSON.stringify(saved));
  render(paired());
  expect(screen.getByText(/Saved plan is invalid/)).toBeInTheDocument();
  expect(command()).toBeEnabled();
  fireEvent.contextMenu(command());
  expect(planItem()).toBeDisabled();
  expect(execute).not.toHaveBeenCalled();
  expect(localStorage.getItem(storageKey)).not.toBeNull();
});

test('an interrupted start preserves the saved recipe and offers only passive checks on remount', async () => {
  const view = render(paired());
  await apply();
  const marker = {kind:'paired', request_id:'a'.repeat(32)};
  execute.mockImplementationOnce(async () => {
    localStorage.setItem(recoveryKey, JSON.stringify(marker));
    throw new Error('Start unconfirmed');
  });
  fireEvent.contextMenu(command());
  fireEvent.click(planItem());
  await screen.findByText('Plan interrupted');
  expect(screen.getByText('Check interrupted plan')).toBeEnabled();
  view.unmount();
  const original = global.fetch;
  global.fetch = jest.fn().mockResolvedValueOnce({ok:true,json:async()=>({success:true,status:'pending'})})
    .mockResolvedValueOnce({ok:true,json:async()=>({success:true,status:'rejected'})});
  try {
    render(paired());
    expect(screen.getByText('Plan Measurement (1)')).toBeInTheDocument();
    expect(command()).toBeDisabled();
    fireEvent.contextMenu(command());
    expect(planItem()).toBeDisabled();
    fireEvent.keyDown(screen.getByRole('menuitem',{name:'Edit plan'}), {key:'Escape'});
    fireEvent.click(screen.getByText('Check interrupted plan'));
    await screen.findByText(/Start unconfirmed. Check request/);
    expect(localStorage.getItem(recoveryKey)).not.toBeNull();
    fireEvent.click(screen.getByText('Check interrupted plan'));
    await waitFor(() => expect(command()).toBeEnabled());
    expect(localStorage.getItem(recoveryKey)).toBeNull();
    expect(global.fetch.mock.calls.map(([url,options]) => [url,options.method || 'GET']))
      .toEqual(Array(2).fill(['/api/pump-probe-vd2/paired/measurement/request/' + marker.request_id,'GET']));
    expect(execute).toHaveBeenCalledTimes(1);
    expect(screen.getByText('Plan Measurement (1)')).toBeEnabled();
  } finally { global.fetch = original; }
});

test('Stop interrupts a hanging project read and its late result cannot start another run', async () => {
  const read = {};
  confirmExperimentFolder.mockImplementationOnce((_, path, signal) =>
    new Promise(resolve => { read.signal = signal; read.finish = () => resolve(path); }));
  render(paired());
  await apply();
  fireEvent.contextMenu(command());
  fireEvent.click(planItem());
  fireEvent.click(await screen.findByText('Stop plan'));
  await screen.findByText('Plan interrupted');
  expect(read.signal.aborted).toBe(true);
  fireEvent.click(screen.getByText('Done'));
  await runPlan();
  read.finish();
  await Promise.resolve();
  expect(execute).toHaveBeenCalledTimes(1);
  expect(screen.getByText('Plan Measurement (1)')).toBeEnabled();
});
