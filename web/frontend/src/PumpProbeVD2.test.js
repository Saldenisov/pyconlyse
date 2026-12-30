import React from 'react';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import PumpProbeVD2, { EditableField, fetchVd2, refreshVd2Passive, TIME_RANGES, Vd2PhaseProtocol } from './PumpProbeVD2';

import { CARDS, ParameterCard, RoiProfiles } from './PumpProbeVD2.API_BASE';
import VD2LiveSettings from './components/VD2LiveSettings';
import VD2Dg645Output from './components/VD2Dg645Output';
import VD2FlashLamp from './components/VD2FlashLamp';

test('delay hints use displayed units and preserve the operator edit instructions', () => {
  const field = CARDS.flatMap(card => card.fields).find(entry => entry.key === 'delay_a');
  const apply = jest.fn();
  const view = render(<EditableField field={field} value="0.000002" onApply={apply} />);
  const input = screen.getByRole('spinbutton', {name: 'Delay A'});
  expect(input).toHaveAttribute('data-help', expect.stringContaining('Delay A in s '));
  view.rerender(<EditableField field={{ ...field, unit: 'µs' }} value="2" onApply={apply} />);
  expect(input).toHaveAttribute('data-help', expect.stringContaining('Delay A in µs '));
  expect(input).toHaveAttribute('data-help', expect.stringContaining('Esc cancels'));
  expect(apply).not.toHaveBeenCalled();
});

test.each([{}, {cameraOnly:true}, {paired:true}])('Live and Operate map to Tango head modes, with preview locking only Mode %j', props => {
  const onApply = jest.fn();
  const panel = live => <VD2LiveSettings {...props} values={{time_range:'1 us', gate_mode:'Normal', streak_mode:'Focus'}}
    onApply={onApply} live={live} directTango />;
  const view = render(panel(false));
  const mode = screen.getByRole('combobox', {name:'Mode'});
  expect(mode).toHaveDisplayValue('Live');
  fireEvent.change(mode, {target:{value:'Operate'}});
  expect(onApply).toHaveBeenLastCalledWith('streak_mode','Operate');
  fireEvent.change(mode, {target:{value:'Focus'}});
  expect(onApply).toHaveBeenLastCalledWith('streak_mode','Focus');
  view.rerender(panel(true));
  expect(mode).toBeDisabled();
  expect(screen.getByRole('combobox',{name:'Gate mode'})).toBeEnabled();
  expect(screen.getByRole('combobox',{name:'Time range'})).toBeEnabled();
});

test('Fluorescence DG645 commits each delay in seconds only after editing in microseconds', () => {
  const onApply = jest.fn();
  render(<VD2LiveSettings fluorescence directTango onApply={onApply}
    values={{delay_a:0.0021887, delay_e:0.00220749, delay_g:0.000123456789}} />);
  expect(onApply).not.toHaveBeenCalled();
  for (const [channel, next] of [['A','2188.75'], ['E','2207.491'], ['G','123.456784']]) {
    const field = screen.getByRole('spinbutton',{name:'Delay ' + channel});
    act(() => field.focus());
    fireEvent.change(field, {target:{value:next}});
    fireEvent.keyDown(field, {key:'Enter'});
    expect(onApply).toHaveBeenLastCalledWith('delay_' + channel.toLowerCase(), String(Number(next) / 1e6));
  }
  expect(onApply).toHaveBeenCalledTimes(3);
});

test('Kymera shows three installed gratings and switches to blaze 500 by index', () => {
  const apply = jest.fn();
  const card = CARDS.find(({ tone }) => tone === 'spectrograph');
  render(<ParameterCard card={card} onApply={apply} values={{
    grating: '150 g/mm', grating_index: 2, blaze: 800,
    grating_options: [
      { value: 1, label: '1 · Blaze 300 nm' },
      { value: 2, label: '2 · Blaze 800 nm' },
      { value: 3, label: '3 · Blaze 500 nm' },
    ],
  }} />);
  const select = screen.getByRole('combobox', { name: 'Grating' });
  expect(select).toHaveValue('2');
  expect(within(select).getAllByRole('option').map((option) => option.textContent))
    .toEqual(['1 · Blaze 300 nm', '2 · Blaze 800 nm', '3 · Blaze 500 nm']);
  fireEvent.change(select, { target: { value: '3' } });
  expect(apply).toHaveBeenCalledWith('grating_index', 3);
});

test.each([true, false])('Live accepts an II-Gain edit during Kymera motion (move verified: %s)', async verified => {
  const writes = [];
  let releaseGrating;
  const values = {
    streak_mode: 'Operate', live_mcp_gain_max: 63, mcp_gain: 0, grating_index: 1,
    grating_options: [{ value: 1, label: 'Blaze 300 nm' }, { value: 2, label: 'Blaze 800 nm' }],
  };
  const state = {
    success: true, connected: true, application_running: true, acquisition_status: 'busy',
    acquisition_mode: 'Live', readout_backend: 'tango',
  };
  global.fetch = jest.fn(async (url, options) => {
    let payload = { success: true, status: 'idle' };
    if (url.endsWith('/pump-probe-vd2/state')) {
      payload = { ...state, values: { ...values } };
    } else if (url.endsWith('/parameter/grating_index')) {
      writes.push('grating');
      await new Promise(resolve => { releaseGrating = resolve; });
      if (!verified) return { ok: false, json: async () => ({ success: false, error: 'Kymera did not verify.' }) };
      values.grating_index = 2;
      payload = { ...state, values: { ...values } };
    } else if (url.endsWith('/parameter/mcp_gain')) {
      values.mcp_gain = Number(JSON.parse(options.body).value);
      writes.push(values.mcp_gain);
      payload = { ...state, values: { ...values } };
    }
    return { ok: true, json: async () => payload };
  });
  const result = render(<PumpProbeVD2 />);
  try {
    fireEvent.click(screen.getByRole('tab', { name: 'Live', exact: true }));
    await screen.findByRole('option', { name: 'Blaze 800 nm' });
    const grating = screen.getByRole('combobox', { name: 'Grating' });
    const gain = screen.getByRole('spinbutton', { name: 'II-Gain' });
    fireEvent.change(grating, { target: { value: '2' } });
    await screen.findByText('Kymera is moving.');
    expect(grating).toBeDisabled();
    expect(gain).toBeEnabled();
    fireEvent.focus(gain);
    fireEvent.change(gain, { target: { value: '7' } });
    fireEvent.blur(gain);
    expect(screen.getByText('Camera settings queued until Kymera finishes.')).toBeVisible();
    expect(writes).toEqual(['grating']);
    await act(async () => releaseGrating());
    await waitFor(() => expect(grating).toBeEnabled());
    expect(writes).toEqual(verified ? ['grating', 7] : ['grating']);
    expect(gain).toHaveValue(verified ? 7 : 0);
  } finally {
    result.unmount();
    global.fetch = originalFetch;
  }
});

jest.mock('./useVd2ServerWorkspace',()=>({...jest.requireActual('./useVd2ServerWorkspace'),__esModule:true,
  default:()=>({ready:true,message:'Session saved on server.',error:'',history:async()=>[],restore:async()=>{}})}));

const originalFetch = global.fetch;
beforeEach(()=>window.localStorage.clear());

test.each([['500 ns', 'Flash Lamp'], ['5 µs', 'Flash Lamp'], ['10 us', 'Continuous lamp'], ['1 ms', 'Continuous lamp']])(
  'at %s the paired Live row shows %s', async (time_range, indicator) => {
    global.fetch = jest.fn(async url => {
      let payload = { success: true };
      if (url.endsWith('/protocol/state')) {
        payload = { ...payload, status: 'idle', paired_available: true };
      } else if (url.endsWith('/pump-probe-vd2/state')) {
        payload = { ...payload, connected: true, application_running: true, acquisition_status: 'idle',
          readout_backend: 'tango', coordinator: { state: 'ON', prepared: true },
          values: { trigger_rate_hz: 10, time_range } };
      } else if (url.endsWith('/flash-lamp')) {
        payload = { ...payload, configured: true, relay_requested: false };
      }
      return { ok: true, json: async () => payload };
    });
    const view = render(<PumpProbeVD2 />);
    try {
      const paired = await screen.findByRole('region', { name: 'Paired ABS/BASE acquisition' });
      const live = within(paired).getByRole('button', { name: 'Live', exact: true });
      const row = within(live.closest('.vd2-paired-live'));
      if (indicator === 'Flash Lamp') expect(await row.findByRole('button', { name: indicator })).toBeVisible();
      else {
        const bulb = await row.findByRole('button', { name: 'Flash Lamp' });
        expect(bulb).toBeDisabled();
        expect(bulb.title).toContain('continuous-lamp timing');
      }
    } finally {
      view.unmount();
      global.fetch = originalFetch;
    }
  },
);

test('crossing from a flash sweep asks before blocking and before moving the mirror', async () => {
  let time_range = '5 us';
  const actions = [];
  const values = () => ({
    success: true, connected: true, application_running: true, acquisition_status: 'idle',
    state: 'ON', readout_backend: 'tango', coordinator: { state: 'ON', prepared: true },
    values: { time_range, trigger_rate_hz: 5, streak_mode: 'Operate' },
  });
  global.fetch = jest.fn(async (url, options) => {
    let payload = { success: true, status: 'idle' };
    if (url.endsWith('/pump-probe-vd2/state')) payload = values();
    if (url.endsWith('/parameter/time_range')) {
      const body = JSON.parse(options.body);
      actions.push(body);
      time_range = body.value;
      payload = values();
    }
    if (url.endsWith('/alignment/continuous-lamp')) actions.push('Move mirror');
    return { ok: true, json: async () => payload };
  });

  const view = render(<PumpProbeVD2 />);
  try {
    fireEvent.click(screen.getByRole('tab', { name: 'Hardware setup' }));
    const range = await screen.findByRole('combobox', { name: 'Time range' });
    await waitFor(() => expect(range).toHaveValue('5 us'));
    fireEvent.change(range, { target: { value: '10 us' } });
    const first = within(screen.getByRole('dialog', { name: 'Deactivate flash lamp?' }));
    expect(actions).toEqual([]);
    fireEvent.click(first.getByRole('button', { name: 'Cancel' }));
    expect(range).toHaveValue('5 us');
    expect(actions).toEqual([]);
    fireEvent.change(range, { target: { value: '10 us' } });
    fireEvent.click(screen.getByRole('button', { name: 'Deactivate and change range' }));
    const second = within(await screen.findByRole('dialog', { name: 'Move mirror to continuous lamp?' }));
    expect(actions).toEqual([{ value: '10 us', deactivate_flash: true }]);
    fireEvent.click(second.getByRole('button', { name: 'Move mirror' }));
    await waitFor(() => expect(actions).toEqual([{ value: '10 us', deactivate_flash: true }, 'Move mirror']));
  } finally {
    view.unmount();
    global.fetch = originalFetch;
  }
});

test('sweep timing and M9 are saved separately in DG645 hardware setup', async () => {
  const commands = [];
  const values = { time_range: '1 us', streak_mode: 'Operate', trigger_rate_hz: 5 };
  const coordinator = { state: 'ON', prepared: true, timing_profile: { ready: true, calibrated_delay_e_us: 2206.5 } };
  const state = { success: true, connected: true, application_running: true, acquisition_status: 'idle',
    readout_backend: 'tango', coordinator, values };
  global.fetch = jest.fn(async (url, options) => {
    let payload = { success: true, status: 'idle' };
    if (url.endsWith('/pump-probe-vd2/state')) payload = state;
    if (url.endsWith('/parameter/save_timing_profile')) {
      commands.push(JSON.parse(options.body));
      coordinator.timing_profile = { ready: true, saved_at: '2026-12-03T14:00:00+00:00' };
      payload = { ...state };
    }
    if (url.endsWith('/command/SaveDg645M9')) {
      commands.push('M9');
      coordinator.m9_saved_at = '2026-12-03T14:00:05+00:00';
      payload = { ...state };
    }
    if (url.endsWith('/parameter/time_range')) {
      values.time_range = JSON.parse(options.body).value;
      coordinator.timing_profile = { ready: true, calibrated_delay_e_us: 2205.4 };
      payload = { ...state };
    }
    return { ok: true, json: async () => payload };
  });
  const confirm = jest.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true);
  const view = render(<PumpProbeVD2 />);
  try {
    await screen.findByText('DCAM dark readout');
    fireEvent.click(screen.getByRole('tab', { name: 'Hardware setup' }));
    const sweep = await screen.findByRole('button', { name: 'Save sweep timing · 1 us' });
    expect(screen.getByText('Calibrated timing loaded · E 2206.5 µs')).toBeVisible();
    fireEvent.click(sweep);
    await screen.findByText('Sweep timing saved');
    const memory = screen.getByRole('button', { name: 'Save to M9' });
    await waitFor(() => expect(memory).toBeEnabled());
    fireEvent.click(memory);
    expect(confirm).toHaveBeenCalledTimes(1);
    expect(commands).toEqual([{ value: '1 us' }]);
    fireEvent.click(memory);
    expect(confirm).toHaveBeenCalledTimes(2);
    await screen.findByText('1 µs saved to M9');
    expect(commands).toEqual([{ value: '1 us' }, 'M9']);
    fireEvent.change(screen.getByRole('combobox', { name: 'Time range' }), { target: { value: '2 us' } });
    await screen.findByText('Calibrated timing loaded · E 2205.4 µs');
    expect(memory).toBeDisabled();
  } finally {
    view.unmount();
    confirm.mockRestore();
    global.fetch = originalFetch;
  }
});

test('DG645 Output can still be switched independently in Hardware Setup', async () => {
  const outputUrl = '/api/pump-probe-vd2/dg645/output';
  const changes = [];
  let enabled = false;
  global.fetch = jest.fn(async (url, options) => {
    expect(url).toBe(outputUrl);
    if (options?.method === 'POST') {
      ({ enabled } = JSON.parse(options.body));
      changes.push(enabled);
    }
    return { ok: true, json: async () => ({ success: true, enabled, rate_hz: 5 }) };
  });
  const view = render(<VD2Dg645Output disabled={false} enableBlocked={false} />);
  try {
    const output = within(screen.getByRole('group', { name: 'DG645 Output' }));
    const toggle = output.getByRole('button', { name: 'DG645 Output' });
    expect(output.getAllByRole('button')).toEqual([toggle]);
    await waitFor(() => expect(toggle).toHaveAttribute('aria-pressed', 'false'));
    expect(toggle).not.toHaveClass('is-active');
    fireEvent.click(toggle);
    await waitFor(() => expect(toggle).toHaveClass('is-active'));
    fireEvent.click(toggle);
    await waitFor(() => expect(toggle).toHaveAttribute('aria-pressed', 'false'));
    expect(toggle).not.toHaveClass('is-active');
    expect(changes).toEqual([true, false]);
  } finally {
    view.unmount();
    global.fetch = originalFetch;
  }
});

test('Live lamp button shows the acknowledged permit and leaves the DG645 clock alone', async () => {
  const lampUrl = '/api/pump-probe-vd2/flash-lamp';
  const changes = [];
  let relay_requested = false;
  global.fetch = jest.fn(async (url, options) => {
    expect(url).toBe(lampUrl);
    if (options?.method === 'POST') {
      relay_requested = JSON.parse(options.body).enabled;
      changes.push(relay_requested);
    }
    return { ok: true, json: async () => ({ success: true, configured: true, relay_requested }) };
  });
  const view = render(<VD2LiveSettings values={{}} onApply={jest.fn()} directTango live flashLamp={{}} />);
  try {
    const bulb = screen.getByRole('button', { name: 'Flash Lamp' });
    await waitFor(() => expect(bulb).toBeEnabled());
    expect(bulb).not.toHaveClass('is-active');
    fireEvent.click(bulb);
    await waitFor(() => expect(bulb).toHaveAttribute('aria-pressed', 'true'));
    expect(bulb).toHaveClass('is-active');
    fireEvent.click(bulb);
    await waitFor(() => expect(bulb).toHaveAttribute('aria-pressed', 'false'));
    expect(changes).toEqual([true, false]);
  } finally {
    view.unmount();
    global.fetch = originalFetch;
  }
});

test('Hardware flash lamp controls are disabled during a managed capture', async () => {
  global.fetch = jest.fn(async () => ({ ok: true, json: async () => ({
    success: true, configured: true, managed: true, relay_requested: false,
  }) }));
  const view = render(<VD2FlashLamp />);
  try {
    await screen.findByText('Acquisition controls lamp');
    expect(screen.getByRole('button', { name: 'Flash Active' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Flash Deactivate' })).toBeDisabled();
  } finally {
    view.unmount();
    global.fetch = originalFetch;
  }
});

test('camera selector updates from the coordinator and locks during LIMA dark checkout', async () => {
  const original = global.fetch;
  const commands = [];
  let state = {
    success: true, state: 'ON', connected: true, application_running: true, acquisition_status: 'idle',
    readout_backend: 'tango', coordinator: { state: 'ON', prepared: false, camera_backend: 'dcam', camera_switchable: true },
    values: { time_range: '1 us', streak_mode: 'Operate', trigger_rate_hz: 5, camera_backend: 'dcam' },
  };
  global.fetch = jest.fn(async (url, options) => {
    if (url.endsWith('/parameter/camera_backend')) {
      commands.push(JSON.parse(options.body));
      state = { ...state, values: { ...state.values, camera_backend: 'lima' },
        coordinator: { ...state.coordinator, camera_backend: 'lima', camera_switchable: false,
          prepared: true, dark_checkout: true } };
    }
    return { ok: true, json: async () => url.endsWith('/pump-probe-vd2/state')
      || url.endsWith('/parameter/camera_backend') ? state : { success: true, status: 'idle' } };
  });
  const view = render(<PumpProbeVD2 />);
  try {
    const select = await screen.findByRole('combobox', { name: 'Camera server' });
    expect(select).toHaveValue('dcam');
    fireEvent.change(select, { target: { value: 'lima' } });
    await waitFor(() => expect(select).toHaveValue('lima'));
    expect(commands).toEqual([{ value: 'lima' }]);
    expect(select).toBeDisabled();
    expect(screen.queryByText('DCAM dark readout')).toBeNull();
    fireEvent.click(screen.getByRole('tab', { name: 'Alignment' }));
    const start = screen.getByRole('button', { name: 'Live', exact: true });
    await waitFor(() => expect(start).toBeEnabled());
    fireEvent.click(start);
    await waitFor(() => expect(global.fetch.mock.calls.some(([url]) => url.endsWith('/alignment/start'))).toBe(true));
    expect(screen.queryByText('Open shutters and start Live')).toBeNull();
  } finally {
    view.unmount();
    global.fetch = original;
  }
});

test('Alignment reports a non-JSON confirmation failure with the route and HTTP status', async () => {
  const idle = {
    success: true, connected: true, application_running: true, acquisition_status: 'idle',
    readout_backend: 'tango', coordinator: { state: 'ON', prepared: true, phase: 'idle' },
    values: { time_range: '1 us', streak_mode: 'Operate', trigger_rate_hz: 5 },
  };
  global.fetch = jest.fn(async url => {
    if (url.endsWith('/alignment/confirmed-start')) {
      return { ok: false, status: 405, json: async () => { throw new SyntaxError('Unexpected token <'); } };
    }
    return { ok: true, json: async () => url.endsWith('/pump-probe-vd2/state')
      || url.endsWith('/parameter/alignment_burst') ? idle : { success: true, status: 'idle' } };
  });
  const view = render(<PumpProbeVD2 />);
  try {
    await screen.findByText('DCAM dark readout');
    fireEvent.click(screen.getByRole('tab', { name: 'Alignment' }));
    const live = screen.getByRole('button', { name: 'Live', exact: true });
    await waitFor(() => expect(live).toBeEnabled());
    fireEvent.click(live);
    fireEvent.click(screen.getByRole('button', { name: 'Open shutters and start Live' }));
    expect(await screen.findByText(
      'VD2 returned an invalid response for /alignment/confirmed-start (HTTP 405).'
    )).toBeVisible();
    expect(global.fetch.mock.calls.filter(([url]) => url.endsWith('/alignment/confirmed-start'))).toHaveLength(1);
  } finally {
    view.unmount();
    global.fetch = originalFetch;
  }
});

test.each([true, false])('switching tabs preserves Burst and its manual controls (dedicated route %s)', async dedicated => {
  const commands = [];
  const dg645Changes = [];
  let burst = true;
  let outputEnabled = true;
  let triggerSource = 'Ext. rising';
  const sourceChanges = [];
  const state = () => ({
    success: true, connected: true, application_running: true, acquisition_status: 'busy',
    acquisition_mode: 'Live', readout_backend: 'tango', dg645_manual_burst: dedicated,
    coordinator: { state: 'RUNNING', prepared: true, phase: 'live' },
    values: { time_range: '1 us', streak_mode: 'Operate', trigger_rate_hz: 10,
      delay_burst_mode: burst ? 'On' : 'Off' },
  });
  global.fetch = jest.fn(async (url, options) => {
    let payload = { success: true, status: 'idle' };
    if (url.endsWith('/pump-probe-vd2/state')) payload = state();
    if (url.endsWith('/parameter/alignment_burst')) {
      burst = JSON.parse(options.body).value;
      commands.push(burst);
      payload = state();
    }
    if (url.endsWith('/parameter/dg645_burst')) {
      burst = JSON.parse(options.body).value;
      dg645Changes.push(burst);
      payload = state();
    }
    if (url.endsWith('/parameter/dg645_trigger_source')) {
      triggerSource = JSON.parse(options.body).value;
      sourceChanges.push(triggerSource);
      payload = { ...state(), value: triggerSource };
    }
    if (url.endsWith('/dg645/output')) {
      if (options?.method === 'POST') outputEnabled = JSON.parse(options.body).enabled;
      payload = { success: true, enabled: outputEnabled, burst_enabled: burst,
        trigger_source: triggerSource, selected_trigger_source: triggerSource };
    }
    if (url.endsWith('/flash-lamp')) {
      payload = { success: true, configured: true, relay_requested: false };
    }
    return { ok: true, json: async () => payload };
  });
  const view = render(<PumpProbeVD2 />);
  try {
    await screen.findByText('DCAM dark readout');
    fireEvent.click(screen.getByRole('tab', { name: 'Alignment' }));
    const stop = screen.getByRole('button', { name: 'Stop', exact: true });
    const row = within(stop.closest('.vd2-live-average'));
    const bulb = row.getByRole('button', { name: 'Flash Lamp' });
    const output = row.getByRole('button', { name: 'DG645 Output' });
    const burstSwitch = row.getByRole('button', { name: 'Burst' });
    expect(row.getAllByRole('button').slice(-4)).toEqual([stop, output, bulb, burstSwitch]);
    await waitFor(() => {
      expect(commands).toEqual([]);
      expect(bulb).toHaveAttribute('aria-pressed', 'false');
      expect(output).toHaveAttribute('aria-pressed', 'true');
      expect(burstSwitch).toHaveAttribute('aria-pressed', 'true');
      expect(burstSwitch).toBeEnabled();
    });
    fireEvent.click(burstSwitch);
    await waitFor(() => expect(burstSwitch).toHaveAttribute('aria-pressed', 'false'));
    fireEvent.click(burstSwitch);
    await waitFor(() => expect(burstSwitch).toHaveAttribute('aria-pressed', 'true'));
    expect(commands).toEqual([false, true]);
    fireEvent.click(screen.getByRole('tab', { name: 'Acquisition' }));
    fireEvent.click(screen.getByRole('tab', { name: 'Alignment' }));
    const alignmentBurst = screen.getByRole('button', { name: 'Burst' });
    await waitFor(() => expect(alignmentBurst).toHaveAttribute('aria-pressed', 'true'));
    expect(commands).toEqual([false, true]);
    fireEvent.click(screen.getByRole('tab', { name: 'Hardware setup' }));
    const hardwareBurst = await screen.findByRole('button', { name: 'Burst' });
    const hardwareRow = within(hardwareBurst.closest('.vd2-dg645-output'));
    expect(hardwareRow.getAllByRole('button')).toEqual([
      hardwareRow.getByRole('button', { name: 'DG645 Output' }),
      hardwareRow.getByRole('button', { name: 'Flash Lamp' }),
      hardwareBurst,
    ]);
    const source = hardwareRow.getByRole('combobox', { name: 'Trigger source' });
    await waitFor(() => expect(source).toHaveValue('Ext. rising'));
    await waitFor(() => expect(hardwareBurst).toHaveAttribute('aria-pressed', 'true'));
    expect(hardwareRow.getByRole('option', { name: 'Internal' })).toBeDisabled();
    fireEvent.click(hardwareBurst);
    await waitFor(() => expect(hardwareBurst).toHaveAttribute('aria-pressed', 'false'));
    expect(commands).toEqual(dedicated ? [false, true] : [false, true, false]);
    expect(dg645Changes).toEqual(dedicated ? [false] : []);
    expect(global.fetch.mock.calls.some(([url, options]) =>
      url.endsWith('/flash-lamp') && options?.method === 'POST'
    )).toBe(false);
    fireEvent.change(source, { target: { value: 'Internal' } });
    await waitFor(() => expect(source).toHaveValue('Internal'));
    expect(sourceChanges).toEqual(['Internal']);
    expect(hardwareBurst).toBeDisabled();
    expect(outputEnabled).toBe(true);

    fireEvent.click(screen.getByRole('tab', { name: 'Live', exact: true }));
    const liveBurst = await screen.findByRole('button', { name: 'Burst' });
    const liveRow = within(liveBurst.closest('.vd2-dg645-output'));
    expect(liveRow.getAllByRole('button')).toEqual([
      liveRow.getByRole('button', { name: 'DG645 Output' }),
      liveRow.getByRole('button', { name: 'Flash Lamp' }),
      liveBurst,
    ]);
    const delayTable = screen.getByRole('table', { name: 'DG645 delay generator parameters' });
    const [sourceRow, delayARow] = within(delayTable).getAllByRole('row');
    const liveSource = within(sourceRow).getByRole('combobox', { name: 'Trigger source' });
    expect(within(delayARow).getByText('Delay A')).toBeVisible();
    expect(liveRow.queryByRole('combobox', { name: 'Trigger source' })).toBeNull();
    await waitFor(() => expect(liveSource).toHaveValue('Internal'));
    fireEvent.change(liveSource, { target: { value: 'Ext. rising' } });
    await waitFor(() => expect(liveBurst).toBeEnabled());
    fireEvent.click(liveBurst);
    await waitFor(() => expect(liveBurst).toHaveAttribute('aria-pressed', 'true'));
    expect(dg645Changes).toEqual(dedicated ? [false, true] : []);
    if (!dedicated) expect(commands).toEqual([false, true, false, true]);
    expect(sourceChanges).toEqual(['Internal', 'Ext. rising']);
    const writesBeforeAlignment = commands.length + dg645Changes.length;
    fireEvent.click(screen.getByRole('tab', { name: 'Alignment' }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Burst' })).toHaveAttribute('aria-pressed', 'true'));
    expect(commands.length + dg645Changes.length).toBe(writesBeforeAlignment);
  } finally {
    view.unmount();
    global.fetch = originalFetch;
  }
});

test('Live has separate round DG645 Output and Flash Lamp controls', async () => {
  const lampUrl = '/api/pump-probe-vd2/flash-lamp';
  const outputUrl = '/api/pump-probe-vd2/dg645/output';
  const changes = [];
  let enabled = false;
  global.fetch = jest.fn(async (url, options) => {
    if (options?.method === 'POST') {
      expect(url).toBe(outputUrl);
      ({ enabled } = JSON.parse(options.body));
      changes.push(enabled);
    }
    return { ok: true, json: async () => url === lampUrl
      ? { success: true, configured: true, relay_requested: true, glow_present: true }
      : { success: true, enabled, rate_hz: 5 } };
  });
  const view = render(<VD2LiveSettings values={{}} onApply={jest.fn()} directTango live flashLamp={{}} manualOutput={{}} />);
  try {
    const bulb = screen.getByRole('button', { name: 'Flash Lamp' });
    const output = screen.getByRole('button', { name: 'DG645 Output' });
    await waitFor(() => {
      expect(bulb).toHaveAttribute('aria-pressed', 'true');
      expect(output).toHaveAttribute('aria-pressed', 'false');
    });
    expect(bulb.title).toContain('Simmer detected');
    fireEvent.click(output);
    await waitFor(() => expect(output).toHaveAttribute('aria-pressed', 'true'));
    expect(output.title).toContain('5 Hz');
    expect(bulb).toHaveAttribute('aria-pressed', 'true');
    expect(changes).toEqual([true]);
  } finally {
    view.unmount();
    global.fetch = originalFetch;
  }
});

test('project manifest and earlier measurements open separately and preserve acquisition context',()=>{
  const onChange=jest.fn(),manifest='E:\\DATA_VD2\\20261103\\vd2-manifest.json';
  render(<Vd2PhaseProtocol settings={{framesPerHis:'10',outputRoot:'E:\\DATA_VD2\\20261103',runName:'next'}}
    protocol={{status:'completed',his_path:'E:\\DATA_VD2\\20261103\\water\\ABS.his',manifest_path:manifest}}
    project={{manifest_path:manifest,samples:[{name:'water',ready:true,measurements:[{id:'old',phase:'ABSORPTION',status:'completed',frames:20,selected:true}]}]}}
    onChange={onChange} onPhaseClick={jest.fn()} onPhaseDoubleClick={jest.fn()}/>);
  fireEvent.click(screen.getByText('Previous measurements · 1 samples'));
  for(const name of ['Project manifest ↗','Run folder ↗','View in Data Treatment ↗']){
    const link=screen.getByRole('link',{name});expect(link).toHaveAttribute('target','_blank');expect(link).toHaveAttribute('rel','noopener noreferrer');
  }
  expect(screen.getByText('Previous measurements · 1 samples')).toBeInTheDocument();
  expect(screen.getByText(/completed · 20 frames/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button',{name:'water',exact:true}));
  expect(onChange).toHaveBeenCalledWith('runName','water');
});

test('processing queue leaves next phase and settings usable and preserves older conversion errors',()=>{
  const jobs=[{job_id:'old',sample_name:'older',phase:'BRUIT',status:'failed',error:'Conversion disk error'},
    {job_id:'new',sample_name:'dark',phase:'BASE',status:'processing'}];
  render(<Vd2PhaseProtocol settings={{framesPerHis:'10',outputRoot:'C:\\test',runName:'dark'}}
    onChange={jest.fn()} onPhaseClick={jest.fn()} onPhaseDoubleClick={jest.fn()}
    protocol={{status:'processing',acquisition_active:false,acquisition_phase:'idle',processing_jobs:jobs}} />);
  expect(screen.getByRole('button',{name:'Absorption',exact:true})).toBeEnabled();
  expect(screen.getByRole('textbox',{name:'Sample name'})).toBeEnabled();
  expect(screen.getByRole('alert')).toHaveTextContent('older · BRUIT: Conversion disk error');
  expect(screen.getByLabelText('H5 conversion queue')).toHaveTextContent('dark · BASE converting');
});

test('per-sample Bruit already saved to the queue allows Base before its H5 is ready',()=>{
  render(<Vd2PhaseProtocol settings={{framesPerHis:'10',outputRoot:'C:\\test',runName:'dark',reuseBruit:'none'}}
    onChange={jest.fn()} onPhaseClick={jest.fn()} onPhaseDoubleClick={jest.fn()}
    protocol={{status:'processing',acquisition_active:false,acquisition_phase:'idle'}}
    project={{samples:[{name:'dark',bruit_reference:'saved-noise'}],bruit_options:[{id:'saved-noise',sample:'dark',status:'processing'}]}} />);
  fireEvent.click(screen.getByText('Before measurement'));
  expect(screen.getByText('5 Hz · manual phases').closest('details')).toHaveTextContent('Bruit source · dark');
  expect(screen.getByRole('button',{name:'Base',exact:true})).toBeEnabled();
  expect(screen.getByRole('button',{name:'Absorption',exact:true})).toBeEnabled();
});

test('a full conversion queue blocks only new phase submissions',()=>{
  render(<Vd2PhaseProtocol settings={{framesPerHis:'10',outputRoot:'C:\\test',runName:'dark'}}
    onChange={jest.fn()} onPhaseClick={jest.fn()} onPhaseDoubleClick={jest.fn()}
    protocol={{status:'processing',acquisition_active:false,acquisition_phase:'idle',queue_full:true}} />);
  expect(screen.getByRole('button',{name:'Absorption',exact:true})).toBeDisabled();
  expect(screen.getByRole('textbox',{name:'Sample name'})).toBeEnabled();
  expect(screen.getByRole('status')).toHaveTextContent('queue is full');
});

function repeatFixture() {
  global.fetch=jest.fn(async(url,options)=>{
    let payload={success:true,status:'idle',devices:[]};
    if(url.includes('/protocol/folders?'))payload.folder='E:\\DATA_VD2';
    if(url==='/api/pump-probe-vd2/state')payload={success:true,state:'ON',connected:true,application_running:true,acquisition_status:'idle',remoteex_status:'idle',values:{}};
    if(url.endsWith('/live/rolling-average'))payload={success:true,enabled:false,frames:4};
    if(url.endsWith('/preview'))payload={success:true,frame_available:false,stream_state:'no_valid_image'};
    if(url.endsWith('/protocol/plan'))payload={success:true,conflict:true,choices:{replace:{token:'replace-quote',run_name:'water'},new_folder:{token:'new-folder-quote',run_name:'water_2'}}};
    if(url.endsWith('/protocol/start'))payload={success:true,status:'acquiring',phase:'ABSORPTION',sample_name:JSON.parse(options.body).destination_token==='new-folder-quote'?'water_2':'water'};
    return {ok:true,json:async()=>payload};
  });
}
async function openRepeat() {
  await waitFor(()=>expect(screen.getByRole('button',{name:'Absorption',exact:true})).toBeEnabled());
  fireEvent.change(screen.getByRole('textbox',{name:'Sample name',exact:true}),{target:{value:'water'}});
  fireEvent.change(screen.getByRole('spinbutton',{name:'Frames / HIS',exact:true}),{target:{value:'20'}});
  fireEvent.doubleClick(screen.getByRole('button',{name:'Absorption',exact:true}));
  return screen.findByRole('dialog',{name:'Repeat Absorption'});
}

test('the Live tab shows preview, ROI profiles and compact hardware controls, with delays in microseconds', async () => {
  const image = { data: new Uint8ClampedArray(16) };
  const draw = jest.fn();
  const canvas = jest.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue({
    createImageData: () => image, putImageData: draw,
  });
  let live = false;
  let acknowledgeLive;
  let delayE = 0.0020615;
  const commands = [];
  const cameraState = () => ({
    success: true, state: 'ON', connected: true, application_running: true,
    acquisition_status: live ? 'busy' : 'idle', acquisition_mode: live ? 'Live' : null,
    remoteex_status: live ? 'busy' : 'idle',
    values: { time_range: '1 us', delay_a: 0.0020417, delay_e: delayE, wavelength_nm: 550 },
  });
  global.fetch = jest.fn(async (url, options) => {
    let payload = { success: true, status: 'idle' };
    if (url === '/api/pump-probe-vd2/state') payload = cameraState();
    else if (url.endsWith('/live/rolling-average')) payload = { success: true, frames: 2, enabled: false };
    else if (url.endsWith('/preview')) payload = live ? {
      success: true, frame_available: true, stream_state: 'acquiring', width: 2, height: 2,
      pixels_b64: 'AAECAw==', received_at: new Date().toISOString(),
    } : { success: true, frame_available: false, stream_state: 'no_valid_image' };
    else if (url.endsWith('/command/StartLive')) {
      commands.push('start');
      await new Promise(resolve => { acknowledgeLive = resolve; });
      live = true;
      payload = cameraState();
    } else if (url.endsWith('/parameter/delay_e')) {
      const { value } = JSON.parse(options.body);
      commands.push({ delay_e: value });
      delayE = Number(value);
      const snapshot = cameraState();
      delete snapshot.acquisition_status;
      delete snapshot.acquisition_mode;
      payload = { ...snapshot, remoteex_status: 'idle' };
    } else if (url.endsWith('/command/StopAcquisition')) {
      commands.push('stop');
      live = false;
      payload = cameraState();
    }
    return { ok: true, headers: { get: () => new Date().toUTCString() }, json: async () => payload };
  });

  const view = render(<PumpProbeVD2 />);
  try {
    const tabs = within(screen.getByRole('tablist', { name: 'VD2 control views' })).getAllByRole('tab');
    expect(tabs.slice(0, 3).map(tab => tab.textContent)).toEqual(['Acquisition', 'Live', 'Hardware setup']);
    fireEvent.click(tabs[1]);
    expect(tabs[1]).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByRole('region', { name: 'Live ROI profiles' })).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Absorption' })).not.toBeInTheDocument();
    const controls = within(screen.getByRole('complementary', { name: 'Live instrument settings' }));
    expect(controls.getByRole('table', { name: 'Streak camera parameters' })).toBeInTheDocument();
    expect(controls.getByRole('table', { name: 'Kymera parameters' })).toBeInTheDocument();
    const dg = within(controls.getByRole('table', { name: 'DG645 delay generator parameters' }));
    expect(await dg.findByDisplayValue('2041.7')).toBeEnabled();
    expect(commands).toEqual([]);

    const toolbar = within(screen.getByLabelText('ROI tools'));
    const on = toolbar.getByRole('button', { name: 'Live On' });
    const off = toolbar.getByRole('button', { name: 'Live Off' });
    expect(toolbar.getByRole('button', { name: 'Show maximum value' })).toBeVisible();
    expect(screen.queryByRole('heading', { name: 'Live image' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Refresh frame' })).not.toBeInTheDocument();
    expect(screen.queryByText(/Waiting for (the first )?frame/)).not.toBeInTheDocument();
    expect(off).toBeDisabled();
    fireEvent.click(on);
    expect(screen.getByRole('button', { name: 'Starting Live…' })).toBeDisabled();
    expect(screen.queryByText('Starting camera…')).not.toBeInTheDocument();
    expect(draw).not.toHaveBeenCalled();
    await waitFor(() => expect(acknowledgeLive).toBeDefined());
    acknowledgeLive();
    await waitFor(() => expect(draw).toHaveBeenCalled());
    await waitFor(() => expect(off).toBeEnabled());
    expect(on).toHaveAttribute('aria-pressed', 'true');
    expect(controls.getByLabelText('Time range')).toBeDisabled();
    expect(screen.getByLabelText('Frame display rate')).toBeInTheDocument();

    const framesBeforeChange = draw.mock.calls.length;
    const e = dg.getByRole('spinbutton', { name: 'Delay E' });
    expect(e).toHaveValue(2061.5);
    fireEvent.focus(e);
    fireEvent.change(e, { target: { value: '2066.5' } });
    fireEvent.blur(e);
    await waitFor(() => expect(commands).toEqual(['start', { delay_e: '0.0020665' }]));
    await waitFor(() => expect(off).toBeEnabled());
    expect(on).toHaveAttribute('aria-pressed', 'true');
    await waitFor(() => expect(draw.mock.calls.length).toBeGreaterThan(framesBeforeChange + 1));
    fireEvent.click(off);
    await waitFor(() => expect(on).toBeEnabled());
    expect(commands).toEqual(['start', { delay_e: '0.0020665' }, 'stop']);
    expect(off).toBeDisabled();
    const previousCanvas = view.container.querySelector('.vd2-preview-canvas');
    expect(previousCanvas.width).toBe(2);
    fireEvent.click(screen.getByRole('tab', { name: 'Hardware setup' }));
    expect(previousCanvas.isConnected).toBe(false);
    expect(previousCanvas.width).toBe(0);
    fireEvent.click(screen.getByRole('tab', { name: 'Live' }));
    expect(view.container.querySelector('.vd2-preview-canvas').width).toBe(2);
  } finally {
    view.unmount();
    canvas.mockRestore();
    global.fetch = originalFetch;
  }
});

test('Acquisition shows averaging beside the ROI tools and retains Frames / HIS', async () => {
  repeatFixture();
  const view = render(<PumpProbeVD2 />);
  try {
    await waitFor(() => expect(screen.getByRole('spinbutton', { name: 'Frames / HIS' })).toBeEnabled());
    const frames = screen.getByRole('spinbutton', { name: 'Frames / HIS' });
    expect(frames).toHaveValue(100);
    const averaging = await screen.findByRole('spinbutton', { name: 'Rolling average frames' });
    await waitFor(() => expect(averaging).toHaveValue(1));
    expect(screen.queryByRole('checkbox', { name: 'Rolling average' })).not.toBeInTheDocument();
    const tools = screen.getByLabelText('ROI tools');
    expect(tools).toContainElement(averaging);
    expect(within(tools).getByRole('button', { name: 'Rectangle' }).compareDocumentPosition(averaging)
      & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    for (const name of ['Live exposure', 'Acquire exposure', 'Integrations', 'Sequence loops']) {
      expect(screen.queryByLabelText(name)).not.toBeInTheDocument();
    }
    fireEvent.click(screen.getByRole('tab', { name: 'Hardware setup' }));
    for (const name of ['Live exposure', 'Acquire exposure', 'Integrations', 'Sequence loops']) {
      expect(screen.getByLabelText(name)).toBeInTheDocument();
    }
    expect(screen.getByLabelText('Live exposure')).toHaveAttribute('min', '1');
    expect(global.fetch.mock.calls.some(([url]) => url.includes('/parameter') || url.includes('/command'))).toBe(false);
  } finally { view.unmount(); global.fetch = originalFetch; }
});

test('Hardware setup shows the DG645 bulb and the Arduino status card', async () => {
  repeatFixture();
  const fetchFixture = global.fetch.getMockImplementation();
  global.fetch.mockImplementation(async (url, options) => {
    if (url.endsWith('/flash-lamp')) return { ok: true, json: async () => ({
      success: true, configured: true, relay_requested: true,
    }) };
    if (url.endsWith('/arduino/status?refresh=1')) return { ok: true, json: async () => ({
      success: true, configured: true, connected: true, mode: 'manual', input_d2: true,
    }) };
    const response = await fetchFixture(url, options);
    if (url !== '/api/pump-probe-vd2/state') return response;
    return { ...response, json: async () => ({
      ...await response.json(), readout_backend: 'tango', coordinator: { state: 'ON', prepared: true },
    }) };
  });
  const view = render(<PumpProbeVD2 />);
  try {
    fireEvent.click(screen.getByRole('tab', { name: 'Hardware setup' }));
    const card = screen.getByRole('heading', { name: 'DG645 delay generator' }).closest('section');
    const bulb = await within(card).findByRole('button', { name: 'Flash Lamp' });
    await waitFor(() => expect(bulb).toHaveAttribute('aria-pressed', 'true'));
    expect(bulb).toHaveClass('is-active');
    const hardware = screen.getByRole('region', { name: 'Hardware setup' });
    const arduino = within(hardware).getByRole('region', { name: 'Arduino status' });
    expect(await within(arduino).findByText('HIGH')).toBeVisible();
    expect(within(arduino).getByRole('button', { name: 'Start Simmer' })).toBeDisabled();
    expect(within(arduino).getByRole('link', { name: 'Arduino control' }))
      .toHaveAttribute('href', '/pump-probe-vd2/arduino');
    expect(global.fetch.mock.calls.some(([, options]) => options?.method === 'POST')).toBe(false);
  } finally { view.unmount(); global.fetch = originalFetch; }
});

test('repeat dialog and Cancel never start acquisition or alter the folder',async()=>{
  repeatFixture();const view=render(<PumpProbeVD2 />);
  try {
    const dialog=await openRepeat();
    expect(dialog).toHaveTextContent('water · 20 frames');
    expect(screen.getByRole('button',{name:'Overwrite Absorption'})).toHaveFocus();
    expect(screen.getByRole('spinbutton',{name:'Frames / HIS'})).toBeDisabled();
    expect(global.fetch.mock.calls.some(([url])=>url.endsWith('/protocol/start'))).toBe(false);
    fireEvent.keyDown(document,{key:'Escape'});
    expect(screen.queryByRole('dialog',{name:'Repeat Absorption'})).not.toBeInTheDocument();
    expect(screen.getByRole('textbox',{name:'Sample name'})).toHaveValue('water');
    expect(global.fetch.mock.calls.some(([url])=>url.endsWith('/protocol/start'))).toBe(false);
  } finally {view.unmount();global.fetch=originalFetch;}
});

test.each([['Overwrite Absorption','replace-quote','water'],['New folder: water_2','new-folder-quote','water_2']])('%s sends the reviewed choice once with the corrected frame count',async(label,token,name)=>{
  repeatFixture();const view=render(<PumpProbeVD2 />);
  try {
    await openRepeat();
    const button=screen.getByRole('button',{name:label});
    fireEvent.click(button);fireEvent.click(button);
    await waitFor(()=>expect(screen.queryByRole('dialog',{name:'Repeat Absorption'})).not.toBeInTheDocument());
    const calls=global.fetch.mock.calls.filter(([url])=>url.endsWith('/protocol/start'));
    expect(calls).toHaveLength(1);
    expect(JSON.parse(calls[0][1].body)).toMatchObject({phase:'ABSORPTION',frames_per_his:'20',run_name:'water',destination_token:token});
    expect(screen.getByRole('textbox',{name:'Sample name'})).toHaveValue(name);
  } finally {view.unmount();global.fetch=originalFetch;}
});

test('missing destination review on an old Web process fails before any acquisition request',async()=>{
  repeatFixture();const normal=global.fetch.getMockImplementation();
  global.fetch.mockImplementation(async(url,options)=>url.endsWith('/protocol/plan')?{ok:false,status:404}:normal(url,options));
  const view=render(<PumpProbeVD2 />);
  try {
    await waitFor(()=>expect(screen.getByRole('button',{name:'Absorption',exact:true})).toBeEnabled());
    fireEvent.doubleClick(screen.getByRole('button',{name:'Absorption',exact:true}));
    await screen.findByText('Measurement overwrite options need Web reload. No acquisition was started.');
    expect(global.fetch.mock.calls.filter(([url])=>url.endsWith('/protocol/start'))).toHaveLength(0);
  } finally {view.unmount();global.fetch=originalFetch;}
});

test('leaving the page during the passive folder review cannot start a late acquisition',async()=>{
  repeatFixture();const normal=global.fetch.getMockImplementation();let finish;
  global.fetch.mockImplementation(async(url,options)=>url.endsWith('/protocol/plan')?new Promise(resolve=>{finish=resolve;}):normal(url,options));
  const view=render(<PumpProbeVD2 />);
  try {
    await waitFor(()=>expect(screen.getByRole('button',{name:'Absorption',exact:true})).toBeEnabled());
    fireEvent.doubleClick(screen.getByRole('button',{name:'Absorption',exact:true}));
    await waitFor(()=>expect(finish).toBeDefined());view.unmount();
    await act(async()=>finish({ok:true,json:async()=>({success:true,conflict:false,choices:{record:{token:'record',run_name:'water'}}})}));
    expect(global.fetch.mock.calls.some(([url])=>url.endsWith('/protocol/start'))).toBe(false);
  } finally {view.unmount();global.fetch=originalFetch;}
});

test('Acquisition ROI movement and Clear persist after page remount',async()=>{
  const key='pyconlyse.vd2.acquisition.rois.v1:12x12';
  window.localStorage.setItem(key,JSON.stringify({version:1,value:[{id:'roi-1',type:'rectangle',x0:3,x1:6,y0:2,y1:8}]}));
  const canvas=jest.spyOn(HTMLCanvasElement.prototype,'getContext').mockReturnValue({createImageData:()=>({data:new Uint8ClampedArray(576)}),putImageData:jest.fn()});
  global.fetch=jest.fn(async url=>({ok:true,json:async()=>url.endsWith('/preview')
    ?{success:true,frame_available:true,width:12,height:12,pixels_b64:window.btoa('\0'.repeat(144)),received_at:'frame'}
    :url==='/api/pump-probe-vd2/state'?{success:true,state:'ON',connected:true,application_running:true,acquisition_status:'idle',values:{}}
      :{success:true,status:'idle',devices:[]}}));
  const view=render(<PumpProbeVD2 />);
  try {
    fireEvent.keyDown(await screen.findByRole('button',{name:'Move Both ROI 1'}),{key:'ArrowRight'});
    expect(JSON.parse(window.localStorage.getItem(key)).value[0]).toMatchObject({x0:4,x1:7});
    view.unmount();
    const utils=render(<PumpProbeVD2 />);
    const region=await screen.findByRole('button',{name:'Move Both ROI 1'});
    expect(region).toHaveAttribute('x','4');expect(region).toHaveAttribute('width','4');
    fireEvent.click(screen.getByRole('button',{name:'Clear',exact:true}));
    expect(JSON.parse(window.localStorage.getItem(key)).value).toEqual([]);
    expect(global.fetch.mock.calls.every(([,options])=>!options?.method||options.method==='GET')).toBe(true);
    utils.unmount();
  } finally {view.unmount();canvas.mockRestore();global.fetch=originalFetch;}
});

test('Alignment ROI survives page remount without camera or magnet writes',async()=>{
  global.fetch=jest.fn(async()=>({ok:true,json:async()=>({success:true,status:'idle',devices:[]})}));
  const view=render(<PumpProbeVD2 />);
  try {
    fireEvent.click(screen.getByRole('tab',{name:'Alignment',exact:true}));
    fireEvent.change(screen.getByLabelText('From, nm'),{target:{value:'550'}});
    fireEvent.change(screen.getByLabelText('To, nm'),{target:{value:'680'}});
    fireEvent.change(screen.getByLabelText('Top, %'),{target:{value:'7'}});
    fireEvent.change(screen.getByLabelText('Bottom, %'),{target:{value:'29'}});
    view.unmount();
    const utils=render(<PumpProbeVD2 />);
    fireEvent.click(screen.getByRole('tab',{name:'Alignment',exact:true}));
    await screen.findByText('No VD2 iTest channels configured.');
    expect(screen.getByLabelText('From, nm')).toHaveValue(550);
    expect(screen.getByLabelText('To, nm')).toHaveValue(680);
    expect(screen.getByLabelText('Top, %')).toHaveValue(7);
    expect(screen.getByLabelText('Bottom, %')).toHaveValue(29);
    expect(global.fetch.mock.calls.every(([,options])=>!options?.method||options.method==='GET')).toBe(true);
    utils.unmount();
  } finally {view.unmount();global.fetch=originalFetch;}
});

test('closing a notification does not mark a failed read as recovered in history', async () => {
  jest.useFakeTimers();
  let failed = true;
  global.fetch = jest.fn(async url => ({ ok: true, json: async () => url === '/api/pump-probe-vd2/state'
    ? failed ? { success: false, error: 'State unavailable' }
      : { success: true, state: 'ON', connected: true, application_running: false, values: {} }
    : { success: true, status: 'idle' } }));
  const view = render(<PumpProbeVD2 />);
  try {
    await screen.findByText('State unavailable');
    fireEvent.click(screen.getByRole('button', { name: 'Close this error' }));
    expect(screen.getByText(/Read history \(1\).*1 active/)).toBeInTheDocument();
    failed = false;
    await act(async () => { jest.advanceTimersByTime(2500); });
    expect(screen.getByText(/Read history \(1\).*resolved/)).toBeInTheDocument();
  } finally { view.unmount(); global.fetch = originalFetch; jest.useRealTimers(); }
});

test.each([
  ['VD2 operation in progress; acquisition status not queried', false],
  ['RemoteEx is not connected', true],
])('a transient acquisition read is retained without treating a deferred check as a failure: %s', async (message, isFailure) => {
  jest.useFakeTimers();
  let recovered = false;
  global.fetch = jest.fn(async url => {
    const payload = url === '/api/pump-probe-vd2/state'
      ? { success: true, state: 'ON', connected: true, application_running: false,
        acquisition_status: recovered ? 'idle' : 'unknown', values: {},
        attribute_errors: recovered ? {} : { acquisition_status: message } }
      : { success: true, status: 'idle' };
    return { ok: true, json: async () => payload };
  });
  const view = render(<PumpProbeVD2 />);
  try {
    await screen.findByText(/Read history \(1\)/);
    expect(Boolean(screen.queryByText(`Acquisition status unavailable: ${message}`))).toBe(isFailure);
    expect(Boolean(screen.queryByText('Acquisition status check deferred: another VD2 operation is in progress.'))).toBe(!isFailure);
    expect(screen.getByRole('button', { name: 'Live', exact: true })).toBeDisabled();
    recovered = true;
    await act(async () => { jest.advanceTimersByTime(2500); });
    expect(screen.queryByText(`Acquisition status unavailable: ${message}`)).not.toBeInTheDocument();
    expect(screen.getByText(/Read history \(1\).*resolved/)).toBeInTheDocument();
    const history = screen.getByLabelText('Recent read warnings');
    history.open = true;
    fireEvent(history, new Event('toggle'));
    expect(within(history).getByText(message)).toBeInTheDocument();
    expect(global.fetch.mock.calls.every(([, options]) => !options?.method)).toBe(true);
  } finally {
    view.unmount(); global.fetch = originalFetch; jest.useRealTimers();
  }
});

test.each(['state', 'protocol'])('a recovered %s read automatically removes its old error without sending commands', async scope => {
  jest.useFakeTimers();
  let failed = true;
  global.fetch = jest.fn(async url => {
    const target = scope === 'state' ? url === '/api/pump-probe-vd2/state' : url.endsWith('/protocol/state');
    const payload = failed && target ? { success: false, error: `${scope} read unavailable` }
      : url === '/api/pump-probe-vd2/state'
        ? { success: true, state: 'ON', connected: true, application_running: false, values: {} }
        : { success: true, status: 'idle' };
    return { ok: payload.success, json: async () => payload };
  });
  const view = render(<PumpProbeVD2 />);
  try {
    await screen.findByText(`${scope} read unavailable`);
    failed = false;
    await act(async () => { jest.advanceTimersByTime(2500); });
    await waitFor(() => expect(screen.queryByText(`${scope} read unavailable`)).not.toBeInTheDocument());
    expect(global.fetch.mock.calls.every(([, options]) => !options?.method)).toBe(true);
  } finally {
    view.unmount(); global.fetch = originalFetch; jest.useRealTimers();
  }
});

test.each([false, true])('Refresh clears resolved connection errors, retains uncertain writes and verifies the preview (still failed: %s)', async previewStillFailed => {
  let recovered = false;
  const healthy = { success: true, state: 'ON', connected: true, application_running: true,
    acquisition_status: 'idle', remoteex_status: 'idle', values: {} };
  global.fetch = jest.fn(async url => {
    let payload = { success: true, status: 'idle' };
    if (url === '/api/pump-probe-vd2/state') payload = healthy;
    else if (url.endsWith('/command/Acquire')) payload = { success: false, error: 'Acquisition write outcome unknown' };
    else if (url.endsWith('/refresh')) payload = recovered ? healthy : { success: false, error: 'Refresh link lost' };
    else if (url.endsWith('/preview')) payload = !recovered || previewStillFailed
      ? { success: false, error: 'Preview link lost' }
      : { success: true, frame_available: false, stream_state: 'no_valid_image' };
    return { ok: payload.success, json: async () => payload };
  });
  const view = render(<PumpProbeVD2 />);
  try {
    await screen.findByText('Preview link lost');
    fireEvent.click(screen.getByRole('button', { name: 'Acquire', exact: true }));
    await screen.findByText('Acquisition write outcome unknown');
    const refresh = within(screen.getByLabelText('VD2 header')).getByRole('button', { name: 'Refresh', exact: true });
    fireEvent.click(refresh);
    await screen.findByText('Refresh link lost');
    recovered = true;
    fireEvent.click(refresh);
    await waitFor(() => expect(screen.queryByText('Refresh link lost')).not.toBeInTheDocument());
    expect(screen.getByText('Acquisition write outcome unknown')).toBeInTheDocument();
    await waitFor(() => expect(refresh).toBeEnabled());
    expect(Boolean(screen.queryByText('Preview link lost'))).toBe(previewStillFailed);
    expect(screen.queryByText('Waiting for first frame')).not.toBeInTheDocument();
    expect(global.fetch.mock.calls.filter(([url]) => url.endsWith('/command/Acquire'))).toHaveLength(1);
    expect(global.fetch.mock.calls.filter(([url]) => url.endsWith('/refresh'))).toHaveLength(2);
  } finally {
    view.unmount(); global.fetch = originalFetch;
  }
});

test('verified state clears an acknowledged command readback failure without replaying the command', async () => {
  jest.useFakeTimers();
  global.fetch = jest.fn(async url => {
    const payload = url.endsWith('/command/StartLive')
      ? { success: false, code: 'READBACK_UNAVAILABLE', command_acknowledged: true, error: 'Live accepted; state read failed' }
      : url === '/api/pump-probe-vd2/state'
        ? { success: true, state: 'ON', connected: true, application_running: true,
          acquisition_status: 'idle', remoteex_status: 'idle', values: {} }
        : url.endsWith('/preview') ? { success: true, frame_available: false, stream_state: 'no_valid_image' }
          : { success: true, status: 'idle' };
    return { ok: payload.success, json: async () => payload };
  });
  const view = render(<PumpProbeVD2 />);
  try {
    await screen.findByText('Tango ON');
    fireEvent.click(screen.getByRole('button', { name: 'Live', exact: true }));
    await screen.findByText('Live accepted; state read failed');
    await act(async () => { jest.advanceTimersByTime(2500); });
    expect(screen.queryByText('Live accepted; state read failed')).not.toBeInTheDocument();
    expect(global.fetch.mock.calls.filter(([url]) => url.endsWith('/command/StartLive'))).toHaveLength(1);
  } finally {
    view.unmount(); global.fetch = originalFetch; jest.useRealTimers();
  }
});

test('a stale state failure cannot undo a successful Refresh', async () => {
  let rejectState;
  const healthy = { success: true, state: 'ON', connected: true, application_running: false,
    acquisition_status: 'idle', remoteex_status: 'idle', values: {} };
  global.fetch = jest.fn(async url => {
    if (url === '/api/pump-probe-vd2/state') return new Promise((_resolve, reject) => { rejectState = reject; });
    return { ok: true, json: async () => url.endsWith('/refresh') ? healthy : { success: true, status: 'idle' } };
  });
  const view = render(<PumpProbeVD2 />);
  try {
    await waitFor(() => expect(rejectState).toBeDefined());
    fireEvent.click(within(screen.getByLabelText('VD2 header')).getByRole('button', { name: 'Refresh' }));
    await screen.findByText('Tango ON');
    await act(async () => { rejectState(new Error('Old connection failed')); });
    expect(screen.queryByText('Old connection failed')).not.toBeInTheDocument();
    expect(screen.getByText('RemoteEx connected')).toBeInTheDocument();
  } finally {
    view.unmount(); global.fetch = originalFetch;
  }
});

test('Refresh waits for an older preview request and verifies a new frame read afterwards', async () => {
  let finishOldPreview;
  let previewReads = 0;
  const healthy = { success: true, state: 'ON', connected: true, application_running: true,
    acquisition_status: 'idle', remoteex_status: 'idle', values: {} };
  global.fetch = jest.fn(async url => {
    if (url.endsWith('/preview') && ++previewReads === 1) {
      return new Promise(resolve => { finishOldPreview = resolve; });
    }
    const payload = url === '/api/pump-probe-vd2/state' || url.endsWith('/refresh') ? healthy
      : url.endsWith('/preview') ? { success: true, frame_available: false, stream_state: 'no_valid_image' }
        : { success: true, status: 'idle' };
    return { ok: true, json: async () => payload };
  });
  const view = render(<PumpProbeVD2 />);
  try {
    await waitFor(() => expect(finishOldPreview).toBeDefined());
    const refresh = within(screen.getByLabelText('VD2 header')).getByRole('button', { name: 'Refresh' });
    fireEvent.click(refresh);
    await waitFor(() => expect(global.fetch.mock.calls.some(([url]) => url.endsWith('/refresh'))).toBe(true));
    await act(async () => { finishOldPreview({ ok: false, json: async () => ({ success: false, error: 'Old preview failed' }) }); });
    await waitFor(() => expect(previewReads).toBe(2));
    expect(screen.queryByText('Old preview failed')).not.toBeInTheDocument();
    expect(screen.queryByText('Waiting for first frame')).not.toBeInTheDocument();
  } finally {
    view.unmount(); global.fetch = originalFetch;
  }
});

test('Refresh retries a failed Alignment calibration and clears it only after successful verification', async () => {
  let recovered = false;
  let calibrated = false;
  const healthy = { success: true, state: 'ON', connected: true, application_running: true,
    acquisition_status: 'idle', remoteex_status: 'idle', values: {} };
  const axes = { width: 3, height: 3, time_unit: 'us', wavelengths: [500, 600, 700], timedelays: [0, 0.5, 1] };
  const canvas = jest.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue({
    createImageData: () => ({ data: new Uint8ClampedArray(36) }), putImageData: jest.fn(),
  });
  global.fetch = jest.fn(async url => {
    let payload = { success: true, status: 'idle' };
    if (url === '/api/pump-probe-vd2/state' || url.endsWith('/refresh')) payload = healthy;
    else if (url.endsWith('/alignment/calibration')) {
      calibrated = recovered;
      payload = recovered ? { success: true, calibration: axes } : { success: false, error: 'Calibration link lost' };
    } else if (url.endsWith('/preview')) payload = { success: true, frame_available: true,
      width: 3, height: 3, pixels_b64: 'AAAAAAAAAAAA', calibration_key: 'optics',
      calibration: calibrated ? axes : null, received_at: new Date().toISOString() };
    return { ok: payload.success, json: async () => payload };
  });
  const view = render(<PumpProbeVD2 />);
  try {
    await screen.findByText('Tango ON');
    fireEvent.click(screen.getByRole('tab', { name: 'Alignment', exact: true }));
    await screen.findByText('Calibration link lost');
    recovered = true;
    fireEvent.click(within(screen.getByLabelText('VD2 header')).getByRole('button', { name: 'Refresh' }));
    await screen.findByText('Calibration · automatic');
    expect(screen.queryByText('Calibration link lost')).not.toBeInTheDocument();
    expect(global.fetch.mock.calls.filter(([, options]) => options?.method === 'POST')
      .every(([url]) => url.endsWith('/refresh') || url.endsWith('/alignment/calibration'))).toBe(true);
  } finally {
    view.unmount(); canvas.mockRestore(); global.fetch = originalFetch;
  }
});

test('no current image clears an old error, stays passive and resumes when a frame arrives', async () => {
  let mode = 'error';
  const context = { createImageData: () => ({ data: new Uint8ClampedArray(16) }), putImageData: jest.fn() };
  const canvas = jest.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(context);
  global.fetch = jest.fn(async url => {
    let payload = { success: true, status: 'idle' };
    if (url.endsWith('/state') && !url.endsWith('/protocol/state') && !url.endsWith('/runtime/state')) {
      payload = { success: true, state: 'ON', connected: true, application_running: true,
        remoteex_status: 'busy', acquisition_status: 'busy', values: {} };
    } else if (url.endsWith('/preview')) {
      payload = mode === 'error' ? { success: false, error: 'Camera link lost' }
        : mode === 'empty' ? { success: true, frame_available: false, stream_state: 'no_valid_image' }
          : { success: true, frame_available: true, stream_state: 'last_frame', width: 2, height: 2,
            pixels_b64: 'AAAAAA==', received_at: new Date().toISOString() };
    }
    return { ok: payload.success, json: async () => payload };
  });
  const view = render(<PumpProbeVD2 />);
  try {
    await screen.findByText('Camera link lost');
    expect(screen.queryByRole('button', { name: 'Refresh frame' })).not.toBeInTheDocument();
    mode = 'empty';
    await waitFor(() => expect(screen.queryByText('Camera link lost')).not.toBeInTheDocument());
    expect(screen.queryByText('No image available yet. Start Live or acquire a frame.')).not.toBeInTheDocument();
    expect(screen.queryByText('Waiting for first frame')).not.toBeInTheDocument();
    expect(screen.queryByText('Waiting for frame')).not.toBeInTheDocument();
    expect(screen.getByLabelText('Frame display rate')).toHaveTextContent('Display 0.0 Hz');
    mode = 'frame';
    await screen.findByText('2 x 2');
    expect(screen.queryByText('No image available yet. Start Live or acquire a frame.')).not.toBeInTheDocument();
    expect(context.putImageData).toHaveBeenCalledTimes(1);
    mode = 'empty';
    await screen.findByText('No current image · Previous frame');
    expect(context.putImageData).toHaveBeenCalledTimes(1);
    mode = 'error';
    await screen.findByText('Camera link lost');
    expect(global.fetch.mock.calls.every(([, options]) => !options?.method)).toBe(true);
  } finally {
    view.unmount(); canvas.mockRestore(); global.fetch = originalFetch;
  }
});

test('both VD2 image screens show drawn-frame Hz; LUT redraws and cached frames cannot inflate it', async () => {
  jest.useFakeTimers();
  let frozenAt = null;
  let frameAvailable = true;
  const context = { createImageData: () => ({ data: new Uint8ClampedArray(4) }), putImageData: jest.fn() };
  const canvas = jest.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(context);
  global.fetch = jest.fn(async url => ({ ok: true, json: async () => url.endsWith('/preview')
    ? { success: true, frame_available: frameAvailable, width: 1, height: 1, pixels_b64: 'AA==', stream_state: 'acquiring',
      received_at: new Date(frozenAt ?? Date.now()).toISOString() }
    : url.endsWith('/state') && !url.endsWith('/protocol/state') && !url.endsWith('/runtime/state')
      ? { success: true, state: 'ON', connected: true, application_running: true, remoteex_status: 'busy', acquisition_status: 'busy', values: {} }
      : { success: true, status: 'idle' } }));
  const view = render(<PumpProbeVD2 />);
  try {
    await screen.findByText('Tango ON');
    for (let i = 0; i < 5; i += 1) await act(async () => { jest.advanceTimersByTime(200); });
    expect(screen.getByLabelText('Frame display rate')).toHaveTextContent('Display 5.0 Hz');
    const draws = context.putImageData.mock.calls.length;
    fireEvent.change(screen.getByRole('combobox', { name: 'LUT palette' }), { target: { value: 'grayscale' } });
    expect(context.putImageData.mock.calls.length).toBeGreaterThan(draws);
    expect(screen.getByLabelText('Frame display rate')).toHaveTextContent('Display 5.0 Hz');
    fireEvent.click(screen.getByRole('tab', { name: 'Alignment', exact: true }));
    expect(screen.getByLabelText('Frame display rate')).toHaveTextContent('Display 5.0 Hz');
    frameAvailable = false;
    await act(async () => { jest.advanceTimersByTime(200); });
    expect(screen.getByLabelText('Frame display rate')).not.toHaveTextContent('Display 0.0 Hz');
    frameAvailable = true;
    await act(async () => { jest.advanceTimersByTime(200); });
    frozenAt = Date.now();
    for (let i = 0; i < 10; i += 1) await act(async () => { jest.advanceTimersByTime(200); });
    expect(screen.getByLabelText('Frame display rate')).toHaveTextContent('Display 0.0 Hz');
    expect(global.fetch.mock.calls.every(([, options]) => !options?.method)).toBe(true);
  } finally {
    view.unmount(); canvas.mockRestore(); global.fetch = originalFetch; jest.useRealTimers();
  }
});

test('confirmed two-frame averaging paces the Alignment canvas to 2.5 Hz with a 5 Hz input', async () => {
  jest.useFakeTimers();
  let previewReads = 0;
  const context = { createImageData: () => ({ data: new Uint8ClampedArray(4) }), putImageData: jest.fn() };
  const canvas = jest.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(context);
  global.fetch = jest.fn(async url => {
    let payload = { success: true, status: 'idle' };
    if (url.endsWith('/preview')) {
      previewReads += 1;
      payload = { success: true, frame_available: true, width: 1, height: 1, pixels_b64: 'AA==',
        stream_state: 'acquiring', received_at: new Date().toISOString() };
    } else if (url.endsWith('/live/rolling-average')) {
      payload = { success: true, enabled: true, frames: 2 };
    } else if (url.endsWith('/state') && !url.endsWith('/protocol/state') && !url.endsWith('/runtime/state')) {
      payload = { success: true, state: 'ON', connected: true, application_running: true,
        remoteex_status: 'busy', acquisition_status: 'busy', acquisition_mode: 'Live', values: {} };
    }
    return { ok: true, headers: { get: () => new Date().toUTCString() }, json: async () => payload };
  });
  const view = render(<PumpProbeVD2 />);
  try {
    await screen.findByText('Tango ON');
    fireEvent.click(screen.getByRole('tab', { name: 'Alignment', exact: true }));
    await screen.findByText('Current: On · 2 frames');
    for (let i = 0; i < 4; i += 1) await act(async () => jest.advanceTimersByTime(200));
    const draws = context.putImageData.mock.calls.length;
    const reads = previewReads;
    for (let i = 0; i < 10; i += 1) await act(async () => jest.advanceTimersByTime(200));
    expect(previewReads - reads).toBe(10);
    expect(context.putImageData.mock.calls.length - draws).toBe(5);
    expect(screen.getByLabelText('Frame display rate')).toHaveTextContent('Display 2.5 Hz');
    fireEvent.click(screen.getByRole('tab', { name: 'Acquisition', exact: true }));
    for (let i = 0; i < 5; i += 1) await act(async () => jest.advanceTimersByTime(200));
    expect(screen.getByLabelText('Frame display rate')).toHaveTextContent('Display 5.0 Hz');
  } finally {
    view.unmount(); canvas.mockRestore(); global.fetch = originalFetch; jest.useRealTimers();
  }
});

test('the Live maximum follows fresh detector peaks across Acquisition and Live', async () => {
  const canvas = jest.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue({
    createImageData: (width, height) => ({ data: new Uint8ClampedArray(width * height * 4) }),
    putImageData: jest.fn(),
  });
  let peak = 16742;
  global.fetch = jest.fn(async (url) => {
    let payload = { success: true };
    if (url.endsWith('/protocol/state')) payload = { success: true, status: 'idle' };
    else if (url.endsWith('/state')) payload = { success: true, state: 'RUNNING', connected: true, application_running: true,
      readout_backend: 'tango', acquisition_status: 'busy', acquisition_mode: 'Live', values: {} };
    else if (url.endsWith('/preview')) payload = peak === null
      ? { success: true, frame_available: false, stream_state: 'no_valid_image' }
      : { success: true, frame_available: true, stream_state: 'acquiring',
        width: 2, height: 2, pixels_b64: window.btoa(String.fromCharCode(0, 64, 128, 255)),
        maximum: 255, peak_counts: peak, received_at: new Date().toISOString() };
    return { ok: true, headers: { get: name => name === 'Date' ? new Date().toUTCString() : null },
      json: async () => payload };
  });
  const view = render(<PumpProbeVD2 />);
  const name = 'Show maximum value';
  try {
    await screen.findByText('Peak 16742 counts');
    const toggle = screen.getByRole('button', { name });
    expect(screen.getByRole('button', { name: 'Clear', exact: true }).nextElementSibling).toBe(toggle);
    expect(toggle).toHaveAttribute('aria-pressed', 'false');
    expect(screen.queryByRole('img', { name: /^Maximum detector counts/ })).not.toBeInTheDocument();
    fireEvent.click(toggle);
    expect(await screen.findByRole('img', { name: 'Maximum detector counts 16742' })).toHaveTextContent('16742');

    fireEvent.click(screen.getByRole('tab', { name: 'Live', exact: true }));
    expect(screen.getByRole('button', { name })).toHaveAttribute('aria-pressed', 'true');
    peak = 19308;
    expect(await screen.findByRole('img', { name: 'Maximum detector counts 19308' })).toHaveTextContent('19308');
    peak = null;
    expect(await screen.findByRole('img', { name: 'Maximum detector counts unavailable' })).toHaveTextContent('—');
    fireEvent.click(screen.getByRole('button', { name }));
    expect(screen.queryByRole('img', { name: /^Maximum detector counts/ })).not.toBeInTheDocument();
    expect(global.fetch.mock.calls.some(([, options]) => options?.method === 'POST')).toBe(false);
  } finally {
    view.unmount();
    canvas.mockRestore();
    global.fetch = originalFetch;
  }
});

test('paired Acquisition Live previews and confirms the two regions independently', async () => {
  const canvas = jest.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue({
    createImageData: (width, height) => ({ data: new Uint8ClampedArray(width * height * 4) }),
    putImageData: jest.fn(),
  });
  let live = false;
  let calibrationKey = 'first-optics';
  const width = 4;
  const height = 40;
  const cameraState = () => ({ success: true, state: 'ON', connected: true, application_running: true,
    acquisition_status: live ? 'busy' : 'idle', acquisition_mode: live ? 'Live' : null,
    remoteex_status: live ? 'busy' : 'idle', values: {} });
  global.fetch = jest.fn(async (url, options) => {
    let payload = { success: true };
    if (url.endsWith('/protocol/state')) payload = { success: true, status: 'idle', paired_available: true };
    else if (url.endsWith('/state')) payload = cameraState();
    else if (url.endsWith('/command/StartLive')) { live = true; payload = cameraState(); }
    else if (url.endsWith('/preview')) payload = live ? {
      success: true, frame_available: true, stream_state: 'acquiring',
      width, height, pixels_b64: window.btoa(String.fromCharCode(0).repeat(width * height)),
      calibration_key: calibrationKey,
      calibration: { width, height, calibration_key: calibrationKey, wavelengths: [450, 490, 540, 590] },
      received_at: new Date().toISOString(),
    } : { success: true, frame_available: false, stream_state: 'no_valid_image' };
    return { ok: true, headers: { get: () => new Date().toUTCString() }, json: async () => payload };
  });

  const view = render(<PumpProbeVD2 />);
  try {
    fireEvent.change(await screen.findByLabelText('Measurement rate'), { target: { value: '10' } });
    const liveButton = screen.getByRole('button', { name: 'Live' });
    await waitFor(() => expect(liveButton).toBeEnabled());
    expect(liveButton).toHaveAttribute('aria-pressed', 'false');
    expect(screen.getByRole('button', { name: 'Confirm' })).toBeDisabled();
    fireEvent.click(liveButton);
    await waitFor(() => expect(screen.getByRole('button', { name: 'Fix' })).toBeEnabled());
    expect(liveButton).toHaveAttribute('aria-pressed', 'true');
    expect(screen.getByLabelText('Bandwidth (nm)')).toHaveValue(140);

    const rectangles = () => Array.from(view.container.querySelectorAll('.vd2-correction-overlay rect'));
    fireEvent.click(screen.getByRole('button', { name: 'Fix' }));
    expect(rectangles().map(rectangle => rectangle.classList.contains('is-fixed'))).toEqual([false, true]);
    fireEvent.change(screen.getByLabelText('Lamp reference rows'), { target: { value: '20' } });
    fireEvent.click(screen.getByRole('button', { name: 'Confirm' }));
    expect(rectangles().map(rectangle => rectangle.classList.contains('is-fixed'))).toEqual([true, true]);
    expect(rectangles()[0]).toHaveAttribute('height', '20');

    fireEvent.click(screen.getByRole('button', { name: 'Unfix' }));
    expect(screen.getByLabelText('Bandwidth (nm)')).toBeEnabled();
    expect(screen.getByLabelText('Lamp reference rows')).toBeDisabled();
    expect(rectangles().map(rectangle => rectangle.classList.contains('is-fixed'))).toEqual([true, false]);

    calibrationKey = 'new-optics';
    await waitFor(() => expect(screen.getByLabelText('Lamp reference rows')).toBeEnabled());
    expect(rectangles().map(rectangle => rectangle.classList.contains('is-fixed'))).toEqual([false, false]);
  } finally {
    view.unmount();
    canvas.mockRestore();
    global.fetch = originalFetch;
  }
});

test('paired Reset restores a wide 30-row reference and shows a guide without calibration', async () => {
  const width = 100;
  const height = 40;
  const canvas = jest.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue({
    createImageData: () => ({ data: new Uint8ClampedArray(width * height * 4) }), putImageData: jest.fn(),
  });
  let calibrated = false;
  let timing = { delay_a: 0.02, delay_c: 0.01, delay_e: 0.002 };
  const wavelengths = Array.from({ length: width }, (_, index) => 400 + index * 2.5);
  global.fetch = jest.fn(async url => {
    let payload = { success: true };
    if (url.endsWith('/protocol/state')) payload = { ...payload, status: 'idle', paired_available: true };
    else if (url.endsWith('/pump-probe-vd2/state') || url.endsWith('/pump-probe-vd2/refresh')) payload = { ...payload, connected: true,
      application_running: true, acquisition_status: 'busy', acquisition_mode: 'Live', readout_backend: 'tango',
      coordinator: { state: 'RUNNING', prepared: true }, values: { trigger_rate_hz: 10, time_range: '1 us', ...timing } };
    else if (url.endsWith('/preview')) payload = { ...payload, frame_available: true, width, height,
      received_at: new Date().toISOString(), pixels_b64: window.btoa('0'.repeat(width * height)),
      ...(calibrated ? { calibration_key: 'axes', calibration: { width, height, wavelengths, center_wavelength_nm: 525,
        calibration_key: 'axes', reference_calibration_key: 'reference' } }
        : { calibration_error: 'Kymera wavelength is outside the measured calibration scan' }) };
    return { ok: true, headers: { get: () => new Date().toUTCString() }, json: async () => payload };
  });

  const view = render(<PumpProbeVD2 />);
  try {
    const guide = () => view.container.querySelector('.vd2-correction-overlay rect[stroke-dasharray]');
    await waitFor(() => expect(guide()).toHaveAttribute('width', '90'));
    expect(guide()).toHaveTextContent('Uncalibrated reference guide');
    expect(screen.getByRole('button', { name: 'Fix reference' })).toBeDisabled();
    fireEvent.change(screen.getByLabelText('Start row'), { target: { value: '7' } });
    expect(guide()).toHaveAttribute('y', '7');
    fireEvent.click(screen.getByRole('button', { name: 'Reset', exact: true }));
    expect(guide()).toHaveAttribute('y', '0');
    expect(guide()).toHaveAttribute('height', '30');

    calibrated = true;
    const fix = screen.getByRole('button', { name: 'Fix reference' });
    await waitFor(() => expect(fix).toBeEnabled());
    expect(screen.getByLabelText('Bandwidth (nm)')).toHaveValue(225);
    expect(screen.getByRole('button', { name: 'Move Spectral reference' })).toHaveAttribute('height', '30');
    fireEvent.click(fix);
    const refresh = screen.getByRole('button', { name: 'Refresh', exact: true });
    timing = { ...timing, delay_c: 0.015 };
    fireEvent.click(refresh);
    await waitFor(() => expect(refresh).toBeEnabled());
    expect(screen.getByRole('button', { name: 'Edit reference' })).toBeVisible();
    timing = { ...timing, delay_e: 0.003 };
    fireEvent.click(refresh);
    await waitFor(() => expect(screen.getByRole('button', { name: 'Fix reference' })).toBeEnabled());
    fireEvent.click(screen.getByRole('button', { name: 'Fix reference' }));
    fireEvent.click(screen.getByRole('button', { name: 'Reset', exact: true }));
    expect(screen.getByRole('button', { name: 'Fix reference' })).toBeEnabled();
    expect(global.fetch.mock.calls.filter(([, options]) => options?.method === 'POST').map(([url]) => url))
      .toEqual(['/api/pump-probe-vd2/refresh', '/api/pump-probe-vd2/refresh']);
  } finally {
    view.unmount();
    canvas.mockRestore();
    global.fetch = originalFetch;
  }
});

test('Alignment calibrates and refreshes kinetics during Live without stopping it', async () => {
  const canvasContext = jest.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue({
    createImageData: (width, height) => ({ data: new Uint8ClampedArray(width * height * 4) }),
    putImageData: jest.fn(),
  });
  let key = 'first-image-settings';
  let calibratedKey = null;
  let samples = [2, 4, 6, 2, 4, 6, 2, 4, 6];
  const axes = () => ({ width: 3, height: 3, time_unit: 'us',
    wavelengths: key === 'first-image-settings' ? [500, 600, 700] : [550, 650, 750],
    timedelays: [0, 0.5, 1] });
  global.fetch = jest.fn(async (url, options) => {
    let payload = { success: true };
    if (url.endsWith('/protocol/state')) payload = { success: true, status: 'idle' };
    else if (url.endsWith('/state')) payload = { success: true, state: 'ON', connected: true, application_running: true,
      acquisition_status: 'busy', acquisition_mode: 'Live', remoteex_status: 'busy', values: {} };
    else if (url.endsWith('/alignment/calibration')) { calibratedKey = key; payload = { success: true, calibration: axes() }; }
    else if (url.endsWith('/live/rolling-average')) payload = { success: true, enabled: false, frames: 2 };
    else if (url.endsWith('/preview')) payload = { success: true, frame_available: true, stream_state: 'acquiring',
      width: 3, height: 3, pixels_b64: window.btoa(String.fromCharCode(...samples)), calibration_key: key,
      calibration: calibratedKey === key ? axes() : null, received_at: new Date().toISOString() };
    else if (url.includes('/alignment/readout?')) {
      const params = new URL(url, 'http://localhost').searchParams;
      const {region} = JSON.parse(params.get('selection'));
      const y = key !== 'first-image-settings' ? 20 : samples[0] === 10 ? 25 : region.wavelengthMin === 600 ? 5 : 4;
      payload = { success: true, version: 1, profile: { frameId: params.get('frame'), timeUnit: 'us',
        wavelengthMin: 500, wavelengthMax: 700, points: [{x: 0, y}, {x: 0.5, y}, {x: 1, y}] },
        comparison: {found: false, error: 'Test frame has too few points.'} };
    }
    return { ok: true, json: async () => payload };
  });
  const view = render(<PumpProbeVD2 />);
  try {
    await screen.findByText('Tango ON');
    fireEvent.click(screen.getByRole('tab', { name: 'Alignment' }));
    await screen.findByText('Calibration · automatic');
    expect(screen.queryByRole('button', { name: 'Refresh calibration' })).not.toBeInTheDocument();
    expect((await screen.findAllByText('4.0')).length).toBeGreaterThan(0);
    const liveImage = screen.getByRole('region', { name: 'Live streak-camera preview' });
    const plot = screen.getByRole('region', { name: 'Alignment kinetics' });
    expect(liveImage.compareDocumentPosition(plot) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    fireEvent.change(screen.getByLabelText('From, nm'), { target: { value: '600' } });
    expect((await screen.findAllByText('5.0')).length).toBeGreaterThan(0);
    expect(screen.getByRole('region', { name: 'Live streak-camera preview' })).toBe(liveImage);
    samples = [10, 20, 30, 10, 20, 30, 10, 20, 30];
    fireEvent.click(screen.getByRole('button', { name: 'Refresh frame' }));
    await waitFor(() => expect(screen.getAllByText('25.0').length).toBeGreaterThan(0));
    key = 'new-image-settings';
    fireEvent.click(screen.getByRole('button', { name: 'Refresh frame' }));
    await waitFor(() => expect(screen.getAllByText('20.0').length).toBeGreaterThan(0));
    expect(global.fetch.mock.calls.filter(([, options]) => options?.method === 'POST').map(([url]) => url)).toEqual([
      '/api/pump-probe-vd2/alignment/calibration', '/api/pump-probe-vd2/alignment/calibration',
    ]);
  } finally {
    view.unmount();
    canvasContext.mockRestore();
    global.fetch = originalFetch;
  }
});

test('Alignment waits for an image and stops calibration retries when the current image disappears', async () => {
  jest.useFakeTimers();
  let haveImage = false;
  let calibrationRequests = 0;
  let calibrated = false;
  const axes = { width: 3, height: 3, time_unit: 'us', wavelengths: [500, 600, 700], timedelays: [0, 0.5, 1] };
  const context = { createImageData: () => ({ data: new Uint8ClampedArray(36) }), putImageData: jest.fn() };
  const canvas = jest.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(context);
  global.fetch = jest.fn(async url => {
    let payload = { success: true, status: 'idle' };
    if (url.endsWith('/state') && !url.endsWith('/protocol/state') && !url.endsWith('/runtime/state')) {
      payload = { success: true, state: 'ON', connected: true, application_running: true,
        acquisition_status: 'idle', remoteex_status: 'idle', values: {} };
    } else if (url.endsWith('/preview')) {
      payload = haveImage ? { success: true, frame_available: true, stream_state: 'last_frame',
        width: 3, height: 3, pixels_b64: 'AAAAAAAAAAAA', calibration_key: 'optics', calibration: calibrated ? axes : null,
        received_at: new Date().toISOString() }
        : { success: true, frame_available: false, stream_state: 'no_valid_image' };
    } else if (url.endsWith('/alignment/calibration')) {
      calibrationRequests += 1;
      if (calibrationRequests === 1) {
        // Preview may still cache the previous frame: the calibration result
        // itself must invalidate it without another GET promoting it as fresh.
        payload = { success: true, calibration: null, frame_available: false, stream_state: 'no_valid_image' };
      } else {
        calibrated = true;
        payload = { success: true, calibration: axes };
      }
    }
    return { ok: true, json: async () => payload };
  });
  const view = render(<PumpProbeVD2 />);
  try {
    await screen.findByText('Tango ON');
    fireEvent.click(screen.getByRole('tab', { name: 'Alignment', exact: true }));
    await screen.findByText('No VD2 iTest channels configured.');
    await screen.findByText('Waiting for first frame');
    await act(async () => { jest.advanceTimersByTime(6000); });
    expect(calibrationRequests).toBe(0);
    haveImage = true;
    fireEvent.click(screen.getByRole('button', { name: 'Refresh frame', exact: true }));
    await screen.findByText('No current image · Previous frame');
    expect(calibrationRequests).toBe(1);
    await act(async () => { jest.advanceTimersByTime(6000); });
    expect(calibrationRequests).toBe(1);
    expect(screen.queryByText('Updating calibration…')).not.toBeInTheDocument();
    haveImage = true;
    fireEvent.click(screen.getByRole('button', { name: 'Refresh frame', exact: true }));
    await screen.findByText('Calibration · automatic');
    expect(calibrationRequests).toBe(2);
    expect(global.fetch.mock.calls.filter(([, options]) => options?.method === 'POST')
      .every(([url]) => url.endsWith('/alignment/calibration'))).toBe(true);
  } finally {
    view.unmount(); canvas.mockRestore(); global.fetch = originalFetch; jest.useRealTimers();
  }
});

test.each(['acquiring', 'saving', 'processing'])('Alignment controls cannot interrupt a HIS %s phase', async status => {
  global.fetch = jest.fn(async url => ({ ok: true, json: async () => url.endsWith('/protocol/state')
    ? { success: true, status }
    : { success: true, state: 'ON', connected: true, application_running: true,
      acquisition_status: 'busy', acquisition_mode: 'Live', remoteex_status: 'busy', values: {} } }));
  const view = render(<PumpProbeVD2 />);
  try {
    await screen.findByText('Tango ON');
    fireEvent.click(screen.getByRole('tab', { name: 'Alignment' }));
    const average = within(screen.getByRole('form', { name: 'Live rolling average' }));
    expect(average.getByRole('button', { name: 'Live', exact: true })).toBeDisabled();
    expect(average.getByRole('button', { name: 'Stop', exact: true })).toBeDisabled();
    expect(screen.queryByRole('button', { name: 'Refresh calibration' })).not.toBeInTheDocument();
    expect(global.fetch.mock.calls.some(([, options]) => options?.method === 'POST')).toBe(false);
  } finally {
    view.unmount();
    global.fetch = originalFetch;
  }
});

test.each([false, true])('HPD-TA stopped is reported only with a connected control link (%s)', async (connected) => {
  global.fetch = jest.fn(async url => {
    let payload = { success: true };
    if (url.endsWith('/refresh') || (url.endsWith('/state') && !url.endsWith('/runtime/state') && !url.endsWith('/protocol/state'))) {
      payload = { success: true, state: 'ON', connected, application_running: false, remoteex_status: connected ? 'idle' : 'disconnected', values: {} };
    }
    return { ok: true, json: async () => payload };
  });
  const view = render(<PumpProbeVD2 />);
  try {
    await screen.findByText('Tango ON');
    expect(screen.getByText(connected ? 'HPD-TA stopped' : 'HPD-TA status unknown')).toBeInTheDocument();
    expect(Boolean(screen.queryByText(/HPD-TA may still be running; its acquisition state is unknown/))).toBe(!connected);
    const header = within(screen.getByLabelText('VD2 header'));
    expect(header.getAllByRole('button').map(button => button.textContent)).toEqual(['Refresh']);
    expect(global.fetch.mock.calls.some(([, options]) => options?.method === 'POST')).toBe(false);
    fireEvent.click(header.getByRole('button', { name: 'Refresh' }));
    await waitFor(() => expect(global.fetch).toHaveBeenCalledWith('/api/pump-probe-vd2/refresh', expect.objectContaining({ method: 'POST' })));
    expect(global.fetch.mock.calls.filter(([, options]) => options?.method === 'POST').map(([url]) => url)).toEqual(['/api/pump-probe-vd2/refresh']);
  } finally {
    view.unmount();
    global.fetch = originalFetch;
  }
});

const protocolProps = {
  settings: { framesPerHis: '10', outputRoot: 'C:\\test', runName: 'dark' },
  onChange: jest.fn(), onPhaseClick: jest.fn(), onPhaseDoubleClick: jest.fn(),
};

test.each(['fresh','repeat','cancel','reuse','project','failed','converting'])('Fluorescence guides 5 Hz Bruit and signal from one button (%s)', async scenario => {
  const starts = [];
  const id = '1'.repeat(32);
  let noise = null;
  let latest = {};
  global.fetch = jest.fn(async (url, options) => {
    let payload = { success: true };
    if (url.endsWith('/pump-probe-vd2/state')) {
      payload = { ...payload, connected: true, application_running: true, acquisition_status: 'busy',
        acquisition_mode: 'Live', remoteex_status: 'busy', readout_backend: 'tango',
        coordinator: { state: 'RUNNING', prepared: true, accelerator_sync: true, camera_backend: 'dcam' },
        values: { trigger_rate_hz: 5, streak_mode: 'Operate', time_range: '1 us',
          delay_a: 0.0021887, delay_e: 0.00220749, delay_g: 0.000123456789 } };
    } else if (url.endsWith('/stages/state')) {
      payload.owis_sample = {state:'ON', axis_state:'ON', position_mm:13, minimum_mm:-40, maximum_mm:260};
    } else if (url.includes('/protocol/folders?')) {
      payload.folder = 'E:\\DATA_VD2';
    } else if (url.endsWith('/protocol/plan')) {
      const request = JSON.parse(options.body);
      if (scenario === 'repeat' && request.phase === 'FLUORESCENCE_BRUIT') {
        payload.conflict = true;
        payload.choices = { replace: {token:'replace'}, new_folder:{token:'new',run_name:'sample_2'} };
      } else payload.choices = { record: { token: 'reviewed', run_name: request.run_name } };
    } else if (url.endsWith('/protocol/start') || url.endsWith('/protocol/state')) {
      if (url.endsWith('/protocol/start')) {
        const body = JSON.parse(options.body);
        starts.push(body);
        if (body.phase === 'FLUORESCENCE_BRUIT') noise = body.destination_token === 'new' ? 'sample_2' : body.run_name;
        latest = {job_id: 'job' + starts.length, sample_name: noise,
          phase:body.phase === 'FLUORESCENCE_BRUIT' ? 'BRUIT' : 'FLUORESCENCE',
          artifact_id:body.phase === 'FLUORESCENCE_BRUIT' ? id : '2'.repeat(32),
          status:scenario === 'failed' ? 'failed' : 'completed',error:scenario === 'failed' ? 'Failed to save Bruit' : ''};
        if (scenario === 'converting' && starts.length === 1) {
          latest = {...latest, status:'processing', process_percent:46};
        }
      }
      payload = { ...payload, status: noise ? 'completed' : 'idle', completed_at: noise ? 'now' : null,
        paired_available: true, fluorescence_available: true, acquisition_active: false, ...latest };
    } else if (url.includes('/protocol/project?') && scenario === 'project') {
      payload.samples = [];
      payload.bruit_options = [
        {id, sample:'previous', status:'completed', completed_at:'2026-12-17T15:00:00Z', fluorescence_settings:{time_range:'1 us'}},
        {id:'3'.repeat(32), sample:'wrong sweep', status:'completed', completed_at:'2026-12-17T16:00:00Z', fluorescence_settings:{time_range:'50 us'}},
        {id:'4'.repeat(32), sample:'abs', status:'completed', completed_at:'2026-12-17T17:00:00Z'},
      ];
    } else if (url.includes('/protocol/project?') && noise) {
      payload.samples = [{ name: noise, bruit_reference: id, measurements: [] }];
      payload.bruit_options = [{ id, sample: noise, status: 'completed' }];
    }
    return { ok: true, json: async () => payload };
  });
  const view = render(<PumpProbeVD2 />);
  try {
    const rate = await screen.findByRole('combobox', {name:'Measurement rate'});
    fireEvent.change(rate, {target:{value:'fluorescence'}});
    const panel = within(screen.getByRole('region', {name:'Fluorescence recording'}));
    expect(screen.getByText('Streak camera')).toBeInTheDocument();
    fireEvent.click(screen.getByText('DG645',{selector:'summary'}));
    const delays = within(screen.getByRole('group',{name:'DG645 fluorescence delays'}));
    expect(screen.getByText('Spectral reference')).toBeInTheDocument();
    expect(panel.getByLabelText('Lamp mirror')).toBeInTheDocument();
    expect(panel.queryByText('Define samples')).toBeNull();
    expect(panel.queryByRole('button',{name:'Move to sample'})).toBeNull();
    expect(delays.getByLabelText('Delay A')).toHaveValue(2188.7);
    expect(delays.getByLabelText('Delay E')).toHaveValue(2207.49);
    expect(delays.getByLabelText('Delay G')).toHaveValue(123.456789);
    expect(delays.getAllByRole('spinbutton')).toHaveLength(3);
    expect(delays.getAllByText('µs')).toHaveLength(3);
    const stage = within(panel.getByRole('group',{name:'Sample translation stage'}));
    expect(await stage.findByText('Sample stage (13.0000 mm)')).toBeVisible();
    expect(stage.queryByRole('button',{name:'Move to Position'})).toBeNull();
    const move = stage.getByLabelText('Sample stage target (mm)');
    await waitFor(() => expect(move).toBeEnabled());
    fireEvent.contextMenu(move);
    expect(screen.getByRole('menuitem',{name:'Define samples'})).toBeEnabled();
    expect(screen.getByRole('menuitem',{name:'Move to sample'})).toBeEnabled();
    fireEvent.keyDown(document,{key:'Escape'});
    for (const delay of delays.getAllByRole('spinbutton')) expect(delay).toBeEnabled();
    expect(global.fetch.mock.calls.some(([url]) => url.includes('/command/move_axis'))).toBe(false);
    expect(panel.getByRole('button', {name:'DG645 Output'})).toBeInTheDocument();
    expect(screen.queryByRole('button', {name:/Burst|Flash Lamp|Absorption|^Base$/})).toBeNull();
    expect(screen.queryByText(/First frame with electrons|Stop condition/)).toBeNull();
    const measure = panel.getByRole('button', {name:'Do Measurement'});
    expect(panel.getByLabelText('Measure Bruit')).toBeChecked();
    expect(panel.queryByRole('button', {name:'Record Bruit'})).toBeNull();
    fireEvent.change(panel.getByLabelText('Bruit frames'), {target:{value:'10'}});
    fireEvent.change(panel.getByLabelText('Integrations'), {target:{value:'25'}});
    if (scenario === 'project') {
      fireEvent.click(panel.getByLabelText('Measure Bruit'));
      expect(panel.getByLabelText('Bruit frames')).toBeDisabled();
      await panel.findByText('Using Bruit from previous.');
      fireEvent.click(measure);
      expect(starts).toHaveLength(0);
      fireEvent.click(await screen.findByRole('button',{name:'Faraday is open'}));
      await waitFor(()=>expect(starts).toHaveLength(1));
      expect(starts[0]).toMatchObject({phase:'FLUORESCENCE',frames_per_his:'25',reuse_bruit:id});
      return;
    }
    await waitFor(() => expect(measure).toBeEnabled());
    fireEvent.click(measure);
    if (scenario === 'failed') {
      await panel.findByText('Failed to save Bruit');
      expect(screen.queryByRole('dialog',{name:'Open Faraday'})).toBeNull();
      expect(starts).toHaveLength(1);
      return;
    }
    if (scenario === 'converting') {
      await panel.findByText(/Process 46%/);
      expect(measure).toBeDisabled();
      expect(move).toBeDisabled();
      expect(screen.queryByRole('dialog',{name:'Open Faraday'})).toBeNull();
      latest = {...latest,status:'completed'};
    }
    await screen.findByRole('dialog',{name:'Open Faraday'},{timeout:3000});
    if (scenario === 'repeat') expect(starts[0].destination_token).toBe('new');
    for (const delay of delays.getAllByRole('spinbutton')) expect(delay).toBeDisabled();
    expect(move).toBeDisabled();
    expect(starts).toHaveLength(1);
    if (scenario === 'cancel' || scenario === 'reuse') {
      fireEvent.click(screen.getByRole('button',{name:'Cancel'}));
      expect(starts).toHaveLength(1);
      if (scenario === 'cancel') return;
      fireEvent.click(panel.getByLabelText('Measure Bruit'));
      await waitFor(() => expect(measure).toBeEnabled(), {timeout:3000});
      fireEvent.click(measure);
    }
    fireEvent.click(await screen.findByRole('button',{name:'Faraday is open'}));
    await waitFor(() => expect(starts).toHaveLength(2));
    expect(starts[0]).toMatchObject({phase:'FLUORESCENCE_BRUIT',frames_per_his:'10',reuse_bruit:'none'});
    expect(starts[1]).toMatchObject({phase:'FLUORESCENCE',frames_per_his:'25',reuse_bruit:id});
    expect(starts[1].run_name).toBe(noise);
    fireEvent.click(await screen.findByRole('button',{name:'Faraday is closed'}));
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(move).toBeEnabled();
  } finally {
    view.unmount();
    window.localStorage.removeItem('pyconlyse.vd2.measurementRate');
    global.fetch = originalFetch;
  }
});

test('5 Hz records phases manually and the lamp button can restore flash permission after Bruit', async () => {
  jest.useFakeTimers();
  let status = 'idle';
  let lampOn = true;
  const lampUrl = '/api/pump-probe-vd2/flash-lamp';
  global.fetch = jest.fn(async (url, options) => {
    let payload = { success: true };
    if (url === lampUrl) {
      if (options?.method === 'POST') lampOn = JSON.parse(options.body).enabled;
      payload = { success: true, configured: true, managed: status === 'acquiring', relay_requested: lampOn };
    } else if (url.includes('/protocol/folders?')) {
      payload.folder = 'E:\\DATA_VD2';
    } else if (url.endsWith('/protocol/plan')) {
      payload.choices = { record: { token: 'reviewed', run_name: 'sample' } };
    } else if (url.endsWith('/protocol/start') || url.endsWith('/protocol/state')) {
      if (url.endsWith('/protocol/start')) {
        expect(JSON.parse(options.body).phase).toBe('BRUIT');
        status = 'acquiring';
        lampOn = false;
      }
      payload = { success: true, status, phase: 'BRUIT', paired_available: true, acquisition_active: status === 'acquiring' };
    } else if (url === '/api/pump-probe-vd2/state') {
      payload = { success: true, connected: true, application_running: true, acquisition_status: 'idle',
        readout_backend: 'tango', coordinator: { state: 'ON', prepared: true }, values: { trigger_rate_hz: 5 } };
    }
    return { ok: true, json: async () => payload };
  });
  const view = render(<PumpProbeVD2 />);
  try {
    const protocol = within(screen.getByRole('region', { name: 'VD2 Bruit Base Absorption protocol' }));
    const bulb = await protocol.findByRole('button', { name: 'Flash Lamp' });
    await waitFor(() => expect(bulb).toHaveAttribute('aria-pressed', 'true'));
    expect(protocol.queryByRole('button', { name: 'Do Measurement' })).not.toBeInTheDocument();
    expect(protocol.getByRole('button', { name: 'Base' })).toBeEnabled();
    expect(protocol.getByRole('button', { name: 'Absorption' })).toBeEnabled();
    fireEvent.click(protocol.getByRole('button', { name: 'Bruit' }));
    await act(async () => { jest.advanceTimersByTime(250); });
    const dialog = screen.getByRole('dialog', { name: 'Bruit preparation' });
    expect(within(dialog).getByText(/Flashes stop automatically/)).toBeInTheDocument();
    fireEvent.click(within(dialog).getByRole('button', { name: 'Start (Space)' }));
    await waitFor(() => expect(global.fetch).toHaveBeenCalledWith(
      '/api/pump-probe-vd2/protocol/start', expect.objectContaining({ method: 'POST' })));
    await act(async () => { jest.advanceTimersByTime(1200); });
    expect(bulb).toBeDisabled();
    expect(bulb).toHaveAttribute('aria-pressed', 'false');
    status = 'completed';
    await act(async () => { jest.advanceTimersByTime(1200); });
    await waitFor(() => expect(bulb).toBeEnabled());
    fireEvent.click(bulb);
    await waitFor(() => expect(bulb).toHaveAttribute('aria-pressed', 'true'));
    expect(global.fetch.mock.calls.filter(([url, opts]) => url === lampUrl && opts?.method === 'POST')
      .map(([, opts]) => JSON.parse(opts.body))).toEqual([{ enabled: true }]);
    fireEvent.change(screen.getByRole('combobox', { name: 'Measurement rate' }), { target: { value: '10' } });
    expect(screen.getByRole('button', { name: 'Do Measurement' })).toBeInTheDocument();
  } finally {
    view.unmount();
    global.fetch = originalFetch;
    jest.useRealTimers();
  }
});

test.each([['Faraday is closed', 'closed'], ['Leave open', 'left_open']])(
  '%s keeps the 10 Hz workflow selected after the clock returns to 5 Hz and the page reloads', async (button, action) => {
    let measurement = { job_id: 'workflow', status: 'completed', close_faraday: true };
    global.fetch = jest.fn(async (url, options) => {
      let payload = { success: true };
      if (url.endsWith('/protocol/state')) {
        payload = { ...payload, status: 'idle', paired_available: true, paired_measurement: measurement };
      } else if (url.endsWith('/paired/measurement/acknowledge')) {
        expect(JSON.parse(options.body)).toEqual({ job_id: 'workflow', action });
        measurement = { ...measurement, close_faraday: false };
        payload.measurement = measurement;
      } else if (url.endsWith('/pump-probe-vd2/state')) {
        payload = { ...payload, connected: true, application_running: true, acquisition_status: 'idle',
          readout_backend: 'tango', coordinator: { state: 'ON', prepared: true }, values: { trigger_rate_hz: 5 } };
      }
      return { ok: true, json: async () => payload };
    });
    let view = render(<PumpProbeVD2 />);
    try {
      fireEvent.click(await screen.findByRole('button', { name: button }));
      await waitFor(() => expect(screen.queryByRole('dialog', { name: 'Close Faraday' })).not.toBeInTheDocument());
      expect(screen.getByLabelText('Measurement rate')).toHaveValue('10');
      expect(screen.getByRole('button', { name: 'Do Measurement' })).toBeVisible();
      view.unmount();
      measurement = { status: 'idle' };
      view = render(<PumpProbeVD2 />);
      expect(await screen.findByLabelText('Measurement rate')).toHaveValue('10');
      fireEvent.change(screen.getByLabelText('Measurement rate'), { target: { value: '5' } });
      expect(screen.getByLabelText('Measurement rate')).toHaveValue('5');
      view.unmount();
      view = render(<PumpProbeVD2 />);
      expect(await screen.findByLabelText('Measurement rate')).toHaveValue('5');
    } finally {
      view.unmount();
      global.fetch = originalFetch;
    }
  },
);

test('replacement links use the current project manifest rather than the older canonical H5',()=>{
  render(<Vd2PhaseProtocol {...protocolProps} protocol={{status:'completed',sample_folder:'C:\\test\\dark',
    his_path:'C:\\test\\dark\\.versions\\ABSORPTION\\2\\ABS.his',manifest_path:'C:\\test\\vd2-manifest.json',is_replacement:true}} />);
  const link=screen.getByRole('link',{name:'Run folder ↗'});
  expect(new URL(link.href).searchParams.get('manifest')).toBe('C:\\test\\vd2-manifest.json');
  fireEvent.contextMenu(link,{clientX:100,clientY:100});
  expect(new URL(screen.getByRole('menuitem',{name:'Open in Data Treatment'}).href).searchParams.get('manifest')).toBe('C:\\test\\vd2-manifest.json');
});

test('noise source offers only latest or per-sample Bruit and keeps provenance out of the control row', () => {
  const onChange = jest.fn();
  render(<Vd2PhaseProtocol {...protocolProps} onChange={onChange} protocol={{ status: 'idle' }}
    project={{ samples: [{ name: 'dark', bruit_reference: 'noise-identity' }],
      bruit_options: [{ id: 'noise-identity', sample: 'metadata_validation', completed_at: '2026-11-03' }] }} />);
  const source = screen.getByRole('combobox', { name: 'Noise Source' });
  expect(source).toHaveValue('latest');
  expect(within(source).getAllByRole('option').map(option => option.textContent)).toEqual([
    'Latest completed Bruit in project', 'Bruit for each sample',
  ]);
  expect(screen.queryByText(/Bruit: metadata_validation/)).not.toBeInTheDocument();
  fireEvent.change(source, { target: { value: 'none' } });
  expect(onChange).toHaveBeenCalledWith('reuseBruit', 'none');
});

test('per-sample noise cannot silently reuse a different samples Bruit', () => {
  const settings = { ...protocolProps.settings, reuseBruit: 'none' };
  const project = { samples: [{ name: 'dark', bruit_reference: 'noise-identity' }],
    bruit_options: [{ id: 'noise-identity', sample: 'another sample' }] };
  const view = render(<Vd2PhaseProtocol {...protocolProps} settings={settings} project={project} protocol={{ status: 'idle' }} />);
  expect(screen.getByRole('button', { name: 'Bruit', exact: true })).toBeEnabled();
  expect(screen.getByRole('button', { name: 'Base', exact: true })).toBeDisabled();
  expect(screen.getByRole('button', { name: 'Absorption', exact: true })).toBeDisabled();
  project.bruit_options = [{ id: 'noise-identity', sample: 'dark' }];
  view.rerender(<Vd2PhaseProtocol {...protocolProps} settings={settings} project={project} protocol={{ status: 'idle' }} />);
  expect(screen.getByRole('button', { name: 'Base', exact: true })).toBeEnabled();
  expect(screen.getByRole('button', { name: 'Absorption', exact: true })).toBeEnabled();
});

test.each(['acquiring', 'saving', 'processing'])('%s blocks a second phase', (status) => {
  render(<Vd2PhaseProtocol {...protocolProps} protocol={{ status, phase: 'BRUIT' }} />);
  expect(screen.getByRole('button', { name: 'Bruit' })).toBeDisabled();
  expect(screen.getByRole('button', { name: 'Absorption' })).toBeDisabled();
  expect(screen.getByLabelText('Sample name')).toBeDisabled();
  expect(screen.getByText(`BRUIT ${status}`)).toBeInTheDocument();
});

test('completed phase displays verified H5 and retained raw source', () => {
  render(<Vd2PhaseProtocol {...protocolProps} protocol={{ status: 'completed',
    his_path: 'C:\\test\\BRUIT.his', h5_path: 'C:\\test\\BRUIT.h5', frame_count: 10, source_his_retained: true }} />);
  expect(screen.getByText(/10 frames · Lossless H5 verified · HIS retained/)).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Base' })).toBeEnabled();
});

test('completed conversion shows only H5 after HIS retirement', () => {
  render(<Vd2PhaseProtocol {...protocolProps} protocol={{ status: 'completed',
    his_path: 'C:\\test\\BRUIT.his', h5_path: 'C:\\test\\BRUIT.h5', frame_count: 10, source_his_retained: false }} />);
  expect(screen.getByText(/10 frames · Lossless H5 verified · HIS removed/)).toBeInTheDocument();
  expect(screen.queryByText('C:\\test\\BRUIT.his')).not.toBeInTheDocument();
  expect(screen.getByText('C:\\test\\BRUIT.h5')).toBeInTheDocument();
});

test('exposure displays actual milliseconds and writes explicit units only after edit', () => {
  const apply = jest.fn();
  render(<EditableField field={{ key: 'live_exposure_time', label: 'Live exposure', type: 'number', duration: true, unit: 'ms' }} value="10 ms" onApply={apply} />);
  const input = screen.getByLabelText('Live exposure');
  expect(input).toHaveValue(10);
  fireEvent.blur(input);
  expect(apply).not.toHaveBeenCalled();
  fireEvent.focus(input);
  fireEvent.change(input, { target: { value: '20' } });
  fireEvent.blur(input);
  expect(apply).toHaveBeenCalledWith('live_exposure_time', '20 ms');
});

test('folder context menu carries selected run into Data Treatment', () => {
  render(<Vd2PhaseProtocol {...protocolProps} protocol={{ status: 'idle' }} />);
  fireEvent.contextMenu(screen.getByLabelText('Everest folder'), { clientX: 200, clientY: 200 });
  const link = screen.getByRole('menuitem', { name: 'Open in Data Treatment' });
  const url = new URL(link.getAttribute('href'), 'http://localhost');
  expect(url.searchParams.get('folder')).toBe('C:\\test\\dark');
  expect(url.searchParams.get('profile')).toBe('VD2');
});

test('time-range selector includes the operator-supplied 2 ms endpoint', () => {
  expect(TIME_RANGES).toContain('2 ms');
});

test('starting a HIS phase keeps fetching preview frames while native state is idle', async () => {
  jest.useFakeTimers();
  let acquiring = false;
  global.fetch = jest.fn(async url => {
    let payload = { success: true };
    if (url.includes('/protocol/folders?')) payload.folder = 'E:/DATA_VD2';
    if (url.endsWith('/protocol/start')) acquiring = true;
    if (url.endsWith('/protocol/start') || url.endsWith('/protocol/state')) {
      payload = { success: true, status: acquiring ? 'acquiring' : 'idle', phase: 'BRUIT' };
    } else if (url.endsWith('/protocol/plan')) {
      payload={success:true,conflict:false,choices:{record:{token:'reviewed',run_name:'test'}}};
    } else if (url.endsWith('/state') && !url.endsWith('/runtime/state')) {
      payload = { success: true, connected: true, application_running: true, remoteex_status: 'idle', values: {} };
    } else if (url.endsWith('/preview')) {
      payload = { success: true, frame_available: false, stream_state: acquiring ? 'acquiring' : 'last_frame' };
    }
    return { ok: true, json: async () => payload };
  });
  const view = render(<PumpProbeVD2 />);
  try {
    await waitFor(() => expect(screen.getByRole('button', { name: 'Live', exact: true })).toBeEnabled());
    fireEvent.doubleClick(screen.getByRole('button', { name: 'Bruit' }));
    await screen.findByText('Acquiring', { exact: true });
    const before = global.fetch.mock.calls.filter(([url]) => url.endsWith('/preview')).length;
    await act(async () => { jest.advanceTimersByTime(600); });
    expect(global.fetch.mock.calls.filter(([url]) => url.endsWith('/preview')).length).toBeGreaterThan(before);
    expect(screen.getByText('Acquiring', { exact: true })).toBeInTheDocument();
  } finally {
    view.unmount();
    global.fetch = originalFetch;
    jest.useRealTimers();
  }
});

test('native busy Live keeps preview polling when Tango cache says idle', async () => {
  jest.useFakeTimers();
  global.fetch = jest.fn(async url => {
    let payload = { success: true };
    if (url.endsWith('/state') && !url.endsWith('/runtime/state') && !url.endsWith('/protocol/state')) {
      payload = { success: true, state: 'ON', connected: true, application_running: true,
        cached_remoteex_status: 'idle', remoteex_status: 'busy', acquisition_status: 'busy',
        acquisition_mode: 'Live', values: {} };
    } else if (url.endsWith('/preview')) {
      payload = { success: true, frame_available: false, stream_state: 'last_frame' };
    }
    return { ok: true, json: async () => payload };
  });
  const view = render(<PumpProbeVD2 />);
  try {
    await screen.findByText('Acquiring', { exact: true });
    const before = global.fetch.mock.calls.filter(([url]) => url.endsWith('/preview')).length;
    await act(async () => { jest.advanceTimersByTime(1100); });
    expect(global.fetch.mock.calls.filter(([url]) => url.endsWith('/preview')).length).toBeGreaterThan(before);
    expect(global.fetch.mock.calls.filter(([url]) => url.endsWith('/live/rolling-average')).every(([, options]) => !options.method)).toBe(true);
  } finally {
    view.unmount();
    global.fetch = originalFetch;
    jest.useRealTimers();
  }
});

test.each(['Live', 'Alignment', 'Acquisition'])('%s toggles OD on the image and averages Burst pairs', async tab => {
  const request = '/preview?display=od&average=5&first_abs=1&span=50'
    + (tab === 'Alignment' ? '&alignment=1' : '');
  global.fetch = jest.fn(async url => {
    let payload = { success: true, status: 'idle' };
    if (url.endsWith('/pump-probe-vd2/state')) {
      payload = { ...payload, connected: true, application_running: true, acquisition_status: 'busy',
        readout_backend: 'tango', live_display_protocol: 2,
        coordinator: { state: 'RUNNING', live_display: { available: true, burst_first_frame: 1, burst_first_abs: true } },
        values: { time_range: '1 us', delay_burst_mode: 'On' } };
    } else if (url.includes('/preview')) {
      payload = { success: true, frame_available: false, stream_state: 'waiting_for_frame' };
    }
    return { ok: true, json: async () => payload };
  });
  const result = render(<PumpProbeVD2 />);
  try {
    fireEvent.click(screen.getByRole('tab', { name: tab, exact: true }));
    const display = await screen.findByRole('button', { name: 'Show OD map' });
    expect(display.closest('.vd2-image-stage').querySelector('canvas')).toBeInTheDocument();
    fireEvent.click(display);
    expect(display).toHaveAttribute('aria-pressed', 'true');
    if (tab !== 'Live') expect(screen.getByRole('heading', { name: /Live OD map/ })).toBeVisible();
    const phase = screen.getByRole('checkbox', {name:'First frame with electrons'});
    expect(phase).toBeChecked();
    expect(phase).toBeDisabled();
    expect(screen.queryByRole('checkbox', { name: 'Rolling average' })).not.toBeInTheDocument();
    const average = screen.getByRole('spinbutton', { name: 'Rolling average window' });
    expect(average).toHaveValue(1);
    fireEvent.change(average, { target: { value: '5' } });
    if (tab !== 'Alignment') expect(screen.getByLabelText('ROI tools')).toContainElement(average);
    await waitFor(() => expect(global.fetch.mock.calls.some(([url]) => url.endsWith(request))).toBe(true));
    fireEvent.click(display);
    expect(display).toHaveAttribute('aria-pressed', 'false');
  } finally {
    result.unmount();
    global.fetch = originalFetch;
  }
});

test.each([
  { configured: 5, liveRate: undefined, frames: 4 },
  { configured: 10, liveRate: undefined, frames: 8 },
  { configured: 10, liveRate: 5, frames: 4 },
  { configured: 5, liveRate: 10, frames: 8 },
  { configured: 10, liveRate: 10, source: 'Ext. rising', burst: 'Off', frames: 4 },
  { configured: 5, liveRate: 5, source: 'Ext. falling', burst: 'On', frames: 8 },
])('Live rolling average uses $frames frames ($configured Hz configured, readback $liveRate, Burst $burst)',
async ({ configured, liveRate, source, burst, frames }) => {
  global.fetch = jest.fn(async url => {
    let payload = { success: true, status: 'idle' };
    if (url.endsWith('/pump-probe-vd2/state')) {
      payload = { ...payload, connected: true, application_running: true, acquisition_status: 'busy',
        acquisition_mode: 'Live', readout_backend: 'tango', live_display_protocol: 3,
        coordinator: { state: 'RUNNING', live_display: { available: true } },
        values: { trigger_rate_hz: configured, delay_repetition_rate: liveRate,
          delay_trigger_mode: source, delay_burst_mode: burst } };
    } else if (url.includes('/preview')) {
      payload = { ...payload, frame_available: false, stream_state: 'waiting_for_frame' };
    }
    return { ok: true, json: async () => payload };
  });
  const result = render(<PumpProbeVD2 />);
  try {
    fireEvent.click(screen.getByRole('tab', { name: 'Live', exact: true }));
    const toolbar = within(screen.getByLabelText('ROI tools'));
    const average = await toolbar.findByRole('group', { name: 'Live rolling average' });
    expect(toolbar.getByRole('button', { name: 'Rectangle' }).nextElementSibling).toBe(average);
    const count = within(average).getByRole('spinbutton', { name: 'Rolling average window' });
    expect(within(average).queryByRole('checkbox')).not.toBeInTheDocument();
    expect(count).toHaveValue(1);
    expect(global.fetch.mock.calls.some(([url]) => url.includes('display=counts&average='))).toBe(false);
    fireEvent.change(count, { target: { value: '4' } });
    await waitFor(() => expect(global.fetch.mock.calls.some(([url]) =>
      url.includes(`/preview?display=counts&average=${frames}&`))).toBe(true));
    global.fetch.mockClear();
    fireEvent.change(count, { target: { value: '1' } });
    await waitFor(() => expect(global.fetch.mock.calls.some(([url]) =>
      url.includes('/preview') && !url.includes('display=counts&average='))).toBe(true));
  } finally {
    result.unmount();
    global.fetch = originalFetch;
  }
});

test.each(['1 us', '50 us'])('at 5 Hz and %s Optical Density counts pairs and requests Bruit', async timeRange => {
  const flash = timeRange === '1 us';
  const calls = [];
  let background = flash ? 'measure_flash' : 'block_light';
  global.fetch = jest.fn(async (url, options) => {
    let payload = { success: true, status: 'idle' };
    if (url.endsWith('/pump-probe-vd2/state')) {
      payload = { ...payload, connected: true, application_running: true, acquisition_status: 'busy',
        acquisition_mode: 'Live', readout_backend: 'tango', live_display_protocol: 3,
        coordinator: { state: 'RUNNING', live_display: { available: true, od: true } },
        values: { time_range: timeRange, trigger_rate_hz: 5, delay_burst_mode: 'Off' } };
    } else if (url.endsWith('/flash-lamp')) {
      payload.relay_requested = false;
    } else if (url.endsWith('/live/od-background')) {
      const request = JSON.parse(options.body);
      calls.push(request);
      background = flash || request.action === 'resume' ? 'ready' : 'restore_light';
    } else if (url.includes('/preview')) {
      payload = { success: true, frame_available: false, stream_state: 'display_unavailable',
        od_background: { key: 'settings', status: background, flash, can_measure: true } };
    }
    return { ok: true, json: async () => payload };
  });
  const result = render(<PumpProbeVD2 />);
  try {
    const display = await screen.findByRole('button', { name: 'Show OD map' });
    expect(display).toBeEnabled();
    fireEvent.click(display);
    const toolbar = within(screen.getByLabelText('ROI tools'));
    const average = toolbar.getByRole('spinbutton', { name: 'Rolling average window' });
    expect(toolbar.queryByRole('checkbox', { name: 'Rolling average' })).not.toBeInTheDocument();
    expect(average).toHaveValue(1);
    await waitFor(() => expect(global.fetch.mock.calls.some(([url]) =>
      url.includes('/preview?display=od&average=1&'))).toBe(true));
    fireEvent.change(average, { target: { value: '2' } });
    fireEvent.change(screen.getByRole('combobox', { name: 'OD calculation method' }), { target: { value: 'spectral' } });
    const dialog = within(screen.getByRole('dialog', { name: 'Spectral reference on water' }));
    expect(dialog.getByText(/There is no fixed reference/)).toBeVisible();
    fireEvent.click(dialog.getByRole('button', { name: 'Use default (first 30 rows)' }));
    await waitFor(() => expect(global.fetch.mock.calls.some(([url]) =>
      url.includes('/preview?display=od&average=2') && url.includes('od_method=spectral'))).toBe(true));
    if (!flash) {
      expect(calls).toEqual([]);
      fireEvent.click(await screen.findByRole('button', { name: 'Light is blocked' }));
      fireEvent.click(await screen.findByRole('button', { name: 'Light is restored' }));
    }
    await screen.findByRole('button', { name: 'Remeasure background' });
    expect(calls.map(call => call.action)).toEqual(flash ? ['measure'] : ['measure', 'resume']);
    expect(calls[0].light_blocked).toBe(!flash);

    global.fetch.mockClear();
    fireEvent.change(average, { target: { value: '1' } });
    await waitFor(() => expect(global.fetch.mock.calls.some(([url]) =>
      url.includes('/preview?display=od&average=1&') && url.includes('od_method=spectral'))).toBe(true));
    const method = screen.getByRole('combobox', { name: 'OD calculation method' });
    fireEvent.change(method, { target: { value: 'mean' } });
    fireEvent.change(method, { target: { value: 'spectral' } });
    const referenceSetup = screen.getByRole('dialog', { name: 'Spectral reference on water' });
    expect(display).toHaveAttribute('aria-pressed', 'true');
    fireEvent.click(within(referenceSetup).getByRole('button', { name: 'Cancel' }));
    expect(referenceSetup).not.toBeInTheDocument();
    expect(display).toHaveAttribute('aria-pressed', 'false');
    expect(display).toHaveTextContent('Photons');
  } finally {
    result.unmount();
    global.fetch = originalFetch;
  }
});

test('OD rectangle plots calibrated spectrum and kinetics only for the matching server ROI', () => {
  const roi = { id: 'roi-1', type: 'rectangle', x0: 0, x1: 1, y0: 0, y1: 1 };
  const preview = { width: 2, height: 2, display_mode: 'od',
    calibration: { wavelengths: [540, 550], timedelays: [0, 0.1], time_unit: 'us' },
    od_profiles: { bounds: [0, 1, 0, 1], spectrum: [-52, 75], kinetics: [4, 19] } };
  const view = render(<RoiProfiles preview={preview} rois={[roi]} calibratedAxes odView />);
  expect(screen.getByRole('region', { name: 'Spectrum' })).toHaveTextContent('-52.0');
  expect(screen.getByRole('region', { name: 'Spectrum' })).toHaveTextContent('75.0 mOD');
  expect(screen.getByRole('img', { name: 'Spectrum dynamic profile' })).toHaveTextContent('Wavelength, nm');
  expect(screen.getByRole('img', { name: 'Kinetics dynamic profile' })).toHaveTextContent('Time, us');
  view.rerender(<RoiProfiles preview={preview} rois={[{ ...roi, y0: 1 }]} calibratedAxes odView />);
  expect(screen.queryByRole('img', { name: 'Kinetics dynamic profile' })).not.toBeInTheDocument();
});

test('draws a Live rectangle and shows calibrated kinetics and spectrum underneath', async () => {
  const width = 12;
  const height = 12;
  const calibration = { width, height, time_unit: 'us',
    wavelengths: Array.from({ length: width }, (_, index) => 400 + index * 2.5),
    timedelays: Array.from({ length: height }, (_, index) => index / 10) };
  const canvas = jest.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue({
    createImageData: () => ({ data: new Uint8ClampedArray(width * height * 4) }), putImageData: jest.fn(),
  });
  global.fetch = jest.fn(async url => {
    let payload = { success: true };
    if (url.endsWith('/protocol/state')) payload = { ...payload, status: 'idle' };
    if (url.endsWith('/pump-probe-vd2/state')) payload = { ...payload, connected: true, application_running: true,
      acquisition_status: 'busy', acquisition_mode: 'Live', values: {} };
    if (url.endsWith('/preview')) payload = { ...payload, frame_available: true, width, height, calibration,
      calibration_key: 'axes', minimum: 0, maximum: 255, stream_state: 'acquiring',
      received_at: new Date().toISOString(), pixels_b64: window.btoa('0'.repeat(width * height)) };
    return { ok: true, headers: { get: () => new Date().toUTCString() }, json: async () => payload };
  });
  const result = render(<PumpProbeVD2 />);
  try {
    fireEvent.click(screen.getByRole('tab', { name: 'Live', exact: true }));
    fireEvent.click(screen.getByRole('button', { name: 'Rectangle', exact: true }));
    const preview = screen.getByRole('region', { name: 'Live streak-camera preview' });
    await waitFor(() => expect(preview.querySelector('.vd2-roi-overlay')).toBeInTheDocument());
    const overlay = preview.querySelector('.vd2-roi-overlay');
    overlay.getBoundingClientRect = () => ({ left: 0, top: 0, width: 120, height: 120 });
    overlay.setPointerCapture = jest.fn();
    const point = (type, x, y) => new MouseEvent(type, { bubbles: true, button: 0, clientX: x, clientY: y });
    fireEvent(overlay, point('pointerdown', 20, 20));
    fireEvent(overlay, point('pointerup', 80, 90));
    const profiles = screen.getByRole('region', { name: 'Live ROI profiles' });
    expect(within(profiles).getByRole('img', { name: 'Spectrum dynamic profile' })).toHaveTextContent('Wavelength, nm');
    expect(within(profiles).getByRole('img', { name: 'Kinetics dynamic profile' })).toHaveTextContent('Time, us');
    expect(preview.nextElementSibling).toBe(profiles);
    fireEvent.click(within(preview).getByRole('button', { name: 'Clear' }));
    expect(within(profiles).queryByRole('img', { name: 'Kinetics dynamic profile' })).not.toBeInTheDocument();
    expect(global.fetch.mock.calls.some(([, options]) => options?.method === 'POST')).toBe(false);
  } finally {
    result.unmount();
    canvas.mockRestore();
    global.fetch = originalFetch;
  }
});

test('switching to OD offers automatic setup and waits for Prepare VD2 before moving', async () => {
  let prepared = false;
  global.fetch = jest.fn(async url => {
    let payload = { success: true };
    if (url.endsWith('/protocol/state')) payload = { ...payload, status: 'idle', paired_available: true };
    if (url.endsWith('/pump-probe-vd2/state') || url.endsWith('/pump-probe-vd2/refresh')) {
      payload = { ...payload, connected: true, application_running: true,
        acquisition_status: 'idle', readout_backend: 'tango', live_display_protocol: 3, spectral_reference_protocol: 3,
        coordinator: { state: 'ON', prepared, live_display: { available: true } },
        values: { wavelength_nm: 525, grating_index: 1, time_range: '1 us', delay_a: 1, delay_e: 2, trigger_rate_hz: 5 } };
    }
    return { ok: true, json: async () => payload };
  });
  const result = render(<PumpProbeVD2 />);
  try {
    const toggle = await screen.findByRole('button', { name: 'Show OD map' });
    fireEvent.click(toggle);
    const prompt = within(screen.getByRole('dialog', { name: 'Spectral reference on water' }));
    expect(prompt.queryByRole('button', { name: 'Use average ABS/BASE' })).not.toBeInTheDocument();
    expect(prompt.getByRole('button', { name: 'Use default (first 30 rows)' })).toBeVisible();
    expect(prompt.queryByRole('button', { name: 'Select manually' })).not.toBeInTheDocument();
    fireEvent.keyDown(prompt.getByRole('button', { name: 'Use default (first 30 rows)' }), { key: 'Escape' });
    expect(screen.queryByRole('dialog', { name: 'Spectral reference on water' })).not.toBeInTheDocument();
    expect(toggle).toHaveAttribute('aria-pressed', 'false');
    fireEvent.contextMenu(toggle);
    const menu = within(screen.getByRole('menu', { name: 'OD calculation method' }));
    expect(menu.getByRole('menuitemradio', { name: 'Spectral correction ABS/BASE' })).toHaveAttribute('aria-checked', 'true');
    fireEvent.click(menu.getByRole('menuitemradio', { name: 'Average ABS/BASE' }));
    expect(toggle).toHaveAttribute('aria-pressed', 'true');
    expect(screen.queryByRole('dialog', { name: 'Spectral reference on water' })).not.toBeInTheDocument();
    fireEvent.click(toggle);
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute('aria-pressed', 'true');
    expect(screen.queryByRole('dialog', { name: 'Spectral reference on water' })).not.toBeInTheDocument();
    fireEvent.keyDown(toggle, { key: 'F10', shiftKey: true });
    fireEvent.click(screen.getByRole('menuitemradio', { name: 'Spectral correction ABS/BASE' }));
    fireEvent.click(screen.getByRole('button', { name: 'Find automatically on water' }));
    const setup = within(screen.getByRole('dialog', { name: 'Water position' }));
    expect(setup.getByRole('link', { name: 'Prepare VD2' })).toHaveAttribute('href', '/experiment-preparation?experiment=VD2');
    expect(toggle).toHaveAttribute('aria-pressed', 'false');
    const action = setup.getByRole('button', { name: 'Faraday closed · Move to water' });
    expect(action).toBeDisabled();
    expect(global.fetch.mock.calls.some(([, options]) => options?.method === 'POST')).toBe(false);

    fireEvent.change(setup.getByLabelText('Water position (mm)'), { target: { value: '4.5' } });
    expect(action).toBeDisabled();
    prepared = true;
    fireEvent.click(screen.getByRole('button', { name: 'Refresh', exact: true }));
    await waitFor(() => expect(action).toBeEnabled());
    expect(setup.getByLabelText('Water position (mm)')).toHaveValue(4.5);
  } finally {
    result.unmount();
    global.fetch = originalFetch;
  }
});

test('the 10 Hz Project and sample panel folds independently of acquisition and the reference strip', async () => {
  global.fetch = jest.fn(async url => {
    let payload = { success: true };
    if (url.endsWith('/protocol/state')) payload = { ...payload, status: 'idle', paired_available: true };
    if (url.endsWith('/pump-probe-vd2/state')) payload = { ...payload, connected: true, application_running: true,
      acquisition_status: 'idle', readout_backend: 'tango', live_display_protocol: 3, spectral_reference_protocol: 3,
      coordinator: { state: 'ON', prepared: true, live_display: { available: true } },
      values: { wavelength_nm: 525, grating_index: 1, time_range: '1 us', delay_a: 1, delay_e: 2, trigger_rate_hz: 10 } };
    else if (url.endsWith('/preview')) payload = { ...payload, stream_state: 'no_valid_image', frame_available: false };
    return { ok: true, json: async () => payload };
  });
  const result = render(<PumpProbeVD2 />);
  try {
    const toggle = await screen.findByRole('button', { name: 'Project and sample' });
    const sample = screen.getByLabelText('Sample name');
    fireEvent.change(sample, { target: { value: 'sample-a' } });
    expect(sample).toBeVisible();
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    expect(sample).not.toBeVisible();
    expect(screen.getByRole('button', { name: 'Do Measurement' })).toBeVisible();
    expect(screen.getByLabelText('Measurement rate')).toHaveValue('10');

    const reference = within(screen.getByRole('region', { name: 'Spectral reference' }));
    const automatic = reference.getByRole('button', { name: 'Find reference automatically' });
    const manual = reference.getByRole('button', { name: 'Manual reference' });
    expect(automatic.closest('.vd2-reference-row')).toBe(manual.closest('.vd2-reference-row'));
    fireEvent.click(manual);
    expect(reference.getByRole('spinbutton', { name: 'End row (exclusive)' })).toBeVisible();

    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute('aria-expanded', 'true');
    expect(sample).toBeVisible();
    expect(sample).toHaveValue('sample-a');
  } finally {
    result.unmount();
    global.fetch = originalFetch;
  }
});

test.each([true,false])('Alignment sends gain and A/E edits once, Live=%s', live => {
  const onApply = jest.fn();
  render(<VD2LiveSettings alignment directTango onApply={onApply} live={live}
    values={{streak_mode:'Operate',operating_mcp_gain:10,operating_mcp_gain_max:63,mcp_gain:0,
      delay_a:0.0021887,delay_e:0.00220749}} />);
  const gain = screen.getByRole('spinbutton',{name:'II-Gain'});
  expect(gain).toHaveValue(10);
  expect(gain).toBeEnabled();
  act(()=>gain.focus());
  fireEvent.change(gain,{target:{value:'19'}});
  fireEvent.keyDown(gain,{key:'Escape'});
  expect(onApply).not.toHaveBeenCalled();
  for (const [label,text] of [['II-Gain','11'],['Delay A','2188.75'],['Delay E','2207.50']]) {
    const field=screen.getByRole('spinbutton',{name:label});
    act(()=>field.focus());
    fireEvent.change(field,{target:{value:text}});
    fireEvent.keyDown(field,{key:'Enter'});
  }
  expect(onApply.mock.calls).toEqual([['mcp_gain','11'],['delay_a','0.00218875'],['delay_e','0.0022075']]);
  expect(screen.queryByLabelText('Delay G')).toBeNull();
});

test('parked VD2 gain uses the requested operating value and respects explicit locks',()=>{
  const onApply=jest.fn();
  const panel=extra=><VD2LiveSettings paired directTango onApply={onApply} values={{
    operating_mcp_gain:10, mcp_gain:0, idle_gain_available:true, ...extra
  }} />;
  const view=render(panel({}));
  const field=()=>screen.getByRole('spinbutton',{name:'II-Gain'});
  expect(field()).toBeEnabled();
  expect(field()).toHaveValue(10);
  act(()=>field().focus());
  fireEvent.change(field(),{target:{value:'12'}});
  fireEvent.keyDown(field(),{key:'Enter'});
  expect(onApply).toHaveBeenCalledWith('mcp_gain','12');
  for(const lock of [{operating_mcp_gain_max:0},{idle_gain_available:false},{camera_backend:'lima'}]){
    view.rerender(panel(lock));
    expect(field()).toBeDisabled();
  }
  view.rerender(panel({operating_mcp_gain_max:63}));
  act(()=>field().focus());
  fireEvent.change(field(),{target:{value:'64'}});
  fireEvent.keyDown(field(),{key:'Enter'});
  expect(onApply).toHaveBeenCalledTimes(1);
});
