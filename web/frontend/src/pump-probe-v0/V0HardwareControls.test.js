import React, { useState } from 'react';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import V0HardwareControls from './V0HardwareControls';

jest.mock('../api/csrfRequest', () => ({
  fetchWithHardwareApproval: (...args) => global.fetch(...args),
}));

test('exposes an armed Newton, pauses it for track and Shamrock changes, and mounts Keysight', async () => {
  const camera = {
    state: 'RUNNING', isgrabbing: true, temperature_current: -50,
    temperature_target: -50, temperature_status: 'stabilized', cooler_on: true, track_count: 2,
  };
  const shamrock = { state: 'ON', wavelength_nm: 450, grating: 1, gratings_number: 3 };
  const pause = jest.fn();
  const originalFetch = global.fetch;
  const respond = payload => ({ ok: true, json: async () => ({ success: true, ...payload }) });
  global.fetch = jest.fn(async (url, options) => {
    const path = decodeURIComponent(url);
    if (path.endsWith('/andor_ccd1/info') || /ANDOR_CCD1\/info$/.test(path)) {
      return respond({ camera_info: { ...camera } });
    }
    if (path.endsWith('ANDOR_CCD1/grabbing')) {
      camera.state = 'ON';
      camera.isgrabbing = false;
      return respond({});
    }
    if (path.includes('/ANDOR_CCD1/attribute/')) {
      const field = path.split('/').pop();
      camera[field] = JSON.parse(options.body).value;
      return respond({ value: camera[field] });
    }
    if (path.endsWith('ANDOR_SHAMROCK1/info')) return respond({ spectrograph_info: { ...shamrock } });
    if (path.endsWith('ANDOR_SHAMROCK1/parameters')) {
      const updates = JSON.parse(options.body);
      Object.assign(shamrock, updates);
      return respond({ results: Object.fromEntries(Object.keys(updates).map(name => [name, { success: true }])) });
    }
    if (path.endsWith('/pdu/outputs')) return respond({ state: 'ON', outputs: [
      { id: 1, name: 'Supply', state: 1 },
      { id: 2, name: 'Auxiliary', state: 0 },
    ] });
    if (path.endsWith('/summary')) return respond({ device_info: { state: 'ON' } });
    return respond({});
  });
  function Hardware() {
    const [realTime, setRealTime] = useState(true);
    return <V0HardwareControls realTime={realTime} stopRealTime={async () => {
      pause();
      setRealTime(false);
    }} />;
  }
  try {
    render(<Hardware />);
    const cooler = await screen.findByRole('button', { name: 'Cooler on' });
    const power = screen.getByRole('region', { name: 'Power distribution' });
    const outlet = await within(power).findByRole('checkbox', { name: 'PDU V0 output 2 Auxiliary' });
    expect(outlet).not.toBeChecked();
    expect(within(outlet.closest('label')).getByText('OFF')).toHaveClass('vd2-pdu-output-state');
    expect(within(screen.getByRole('region', { name: 'Detection' })).getByRole('button', { name: 'Cooler on' })).toBe(cooler);
    const synchronization = screen.getByRole('region', { name: 'Synchronization' });
    expect(within(synchronization).getByRole('region', { name: 'DG645 controls' })).toBeVisible();
    expect(within(synchronization).getByRole('region', { name: 'Keysight 33509B controls' })).toBeVisible();
    expect(screen.getByLabelText('Tracks')).toBeDisabled();
    expect(await screen.findByLabelText('Grating')).toBeDisabled();
    fireEvent.click(cooler);
    expect(await screen.findByRole('button', { name: 'Cooler off' })).toHaveAttribute('aria-pressed', 'false');
    const temperature = screen.getByLabelText('Setpoint (°C)');
    fireEvent.change(temperature, { target: { value: '-48' } });
    fireEvent.blur(temperature);
    await waitFor(() => expect(camera.temperature_target).toBe(-48));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Stop', exact: true })).toBeEnabled());
    fireEvent.click(screen.getByRole('button', { name: 'Stop', exact: true }));
    await waitFor(() => expect(screen.getByLabelText('Tracks')).toBeEnabled());
    expect(pause).toHaveBeenCalledTimes(1);
    const tracks = screen.getByLabelText('Tracks');
    fireEvent.change(tracks, { target: { value: '3' } });
    fireEvent.blur(tracks);
    await waitFor(() => expect(camera.track_count).toBe(3));
    const grating = screen.getByLabelText('Grating');
    expect(within(grating).getByRole('option', { name: '2' })).toBeInTheDocument();
    fireEvent.change(grating, { target: { value: '2' } });
    await waitFor(() => expect(shamrock.grating).toBe(2));
    await waitFor(() => expect(screen.getByLabelText('Center wavelength (nm)')).toBeEnabled());
    const wavelength = screen.getByLabelText('Center wavelength (nm)');
    fireEvent.change(wavelength, { target: { value: '560' } });
    fireEvent.blur(wavelength);
    await waitFor(() => expect(shamrock.wavelength_nm).toBe(560));
  } finally {
    global.fetch = originalFetch;
  }
});
