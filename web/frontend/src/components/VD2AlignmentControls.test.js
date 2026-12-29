import React from 'react';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import VD2AlignmentControls from './VD2AlignmentControls';
import { AlignmentChannels } from './AlignmentChannels';
import { elyseSupervisionClient } from '../api/elyseSupervisionClient';

const mockCommand = jest.fn();
const mockZero = jest.fn();
const mockSequence = jest.fn();

let mockSetRunning;
jest.mock('./VD2Alignment', () => ({
  VD2AlignmentMagnets: ({ renderToolbar, onRunning }) => {
    mockSetRunning = onRunning;
    return <>{renderToolbar(null)}<section aria-label="VD2 iTest magnets" /></>;
  },
}));
jest.mock('../useAcquisitionTelemetry', () => () => ({
  payload: null, failure: '', elapsed: 0, refresh: jest.fn(),
}));
jest.mock('../AcquisitionCommands', () => ({
  __esModule: true,
  default: ({ children }) => children,
  useAcquisitionConnection: () => ({view:{session_id:'session1'}}),
  useSupervisionVICommand: () => mockZero,
  useSupervisionVISequence: () => mockSequence,
  AcquisitionCommand: ({ operation, name, children }) =>
    <button type="button" aria-label={name} disabled={!operation} onClick={() => mockCommand(operation)}>
      {children}
    </button>,
}));

const originalFetch = global.fetch;
afterEach(() => {
  global.fetch = originalFetch;
  jest.clearAllMocks();
  jest.restoreAllMocks();
});

function showControls(account, props) {
  global.fetch = jest.fn().mockResolvedValue({
    ok: true, json: async () => account,
  });
  return render(<VD2AlignmentControls {...props} />).container.firstChild;
}

test('alignment releases its demand for preview frames on completion and unmount', async () => {
  global.fetch = jest.fn().mockResolvedValue({ ok: true, json: async () => ({}) });
  const onRunning = jest.fn();
  const view = render(<VD2AlignmentControls onRunning={onRunning} />);
  await act(async () => mockSetRunning(true));
  act(() => mockSetRunning(false));
  act(() => mockSetRunning(true));
  view.unmount();
  expect(onRunning.mock.calls).toEqual([[true], [false], [true], [false]]);
});

test('uses the light theme for the authenticated Jean-Philippe account only', async () => {
  const controls = showControls({ authenticated: true, username: 'jplarbre' });
  await waitFor(() => expect(controls).toHaveClass('is-light'));
  expect(within(controls).getByRole('region', { name: 'VD2 iTest magnets' })).toBeVisible();
  expect(within(controls).getByRole('region', { name: 'Elyse magnet controls' })).toBeVisible();
});

test.each([
  { authenticated: true, username: 'saldenisov' },
  { authenticated: false, username: 'jplarbre' },
])('uses the dark theme with session %j', async (account) => {
  const controls = showControls(account);
  const response = await global.fetch.mock.results[0].value;
  await response.json();
  expect(controls).not.toHaveClass('is-light');
});

test('routes all five cards to their existing Voie déviée channels only on click', async () => {
  showControls({ authenticated: true, username: 'saldenisov' });
  const magnets = [
    ['Quadrupole 1', 0], ['Quadrupole 2', 1], ['Triplet 2-1', 2], ['Triplet 2-2', 3], ['V4', 5],
  ];
  const actions = [
    ['Marche / Arrêt', 'toggle'], ['X1 / X10', 'range'], ['<<', 'decrease_large'],
    ['<', 'decrease'], ['>', 'increase'], ['>>', 'increase_large'],
  ];
  for (const [label, channel] of magnets) {
    const card = screen.getByRole('region', { name: label });
    expect(within(card).getByLabelText(`${label} · Setpoint`)).toBeVisible();
    expect(within(card).getByLabelText(`${label} · Readback`)).toBeVisible();
    for (const [name, action] of actions) {
      const button = within(card).getByRole('button', { name: `${label} · ${name}` });
      mockCommand.mockClear();
      fireEvent.wheel(button, { deltaY: 100 });
      expect(mockCommand).not.toHaveBeenCalled();
      fireEvent.click(button);
      expect(mockCommand).toHaveBeenCalledTimes(1);
      expect(mockCommand).toHaveBeenCalledWith(`magnets.deviated.${channel}.${action}`);
    }
  }
});

test('does not send commands when alignment is read-only', () => {
  showControls({ authenticated: true, username: 'saldenisov' }, { readOnly: true });
  const button = screen.getByRole('button', { name: 'V4 · >' });
  expect(button).toBeDisabled();
  fireEvent.click(button);
  expect(mockCommand).not.toHaveBeenCalled();
  expect(screen.getByRole('button', { name: '0 V' })).toBeDisabled();
});

test.each([[true,'Quadrupole 1','C7NI6703',6,'magnets.deviated.0.increase'],
  [false,'H2','C6NI6703',2,'magnets.direct.5.increase']])(
  'target wheel uses confirmed VI clicks only while focused (%s)',async (vd2,name,bank,index,operation) => {
    const data = Array(10).fill(0);
    const payload = {server_state:'ON',snapshot:{publications:{[bank]:{data,age_seconds:0,stale:false,
      error:{status:false,code:0},lv_type:{type:'Cluster',name:bank,fields:data.map(()=>({type:'DBL'}))}}}}};
    const telemetry = {payload,refresh:jest.fn()};
    jest.spyOn(elyseSupervisionClient,'telemetry').mockResolvedValue(payload);
    const busy = jest.fn();
    mockSequence.mockImplementation(async (ops, session, guard) => {
      if (!session) return 'session1';
      guard();
      expect(ops).toEqual([operation]);
      data[index] += 0.1;
    });
    const show = readOnly => <AlignmentChannels vd2={vd2} telemetry={telemetry} onTargetBusy={busy} readOnly={readOnly}/>;
    const view = render(show(false));
    const field = screen.getByRole('spinbutton',{name:name+' target (A)'});
    fireEvent.wheel(field,{deltaY:-100});
    expect(mockSequence).not.toHaveBeenCalled();
    field.focus();
    fireEvent.wheel(field,{deltaY:-100});
    if (vd2) fireEvent.click(screen.getByLabelText('Increase Quadrupole 1 target'));
    else fireEvent.wheel(field,{deltaY:-100});
    expect(field).toHaveValue(2);
    await waitFor(()=>expect(telemetry.refresh).toHaveBeenCalledTimes(1));
    expect(data[index]).toBeCloseTo(2);
    expect(busy.mock.calls).toEqual([[true],[false]]);
    expect(mockSequence).toHaveBeenCalledTimes(21);
    view.rerender(show(true));
    expect(field).toBeDisabled();
    fireEvent.wheel(field,{deltaY:100});
    expect(mockSequence).toHaveBeenCalledTimes(21);
  });

test.each([[true,'Quadrupole 1','C7NI6703',6,'magnets.deviated.0.increase'],
  [false,'H2','C6NI6703',2,'magnets.direct.5.increase']])(
  'minimal %s shows Name, Current and Target and delegates 0.05 A to five X1 clicks',async (vd2,name,bank,index,operation)=>{
    const makeBank = (name,size) => ({data:Array(size).fill(0),age_seconds:0.1,stale:false,
      error:{status:false,code:0},lv_type:{type:'Cluster',name,fields:Array(size).fill({type:'DBL'})}});
    const supply = makeBank(bank,10);
    const reading = makeBank('C1NI6071E',64);
    reading.data[vd2 ? 19 : 30] = -0.37;
    const payload={server_state:'ON',snapshot:{publications:{[bank]:supply,C1NI6071E:reading}}};
    const telemetry = {payload,refresh:jest.fn()};
    jest.spyOn(elyseSupervisionClient,'telemetry').mockResolvedValue(payload);
    mockSequence.mockImplementation(async (ops, session, guard) => {
      if (!session) return 'session1';
      guard();
      expect(ops).toEqual([operation]);
      supply.data[index] += 0.01;
    });
    render(<AlignmentChannels minimal vd2={vd2} telemetry={telemetry}/>);
    for (const label of ['Name','Current','Target']) expect(screen.getByText(label)).toBeVisible();
    const card = within(screen.getByRole('region',{name}));
    expect(card.getByLabelText(name+' measured')).toHaveTextContent('-0.37 A');
    expect(card.queryByText('Setpoint')).toBeNull();
    expect(card.queryByRole('button',{name:name+' · >'})).toBeNull();
    fireEvent.click(card.getByRole('button',{name}));
    expect(card.getByRole('button',{name:name+' · >'})).toBeVisible();
    fireEvent.click(card.getByRole('button',{name}));
    const field = card.getByRole('spinbutton',{name:name+' target (A)'});
    fireEvent.contextMenu(field);
    expect(card.getByRole('button',{name:'0.01 A'})).toBeEnabled();
    expect(card.getByRole('button',{name:'1 A'})).toBeEnabled();
    const step = card.getByRole('button',{name:'0.05 A'});
    fireEvent.click(step);
    expect(mockSequence).not.toHaveBeenCalled();
    expect(mockCommand).not.toHaveBeenCalled();
    expect(field).toHaveFocus();
    fireEvent.wheel(field,{deltaY:-100});
    await waitFor(()=>expect(telemetry.refresh).toHaveBeenCalledTimes(1));
    expect(mockSequence).toHaveBeenCalledTimes(1);
    expect(supply.data[index]).toBe(0);
    fireEvent.click(card.getByRole('button',{name:'X1'}));
    fireEvent.keyDown(field,{key:'Enter'});
    await waitFor(()=>expect(telemetry.refresh).toHaveBeenCalledTimes(2));
    expect(supply.data[index]).toBeCloseTo(0.05);
    expect(mockSequence).toHaveBeenCalledTimes(7);
  });

test('V0 Show all lists the direct line first', () => {
  const {container} = render(<AlignmentChannels expanded readOnly />);
  expect(Array.from(container.querySelectorAll('.alignment-line-title'), node => node.textContent))
    .toEqual(['V0 · Direct · 11', 'VD2 · Deviated · 9']);
  expect(mockCommand).not.toHaveBeenCalled();
});

test('shared controls always target the direct line and Show all only changes visibility', async () => {
  showControls({ authenticated: true, username: 'saldenisov' });
  const panel = screen.getByRole('region', { name: 'Elyse magnet controls' });
  expect(within(panel).getAllByRole('region')).toHaveLength(7);
  expect(screen.getByLabelText('Phase HF / Laser · Setpoint')).toBeVisible();
  expect(screen.getByLabelText('Focale · Readback')).toBeVisible();
  fireEvent.click(screen.getByRole('button', { name: 'Show all' }));
  expect(within(panel).getAllByRole('region')).toHaveLength(20);
  expect(Array.from(panel.querySelectorAll('.alignment-line-title'), node => node.textContent))
    .toEqual(['VD2 · Deviated · 9', 'V0 · Direct · 11']);
  expect(mockCommand).not.toHaveBeenCalled();
  for (const [label, channel] of [['Focale', 'direct.1'], ['Phase HF / Laser', 'direct.2'],
    ['H5', 'deviated.7'], ['H1', 'direct.3']]) {
    fireEvent.click(screen.getByRole('button', { name: label + ' · >' }));
    expect(mockCommand).toHaveBeenLastCalledWith('magnets.' + channel + '.increase');
  }
  fireEvent.click(screen.getByText('Show fewer'));
  expect(within(panel).getAllByRole('region')).toHaveLength(7);
  expect(mockCommand).toHaveBeenCalledTimes(4);
});

test('Elyse 0 V uses the existing VI command and checks fresh setpoints', async () => {
  const confirmation = jest.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true);
  const bank = name => ({ stale: false, age_seconds: 0.1, error: { status: false, code: 0 },
    lv_type: { type: 'Cluster', name, fields: Array(10).fill({ type: 'DBL' }) }, data: Array(10).fill(0) });
  const publications = { C6NI6703: bank('C6NI6703'), C7NI6703: bank('C7NI6703') };
  publications.C7NI6703.data[6] = 0.1;
  const telemetry = jest.spyOn(elyseSupervisionClient, 'telemetry').mockResolvedValue({server_state: 'ON', snapshot: {publications}});
  mockSequence.mockImplementation(async (operations, session) => {
    if (!session) return 'session1';
    publications.C7NI6703.data[6] = 0;
    return {outcome: 'DISPATCHED'};
  });
  showControls({ authenticated: true, username: 'jplarbre' });
  const button = screen.getByRole('button', { name: '0 V' });
  fireEvent.click(button);
  expect(mockSequence).not.toHaveBeenCalled();
  fireEvent.click(button);
  expect(confirmation).toHaveBeenLastCalledWith(expect.stringContaining('direct line'));
  expect(await screen.findByText(/Verified 18 Elyse setpoints/)).toHaveAttribute('role', 'status');
  expect(mockSequence).toHaveBeenCalledWith(['magnets.zero'], 'session1', expect.any(Function));
  expect(mockZero).not.toHaveBeenCalled();
  expect(telemetry).toHaveBeenCalledTimes(3);
});

test('two magnet targets share one VI event at a time and neither blocks editing the other', async () => {
  const values = Array(10).fill(0);
  const payload = {server_state:'ON',snapshot:{publications:{C7NI6703:{data:values,age_seconds:0,stale:false,
    error:{status:false,code:0},lv_type:{type:'Cluster',name:'C7NI6703',fields:values.map(()=>({type:'DBL'}))}}}}};
  const telemetry = {payload,refresh:jest.fn()};
  jest.spyOn(elyseSupervisionClient,'telemetry').mockResolvedValue(payload);
  const busy = jest.fn(), order = [];
  let release, outstanding = 0;
  mockSequence.mockImplementation(async (ops, session, guard) => {
    if (!session) return 'session1';
    guard();
    const axis = Number(ops[0].split('.')[2]);
    order.push(axis);
    expect(++outstanding).toBe(1);
    if (order.length === 1) await new Promise(resolve => { release = resolve; });
    values[6 + axis] += 0.1;
    outstanding--;
  });
  render(<AlignmentChannels vd2 telemetry={telemetry} onTargetBusy={busy} />);
  const set = (index, value) => {
    const field = screen.getByLabelText('Quadrupole ' + index + ' target (A)');
    expect(field).toBeEnabled();
    fireEvent.change(field, {target:{value}});
    fireEvent.keyDown(field,{key:'Enter'});
  };
  set(1,'0.5');
  await waitFor(()=>expect(order).toEqual([0]));
  set(2,'0.2');
  expect(screen.getByLabelText('Stop Quadrupole 2')).toBeEnabled();
  release();
  await waitFor(()=>expect(telemetry.refresh).toHaveBeenCalledTimes(2));
  expect(order.indexOf(1)).toBeLessThan(order.lastIndexOf(0));
  expect(values[6]).toBeCloseTo(0.5);
  expect(values[7]).toBeCloseTo(0.2);
  expect(busy.mock.calls).toEqual([[true],[false]]);
});
