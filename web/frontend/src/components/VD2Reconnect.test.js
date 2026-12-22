import {act, fireEvent, render, screen, waitFor} from '@testing-library/react';
import VD2Reconnect from './VD2Reconnect';
import VD2ArduinoStatus from './VD2ArduinoStatus';
import PumpProbeHelp from './PumpProbeHelp';
import {InstrumentPicker} from './VD2OperatorWorkspace';
import {ParameterCard} from '../PumpProbeVD2.API_BASE';

const originalFetch = global.fetch;
const desk = {instrument:'camera',setInstrument:jest.fn()};
const coordinator = {prepared:true, state:'ON'};
const devices = [
  ['spectrograph','Kymera','manip/CR/ANDOR_KYMERA1'],
  ['timing','DG645','manip/sync/DG645'],
  ['camera','Streak camera','vd2/camera/dcam'],
  ['arduino','Arduino','arduino/status'],
];
let failing;
const picker = name => screen.getByRole('button',{name});
const item = () => screen.getByRole('menuitem',{name:'Reconnect'});

beforeEach(() => {
  failing = '';
  desk.setInstrument.mockReset();
  global.fetch = jest.fn(async url => {
    const down = Boolean(failing && url.includes(failing));
    const data = url.includes('/arduino/status')
      ? {configured:true,connected:!down,mode:'automatic',simmer_confirmed:false}
      : {state:down ? 'DevState.FAULT' : 'DevState.ON'};
    return {ok:true,json:async()=>({success:true,...data})};
  });
});
afterEach(() => {
  global.fetch = originalFetch;
  jest.useRealTimers();
});

function Setup({children, ...props}) {
  return <VD2Reconnect coordinator={coordinator} {...props}>
    <InstrumentPicker desk={desk} values={{}}/>
    <VD2ArduinoStatus />
    {children}
  </VD2Reconnect>;
}

test.each(devices)('%s highlights independently, selects on click and reconnects only from the menu',
  async (instrument, name, path) => {
    failing = path;
    const onReconnect = jest.fn(async () => {
      failing = '';
      return {reconnection:{message:'Link verified'}};
    });
    render(<Setup onReconnect={onReconnect} />);
    const button = picker(name);
    await waitFor(() => expect(button).toHaveAttribute('data-vd2-link','offline'));
    for (const [,label] of devices) {
      if (label !== name) expect(picker(label)).not.toHaveAttribute('data-vd2-link','offline');
    }
    expect(screen.queryByText(/Reconnect/)).toBeNull();
    fireEvent.click(button);
    expect(desk.setInstrument).toHaveBeenCalledWith(instrument);
    fireEvent.contextMenu(button,{clientX:240,clientY:120});
    expect(onReconnect).not.toHaveBeenCalled();
    expect(item()).toHaveFocus();
    fireEvent.click(item());
    expect(await screen.findByText('Link verified')).toBeVisible();
    expect(onReconnect).toHaveBeenCalledWith(instrument);
    expect(onReconnect).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole('menu')).toBeNull();
    await waitFor(() => expect(button).toHaveAttribute('data-vd2-link','normal'),{timeout:3500});
    expect(global.fetch.mock.calls.every(([,options]) => !options?.method)).toBe(true);
  });

test('streak head fault flags the camera even when DCAM is ON, and clears on healthy readback', async () => {
  jest.useFakeTimers();
  failing = 'head/c13410';
  render(<Setup onReconnect={jest.fn()}/>);
  await act(async () => {});
  expect(picker('Streak camera')).toHaveAttribute('data-vd2-link','offline');
  failing = '';
  await act(async () => {jest.advanceTimersByTime(6000);});
  expect(picker('Streak camera')).toHaveAttribute('data-vd2-link','normal');
});

test('camera, DG and Kymera headings share keyboard, escape and outside dismissal. Simmer off is not a disconnect', async () => {
  const onReconnect = jest.fn();
  render(<Setup onReconnect={onReconnect}>
    <ParameterCard card={{tone:'spectrograph',title:'Spectrograph',fields:[]}} values={{}} />
  </Setup>);
  await screen.findByText('Not confirmed');
  expect(picker('Arduino')).toHaveAttribute('data-vd2-link','normal');
  const heading = screen.getByRole('heading',{name:'Spectrograph'});
  fireEvent.keyDown(heading,{key:'F10',shiftKey:true});
  expect(item()).toBeEnabled();
  fireEvent.keyDown(document,{key:'Escape'});
  expect(heading).toHaveFocus();
  expect(screen.queryByRole('menu')).toBeNull();
  fireEvent.contextMenu(screen.getByRole('heading',{name:'Arduino'}));
  expect(item()).toBeEnabled();
  fireEvent.pointerDown(document.body);
  expect(screen.queryByRole('menu')).toBeNull();
  expect(onReconnect).not.toHaveBeenCalled();
});

test.each([{disabled:true},{live:true},{lima:true},{coordinator:{prepared:false}}])(
  'prevents reconnect during an unsafe or unsupported state %j', async flags => {
    const onReconnect = jest.fn();
    render(<Setup onReconnect={onReconnect} {...flags} />);
    await screen.findByText('Not confirmed');
    fireEvent.contextMenu(picker('Streak camera'));
    expect(item()).toBeDisabled();
    fireEvent.click(item());
    expect(onReconnect).not.toHaveBeenCalled();
  });

test('Kymera fault reported by coordinator highlights only Kymera and keeps recovery warnings visible', async () => {
  render(<Setup coordinator={{prepared:true,state:'FAULT',error:'SHAMROCK_COMMUNICATION_ERROR'}}
    onReconnect={async()=>({reconnection:{message:'Kymera',warning:'Zero order. Set the central wavelength.'}})} />);
  expect(picker('Kymera')).toHaveAttribute('data-vd2-link','offline');
  expect(picker('Streak camera')).toHaveAttribute('data-vd2-link','normal');
  fireEvent.contextMenu(picker('Kymera'));
  fireEvent.click(item());
  expect(await screen.findByRole('alert')).toHaveTextContent('Zero order');
});

test('in-flight operations block duplicates. Failed connection remains visible', async () => {
  let finish;
  const onReconnect = jest.fn(() => new Promise(resolve => {finish=resolve;}));
  render(<Setup onReconnect={onReconnect}/>);
  fireEvent.contextMenu(picker('DG645'));
  fireEvent.click(item());
  expect(screen.getByRole('status')).toHaveTextContent('Checking DG645');
  fireEvent.contextMenu(picker('DG645'));
  expect(item()).toBeDisabled();
  fireEvent.click(item());
  expect(onReconnect).toHaveBeenCalledTimes(1);
  await act(async () => finish({error:'No device reply'}));
  expect(screen.getByRole('alert')).toHaveTextContent('No device reply');
  expect(picker('DG645')).toHaveAttribute('data-vd2-link','offline');
});

test('no VD2 menu on a standalone panel or legacy connection', async () => {
  render(<Setup onReconnect={null}/>);
  await screen.findByText('Not confirmed');
  fireEvent.contextMenu(picker('Kymera'));
  expect(screen.queryByRole('menu')).toBeNull();
  expect(global.fetch.mock.calls.some(([url]) => url.includes('/api/device/'))).toBe(false);
});

test('hover shows the link, refreshes under a stationary pointer and yields to the context menu', async () => {
  jest.useFakeTimers();
  const onReconnect = jest.fn();
  render(<PumpProbeHelp><Setup onReconnect={onReconnect} /></PumpProbeHelp>);
  await act(async () => {});
  const kymera = picker('Kymera');
  fireEvent.pointerOver(kymera);
  await act(async () => { jest.advanceTimersByTime(350); });
  expect(screen.getByRole('tooltip')).toHaveTextContent('Kymera · Connected to Tango. Right-click and select Reconnect.');
  failing = 'KYMERA1';
  await act(async () => { jest.advanceTimersByTime(6000); });
  expect(screen.getByRole('tooltip')).toHaveTextContent('Kymera · Disconnected or unavailable.');
  fireEvent.contextMenu(kymera);
  expect(screen.queryByRole('tooltip')).toBeNull();
  expect(item()).toBeEnabled();
  expect(onReconnect).not.toHaveBeenCalled();
});

test('missing Tango data cannot be presented as connected', async () => {
  global.fetch = jest.fn(async () => ({ok:true,json:async () => ({success:true})}));
  render(<Setup onReconnect={jest.fn()}/>);
  await waitFor(() => expect(picker('DG645').dataset.help).toContain('Connection not confirmed'));
  expect(picker('Streak camera').dataset.help).not.toContain('Connected to Tango');
});
