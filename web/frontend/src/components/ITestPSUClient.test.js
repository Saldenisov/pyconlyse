import React from 'react';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom';
import io from 'socket.io-client';
import { fetchWithHardwareApproval } from '../api/csrfRequest';
import ITestPSUClient from './ITestPSUClient';

jest.mock('socket.io-client', () => jest.fn());
jest.mock('../api/csrfRequest', () => ({ fetchWithHardwareApproval: jest.fn() }));

const device = 'elyse/pdu/itest';
const originalFetch = global.fetch;
const response = (body) => ({ ok: true, status: 200, json: async () => body });
const slots = {
  ids: [1], names: ['T1-1'], states: [0], currents_setpoint: [0],
  currents_meas: [0], current_limits: [-15, 15],
};

function handler(socket, event) {
  return socket.on.mock.calls.find(([name]) => name === event)[1];
}

beforeEach(() => {
  io.mockReset();
  io.mockImplementation(() => ({ on: jest.fn(), emit: jest.fn(), disconnect: jest.fn() }));
  fetchWithHardwareApproval.mockReset();
  global.fetch = jest.fn((url) => Promise.resolve(response(
    url.endsWith('/tab_config')
      ? { tab_configs: { V0: { slots: [1], defaults: {}, enabled: true } } }
      : slots
  )));
});

afterEach(() => { global.fetch = originalFetch; });

test('alignment can show every physical slot without changing the saved V0 selection', async () => {
  global.fetch = jest.fn(async url => response(url.endsWith('/tab_config')
    ? { tab_configs: { V0: { slots: [1] } } }
    : { ids: [1, 7], names: ['T1-1', 'Bcd1'], states: [1, 1], currents_setpoint: [1, 0],
        currents_meas: [1, 0], current_limits: [-15, 15, -5, 5] }));
  const panel = expanded => <ITestPSUClient compact fixedTab="V0" deviceName={device} showAllSlots={expanded} />;
  const view = render(panel(false));
  await screen.findByText('T1-1');
  expect(screen.queryByText('Bcd1')).toBeNull();
  view.rerender(panel(true));
  expect(screen.getByText('Bcd1')).toBeVisible();
  expect(screen.getByText('All iTest channels · 2/2')).toBeVisible();
  expect(screen.getByText('Slot 7')).toBeVisible();
  view.rerender(panel(false));
  expect(screen.queryByText('Bcd1')).toBeNull();
  expect(fetchWithHardwareApproval).not.toHaveBeenCalled();
});

test('Show all orders each experiment first, without duplicating shared or dropping extra slots', async () => {
  global.fetch = jest.fn(async url => response(url.endsWith('/tab_config')
    ? { tab_configs: { V0: { slots: [3, 1] }, VD2: { slots: [1, 6, 9] } } }
    : { ids: [8, 1, 3, 7, 6, 9], names: ['Extra', 'T1-1', 'H1', 'Dip1', 'V1', 'Dip2'],
        states: Array(6).fill(1), currents_setpoint: Array(6).fill(0), currents_meas: Array(6).fill(0),
        current_limits: Array(6).fill([-15, 15]).flat() }));
  const panel = tab => <ITestPSUClient compact fixedTab={tab} deviceName={device} showAllSlots
    extraSlotNames={tab === 'V0' ? {dip1: 'Dipole 1'} : undefined} />;
  const view = render(panel('VD2'));
  const order = () => Array.from(view.container.querySelectorAll('.slot-header h4'), el => el.textContent);
  await waitFor(() => expect(order()).toEqual(['T1-1', 'V1', 'Dip2', 'H1', 'Extra', 'Dip1']));
  view.rerender(panel('V0'));
  await waitFor(() => expect(order()).toEqual(['H1', 'T1-1', 'Dipole 1', 'V1', 'Dip2', 'Extra']));
  expect(fetchWithHardwareApproval).not.toHaveBeenCalled();
});

test('minimal editor displays readback once and offers step on right click without applying a current', async () => {
  const view = render(<ITestPSUClient compact minimal fixedTab="V0" deviceName={device} />);
  const input = await screen.findByRole('spinbutton', { name: 'T1-1 current (A)' });
  expect(screen.getByLabelText('T1-1 measured current')).toHaveTextContent('0.000 A');
  expect(view.container.querySelector('.slot-limits, .slot-readings, .btn-set-current')).toBeNull();
  expect(fireEvent.contextMenu(input)).toBe(false);
  fireEvent.click(screen.getByRole('button', {name: '0.01 A'}));
  expect(input).toHaveFocus();
  expect(input).toHaveAttribute('title', expect.stringContaining('0.01 A'));
  fireEvent.keyDown(input, {key:'F10', shiftKey:true});
  fireEvent.keyDown(screen.getByRole('button', {name:'0.01 A'}), {key:'Escape'});
  expect(screen.queryByRole('group', {name:/step options/})).toBeNull();
  expect(fetchWithHardwareApproval).not.toHaveBeenCalled();
  window.localStorage.removeItem(`pyconlyse.itest.current-step.${device}.1`);
});

test('minimal current field fits -0.000 and widens for -15.000, Enter and wheel still apply to the same slot', async () => {
  fetchWithHardwareApproval.mockImplementation(async (_url, request) => response({
    success:true, slot_id:1, current_setpoint:JSON.parse(request.body).value,
  }));
  render(<ITestPSUClient compact minimal fixedTab="V0" deviceName={device} />);
  const field = await screen.findByRole('spinbutton', {name:'T1-1 current (A)'});
  field.focus();
  fireEvent.change(field, {target:{value:'-0.123'}});
  expect(field).not.toHaveClass('is-wide');
  fireEvent.change(field, {target:{value:'-15.000'}});
  expect(field).toHaveClass('is-wide');
  expect(fetchWithHardwareApproval).not.toHaveBeenCalled();
  fireEvent.keyDown(field, {key:'Enter'});
  await waitFor(() => expect(field).not.toHaveAttribute('readonly'));
  fireEvent.wheel(field, {deltaY:-100});
  await waitFor(() => expect(field).toHaveValue(-14.9));
  expect(fetchWithHardwareApproval.mock.calls.map(([url, opts]) => [url, JSON.parse(opts.body).value]))
    .toEqual([-15, -14.9].map(value => [`/api/device/itest/${device}/slot/1/current`, value]));
});

test.each(['normal', 'mismatch', 'blur', 'locked'])('minimal wheel preserves each step and stops safely (%s)', async mode => {
  let finish;
  fetchWithHardwareApproval.mockImplementationOnce(() => new Promise(resolve => {finish = resolve;}));
  fetchWithHardwareApproval.mockImplementation(async (_url, request) => response({
    success:true, slot_id:1, current_setpoint:JSON.parse(request.body).value,
  }));
  const panel = locked => <ITestPSUClient compact minimal fixedTab="V0" deviceName={device} readOnly={locked} />;
  const view = render(panel(false));
  const field = await screen.findByRole('spinbutton', {name:'T1-1 current (A)'});
  fireEvent.wheel(field, {deltaY:-100});
  expect(fetchWithHardwareApproval).not.toHaveBeenCalled();
  field.focus();
  for (const deltaY of [-100, -100, -100, 100, 100]) fireEvent.wheel(field, {deltaY});
  expect(field).toHaveValue(0.1);
  expect(fetchWithHardwareApproval).toHaveBeenCalledTimes(1);
  if (mode === 'blur') act(() => field.blur());
  if (mode === 'locked') view.rerender(panel(true));
  await act(async () => finish(response({success:true, slot_id:1, current_setpoint:mode === 'mismatch' ? 0 : 0.1})));
  expect(fetchWithHardwareApproval.mock.calls.map(([, opts]) => JSON.parse(opts.body).value))
    .toEqual(mode === 'normal' ? [0.1, 0.2, 0.3, 0.2, 0.1] : [0.1]);
  if (mode === 'mismatch') expect(field).toHaveValue(0);
});

test('the measured current follows a moving wheel target and the focused field resynchronizes at arrival', async () => {
  fetchWithHardwareApproval.mockImplementation(async (_url, request) => response({
    success:true, slot_id:1, current_setpoint:JSON.parse(request.body).value,
  }));
  render(<ITestPSUClient compact minimal fixedTab="V0" deviceName={device} />);
  const field = await screen.findByRole('spinbutton',{name:'T1-1 current (A)'});
  const update = (set,actual) => act(() => handler(io.mock.results[0].value,'device_update')({device, slots:[
    {id:1,name:'T1-1',state:true,current_setpoint:set,current_measured:actual},
  ]}));
  field.focus();
  fireEvent.wheel(field,{deltaY:-100});
  await screen.findByText('Tracking');
  update(0.1,0.03);
  expect(screen.getByLabelText('T1-1 measured current')).toHaveTextContent('0.030 A');
  expect(field).toHaveValue(0.1);
  fireEvent.wheel(field,{deltaY:-100});
  await screen.findByText('Tracking');
  update(0.1,0.1);
  expect(field).toHaveValue(0.2);
  update(0.2,0.199);
  expect(screen.queryByText('Tracking')).toBeNull();
  update(0.4,0.4);
  expect(field).toHaveFocus();
  expect(field).toHaveValue(0.4);
  fireEvent.wheel(field,{deltaY:-100});
  await waitFor(() => expect(fetchWithHardwareApproval).toHaveBeenLastCalledWith(expect.anything(),
    expect.objectContaining({body:JSON.stringify({value:0.5})})));
});

test('wheel writes immediately and coalesces rapid steps while the first write is pending', async () => {
  global.fetch.mockImplementation(async (url) => response(url.endsWith('/tab_config')
    ? { tab_configs: { V0: { slots: [1] } } }
    : { ...slots, currents_setpoint: [1], current_limits: [0, 4] }));
  let finishFirst;
  fetchWithHardwareApproval.mockImplementationOnce(() => new Promise((resolve) => { finishFirst = resolve; }));
  fetchWithHardwareApproval.mockImplementation(async (_url, request) => response({
    success: true, slot_id: 1, current_setpoint: JSON.parse(request.body).value,
  }));
  const storageKey = `pyconlyse.itest.current-step.${device}.1`;
  const view = render(<ITestPSUClient deviceName={device} />);

  try {
    const input = await screen.findByRole('spinbutton', { name: 'T1-1 current (A)' });
    fireEvent.click(screen.getByRole('button', { name: /T1-1 current step/ }));
    fireEvent.click(screen.getByRole('button', { name: '1 A', exact: true }));
    expect(fireEvent.wheel(input, { deltaY: -100 })).toBe(true);
    expect(input).toHaveValue(1);
    expect(fetchWithHardwareApproval).not.toHaveBeenCalled();

    input.focus();
    expect(fireEvent.wheel(input, { deltaY: -100 })).toBe(false);
    expect(input).toHaveValue(2);
    expect(fetchWithHardwareApproval).toHaveBeenCalledWith(`/api/device/itest/${device}/slot/1/current`,
      expect.objectContaining({ method: 'POST', body: JSON.stringify({ value: 2 }) }));
    fireEvent.wheel(input, { deltaY: -100 });
    fireEvent.wheel(input, { deltaY: -100 });
    fireEvent.wheel(input, { deltaY: -100 });
    expect(input).toHaveValue(4);
    fireEvent.wheel(input, { deltaY: 100 });
    expect(input).toHaveValue(3);
    expect(fetchWithHardwareApproval).toHaveBeenCalledTimes(1);

    await act(async () => { finishFirst(response({ success: true, slot_id: 1, current_setpoint: 2 })); });
    expect(fetchWithHardwareApproval).toHaveBeenCalledTimes(2);
    expect(fetchWithHardwareApproval).toHaveBeenLastCalledWith(`/api/device/itest/${device}/slot/1/current`,
      expect.objectContaining({ body: JSON.stringify({ value: 3 }) }));
    expect(input).toHaveValue(3);

    fireEvent.change(input, { target: { value: '2' } });
    expect(fetchWithHardwareApproval).toHaveBeenCalledTimes(2);
    fireEvent.keyDown(input, { key: 'Enter' });
    await waitFor(() => expect(input).not.toHaveAttribute('readonly'));
    expect(fetchWithHardwareApproval).toHaveBeenCalledTimes(3);
    view.rerender(<ITestPSUClient deviceName={device} readOnly />);
    fireEvent.wheel(input, { deltaY: 100 });
    expect(input).toHaveValue(2);
    expect(fetchWithHardwareApproval).toHaveBeenCalledTimes(3);
  } finally {
    window.localStorage.removeItem(storageKey);
  }
});

test.each(['V0', 'VD2'])('%s Alignment keeps the focused wheel value and the next increment through readback updates', async (tab) => {
  global.fetch.mockImplementation(async (url) => response(url.endsWith('/tab_config')
    ? { tab_configs: { [tab]: { slots: [1] } } }
    : { ...slots, currents_setpoint: [1] }));
  fetchWithHardwareApproval.mockResolvedValueOnce(response({ success: true, slot_id: 1, current_setpoint: 1.1 }));
  fetchWithHardwareApproval.mockResolvedValueOnce(response({ success: true, slot_id: 1, current_setpoint: 1.18 }));
  render(<ITestPSUClient deviceName={device} fixedTab={tab} compact />);
  const input = await screen.findByRole('spinbutton', { name: 'T1-1 current (A)' });
  input.focus();
  fireEvent.wheel(input, { deltaY: -100 });
  await waitFor(() => expect(screen.getByRole('button', { name: 'Set' })).toBeEnabled());

  act(() => { handler(io.mock.results[0].value, 'device_update')({ device, slots: [
    { id: 1, name: 'T1-1', state: true, current_setpoint: 1, current_measured: 0.98 },
  ] }); });
  expect(input).toHaveValue(1.1);
  expect(screen.getByText('0.980 A')).toBeInTheDocument();

  fireEvent.wheel(input, { deltaY: -100 });
  expect(fetchWithHardwareApproval).toHaveBeenLastCalledWith(`/api/device/itest/${device}/slot/1/current`,
    expect.objectContaining({ body: JSON.stringify({ value: 1.2 }) }));
  await waitFor(() => expect(screen.getByRole('button', { name: 'Set' })).toBeEnabled());
  expect(input).toHaveValue(1.2);

  act(() => input.blur());
  expect(input).toHaveValue(1.18);
  expect(fetchWithHardwareApproval).toHaveBeenCalledTimes(2);
});

test('a failed wheel write drops the queued target and shows the last confirmed current', async () => {
  let rejectWrite;
  fetchWithHardwareApproval.mockImplementationOnce(() => new Promise((_resolve, reject) => { rejectWrite = reject; }));
  render(<ITestPSUClient deviceName={device} />);
  const input = await screen.findByRole('spinbutton', { name: 'T1-1 current (A)' });
  input.focus();
  fireEvent.wheel(input, { deltaY: -100 });
  fireEvent.wheel(input, { deltaY: -100 });
  expect(input).toHaveValue(0.2);

  await act(async () => { rejectWrite(new Error('Current write failed')); });
  expect(screen.getByText('Current write failed')).toBeInTheDocument();
  expect(input).toHaveValue(0);
  expect(fetchWithHardwareApproval).toHaveBeenCalledTimes(1);
});

test('subscribes on connection without a manual monitor control or hardware command', async () => {
  render(<ITestPSUClient deviceName={device} />);
  await screen.findByText(`iTest PSU: ${device}`);
  const socket = io.mock.results[0].value;
  act(() => { handler(socket, 'connect')(); });
  expect(socket.emit).toHaveBeenCalledWith('subscribe_device', { device });
  act(() => { handler(socket, 'subscribed')({ device }); });
  expect(screen.getByRole('status')).toHaveTextContent('Monitoring automatically');
  expect(screen.queryByRole('button', { name: /Monitoring/ })).not.toBeInTheDocument();
  expect(fetchWithHardwareApproval).not.toHaveBeenCalled();
  expect(global.fetch.mock.calls.every(([, options]) => !options.method || options.method === 'GET')).toBe(true);
});

test('restores monitoring after reconnect and accepts fresh measured values', async () => {
  render(<ITestPSUClient deviceName={device} />);
  await screen.findByText(`iTest PSU: ${device}`);
  const socket = io.mock.results[0].value;
  act(() => {
    handler(socket, 'connect')();
    handler(socket, 'subscribed')({ device });
    handler(socket, 'disconnect')();
  });
  expect(screen.getByRole('status')).toHaveTextContent('Waiting for monitoring');
  act(() => { handler(socket, 'connect')(); });
  expect(socket.emit.mock.calls.filter(([event]) => event === 'subscribe_device')).toHaveLength(2);
  act(() => { handler(socket, 'device_error')({ device, error: 'Temporary read failure' }); });
  expect(screen.getByText('Temporary read failure')).toBeInTheDocument();
  act(() => { handler(socket, 'device_update')({ device, slots: [
    { id: 1, name: 'T1-1', state: false, current_setpoint: 0, current_measured: 1.234 },
  ] }); });
  expect(screen.getByRole('status')).toHaveTextContent('Monitoring automatically');
  expect(screen.getByText('1.234 A')).toBeInTheDocument();
  expect(screen.queryByText('Temporary read failure')).not.toBeInTheDocument();
  expect(fetchWithHardwareApproval).not.toHaveBeenCalled();
});

test('ignores a disposed connection after changing device or unmounting', async () => {
  const view = render(<ITestPSUClient deviceName={device} />);
  await screen.findByText(`iTest PSU: ${device}`);
  const old = io.mock.results[0].value;
  view.rerender(<ITestPSUClient deviceName="test/pdu/second" />);
  await waitFor(() => expect(io).toHaveBeenCalledTimes(2));
  const current = io.mock.results[1].value;
  act(() => { handler(old, 'connect')(); });
  expect(old.emit).not.toHaveBeenCalled();
  act(() => { handler(current, 'connect')(); });
  expect(current.emit).toHaveBeenCalledWith('subscribe_device', { device: 'test/pdu/second' });
  view.unmount();
  const count = current.emit.mock.calls.length;
  act(() => { handler(current, 'connect')(); });
  expect(current.emit).toHaveBeenCalledTimes(count);
  expect(current.disconnect).toHaveBeenCalledTimes(1);
  expect(fetchWithHardwareApproval).not.toHaveBeenCalled();
});

test('shows connection errors and waits for Socket.IO to reconnect', async () => {
  render(<ITestPSUClient deviceName={device} />);
  await screen.findByText(`iTest PSU: ${device}`);
  const socket = io.mock.results[0].value;
  act(() => { handler(socket, 'connect_error')(new Error('Connection unavailable')); });
  expect(screen.getByText('Connection unavailable')).toBeInTheDocument();
  expect(screen.getByRole('status')).toHaveTextContent('Waiting for monitoring');
  expect(fetchWithHardwareApproval).not.toHaveBeenCalled();
});

test.each([null, 'VD2'])('reconnects iTest and verifies current readback in the shared panel (%s)', async (tab) => {
  global.fetch.mockImplementation(async (url) => response(url.endsWith('/tab_config')
    ? { tab_configs: { [tab || 'V0']: { slots: [1] } } }
    : { ...slots, currents_meas: url.endsWith('?qualified=1') ? [0.002] : [null] }));
  fetchWithHardwareApproval.mockResolvedValueOnce(response({ success: true }));
  render(<ITestPSUClient deviceName={device} fixedTab={tab} compact={Boolean(tab)} />);

  expect(await screen.findByText('iTest readback unavailable')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Set' })).toBeDisabled();
  fireEvent.click(screen.getByRole('button', { name: 'Reconnect iTest' }));

  expect(await screen.findByText('iTest connected')).toBeInTheDocument();
  expect(screen.getByText('0.002 A')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Set' })).toBeEnabled();
  expect(fetchWithHardwareApproval).toHaveBeenCalledTimes(1);
  expect(fetchWithHardwareApproval).toHaveBeenCalledWith(`/api/device/${device}/command/reload_connection`,
    expect.objectContaining({ method: 'POST', body: JSON.stringify({ args: null }) }));
});

test('socket monitoring cannot mask a missing current readback or a failed reconnect', async () => {
  global.fetch.mockImplementation(async (url) => response(url.endsWith('/tab_config')
    ? { tab_configs: { V0: { slots: [1] } } } : { ...slots, currents_meas: [null] }));
  fetchWithHardwareApproval.mockResolvedValueOnce(response({ success: true }));
  render(<ITestPSUClient deviceName={device} />);
  await screen.findByRole('button', { name: 'Reconnect iTest' });
  const socket = io.mock.results[0].value;
  act(() => { handler(socket, 'device_update')({ device, state: 'ON', slots: [
    { id: 1, name: 'T1-1', state: false, current_setpoint: 0, current_measured: null },
  ] }); });
  expect(screen.getByRole('status')).toHaveTextContent('Monitoring automatically');
  expect(screen.getByText('iTest readback unavailable')).toBeInTheDocument();

  fireEvent.click(screen.getByRole('button', { name: 'Reconnect iTest' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('no valid current readback');
  expect(screen.getByRole('button', { name: 'Set' })).toBeDisabled();
});

test('VD2 Alignment shows connection on the title and places Zero all before Reconnect', async () => {
  global.fetch.mockImplementation(async url => response(url.endsWith('/tab_config')
    ? { tab_configs: { VD2: { slots: [1] } } } : slots));
  const zeroAll = jest.fn();
  render(<ITestPSUClient deviceName={device} fixedTab="VD2" compact vd2Actions={{ zeroAll, canZero: true }} />);
  const status = await screen.findByRole('status', { name: 'iTest PSU connected' });
  expect(status).toHaveClass('is-connected');
  expect(screen.queryByText('Monitoring automatically')).toBeNull();
  const zero = screen.getByRole('button', { name: 'Zero' });
  expect(zero.nextElementSibling).toBe(screen.getByRole('button', { name: 'Reconnect iTest' }));
  fireEvent.click(zero);
  expect(zeroAll).toHaveBeenCalledTimes(1);
  act(() => handler(io.mock.results[0].value, 'disconnect')());
  expect(status).toHaveClass('is-disconnected');
  expect(zero).toBeDisabled();
});

test('right-click saves a channel step shared by Alignment and Equipment; each arrow sends a bounded setpoint', async () => {
  const storageKey = `pyconlyse.itest.current-step.${device}.1`;
  window.localStorage.removeItem(storageKey);
  let setpoint = 1;
  global.fetch.mockImplementation(async (url) => response(url.endsWith('/tab_config')
    ? { tab_configs: { V0: { slots: [1, 2] }, VD2: { slots: [1, 2] } } }
    : { ids: [1, 2], names: ['T1-1', 'T1-2'], states: [0, 1], currents_setpoint: [setpoint, 2],
      currents_meas: [0, 2], current_limits: [0, 2, 0, 15] }));
  fetchWithHardwareApproval.mockImplementation(async (_url, request) => {
    setpoint = JSON.parse(request.body).value;
    return response({ success: true, slot_id: 1, current_setpoint: setpoint });
  });

  const { unmount: unmountAlignment } = render(<ITestPSUClient deviceName={device.toUpperCase()} fixedTab="VD2" compact />);
  const increase = await screen.findByRole('button', { name: 'Increase T1-1 current' });
  expect(fireEvent.contextMenu(increase)).toBe(false);
  expect(screen.getByRole('group', { name: 'T1-1 current step options' })).toBeVisible();
  expect(screen.getByRole('button', { name: '0.1 A', exact: true })).toHaveAttribute('aria-pressed', 'true');
  fireEvent.click(screen.getByRole('button', { name: '1 A', exact: true }));
  expect(screen.getByRole('button', { name: 'T1-2 current step: 0.1 A' })).toBeInTheDocument();
  expect(fetchWithHardwareApproval).not.toHaveBeenCalled();

  fireEvent.click(increase);
  const input = screen.getByRole('spinbutton', { name: 'T1-1 current (A)' });
  await waitFor(() => expect(input).toHaveValue(2));
  expect(increase).toBeDisabled();
  expect(fetchWithHardwareApproval).toHaveBeenCalledWith(
    `/api/device/itest/${device.toUpperCase()}/slot/1/current`,
    expect.objectContaining({ method: 'POST', body: JSON.stringify({ value: 2 }) }),
  );
  expect(screen.getAllByRole('checkbox')[0]).not.toBeChecked();
  unmountAlignment();

  const { unmount: unmountEquipment } = render(<ITestPSUClient deviceName={device} />);
  try {
    const decrease = await screen.findByRole('button', { name: 'Decrease T1-1 current' });
    expect(screen.getByRole('button', { name: 'T1-1 current step: 1 A' })).toBeInTheDocument();
    fireEvent.click(decrease);
    await waitFor(() => expect(screen.getByRole('spinbutton', { name: 'T1-1 current (A)' })).toHaveValue(1));
    expect(fetchWithHardwareApproval).toHaveBeenLastCalledWith(
      `/api/device/itest/${device}/slot/1/current`,
      expect.objectContaining({ method: 'POST', body: JSON.stringify({ value: 1 }) }),
    );
    expect(fetchWithHardwareApproval).toHaveBeenCalledTimes(2);
  } finally {
    unmountEquipment();
    window.localStorage.removeItem(storageKey);
  }
});
