import React from 'react';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import PumpProbeVD2 from '../PumpProbeVD2';
import { RoiProfiles } from '../PumpProbeVD2.API_BASE';
import { AlignmentOdKinetics } from './VD2Alignment';
import { LayoutOptions, useOperatorWorkspace, VD2WorkspaceContext } from './VD2OperatorWorkspace';
import { deviceSummary } from './VD2DeskGraphics';
import { saveAppearance } from './operatorAppearance';

jest.mock('../useVd2ServerWorkspace', () => ({
  ...jest.requireActual('../useVd2ServerWorkspace'), __esModule: true,
  default: () => ({ ready: true, history: async () => [], restore: async () => {} }),
}));

const originalFetch = global.fetch;
function mockSession(username = 'Saldenisov', authenticated = true) {
  global.fetch = jest.fn(async url => {
    let data = {};
    if (url === '/api/status') data = { username, authenticated };
    if (url.endsWith('/pump-probe-vd2/state')) data = {
      state: 'ON', connected: true, application_running: true, acquisition_status: 'idle',
      readout_backend: 'tango', coordinator: { prepared: true, camera_backend: 'dcam' },
      values: { mcp_gain: 10, time_range: '1 us', gate_mode: 'Normal', streak_mode: 'Operate' },
    };
    if (url.endsWith('/protocol/state')) data = { status: 'idle', paired_available: true };
    if (url.includes('/api/devices')) data = { devices: [] };
    return { ok: true, json: async () => ({ success: true, ...data }) };
  });
}

beforeEach(() => {
  localStorage.clear();
  mockSession();
});
afterEach(() => {
  global.fetch = originalFetch;
  localStorage.clear();
});

const button = name => screen.getByRole('button', { name });
const tab = name => fireEvent.click(screen.getByRole('tab', { name }));
test('the three live camera selectors stay visible in both rates, Live and Alignment', async () => {
  render(<PumpProbeVD2 />);
  await screen.findByRole('button', {name: /5 Hz/});
  const checkCamera = () => {
    for (const [name,value] of [['Time range','1 us'], ['Gate mode','Normal'], ['Mode','Operate']]) {
      const field = screen.getByRole('combobox', {name});
      expect(field).toBeVisible();
      expect(field).toHaveValue(value);
    }
  };
  checkCamera();
  fireEvent.click(button(/5 Hz/));
  checkCamera();
  tab('Live');
  checkCamera();
  tab('Alignment');
  checkCamera();
});
const preview = {
  width: 2, height: 2, display_mode: 'od',
  calibration: { wavelengths: [540, 550], timedelays: [0, .1], time_unit: 'us' },
  od_profiles: { bounds: [0, 1, 0, 1], spectrum: [-52, 75], kinetics: [4, 19] },
};
const bounds = { x0: 0, x1: 1, y0: 0, y1: 1 };
function Plots({ page }) {
  const desk = useOperatorWorkspace(page);
  return <VD2WorkspaceContext.Provider value={desk}>
    <div data-testid="layout" {...desk?.frame} data-focus={desk?.focused}>
      <LayoutOptions desk={desk} />
      {page === 'alignment'
        ? <AlignmentOdKinetics preview={preview} geometry={{ bounds, timeUnit: 'us' }} fresh />
        : <RoiProfiles preview={preview} rois={[{ id: 'r', type: 'rectangle', ...bounds }]}
            selectedId="r" calibratedAxes odView acquisition={page === 'acquisition'} />}
    </div>
  </VD2WorkspaceContext.Provider>;
}

test.each([['jplarbre', true], ['admin', true], ['saldenisov', false], ['saldenisov2', true]])(
  'account %s authenticated=%s uses the correct default workspace', async (username, authenticated) => {
    mockSession(username, authenticated);
    const { container } = render(<PumpProbeVD2 />);
    await screen.findByText('Tango ON');
    if (!authenticated) {
      expect(container.querySelector('.vd2-personal')).toBeNull();
      expect(screen.queryByRole('button', { name: 'Layout' })).toBeNull();
      expect(screen.getByRole('link', { name: 'DCAM dark readout' })).toBeInTheDocument();
      return;
    }
    await screen.findByRole('button', {name:'Layout'});
    expect(Boolean(container.querySelector('.vd2-light'))).toBe(username === 'jplarbre');
    if (username === 'jplarbre') {
      tab('Alignment');
      await waitFor(() => expect(container.querySelector('.vd2-alignment-controls')).toHaveClass('is-light'));
    }
  },
);

test('classic opt-out is scoped to the logged-in user',async () => {
  localStorage.setItem('pyconlyse.appearance.v1.saldenisov','classic');
  const {container} = render(<PumpProbeVD2 />);
  await screen.findByText('Tango ON');
  expect(container.querySelector('.vd2-personal')).toBeNull();
  expect(screen.getByRole('link',{name:'DCAM dark readout'})).toBeInTheDocument();
});

test('a live theme switch updates this operator only and does not issue hardware requests', async () => {
  mockSession('jplarbre');
  const {container} = render(<PumpProbeVD2 />);
  await waitFor(()=>expect(container.querySelector('.vd2-light')).toBeInTheDocument());
  act(()=>saveAppearance('saldenisov','dark'));
  expect(container.querySelector('.vd2-light')).toBeInTheDocument();
  act(()=>saveAppearance('jplarbre','dark'));
  expect(container.querySelector('.vd2-light')).toBeNull();
  expect(container.querySelector('.vd2-personal')).toBeInTheDocument();
  act(()=>saveAppearance('jplarbre','classic'));
  expect(container.querySelector('.vd2-personal')).toBeNull();
  expect(global.fetch.mock.calls.filter(([,options])=>options?.method==='POST')).toEqual([]);
});

test('paired workspace has one action, in Measurement, distinct from camera and delays', async () => {
  localStorage.setItem('pyconlyse.vd2.measurementRate', '10');
  const {container} = render(<PumpProbeVD2 />);
  const rates = await screen.findByRole('group', {name: 'Measurement rate'});
  expect(within(rates).getByRole('button', {name: '10 Hz Paired'})).toHaveAttribute('aria-pressed', 'true');
  expect(within(rates).getByRole('button', {name: '5 Hz Manual'})).toHaveAttribute('aria-pressed', 'false');
  expect(screen.queryByRole('combobox', {name: 'Measurement rate'})).toBeNull();
  const action = button('Do Measurement');
  expect(action.closest('[data-vd2-pane="settings"]')).toContainElement(rates);
  expect(action.closest('details')).toBeNull();
  expect(container.querySelectorAll('.vd2-quick-instruments')).toHaveLength(2);
  expect(button('Live').closest('[data-vd2-pane="map"]')).toBeInTheDocument();
  fireEvent.click(button('ROI and averaging'));
  expect(button('ROI and averaging')).toHaveAttribute('aria-expanded', 'true');
  fireEvent.click(container.querySelector('.vd2-desk-path'));
  expect(screen.getByLabelText('Everest folder')).toBeVisible();
});

test('switching screens keeps the paired form without recording or changing an instrument', async () => {
  localStorage.setItem('pyconlyse.vd2.measurementRate', '10');
  render(<PumpProbeVD2 />);
  await screen.findByRole('button', {name:'10 Hz Paired'});
  const count = () => screen.getByRole('spinbutton', {name:/^Pairs/});
  fireEvent.change(count(), {target:{value:'125'}});
  fireEvent.click(screen.getByLabelText('First frame with electrons'));
  tab('Hardware setup');
  tab('Acquisition');
  expect(count()).toHaveValue(125);
  expect(screen.getByLabelText('First frame with electrons')).not.toBeChecked();
  expect(global.fetch.mock.calls.some(([url, opts]) =>
    opts?.method === 'POST' && /measurement\/start|\/parameter\//.test(url))).toBe(false);
  expect(deviceSummary('spectrograph',{grating_index:1,wavelength_nm:400.00000000000006})).toBe('Grating 1 · 400.00 nm');
});

test('5 Hz leaves phase controls manual and the selected folder editable', async () => {
  localStorage.setItem('pyconlyse.vd2.measurementRate', '5');
  const {container} = render(<PumpProbeVD2 />);
  const manual = await screen.findByRole('button', {name: '5 Hz Manual'});
  expect(manual).toHaveAttribute('aria-pressed', 'true');
  expect(screen.queryByRole('button', {name: 'Do Measurement'})).toBeNull();
  expect(container.querySelectorAll('.vd2-project .vd2-phase-button')).toHaveLength(3);
  fireEvent.click(container.querySelector('.vd2-desk-path'));
  expect(screen.getByRole('button', {name: 'Browse Everest folder'})).toBeVisible();
});

test('a completed conversion is silent in the operator workspace', async () => {
  const request = global.fetch;
  global.fetch = async (url, ...args) => url.endsWith('/protocol/state')
    ? {ok: true, json: async () => ({success:true, status:'idle', paired_available:true,
        processing_jobs:[{job_id:'one',status:'completed',sample_name:'Previous'}]})}
    : request(url, ...args);
  render(<PumpProbeVD2 />);
  await screen.findByRole('button', {name:'Layout'});
  expect(screen.queryByLabelText('H5 conversion queue')).toBeNull();
});

test('a conversion failure is visible without opening history', async () => {
  const request = global.fetch;
  global.fetch = async (url, ...args) => url.endsWith('/protocol/state')
    ? {ok: true, json: async () => ({success:true, status:'idle', paired_available:true,
        processing_jobs:[{job_id:'one',status:'failed',error:'Conversion failed',sample_name:'Previous'}]})}
    : request(url, ...args);
  render(<PumpProbeVD2 />);
  await screen.findByRole('button', {name:'Layout'});
  expect(await screen.findByText(/Previous.*Conversion failed/)).toBeVisible();
});

test('personal workspace preserves alignment instruments together and isolates the other screens', async () => {
  const { container } = render(<PumpProbeVD2 />);
  await screen.findByRole('button', { name: 'Layout' });
  expect(screen.queryByText('DCAM dark readout')).toBeNull();
  tab('Live');
  expect(screen.queryByText('Delay H')).toBeNull();
  fireEvent.click(button('All settings'));
  expect(screen.getByText('Delay H')).toBeInTheDocument();
  fireEvent.click(button('Show fewer'));
  tab('Hardware setup');
  fireEvent.click(button('Kymera'));
  expect(container.querySelector('.vd2-hardware-grid')).toHaveAttribute('data-instrument', 'spectrograph');
  tab('Delay Lines');
  expect(screen.getByLabelText('ND actuator position')).toBeInTheDocument();
  tab('Alignment');
  for (const name of ['VD2 iTest magnets', 'Elyse magnet controls', 'Thorlabs neutral density filter']) {
    expect(screen.getByRole('region', { name })).toBeVisible();
  }
  expect(screen.getByLabelText('V4 target (A)')).toBeInTheDocument();
  expect(screen.getByLabelText('V4 measured')).toBeInTheDocument();
  expect(screen.queryByLabelText('V4 · Setpoint')).toBeNull();
  expect(screen.queryByLabelText('V4 · >')).toBeNull();
  expect(screen.queryByLabelText('Acquisition OD profiles')).toBeNull();
  expect(screen.queryByLabelText('Live ROI profiles')).toBeNull();
  expect(screen.queryByRole('button', { name: 'Expand spectrum' })).toBeNull();
  fireEvent.click(button('Layout'));
  expect(screen.queryByText('Swap plots')).toBeNull();
});

test('operator can enlarge either graph, escape, and dock without losing ROI or zoom', async () => {
  const view = render(<Plots page="acquisition" />);
  const expand = await screen.findByRole('button', { name: 'Expand kinetics' });
  const kinetics = screen.getByRole('region', { name: 'OD kinetics' });
  const spectrum = screen.getByRole('region', { name: 'OD spectrum' });
  fireEvent.click(button('Zoom in OD kinetics'));
  fireEvent.click(expand);
  expect(kinetics).toHaveAttribute('data-enlarged', 'true');
  fireEvent.keyDown(window, { key: 'Escape' });
  expect(kinetics).not.toHaveAttribute('data-enlarged');
  expect(button('Reset zoom OD kinetics')).toBeEnabled();
  fireEvent.click(button('Expand spectrum'));
  expect(spectrum).toHaveAttribute('data-enlarged', 'true');
  fireEvent.click(button('Restore spectrum'));
  fireEvent.click(button('Move kinetics'));
  fireEvent.change(screen.getByRole('combobox', { name: 'Kinetics' }), { target: { value: '2' } });
  expect(kinetics).toHaveAttribute('data-dock', 'settings');
  expect(within(kinetics).getByRole('img')).toHaveAccessibleName('OD kinetics dynamic profile');
  view.rerender(<Plots page="live" />);
  expect(screen.getByRole('region', { name: 'Kinetics' })).toHaveAttribute('data-dock', 'image');
  view.unmount();
  render(<Plots page="acquisition" />);
  await waitFor(() => expect(screen.getByRole('region', { name: 'OD kinetics' })).toHaveAttribute('data-dock', 'settings'));
});

test('dragging a plot onto the other plot swaps their order without issuing commands', async () => {
  render(<Plots page="live" />);
  const grip = await screen.findByRole('button', { name: 'Move spectrum' });
  const source = screen.getByRole('region', { name: 'Spectrum' });
  const target = screen.getByRole('region', { name: 'Kinetics' });
  const dataTransfer = { setData: jest.fn() };
  fireEvent.dragStart(grip, { dataTransfer });
  fireEvent.dragOver(target, { dataTransfer });
  fireEvent.drop(target, { dataTransfer });
  expect(source.style.getPropertyValue('--pane-col')).toBe('1');
  expect(target.style.getPropertyValue('--pane-col')).toBe('2');
  expect(global.fetch).toHaveBeenCalledTimes(1);
});

test('alignment expands kinetics and keeps raw mode available for short traces', async () => {
  render(<Plots page="alignment" />);
  fireEvent.click(await screen.findByRole('button', { name: 'Expand kinetics' }));
  expect(screen.getByTestId('layout')).toHaveAttribute('data-focus', 'kinetics');
  const fit = screen.getByRole('checkbox', { name: 'Fit curve' });
  expect(fit).toBeChecked();
  expect(screen.getByText(/No reliable fit/)).toBeVisible();
  expect(screen.queryByLabelText('Positive OD peak')).toBeNull();
  fireEvent.click(fit);
  expect(screen.getByLabelText('Positive OD peak')).toHaveTextContent('Raw 19.0 mOD');
  expect(screen.queryByText(/spectrum/i)).toBeNull();
});

test('measurement owns restore and stages, with shared DG645 switches and A/E/G',async()=>{
  localStorage.setItem('pyconlyse.vd2.measurementRate','10');
  const request = global.fetch;
  global.fetch = jest.fn(async(url,...args)=> url.endsWith('/dg645/output')
    ? {ok:true,json:async()=>({success:true,enabled:true,burst_enabled:false,selected_trigger_source:'Ext. rising'})}
    : request(url,...args));
  const {container}=render(<PumpProbeVD2/>);
  await screen.findByRole('button',{name:'Layout'});
  expect(button('Restore session').closest('.vd2-dock-title')).toHaveTextContent('Measurement');
  expect(screen.getByLabelText('Lamp mirror')).toBeVisible();
  expect(screen.getByLabelText('Sample stage target (mm)')).toBeVisible();
  expect(screen.queryByRole('button',{name:'Sample stage'})).toBeNull();
  const panel=screen.getByLabelText('Delay E').closest('details');
  expect(panel).not.toHaveAttribute('open');
  fireEvent.click(panel.querySelector('summary'));
  for(const name of ['Delay A','Delay E','Delay G']) expect(within(panel).getByLabelText(name)).toBeVisible();
  expect(within(panel).queryByLabelText('Delay B')).toBeNull();
  expect(within(panel).getByRole('button',{name:'Burst'})).toHaveAttribute('aria-pressed','false');
  expect(within(panel).getByRole('button',{name:'DG645 Output'})).toHaveAttribute('aria-pressed','true');
  expect(container.querySelectorAll('.vd2-desk-sources .vd2-dg645-output')).toHaveLength(1);
  expect(global.fetch.mock.calls.some(([,opts])=>opts?.method==='POST')).toBe(false);
});
