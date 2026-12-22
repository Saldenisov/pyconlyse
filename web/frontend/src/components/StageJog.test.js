import {fireEvent, render, screen, waitFor, within} from '@testing-library/react';
import {fetchWithHardwareApproval} from '../api/csrfRequest';
import {VD2SampleHolder} from './VD2TranslationStages';
import AlignmentSampleStage from '../pump-probe-v0/AlignmentSampleStage';
import NeutralDensityFilter from './NeutralDensityFilter';

jest.mock('../api/csrfRequest',()=>({fetchWithHardwareApproval:jest.fn()}));
jest.mock('./operatorAppearance',()=>({useOperatorAppearance:()=>null}));
const originalFetch=global.fetch;
const ok=data=>({ok:true,json:async()=>({success:true,...data})});
afterEach(()=>{
  localStorage.clear();
  global.fetch=originalFetch;
  jest.resetAllMocks();
});

test('V0 sample jog uses the hardware position despite a local origin and a pending edit',()=>{
  const move=jest.fn();
  const props={originKey:'test',positionMm:12.5,targetMm:25,available:true,onMove:move};
  render(<AlignmentSampleStage {...props}/>);
  fireEvent.click(screen.getByText('Assign'));
  fireEvent.change(screen.getByLabelText('Target (mm)'),{target:{value:'4'}});
  const up=screen.getByLabelText('Increase sample stage position');
  expect(screen.queryByText('Define samples')).toBeNull();
  expect(screen.queryByRole('combobox')).toBeNull();
  fireEvent.contextMenu(screen.getByLabelText('Target (mm)'));
  const menu=within(screen.getByRole('menu'));
  expect(menu.getByText('Move to sample')).toBeEnabled();
  expect(menu.getByText('Define samples')).toBeEnabled();
  fireEvent.click(menu.getByText('0.1 mm'));
  expect(move).not.toHaveBeenCalled();
  fireEvent.click(up);
  expect(move).toHaveBeenCalledWith(12.6);
});

test('limits, invalid feedback and busy states inhibit jog',()=>{
  const props={originKey:'test',positionMm:78,targetMm:78,available:true,onMove:jest.fn()};
  const view=render(<AlignmentSampleStage {...props}/>);
  expect(screen.getByLabelText('Increase sample stage position')).toBeDisabled();
  expect(screen.getByLabelText('Decrease sample stage position')).toBeEnabled();
  for(const extra of [{moving:true},{locked:true},{available:false},{positionMm:null}]){
    view.rerender(<AlignmentSampleStage {...props} {...extra}/>);
    expect(screen.getByLabelText('Decrease sample stage position')).toBeDisabled();
  }
  expect(props.onMove).not.toHaveBeenCalled();
});

test('VD2 jog sends one move on axis 2 and keeps step after remount',async()=>{
  global.fetch=jest.fn().mockResolvedValue(ok({owis_sample:{state:'ON',axis_state:'ON',position_mm:25,minimum_mm:0,maximum_mm:50}}));
  fetchWithHardwareApproval.mockResolvedValue(ok({result:'0'}));
  const view=render(<VD2SampleHolder measurement/>);
  await screen.findByText('Sample stage (25.0000 mm)');
  fireEvent.keyDown(screen.getByLabelText('Sample stage target (mm)'),{key:'F10',shiftKey:true});
  fireEvent.click(screen.getByRole('menuitemradio',{name:'1 mm'}));
  expect(fetchWithHardwareApproval).not.toHaveBeenCalled();
  view.unmount();
  render(<VD2SampleHolder measurement/>);
  await screen.findByText('Sample stage (25.0000 mm)');
  fireEvent.click(screen.getByLabelText('Decrease sample stage position'));
  await waitFor(()=>expect(fetchWithHardwareApproval).toHaveBeenCalledTimes(1));
  const [url,opts]=fetchWithHardwareApproval.mock.calls[0];
  expect(url).toMatch(/move_axis$/);
  expect(JSON.parse(opts.body)).toEqual({args:[2,24]});
});

test('ND filter keeps fine steps and sends the chosen step with the counts guard',async()=>{
  global.fetch=jest.fn().mockResolvedValue(ok({value:JSON.stringify({ready:true,position_mm:.17,min_mm:0,max_mm:6,counts:300})}));
  fetchWithHardwareApproval.mockResolvedValue(ok({}));
  render(<NeutralDensityFilter compact/>);
  await screen.findByText('0.1700 mm');
  fireEvent.contextMenu(screen.getByLabelText('Increase ND position'));
  expect(screen.getByRole('menuitemradio',{name:'0.001 mm'})).toBeEnabled();
  fireEvent.click(screen.getByRole('menuitemradio',{name:'1 mm'}));
  expect(screen.getByLabelText('Decrease ND position')).toBeDisabled();
  fireEvent.click(screen.getByLabelText('Increase ND position'));
  await waitFor(()=>expect(fetchWithHardwareApproval).toHaveBeenCalledTimes(1));
  expect(JSON.parse(fetchWithHardwareApproval.mock.calls[0][1].body)).toEqual({args:[300,1.17]});
});

test('VD2 cannot confirm a 0.01 mm jog from an unchanged position',async()=>{
  const state=position_mm=>ok({owis_sample:{state:'ON',axis_state:'ON',position_mm,minimum_mm:0,maximum_mm:50}});
  global.fetch=jest.fn().mockResolvedValueOnce(state(25)).mockResolvedValueOnce(state(25)).mockResolvedValue(state(25.01));
  fetchWithHardwareApproval.mockResolvedValue(ok({result:'0'}));
  const onSelection=jest.fn();
  render(<VD2SampleHolder measurement sampleMap={{folder:'Test',onSelection}}/>);
  await screen.findByText('Sample stage (25.0000 mm)');
  const up=screen.getByLabelText('Increase sample stage position');
  fireEvent.click(up);
  await waitFor(()=>expect(global.fetch).toHaveBeenCalledTimes(2));
  expect(onSelection).not.toHaveBeenCalled();
  expect(up).toBeDisabled();
  await waitFor(()=>expect(onSelection).toHaveBeenCalledTimes(1),{timeout:3000});
  expect(global.fetch).toHaveBeenCalledTimes(3);
  expect(up).toBeEnabled();
});
