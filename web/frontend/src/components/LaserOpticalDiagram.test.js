import React from 'react';
import { fireEvent, queryHelpers, render, screen, within, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom';
import LaserOpticalDiagram from './LaserOpticalDiagram';

const model = () => {
  const axes = ['ActuatorX3','ActuatorY3','ActuatorX4','ActuatorY4'].map(role => ({ role, device:role, state:'ON',ready:true,position:2,move_supported:true }));
  return {
    point:{ name:'point1',number:1,settings:{ MainLaserDiaphragm1:10,CrimpingDiaphragm1:15,CrimpingDiaphragm2:20,TranslationStage1:[3,0] } },
    points:Array.from({length:6},(_,i)=>({ name:'point'+(i+1),number:i+1,settings:{} })),
    snapshot:{groups:{'Actuators 1':['ActuatorX3','ActuatorY3'],'Actuators 2':['ActuatorX4','ActuatorY4']},actuators:axes,
      manual_devices:[{role:'TranslationStage1',device:'manip/general/DS_OWIS_Aggregator',state:'ON',ready:true,move_supported:true,axes:[{axis:3,position:0}]}],
      other_devices:[{role:'MainLaserDiaphragm1',position:10,state:'ON',move_supported:true},
        {role:'CrimpingDiaphragm1',position:15,state:'ON',move_supported:true},
        {role:'CrimpingDiaphragm2',position:20,state:'ON',move_supported:true},
        {role:'MainLaserDiaphragm2',position:90,state:'ON',move_supported:true},
        {role:'HalfWavePlate1',position:100,state:'ON',move_supported:true},
        {role:'Shutter1',position:0,state:'ON',move_supported:true,commanded_flipper_state:'DOWN_CLEAR'},
        {role:'Shutter2',position:0,state:'ON',move_supported:true,commanded_flipper_state:'UP_BLOCKED'}]},
    onEdit:jest.fn(),onApplyPoint:jest.fn(),onMoveAxis:jest.fn(),onMoveOptic:jest.fn().mockResolvedValue(true),
    onMoveStage:jest.fn().mockResolvedValue(true),onStopStage:jest.fn().mockResolvedValue(true),
  };
};

test.each([1,2])('Working on LP%s uses its registered complete preset and follows point interlocks', (camera) => {
 const props=model();
 if(camera===1) props.snapshot.actuators=props.snapshot.actuators.map(a=>({...a,role:a.role.replace('3','1').replace('4','2')}));
 const settings={MainLaserDiaphragm1:100,HalfWavePlate1:20.5,Shutter1:1,...(camera===2?{Shutter2:1,TranslationStage1:[3,0]}:{})};
 props.snapshot.rules={working:settings};props.snapshot.active_point='working';
 const view=render(<LaserOpticalDiagram {...props}/>);
 const layout=screen.getByRole('group',{name:'Layout, top view'});
 const drawing=queryHelpers.queryByAttribute('class',layout,'laser-table-drawing');
 const button=within(drawing).getByRole('button',{name:'Working point preset'});
 expect(button).toHaveTextContent('Working');expect(button).toHaveAttribute('aria-pressed','true');
 expect(within(drawing).getByText('Laser',{exact:true})).toBeInTheDocument();
 fireEvent.click(button);
 expect(props.onApplyPoint).toHaveBeenCalledWith({name:'working',settings,number:'working'});
 expect(props.onMoveAxis).not.toHaveBeenCalled();expect(props.onMoveOptic).not.toHaveBeenCalled();
 view.rerender(<LaserOpticalDiagram {...props} pointDisabled/>);
 expect(screen.getByRole('button',{name:'Working point preset'})).toBeDisabled();
 fireEvent.click(screen.getByRole('button',{name:'Working point preset'}));
 expect(props.onApplyPoint).toHaveBeenCalledTimes(1);
});

test('axis arrows follow each real mirror with reversed upper/lower arrangement',()=>{
 const props=model();render(<LaserOpticalDiagram {...props}/>);
 const firstX=screen.getByLabelText('Mirror 3 X');const firstY=screen.getByLabelText('Mirror 3 Y');
 const secondX=screen.getByLabelText('Mirror 4 X');const secondY=screen.getByLabelText('Mirror 4 Y');
 expect(within(firstX).getByText('X3')).toBeInTheDocument();
 expect(within(firstY).getByText('Y3')).toBeInTheDocument();
 expect(within(secondX).getByText('X4')).toBeInTheDocument();
 expect(within(secondY).getByText('Y4')).toBeInTheDocument();
 expect(screen.queryByRole('button',{name:'Increase ActuatorX1'})).not.toBeInTheDocument();
 expect(parseFloat(firstX.style.top)).toBeLessThan(parseFloat(firstY.style.top));
 expect(parseFloat(secondY.style.top)).toBeLessThan(parseFloat(secondX.style.top));
 expect(parseFloat(firstY.style.left)).toBeLessThan(82);
 expect(parseFloat(firstX.style.left)).toBeGreaterThan(82);
 expect(parseFloat(secondX.style.left)).toBeGreaterThan(82);
 expect(parseFloat(secondY.style.left)).toBeLessThan(82);
 expect(parseFloat(secondX.style.top)).toBeLessThan(parseFloat(firstX.style.top));
 fireEvent.click(within(firstY).getByRole('button',{name:'Decrease ActuatorY3'}));
 expect(props.onMoveAxis).toHaveBeenCalledWith(props.snapshot.actuators[1],1.5);
 fireEvent.click(within(secondX).getByRole('button',{name:'Increase ActuatorX4'}));
 expect(props.onMoveAxis).toHaveBeenLastCalledWith(props.snapshot.actuators[2],2.5);
});

test('unavailable axis is red, labelled, and cannot issue a move',()=>{
 const props=model();props.snapshot.actuators[1].state='FAULT';
 props.snapshot.actuators[1].hardware_lifecycle_status='USB transport could not be opened';
 render(<LaserOpticalDiagram {...props}/>);
 const axis=screen.getByLabelText('Mirror 3 Y');expect(axis).toHaveClass('unavailable');
 const issues=screen.getByRole('status',{name:'Layout connection issues'});
 expect(issues).toHaveTextContent('Y3 unavailable');
 expect(issues).toHaveTextContent('ActuatorY3');
 expect(issues).toHaveTextContent('USB transport could not be opened');
 expect(within(axis).getAllByRole('button').every(b=>b.disabled)).toBe(true);
});

test('live opening edits move only selected optic; preset right click never moves',async()=>{
 const props=model();render(<LaserOpticalDiagram {...props}/>);
 fireEvent.change(screen.getByLabelText('D2 opening (%)'),{target:{value:'45'}});
 expect(props.onMoveOptic).not.toHaveBeenCalled();
 fireEvent.click(screen.getByRole('button',{name:'Apply D2 opening'}));
 await waitFor(()=>expect(props.onMoveOptic).toHaveBeenCalledWith(props.snapshot.other_devices[1],45));
 expect(props.onEdit).not.toHaveBeenCalled();
 fireEvent.contextMenu(screen.getByRole('button',{name:'Point 4 preset'}));
 expect(props.onEdit).toHaveBeenCalledWith(expect.anything(),props.points[3]);
 expect(props.onApplyPoint).not.toHaveBeenCalled();
 const layout=screen.getByRole('group',{name:'Layout, top view'});
 const aperture=queryHelpers.queryByAttribute('data-optic-role',layout,'CrimpingDiaphragm2');
 expect(aperture).toHaveClass('laser-table-aperture');
 expect(aperture).toContainElement(screen.getByRole('button',{name:'Point 1 preset'}));
 expect(aperture).toContainElement(screen.getByRole('button',{name:'Point 4 preset'}));
});

test('delay target edits are passive, preserve drafts across polling and address only the configured axis',async()=>{
 const props=model(); const view=render(<LaserOpticalDiagram {...props}/>);
 fireEvent.change(screen.getByLabelText('Delay line target'),{target:{value:'-10'}});
 expect(props.onMoveStage).not.toHaveBeenCalled();
 const updated={...props.snapshot,manual_devices:[{...props.snapshot.manual_devices[0],axes:[{axis:3,position:2}]}]};
 view.rerender(<LaserOpticalDiagram {...props} snapshot={updated}/>);
 expect(screen.getByLabelText('Delay line target')).toHaveValue(-10);
 expect(screen.getByLabelText('Delay line current position')).toHaveTextContent('2.000');
 fireEvent.click(screen.getByRole('button',{name:'Move delay line to target'}));
 await waitFor(()=>expect(props.onMoveStage).toHaveBeenCalledWith(updated.manual_devices[0],3,-10));
 fireEvent.click(screen.getByRole('button',{name:'Stop delay line'}));
 expect(props.onStopStage).toHaveBeenCalledWith(updated.manual_devices[0],3);
 await waitFor(()=>expect(screen.getByRole('button',{name:'Move delay line to target'})).toBeEnabled());
 fireEvent.change(screen.getByLabelText('Delay line target'),{target:{value:''}});
 expect(screen.getByRole('button',{name:'Move delay line to target'})).toBeDisabled();
});

test('flippers have their own devices and commands and never move either mirror',()=>{
 const props=model();render(<LaserOpticalDiagram {...props}/>);
 fireEvent.click(screen.getByRole('button',{name:'Raise S1 flipper'}));
 expect(props.onMoveOptic).toHaveBeenLastCalledWith(props.snapshot.other_devices[5],-1);
 fireEvent.click(screen.getByRole('button',{name:'Lower S2 flipper'}));
 expect(props.onMoveOptic).toHaveBeenLastCalledWith(props.snapshot.other_devices[6],1);
 expect(props.onMoveAxis).not.toHaveBeenCalled();
 expect(screen.getByRole('button',{name:'D1 aperture · MainLaserDiaphragm2'})).toBeInTheDocument();
 expect(screen.getByRole('button',{name:'λ/2 aperture · HalfWavePlate1'})).toBeInTheDocument();
 expect(screen.queryByText('Screen')).not.toBeInTheDocument();
});

test('delay motion stays locked until target readback even when the aggregate state remains ON',async()=>{
 const props=model(); const view=render(<LaserOpticalDiagram {...props}/>);
 fireEvent.change(screen.getByLabelText('Delay line target'),{target:{value:'-700'}});
 fireEvent.click(screen.getByRole('button',{name:'Move delay line to target'}));
 await waitFor(()=>expect(props.onMoveStage).toHaveBeenCalled());
 expect(screen.getByRole('button',{name:'Move delay line to target'})).toBeDisabled();
 expect(screen.getByRole('button',{name:'Stop delay line'})).toBeEnabled();
 const at=(position)=>({...props.snapshot,manual_devices:[{...props.snapshot.manual_devices[0],state:'ON',axes:[{axis:3,position}]}]});
 view.rerender(<LaserOpticalDiagram {...props} snapshot={at(-321)}/>);
 expect(screen.getByRole('button',{name:'Increase delay line position'})).toBeDisabled();
 view.rerender(<LaserOpticalDiagram {...props} snapshot={at(-700)}/>);
 await waitFor(()=>expect(screen.getByRole('button',{name:'Move delay line to target'})).toBeEnabled());
});

test('unavailable or ambiguous delay axes cannot send a motion command',()=>{
 const props=model();props.snapshot.manual_devices[0].disconnected=true;
 const view=render(<LaserOpticalDiagram {...props}/>);
 expect(screen.getByRole('button',{name:'Move delay line to target'})).toBeDisabled();
 expect(screen.getByRole('button',{name:'Increase delay line position'})).toBeDisabled();
 props.snapshot.manual_devices[0].disconnected=false;
 props.snapshot.manual_devices[0].axes=[{axis:1,position:0}];
 view.rerender(<LaserOpticalDiagram {...props}/>);
 expect(screen.getByRole('button',{name:'Move delay line to target'})).toBeDisabled();
 expect(screen.getByRole('button',{name:'Stop delay line'})).toBeDisabled();
 expect(props.onMoveStage).not.toHaveBeenCalled();
});
