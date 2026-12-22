import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { fetchWithHardwareApproval } from '../api/csrfRequest';
import { readTopas } from '../topasClient';
import TopasControl from '../TopasControl';
import DSStandaMotorsClient from './DSStandaMotorsClient';
import AlignmentPanel from '../pump-probe-v0/AlignmentPanel';

jest.mock('socket.io-client', () => () => ({
  on: jest.fn(), disconnect: jest.fn(),
}));
jest.mock('../api/csrfRequest', () => ({ fetchWithHardwareApproval: jest.fn() }));
jest.mock('../topasClient', () => ({ readTopas: jest.fn(), TOPAS_DEVICE: 'test-topas' }));

const dm = 'elyse/motorized_devices/de1';
const json = value => ({ ok: true, json: async () => value });

let actual;
let originalFetch;

beforeEach(() => {
  originalFetch = global.fetch;
  actual = 99.929;
  global.fetch = jest.fn(async (url) => {
    if (url.endsWith('/attribute/position')) return json({ value: actual });
    if (url.endsWith('/state')) return json({ state: 'ON' });
    return json({ friendly_name: ['IrisElyse_1'], unit: ['%'], limit_min: ['0'], limit_max: ['100'] });
  });
  fetchWithHardwareApproval.mockReset();
  readTopas.mockResolvedValue({ fresh: true, age_s: 0, data: {} });
});

afterEach(() => { global.fetch = originalFetch; });

test('editing a target preserves actual position and Move sends a scalar, then reads position', async () => {
  fetchWithHardwareApproval.mockResolvedValueOnce(json({ success: true }));
  render(<DSStandaMotorsClient motorOverride={[dm]} />);
  const input = await screen.findByRole('spinbutton', { name: 'IrisElyse_1 target' });
  fireEvent.change(input, { target: { value: '9' } });
  expect(screen.getByText('99.929')).toBeInTheDocument();
  expect(fetchWithHardwareApproval).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: 'Move IrisElyse_1 to target' }));

  expect(fetchWithHardwareApproval).toHaveBeenCalledTimes(1);
  expect(fetchWithHardwareApproval).toHaveBeenCalledWith(
    `/api/device/${dm}/command/move_axis_abs`, expect.objectContaining({
      method: 'POST', body: JSON.stringify({ args: 9 }),
    })
  );
  await waitFor(() => expect(global.fetch.mock.calls.filter(([url]) => url.endsWith('/attribute/position'))).toHaveLength(2));
  expect(screen.getByText('99.929')).toBeInTheDocument();
  actual = 9.002;
  expect(await screen.findByText('9.002')).toBeInTheDocument();
});

test('an accepted command with a mismatched position shows the measured position and an error', async () => {
  jest.useFakeTimers();
  try {
    fetchWithHardwareApproval.mockResolvedValueOnce(json({ success: true }));
    render(<DSStandaMotorsClient motorOverride={[dm]} />);
    fireEvent.change(await screen.findByRole('spinbutton', { name: 'IrisElyse_1 target' }), {
      target: { value: '9' },
    });
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Move IrisElyse_1 to target' }));
    });
    jest.setSystemTime(Date.now() + 20500);
    await act(async () => { jest.advanceTimersByTime(500); });
    expect(screen.getByText(/Requested 9 %, read back 99.929 %/)).toBeInTheDocument();
    expect(screen.getByText('99.929')).toBeInTheDocument();
  } finally {
    jest.useRealTimers();
  }
});

test('TOPAS embeds the two V0 input optics using their STANDA devices', async () => {
  render(<MemoryRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
    <TopasControl />
  </MemoryRouter>);
  const optics = within(screen.getByRole('region', { name: 'Input optics' }));
  expect(await optics.findByRole('spinbutton', { name: 'λ/2 wave plate target' })).toBeEnabled();
  expect(optics.getByRole('spinbutton', { name: 'D2 diaphragm target' })).toBeEnabled();
  await waitFor(() => {
    expect(global.fetch).toHaveBeenCalledWith('/api/device/manip/V0/L-2_1/attribute/position', expect.anything());
    expect(global.fetch).toHaveBeenCalledWith('/api/device/manip/V0/dv02/attribute/position', expect.anything());
  });
  expect(fetchWithHardwareApproval).not.toHaveBeenCalled();
});

test('V0 Alignment reads the wave plate and sends an explicitly entered in-range target', async () => {
  const readMotor = global.fetch.getMockImplementation();
  global.fetch.mockImplementation(url =>
    url.startsWith('/api/devices?') ? Promise.resolve(json({ devices: [] })) : readMotor(url)
  );
  fetchWithHardwareApproval.mockImplementationOnce(async () => {
    actual = 20.5;
    return json({ success: true });
  });
  render(<AlignmentPanel />);
  const plate = within(screen.getByRole('region', { name: 'λ/2 wave plate' }));
  const target = await plate.findByRole('spinbutton', { name: 'λ/2 wave plate target' });
  expect(target).toBeEnabled();
  expect(plate.getByText('99.93')).toBeInTheDocument();
  expect(fetchWithHardwareApproval).not.toHaveBeenCalled();
  fireEvent.change(target, { target: { value: '20.5' } });
  fireEvent.click(plate.getByRole('button', { name: 'Move λ/2 wave plate to target' }));
  expect(fetchWithHardwareApproval).toHaveBeenCalledTimes(1);
  expect(fetchWithHardwareApproval).toHaveBeenCalledWith(
    '/api/device/manip/V0/L-2_1/command/move_axis_abs',
    expect.objectContaining({ method: 'POST', body: JSON.stringify({ args: 20.5 }) }),
  );
  expect(await plate.findByText('20.50')).toBeInTheDocument();
});

test('compact wave plate uses percent steps from actual position and keeps Stop available during motion',async()=>{
  const move=jest.fn();
  fetchWithHardwareApproval.mockImplementation(async(url)=>{
    if(url.endsWith('/move_axis_abs')) {
      move();
      actual=19.5;
    }
    return json({success:true});
  });
  const name='manip/V0/L-2_1';
  actual=20;
  render(<DSStandaMotorsClient compact motorOverride={[name]} motorLabels={{[name]:'λ/2 wave plate'}}/>);
  const target=await screen.findByLabelText('λ/2 wave plate target');
  expect(screen.queryByRole('combobox')).toBeNull();
  fireEvent.change(target,{target:{value:'93'}});
  fireEvent.contextMenu(target);
  expect(screen.getByRole('menuitem',{name:'Refresh'})).toBeEnabled();
  expect(screen.getByRole('menuitemradio',{name:'0.1 %'})).toHaveAttribute('aria-checked','true');
  fireEvent.click(screen.getByRole('menuitemradio',{name:'0.5 %'}));
  expect(fetchWithHardwareApproval).not.toHaveBeenCalled();
  fireEvent.click(screen.getByLabelText('Decrease λ/2 wave plate position'));
  expect(screen.getByText('Stop')).toBeEnabled();
  expect(fetchWithHardwareApproval).toHaveBeenCalledWith(
    '/api/device/manip/V0/L-2_1/command/move_axis_abs',
    expect.objectContaining({body:JSON.stringify({args:19.5})}));
  expect(await screen.findByText('19.50')).toBeInTheDocument();
  expect(move).toHaveBeenCalledTimes(1);
  localStorage.clear();
});
