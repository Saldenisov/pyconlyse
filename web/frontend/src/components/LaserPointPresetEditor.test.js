import React from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import '@testing-library/jest-dom';
import LaserPointingController from './LaserPointingController';
const makeSnapshot=()=>({device:'manip/V0/LaserPointing-Cam2',state:'ON',active_point:'point1',
 rules:{point1:{CrimpingDiaphragm1:10,MainLaserDiaphragm1:20}},capabilities:{edit_point:true,apply_point:true,interlocked_motion:true},
 automatic_search:{status:'idle',config:{step_schedule:[10,6,2]}},
 other_devices:[{role:'MainLaserDiaphragm1',device:'elyse/de1',position:20,unit:'%',ready:true,state:'ON',move_supported:true},
 {role:'CrimpingDiaphragm1',device:'manip/dv01',position:10,unit:'%',ready:true,state:'ON',move_supported:true}]});
let originalFetch,snapshot;
beforeEach(()=>{originalFetch=global.fetch;snapshot=makeSnapshot();global.fetch=jest.fn(async(url,options={})=>{
 if(url.endsWith('/command/update_controller_point')){const args=JSON.parse(JSON.parse(options.body).args);
 snapshot={...snapshot,rules:{...snapshot.rules,[args.point]:{...snapshot.rules[args.point],...args.settings}}};}
 return {ok:true,json:async()=>({success:true,snapshot})};});});
afterEach(()=>{global.fetch=originalFetch;});

test('live opening issues one selected motor command, without editing presets',async()=>{
 render(<LaserPointingController deviceName={snapshot.device}/>);
 const input=await screen.findByLabelText('D1 opening (%)');fireEvent.change(input,{target:{value:'60'}});
 expect(global.fetch.mock.calls.filter(([,o])=>o?.method==='POST')).toHaveLength(0);
 fireEvent.click(screen.getByRole('button',{name:'Apply D1 opening'}));
 await waitFor(()=>expect(global.fetch).toHaveBeenCalledWith('/api/device/manip%2Fdv01/command/move_axis_abs',
 expect.objectContaining({body:JSON.stringify({args:60})})));
 expect(global.fetch.mock.calls.filter(([,o])=>o?.method==='POST')).toHaveLength(1);
});

test('right click on P1 saves persistent targets without applying optics',async()=>{
 render(<LaserPointingController deviceName={snapshot.device}/>);
 fireEvent.contextMenu(await screen.findByRole('button',{name:'Point 1 preset'}));
 const dialog=screen.getByRole('dialog');fireEvent.change(within(dialog).getByLabelText('CrimpingDiaphragm1 target (%)'),{target:{value:'30'}});
 expect(within(dialog).queryByLabelText('MainLaserDiaphragm1 target (%)')).not.toBeInTheDocument();
 expect(within(dialog).getByText('Keep current')).toBeInTheDocument();
 fireEvent.click(within(dialog).getByRole('button',{name:'Save preset'}));
 await waitFor(()=>expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
 const calls=global.fetch.mock.calls.filter(([,o])=>o?.method==='POST');expect(calls).toHaveLength(1);
 expect(JSON.parse(JSON.parse(calls[0][1].body).args)).toEqual({point:'point1',settings:{CrimpingDiaphragm1:30},expected_settings:makeSnapshot().rules.point1});
});

test('failed persistence keeps editor open and does not apply optics',async()=>{
 const base=global.fetch;global.fetch=jest.fn(async(url,options)=>url.endsWith('/command/update_controller_point')
 ? {ok:false,json:async()=>({success:false,error:'Point settings changed'})}:base(url,options));
 render(<LaserPointingController deviceName={snapshot.device}/>);
 fireEvent.contextMenu(await screen.findByRole('button',{name:'Point 1 preset'}));
 fireEvent.click(within(screen.getByRole('dialog')).getByRole('button',{name:'Save & apply'}));
 await waitFor(()=>expect(within(screen.getByRole('dialog')).getByRole('alert')).toHaveTextContent('Point settings changed'));
 expect(global.fetch.mock.calls.some(([url])=>url.endsWith('/command/apply_controller_point'))).toBe(false);
});
