import React from 'react';
import {fireEvent, render, screen} from '@testing-library/react';
import {AlignmentChannels} from './AlignmentChannels';

const mockSequence = jest.fn();
jest.mock('../AcquisitionCommands', () => ({
  useAcquisitionConnection: () => ({view:{session_id:'fixture'}}),
  useSupervisionVICommand: () => jest.fn(),
  useSupervisionVISequence: () => mockSequence,
  AcquisitionCommand: () => null,
}));

function bank(name, length, values) {
  const fields = Array(length).fill({type:'DBL'});
  return {
    age_seconds:0.2, stale:false, error:{status:false, code:0},
    lv_type:{type:'LvVariant', contained_type:{type:'Cluster', name, fields}},
    data:Object.assign(Array(length).fill(0), values),
  };
}

function channels(vd2, phase, stale=false) {
  const publications = {
    C1NI6071E:bank('C1NI6071E',64,{20:49.37,45:66.06}),
    C7NI6703:bank('C7NI6703',10,{5:50}),
    C8NI6703:{...bank('C8NI6703',10,{5:phase}),stale},
  };
  const telemetry={payload:{server_state:'ON',snapshot:{publications}}};
  return <AlignmentChannels vd2={vd2} minimal telemetry={telemetry}/>;
}

test.each([true,false])('VD2=%s reads shared direct-line setpoints separately from HF1 and solenoid measurements',vd2=>{
  const {rerender}=render(channels(vd2,160));
  const field=screen.getByLabelText('Phase HF / Laser target (°)');
  const setpoint=screen.getByLabelText('Phase HF / Laser setpoint');
  expect(field).toHaveValue(160);
  expect(field.title).toContain('HF / Laser phase setpoint · C8NI6703[5]');
  expect(setpoint).toHaveTextContent('Set 160°');
  expect(screen.queryByLabelText('Phase HF / Laser measured')).toBeNull();
  fireEvent.click(screen.getByRole('button',{name:'Phase HF / Laser'}));
  const hf1=screen.getByLabelText('Phase HF / Laser · HF1');
  expect(hf1).toHaveTextContent('66');
  expect(hf1.parentElement.title).toContain('Measured HF1 phase · C1NI6071E[45]');
  expect(screen.getByLabelText('Focale target (A)')).toHaveValue(50);
  expect(screen.getByLabelText('Focale measured')).toHaveTextContent('49.4 A');
  field.focus();
  fireEvent.change(field,{target:{value:'165'}});
  expect(field).toHaveValue(165);
  expect(setpoint).toHaveTextContent('Set 160°');
  fireEvent.blur(field);
  rerender(channels(vd2,162));
  expect(field).toHaveValue(162);
  fireEvent.change(field,{target:{value:'155'}});
  rerender(channels(vd2,162,true));
  expect(field).toBeDisabled();
  expect(field).toHaveValue(null);
  expect(setpoint).toHaveTextContent('Set —°');
  expect(hf1).toHaveTextContent('66');
  rerender(channels(vd2,0));
  expect(setpoint).toHaveTextContent('Set 0°');
  expect(field).toHaveValue(0);
  rerender(channels(vd2,161));
  expect(field).toHaveValue(161);
  expect(mockSequence).not.toHaveBeenCalled();
});
