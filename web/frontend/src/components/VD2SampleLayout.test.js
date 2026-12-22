import {fireEvent,render,screen,waitFor,within} from '@testing-library/react';
import {VD2SampleHolder} from './VD2TranslationStages';
import {coordinates,layoutKey,layoutStore,newLayout,sampleFields,slot,validateLayout} from './vd2SamplePositions';
import {fetchWithHardwareApproval} from '../api/csrfRequest';
import {voiceTranscript} from './vd2VoiceTranscript';

jest.mock('../api/csrfRequest',()=>({fetchWithHardwareApproval:jest.fn()}));
jest.mock('./vd2VoiceTranscript',()=>({...jest.requireActual('./vd2VoiceTranscript'),voiceTranscript:jest.fn()}));
jest.mock('./vd2SamplePositions',()=>({...jest.requireActual('./vd2SamplePositions'),layoutStore:jest.fn()}));

const original=global.fetch;
const response=data=>({ok:true,json:async()=>({success:true,...data})});
const stage=(position_mm=0)=>response({owis_sample:{state:'ON',axis_state:'ON',minimum_mm:-40,maximum_mm:260,position_mm}});
const onSelection=jest.fn(),setMoving=jest.fn();
const sampleMap={account:{username:'Operator',theme:'light'},folder:'E:/Test',onSelection,setMoving,voiceEnabled:true};
let stored;
beforeEach(()=>{
  jest.clearAllMocks();
  stored=null;
  global.fetch=jest.fn().mockResolvedValue(stage());
  fetchWithHardwareApproval.mockResolvedValue(response({result:'0'}));
  layoutStore.mockImplementation(async (key,layout)=>layout?(stored=layout):stored);
});
afterEach(()=>{global.fetch=original;});

test('default fixed slots, independent signed LANEX and nonzero water never change the origin',()=>{
  const layout=newLayout();
  expect(coordinates(layout).map(i=>i.mm)).toEqual([0,18,36,54,72]);
  expect(layout.path).toBe('10');
  expect(validateLayout(layout).slots.every(s=>s.kind==='gap')).toBe(true);
  layout.slots[0]={...slot('sample'),name:'PS',path:'5'};
  layout.slots[1]=slot('water');
  layout.lanex='-17.35';
  layout.end='right';
  const items=coordinates(validateLayout(layout));
  expect(items.map(i=>i.mm)).toEqual([0,18,36,54,72,-17.35]);
  expect(items[0].path).toBe('5');
  expect(sampleFields(items[0]).sampleDescription).toContain('Optical path 5 mm');
  expect(sampleFields(items[5]).runName).toBe('');
  expect(layoutKey('OPERATOR','E:\\Test\\')).toBe(layoutKey('operator','E:/test'));
  expect(layoutKey('Operator','E:/other')).not.toBe(layoutKey('Operator','E:/test'));
  for(const changes of [{spacing:'0'},{path:'-2'},{sign:0},{lanex:'NaN'},{slots:[slot('lanex')]},
    {slots:[slot('water'),slot('water')]},{slots:[slot('water'),{...slot('sample'),name:'../outside'}]}]){
    expect(()=>validateLayout({...layout,...changes})).toThrow();
  }
});

test('legacy offset, notes and screen are preserved without silently re-zeroing the holder',()=>{
  const layout=validateLayout({version:1,end:'right',sign:-1,water:'18',spacing:'18',path:'10',
    slots:[slot('water'),{...slot('sample'),name:'PS',description:'Original note'},slot('gap'),slot('lanex')]});
  expect(layout.slots).toHaveLength(3);
  expect(layout.slots[1].description).toBe('Original note');
  expect(layout.lanex).toBe('-36');
  expect(coordinates(layout).map(i=>i.mm)).toEqual([18,0,-18,-36]);
  expect(validateLayout(JSON.parse(JSON.stringify(layout)))).toEqual(layout);
});

function sampleMenu(input,name){
  fireEvent.contextMenu(input);
  fireEvent.click(screen.getByRole('menuitem',{name}));
}

async function editor(){
  render(<VD2SampleHolder measurement sampleMap={sampleMap}/>);
  const input=screen.getByLabelText('Sample stage target (mm)');
  await waitFor(()=>expect(input).toBeEnabled());
  sampleMenu(screen.getByLabelText('Sample stage target (mm)'),'Define samples');
  const box=within(await screen.findByRole('dialog'));
  await box.findByRole('button',{name:'Holder settings'});
  const cells=()=>within(box.getByRole('group',{name:'Sample stage layout'})).getAllByRole('button');
  const role=kind=>fireEvent.click(within(box.getByRole('group',{name:'Slot type'})).getByText(kind));
  return {input,box,cells,role};
}

test('manual slot count and spacing, cuvette defaults and first slot reversal',async()=>{
  const {box,cells}=await editor();
  expect(cells()).toHaveLength(5);
  expect(box.getByText('0 of 5 occupied')).toBeVisible();
  expect(box.getByText('18 mm spacing')).toBeVisible();
  expect(box.getByText('First slot left')).toBeVisible();
  expect(box.getByText('Cuvette path 10 mm')).toBeVisible();
  expect(box.queryByLabelText('Holder slots')).toBeNull();
  fireEvent.contextMenu(box.getByText('Sample holder'));
  expect(box.getByLabelText('Holder slots')).toBeVisible();
  expect(box.queryByLabelText('Direction')).toBeNull();
  expect(box.queryByLabelText('Water (mm)')).toBeNull();
  expect(box.queryByText('+ Gap after')).toBeNull();
  expect(box.queryByRole('button',{name:/^(5|9) slots$/})).toBeNull();
  const size=box.getByLabelText('Holder slots');
  expect(size).toHaveValue(5);
  expect(box.getByLabelText('Spacing (mm)')).not.toHaveAttribute('list');
  const path=box.getByRole('combobox',{name:'Default cuvette path'});
  expect(path).toHaveValue('10');
  expect(within(path).getAllByRole('option').map(o=>o.textContent)).toEqual(['10 mm','5 mm','2 mm','1 mm','Enter your choice']);
  fireEvent.change(path,{target:{value:'2'}});
  expect(box.getByText('Cuvette path 2 mm')).toBeVisible();
  size.focus();
  fireEvent.change(size,{target:{value:'7'}});
  expect(size).toHaveFocus();
  expect(cells()).toHaveLength(7);
  expect(cells()[6]).toHaveTextContent('108 mm');
  expect(box.getByText('0 of 7 occupied')).toBeVisible();
  fireEvent.change(size,{target:{value:'9'}});
  expect(cells()).toHaveLength(9);
  expect(cells()[8]).toHaveTextContent('144 mm');
  fireEvent.change(size,{target:{value:'4'}});
  expect(cells()).toHaveLength(4);
  fireEvent.blur(size);
  fireEvent.change(box.getByLabelText('Spacing (mm)'),{target:{value:'13'}});
  fireEvent.change(box.getByLabelText('First slot'),{target:{value:'right'}});
  fireEvent.click(box.getByRole('button',{name:'Holder settings'}));
  expect(box.queryByLabelText('Holder slots')).toBeNull();
  expect(cells()).toHaveLength(4);
  expect(cells()[0]).toHaveTextContent('39 mm');
  expect(cells()[3]).toHaveTextContent('0 mm');
  expect(fetchWithHardwareApproval).not.toHaveBeenCalled();
});

test('typing a multi-digit size preserves occupied cells and confirms destructive resizing only on commit',async()=>{
  const {box,cells,role}=await editor();
  fireEvent.click(cells()[4]);
  role('Water');
  fireEvent.contextMenu(box.getByText('Sample holder'));
  const size=box.getByLabelText('Holder slots');
  const confirm=jest.spyOn(window,'confirm').mockReturnValue(false);
  try{
    fireEvent.change(size,{target:{value:''}});
    fireEvent.change(size,{target:{value:'1'}});
    fireEvent.change(size,{target:{value:'12'}});
    expect(confirm).not.toHaveBeenCalled();
    expect(cells()).toHaveLength(12);
    expect(cells()[4]).toHaveTextContent('Water');
    fireEvent.change(size,{target:{value:'3'}});
    fireEvent.blur(size);
    expect(confirm).toHaveBeenCalledTimes(1);
    expect(size).toHaveValue(12);
    expect(cells()[4]).toHaveTextContent('Water');
  }finally{confirm.mockRestore();}
});

test('Water and Sample allow custom values and reverting to the holder default',async()=>{
  const {box,cells,role}=await editor();
  fireEvent.contextMenu(box.getByText('Sample holder'));
  fireEvent.change(box.getByLabelText('Default cuvette path'),{target:{value:'custom'}});
  fireEvent.change(box.getByLabelText('Custom default cuvette path (mm)'),{target:{value:'8.25'}});
  fireEvent.doubleClick(cells()[0]);
  role('Water');
  const field=()=>box.getByLabelText('Cuvette path (mm)');
  expect(field()).toHaveValue('');
  expect(cells()[0]).toHaveTextContent('8.25 mm');
  fireEvent.change(field(),{target:{value:'custom'}});
  const input=box.getByLabelText('Custom cuvette path (mm)');
  fireEvent.change(input,{target:{value:'1'}});
  fireEvent.change(input,{target:{value:'1.75'}});
  expect(cells()[0]).toHaveTextContent('1.75 mm');
  fireEvent.click(cells()[1]);
  role('Sample');
  fireEvent.change(box.getByLabelText('Sample name'),{target:{value:'PS'}});
  fireEvent.change(field(),{target:{value:'custom'}});
  fireEvent.change(box.getByLabelText('Custom cuvette path (mm)'),{target:{value:'3.2'}});
  expect(cells()[1]).toHaveTextContent('3.2 mm');
  fireEvent.change(field(),{target:{value:''}});
  fireEvent.click(cells()[0]);
  expect(box.getByLabelText('Custom cuvette path (mm)')).toHaveValue(1.75);
  fireEvent.click(box.getByLabelText('Close sample layout'));
  await waitFor(()=>expect(screen.queryByRole('dialog')).toBeNull());
  expect(coordinates(stored).slice(0,2).map(i=>i.path)).toEqual(['1.75','8.25']);
  expect(fetchWithHardwareApproval).not.toHaveBeenCalled();
});

test('reassigning Water to an occupied slot protects the displaced sample and notes',async()=>{
  const {box,cells,role}=await editor();
  fireEvent.contextMenu(cells()[0]);
  role('Water');
  fireEvent.doubleClick(cells()[2]);
  role('Sample');
  fireEvent.change(box.getByLabelText('Sample name'),{target:{value:'PS'}});
  fireEvent.change(box.getByLabelText('Description'),{target:{value:'Cold'}});
  const confirm=jest.spyOn(window,'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true);
  try{
    role('Water');
    expect(cells()[2]).toHaveTextContent('PS');
    role('Water');
    expect(cells()[2]).toHaveTextContent('Water');
    expect(cells()[0]).toHaveTextContent('PS');
    fireEvent.click(cells()[0]);
    expect(box.getByLabelText('Description')).toHaveValue('Cold');
  }finally{confirm.mockRestore();}
});

test('different cuvette paths coexist within the holder and use English voice notes',async()=>{
  const {box,cells,role}=await editor();
  fireEvent.contextMenu(cells()[1]);
  expect(box.queryByLabelText('Holder slots')).toBeNull();
  role('Sample');
  expect(box.getByLabelText('Voice language')).toHaveValue('en-US');
  fireEvent.change(box.getByLabelText('Sample name'),{target:{value:'Five'}});
  fireEvent.change(box.getByLabelText('Cuvette path (mm)'),{target:{value:'5'}});
  fireEvent.doubleClick(cells()[0]);
  role('Sample');
  fireEvent.change(box.getByLabelText('Sample name'),{target:{value:'Ten'}});
  fireEvent.click(box.getByLabelText('Close sample layout'));
  await waitFor(()=>expect(screen.queryByRole('dialog')).toBeNull());
  expect(coordinates(stored).slice(0,2).map(i=>i.path)).toEqual(['10','5']);
  expect(fetchWithHardwareApproval).not.toHaveBeenCalled();
});

test('assign Water to slot 2, name slot 1 and move only after explicit selection',async()=>{
  const {box,input,cells,role}=await editor();
  fireEvent.contextMenu(cells()[1]);
  role('Water');
  expect(cells()[1]).toHaveTextContent('Water');
  expect(cells()[1]).toHaveTextContent('18 mm');
  fireEvent.doubleClick(cells()[0]);
  role('Sample');
  fireEvent.change(box.getByLabelText('Sample name'),{target:{value:'PS'}});
  fireEvent.change(box.getByLabelText('Description'),{target:{value:'Cold solution'}});
  fireEvent.click(box.getByRole('button',{name:'Holder settings'}));
  fireEvent.change(box.getByLabelText('LANEX (mm)'),{target:{value:'-25.3'}});
  expect(cells()).toHaveLength(5);
  expect(box.getByText('2 of 5 occupied')).toBeVisible();
  fireEvent.click(box.getByLabelText('Close sample layout'));
  await waitFor(()=>expect(screen.queryByRole('dialog')).toBeNull());
  expect(fetchWithHardwareApproval).not.toHaveBeenCalled();
  expect(onSelection).not.toHaveBeenCalled();
  sampleMenu(input,'Move to sample');
  const pick=within(await screen.findByRole('dialog'));
  expect((await pick.findAllByRole('button',{name:/Empty/}))[0]).toBeDisabled();
  expect(pick.getByRole('button',{name:/LANEX/})).toHaveTextContent('-25.3 mm');
  let resolve;
  global.fetch.mockImplementationOnce(()=>new Promise(r=>{resolve=r;}));
  fireEvent.click(pick.getByRole('button',{name:/PS/}));
  await waitFor(()=>expect(resolve).toBeDefined());
  expect(onSelection).not.toHaveBeenCalled();
  expect(JSON.parse(fetchWithHardwareApproval.mock.calls[0][1].body)).toEqual({args:[2,0]});
  resolve(stage(0));
  await waitFor(()=>expect(onSelection).toHaveBeenCalledWith('E:/Test',{
    runName:'PS',sampleDescription:'Cold solution\nSample stage 0 mm · Optical path 10 mm',sampleVoice:null}));
  expect(setMoving.mock.calls).toEqual([[true],[false]]);
});

test('unreachable positions, failed commands and locked acquisition cannot apply a sample',async()=>{
  stored={...newLayout(),spacing:'262',slots:[slot('water'),{...slot('sample'),name:'Far'}]};
  const view=render(<VD2SampleHolder measurement sampleMap={sampleMap}/>);
  const input=screen.getByLabelText('Sample stage target (mm)');
  await waitFor(()=>expect(input).toBeEnabled());
  sampleMenu(input,'Move to sample');
  expect(await screen.findByRole('button',{name:/Far/})).toBeDisabled();
  fetchWithHardwareApproval.mockResolvedValue(response({result:'fault'}));
  fireEvent.click(screen.getByRole('button',{name:/Water/}));
  await screen.findByText('fault');
  expect(onSelection).not.toHaveBeenCalled();
  view.rerender(<VD2SampleHolder measurement sampleMap={sampleMap} disabled/>);
  expect(input).toBeDisabled();
  fireEvent.contextMenu(screen.getByRole('form',{name:'OWIS target'}));
  expect(screen.getByRole('menuitem',{name:'Define samples'})).toBeDisabled();
});

test('manual Enter clears the named sample only on arrival',async()=>{
  render(<VD2SampleHolder measurement sampleMap={sampleMap}/>);
  const input=screen.getByLabelText('Sample stage target (mm)');
  await waitFor(()=>expect(input).toBeEnabled());
  global.fetch.mockResolvedValue(stage(27));
  fireEvent.change(input,{target:{value:'27'}});
  fireEvent.keyDown(input,{key:'Enter'});
  await waitFor(()=>expect(onSelection).toHaveBeenCalledWith('E:/Test',{runName:'',sampleDescription:'',sampleVoice:null}));
});

test('manual millimetres remain available after picking LANEX, voice belongs only to its own sample', async()=>{
  const voice={mime:'audio/ogg',data:'T2dnUw==',transcript:'PS in water'};
  stored={...newLayout(),spacing:'13',lanex:'26',slots:[slot('water'),{...slot('sample'),name:'PS',voice}]};
  render(<VD2SampleHolder measurement sampleMap={sampleMap}/>);
  const input=screen.getByLabelText('Sample stage target (mm)');
  await waitFor(()=>expect(input).toBeEnabled());
  for(const [name,target] of [['PS',13],['LANEX',26]]){
    global.fetch.mockResolvedValue(stage(target));
    sampleMenu(input,'Move to sample');
    fireEvent.click(await screen.findByRole('button',{name:new RegExp(name)}));
    await waitFor(()=>expect(onSelection).toHaveBeenLastCalledWith('E:/Test',
      expect.objectContaining({runName:target===13?'PS':'',sampleVoice:target===13?voice:null})));
  }
  sampleMenu(input,'Move to sample');
  fireEvent.click(await screen.findByText('Enter mm'));
  expect(screen.queryByRole('dialog')).toBeNull();
  expect(fetchWithHardwareApproval).toHaveBeenCalledTimes(2);
});

test('an accepted command followed by a readback fault never labels the sample as reached',async()=>{
  stored={...newLayout(),slots:[slot('water')]};
  render(<VD2SampleHolder measurement sampleMap={sampleMap}/>);
  const input=screen.getByLabelText('Sample stage target (mm)');
  await waitFor(()=>expect(input).toBeEnabled());
  global.fetch.mockResolvedValue(response({owis_sample:{state:'FAULT',axis_state:'FAULT'}}));
  sampleMenu(input,'Move to sample');
  fireEvent.click(await screen.findByRole('button',{name:/Water/}));
  await screen.findByText(/Check OWIS sample stage/);
  expect(onSelection).toHaveBeenCalledWith('E:/Test',sampleFields(null));
  expect(setMoving).toHaveBeenLastCalledWith(false);
});

test('custom distances include empty slots and stay with the holder when water moves',async()=>{
  const {box,cells,role}=await editor();
  fireEvent.contextMenu(cells()[2]);
  const distance=box.getByLabelText('From slot 2 (mm)');
  fireEvent.change(distance,{target:{value:'+13'}});
  expect(cells()[2]).toHaveTextContent('31 mm');
  expect(cells()[3]).toHaveTextContent('49 mm');
  role('Water');
  fireEvent.click(cells()[1]);
  role('Water');
  expect(cells()[2]).toHaveTextContent('Empty');
  expect(cells()[2]).toHaveTextContent('31 mm');
  fireEvent.contextMenu(box.getByText('Sample holder'));
  fireEvent.change(box.getByLabelText('Holder slots'),{target:{value:'7'}});
  fireEvent.click(box.getByLabelText('Close sample layout'));
  await waitFor(()=>expect(stored).toBeTruthy());
  const layout=validateLayout(JSON.parse(JSON.stringify(stored)));
  expect(coordinates(layout).map(i=>i.mm)).toEqual([0,18,31,49,67,85,103]);
  expect(coordinates({...layout,sign:-1,origin:'18',lanex:'-7',spacing:'10'}).map(i=>i.mm))
    .toEqual([18,8,-5,-15,-25,-35,-45,-7]);
  expect(fetchWithHardwareApproval).not.toHaveBeenCalled();
});

test('rejects invalid distances and lets a custom interval revert to default',async()=>{
  const {box,cells}=await editor();
  fireEvent.contextMenu(cells()[1]);
  const distance=box.getByLabelText('From slot 1 (mm)');
  for(const value of ['+','0','-1','abc','0.00001']){
    fireEvent.change(distance,{target:{value}});
    expect(distance).toHaveAttribute('aria-invalid','true');
    expect(()=>validateLayout({...newLayout(),version:3,intervals:[value,'','','']})).toThrow();
  }
  fireEvent.change(distance,{target:{value:'+13,5'}});
  expect(cells()[2]).toHaveTextContent('31.5 mm');
  fireEvent.click(box.getByText('Use default'));
  expect(cells()[2]).toHaveTextContent('36 mm');
});

test('autosaves valid edits, flushes on Escape, and restores them on reopen',async()=>{
  const {box,role}=await editor();
  expect(box.queryByText(/^(Save layout|Cancel|Import|Export)$/i)).toBeNull();
  role('Sample');
  fireEvent.change(box.getByLabelText('Sample name'),{target:{value:'Salt'}});
  await waitFor(()=>expect(stored?.slots[0].name).toBe('Salt'));
  fireEvent.change(box.getByLabelText('Description'),{target:{value:'Last edit'}});
  fireEvent(screen.getByRole('dialog'),new Event('cancel',{cancelable:true}));
  await waitFor(()=>expect(screen.queryByRole('dialog')).toBeNull());
  sampleMenu(screen.getByLabelText('Sample stage target (mm)'),'Define samples');
  expect(await screen.findByLabelText('Description')).toHaveValue('Last edit');
  expect(screen.getByLabelText('Sample name')).toHaveValue('Salt');
  expect(fetchWithHardwareApproval).not.toHaveBeenCalled();
});

test('invalid edits and failed writes stay open without overwriting the valid layout',async()=>{
  stored={...newLayout(),slots:[slot('water')]};
  const {box}=await editor();
  const change=name=>fireEvent.change(box.getByLabelText('Sample name'),{target:{value:name}});
  const dismiss=()=>fireEvent.click(box.getByLabelText('Close sample layout'));
  change('A/B');
  dismiss();
  expect(await box.findByRole('alert')).toHaveTextContent('valid name');
  expect(stored.slots[0].name).toBe('Water');
  layoutStore.mockRejectedValueOnce(new Error('Quota exceeded'));
  change('New water');
  dismiss();
  expect(await box.findByRole('alert')).toHaveTextContent('Quota exceeded');
  expect(stored.slots[0].name).toBe('Water');
  dismiss();
  await waitFor(()=>expect(screen.queryByRole('dialog')).toBeNull());
  expect(stored.slots[0].name).toBe('New water');
});

test('a late write cannot replace the last edit made just before closing',async()=>{
  const {box,role}=await editor();
  let release;
  layoutStore.mockImplementationOnce((key,layout)=>new Promise(resolve=>{
    release=()=>{stored=layout;resolve();};
  }));
  role('Water');
  await waitFor(()=>expect(release).toBeDefined());
  fireEvent.change(box.getByLabelText('Description'),{target:{value:'Final value'}});
  fireEvent.click(box.getByLabelText('Close sample layout'));
  expect(box.getByLabelText('Close sample layout')).toBeDisabled();
  release();
  await waitFor(()=>expect(screen.queryByRole('dialog')).toBeNull());
  expect(stored.slots[0].description).toBe('Final value');
});

test('voice survives recognition failure, retry and reopening the same sample',async()=>{
  const media=Object.getOwnPropertyDescriptor(navigator,'mediaDevices');
  const recorder=window.MediaRecorder;
  try{
    Object.defineProperty(navigator,'mediaDevices',{configurable:true,value:{
      getUserMedia:jest.fn().mockResolvedValue({getTracks:()=>[]}),
    }});
    window.MediaRecorder=class {
      start(){this.state='recording';this.mimeType='audio/webm;codecs=opus';}
      stop(){
        this.state='inactive';this.mimeType='';
        this.ondataavailable({data:new Blob(['sample'])});
        this.onstop();
      }
    };
    let fail;
    voiceTranscript.mockImplementationOnce(()=>new Promise((resolve,reject)=>{fail=reject;}))
      .mockResolvedValueOnce('First sample.');
    const {box,role,cells}=await editor();
    role('Sample');
    fireEvent.click(box.getByText('Record voice'));
    fireEvent.click(await box.findByText('Stop recording'));
    await waitFor(()=>expect(stored?.slots[0].voice?.mime).toBe('audio/webm'));
    expect(cells()[0]).toHaveTextContent('Voice attached');
    expect(box.getByLabelText('Close sample layout')).toBeDisabled();
    fail(new Error('Whisper is busy.'));
    await box.findByText(/Whisper is busy/);
    fireEvent.click(box.getByText('Transcribe'));
    await waitFor(()=>expect(box.getByLabelText('Description')).toHaveValue('First sample.'));
    fireEvent.click(box.getByLabelText('Close sample layout'));
    await waitFor(()=>expect(screen.queryByRole('dialog')).toBeNull());
    sampleMenu(screen.getByLabelText('Sample stage target (mm)'),'Define samples');
    expect(await screen.findByText('slot-1-voice.webm')).toBeVisible();
    expect(screen.getByLabelText('Description')).toHaveValue('First sample.');
    expect(stored.slots[0].voice.transcript).toBe('First sample.');
    expect(stored.slots[1].voice).toBeNull();
    expect(fetchWithHardwareApproval).not.toHaveBeenCalled();
  }finally{
    window.MediaRecorder=recorder;
    if(media)Object.defineProperty(navigator,'mediaDevices',media);
    else delete navigator.mediaDevices;
  }
});
