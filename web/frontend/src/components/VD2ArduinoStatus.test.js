import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import VD2ArduinoPage from '../VD2ArduinoPage';
import VD2ArduinoStatus from './VD2ArduinoStatus';

const API = '/api/pump-probe-vd2/arduino/status';
const ready = {
  success: true, connected: true, configured: true, mode: 'automatic', simmer_input: 'A0',
  a0_window_configured: true, a0_adc: 10, a0_min_adc: 9, a0_max_adc: 12,
  a0_in_range: false, simmer_confirmed: false, relay_requested: false,
};

test('one click requests simmer only and rechecks A0 after the Arduino replies', async () => {
  const original = global.fetch;
  const posts = [];
  let finish;
  let lit = false;
  global.fetch = jest.fn(async (url, options) => {
    if (options.method === 'POST') {
      posts.push([url, JSON.parse(options.body)]);
      return new Promise(resolve => {
        finish = () => {
          lit = true;
          resolve({ ok: true, json: async () => ({ success: true, simmer_confirmed: true, relay_requested: false }) });
        };
      });
    }
    return { ok: true, json: async () => ({ ...ready, simmer_confirmed: lit, a0_in_range: lit }) };
  });
  const view = render(<VD2ArduinoStatus />);
  try {
    await screen.findByText('Not confirmed');
    expect(posts).toEqual([]);
    fireEvent.click(screen.getByText('Start Simmer'));
    expect(screen.getByText('Igniting…')).toBeDisabled();
    fireEvent.click(screen.getByText('Igniting…'));
    expect(screen.getByText('Check status')).toBeDisabled();
    finish();
    expect(await screen.findByText('Simmer detected')).toBeDisabled();
    expect(screen.getByText('Off')).toBeVisible();
    expect(posts).toEqual([['/api/pump-probe-vd2/arduino/simmer', { action: 'ignite' }]]);
    expect(global.fetch).toHaveBeenLastCalledWith(API + '?refresh=1', expect.anything());
  } finally { view.unmount(); global.fetch = original; }
});

test.each([{ connected: false }, { a0_adc: 1023 }, { a0_window_configured: false },
  { relay_requested: true }, { simmer_input: 'D2' }, { simmer_confirmed: null }])(
  'blocks simmer on an invalid or occupied gate %j', async changes => {
    const original = global.fetch;
    global.fetch = jest.fn(async () => ({ ok: true, json: async () => ({ ...ready, ...changes }) }));
    const view = render(<VD2ArduinoStatus />);
    try {
      await screen.findByText(/Connected · Auto|Awaiting status/);
      await screen.findByText(/^(On|Off)$/);
      expect(screen.getByText('Start Simmer')).toBeDisabled();
    } finally { view.unmount(); global.fetch = original; }
  },
);

test('no automatic retry after unconfirmed ignition', async () => {
  const original = global.fetch;
  global.fetch = jest.fn(async (url, options) => options.method === 'POST'
    ? { ok: false, json: async () => ({ error: 'Stable arc not confirmed' }) }
    : { ok: true, json: async () => ready });
  const view = render(<VD2ArduinoStatus />);
  try {
    await screen.findByText('Not confirmed');
    fireEvent.click(screen.getByText('Start Simmer'));
    expect(await screen.findByRole('alert')).toHaveTextContent('Stable arc not confirmed');
    await screen.findByText('Not confirmed');
    expect(global.fetch.mock.calls.filter(([, options]) => options.method === 'POST')).toHaveLength(1);
  } finally { view.unmount(); global.fetch = original; }
});
const reply = (mode, level) => ({
  ok: true,
  json: async () => ({ success: true, connected: true, configured: true, mode,
    input_d2: level, relay_requested: false }),
});

test('Arduino control page checks D2 on open and controls the flash permit separately', async () => {
  const lampUrl = '/api/pump-probe-vd2/flash-lamp';
  const originalFetch = global.fetch;
  const mutations = [];
  let permitted = false;
  global.fetch = jest.fn(async (url, options) => {
    if (url === lampUrl) {
      if (options?.method === 'POST') {
        ({ enabled: permitted } = JSON.parse(options.body));
        mutations.push(permitted);
      }
      return { ok: true, json: async () => ({ success: true, configured: true, relay_requested: permitted }) };
    }
    return { ok: true, json: async () => ({
      success: true, connected: true, configured: true, mode: 'manual', input_d2: true,
      relay_requested: permitted, observed_at: '2026-12-04T12:22:03.059080+00:00',
    }) };
  });
  const view = render(<VD2ArduinoPage />);
  try {
    expect(screen.getByRole('heading', { name: 'VD2 Arduino' })).toBeVisible();
    expect(screen.getByRole('link', { name: 'Back to Hardware setup' })).toHaveAttribute('href', '/pump-probe-vd2?tab=hardware');
    expect(await screen.findByText('HIGH')).toBeVisible();
    expect(screen.getByText('Last reading')).toBeVisible();
    expect(global.fetch).toHaveBeenCalledWith(`${API}?refresh=1`, expect.any(Object));
    expect(mutations).toEqual([]);
    const activate = screen.getByRole('button', { name: 'Flash Active' });
    const deactivate = screen.getByRole('button', { name: 'Flash Deactivate' });
    await waitFor(() => expect(activate).toBeEnabled());
    fireEvent.click(activate);
    await waitFor(() => expect(deactivate).toBeEnabled());
    fireEvent.click(deactivate);
    await waitFor(() => expect(deactivate).toBeDisabled());
    expect(mutations).toEqual([true, false]);
  } finally {
    view.unmount();
    global.fetch = originalFetch;
  }
});

test('displays the last observed D2 edge separately from the last gate fault', async () => {
  const originalFetch = global.fetch;
  global.fetch = jest.fn(async () => ({ok:true,json:async () => ({success:true, connected:true, input_d2:true,
    last_gate_fault:{at:'2026-12-16T15:25:25Z',message:'D2 readback is LOW'},d2_falls:2,
    last_d2_fall:'2026-12-16T15:25:24Z'})}));
  const view = render(<VD2ArduinoStatus />);
  try {
    expect(await screen.findByText('HIGH')).toBeVisible();
    expect(screen.getByText('D2 HIGH → LOW (2)')).toBeVisible();
    expect(screen.getByText(/D2 readback is LOW/)).toBeVisible();
  } finally {view.unmount();global.fetch = originalFetch;}
});

test('A0 diagnostics explain why flash is blocked even with a nonzero signal', async () => {
  const previous = global.fetch;
  global.fetch = jest.fn(async url => ({ok:true, json:async () => url.startsWith(API)
    ? {success:true, connected:true, simmer_input:'A0', a0_adc:531, a0_min_adc:517, a0_max_adc:544,
       a0_window_configured:false, relay_requested:false}
    : {success:true, configured:true, relay_requested:false, simmer_source:'A0_MONITOR'}}));
  const view = render(<VD2ArduinoPage />);
  try {
    expect(await screen.findByText(/A0 monitor only/)).toBeVisible();
    expect(screen.getByRole('button', {name:'Flash Lamp'})).toBeDisabled();
    expect(screen.queryByText('D2 input')).toBeNull();
  } finally {view.unmount(); global.fetch = previous;}
});

test('shows D2 and checks the physical status on request', async () => {
  const originalFetch = global.fetch;
  const originalTimeout = AbortSignal.timeout;
  AbortSignal.timeout ||= () => new AbortController().signal;
  let level = true;
  global.fetch = jest.fn(async (path) => {
    if (path !== API) level = false;
    return reply(path === API ? 'automatic' : 'manual', level);
  });
  const view = render(<VD2ArduinoStatus />);
  try {
    expect(await screen.findByText('HIGH')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Check status' }));
    await waitFor(() => expect(global.fetch).toHaveBeenCalledWith(`${API}?refresh=1`, expect.any(Object)));
    expect(await screen.findByText('LOW')).toBeInTheDocument();
  } finally {
    view.unmount();
    global.fetch = originalFetch;
    AbortSignal.timeout = originalTimeout;
  }
});

test('A0 shows nominal voltage and distinguishes monitor-only from a valid permit', async()=>{
  const original=global.fetch;
  global.fetch=jest.fn().mockResolvedValue({ok:true,json:async()=>({success:true,connected:true,
    simmer_input:'A0', a0_adc:524, a0_min_adc:521, a0_max_adc:527,
    a0_window_configured:false, relay_requested:false})});
  const view=render(<VD2ArduinoStatus/>);
  try {
    expect(await screen.findByText('Test simmer · A0')).toBeVisible();
    expect(screen.getByText('≈ 2.559 V · 524/1023')).toBeVisible();
    expect(screen.getByText('Monitor only · ARM blocked')).toBeVisible();
    expect(screen.queryByText('D2 input')).toBeNull();
  } finally {view.unmount();global.fetch=original;}
});
