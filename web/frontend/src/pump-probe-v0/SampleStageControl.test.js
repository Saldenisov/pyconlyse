import React from 'react';
import {fireEvent, render, screen, waitFor} from '@testing-library/react';
import SampleStageControl from './SampleStageControl';

jest.mock('../components/operatorAppearance',()=>({useOperatorAppearance:()=>({username:'test'})}));
jest.mock('../components/VD2SampleLayoutDialog',()=>({experiment,folder,onMove})=>
  <button onClick={()=>onMove({mm:13,name:'Water',kind:'water'})}>{experiment} {folder}</button>);

function setup() {
  const props={folder:'run',available:true,positions:[0,13],positionMm:0,targetMm:0,
    onMove:jest.fn().mockResolvedValue({}),onStop:jest.fn(),onSelectName:jest.fn(),sampleName:'Sample'};
  const {rerender}=render(<SampleStageControl {...props}/>);
  return {...props,update:changes=>rerender(<SampleStageControl {...props} {...changes}/>)};
}
test('V0 sample name follows a confirmed position, never a setpoint alone',async()=>{
  const {onMove,onSelectName,update}=setup();
  fireEvent.contextMenu(screen.getByRole('textbox'));
  fireEvent.click(screen.getByRole('menuitem',{name:'Move to sample'}));
  expect(onMove).not.toHaveBeenCalled();
  fireEvent.click(screen.getByText('V0 run'));
  update({moving:true,targetMm:13});
  await waitFor(()=>expect(onMove).toHaveBeenCalledWith(13));
  expect(onSelectName).not.toHaveBeenCalled();
  update({positionMm:13,targetMm:13});
  expect(onSelectName).toHaveBeenCalledWith('Water');
});
test('failed move leaves the name unchanged',async()=>{
  const {onMove,onSelectName}=setup();
  onMove.mockResolvedValue(null);
  fireEvent.contextMenu(screen.getByRole('textbox'));
  fireEvent.click(screen.getByRole('menuitem',{name:'Move to sample'}));
  fireEvent.click(screen.getByText('V0 run'));
  expect(await screen.findByText(/Move not confirmed/)).toBeInTheDocument();
  expect(onSelectName).not.toHaveBeenCalled();
});
test('manual moves validate V0 travel and accept decimal commas',()=>{
  const {onMove,onSelectName}=setup();
  const input=screen.getByRole('textbox');
  for(const value of ['','-1','78.1','12,5']){
    fireEvent.change(input,{target:{value}});
    fireEvent.submit(input.form);
  }
  expect(onMove).toHaveBeenCalledTimes(1);
  expect(onMove).toHaveBeenCalledWith(12.5);
  expect(onSelectName).not.toHaveBeenCalled();
});
