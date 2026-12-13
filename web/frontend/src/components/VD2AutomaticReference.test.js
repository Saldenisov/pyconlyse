import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { useState } from 'react';
import { fetchVd2 } from '../PumpProbeVD2.API_BASE';
import VD2AutomaticReference from './VD2AutomaticReference';

jest.mock('../PumpProbeVD2.API_BASE', () => ({ API_BASE: '/vd2', fetchVd2: jest.fn() }));

test.each([[true, 0, true], [false, 4.5, true], [true, 0, false], [false, 4.5, false]])(
  'finds the water reference and returns to the sample (zero: %s, mm: %s, start capture: %s)', async (atZero, water, startCapture) => {
  const onReference = jest.fn();
  const onMeasurement = jest.fn();
  const onLive = jest.fn();
  const expectedBand = { center_nm: 587, half_width_nm: 127, monitor_start: 5, monitor_rows: 51 };
  onReference.mockReturnValue(expectedBand);
  const pulse = { arrival_us: 0.53, wavelength_min_nm: 460, wavelength_max_nm: 714 };
  const result = { success: true, key: 'calibrated', start: 5, stop: 51, ...pulse };
  fetchVd2.mockClear();
  fetchVd2.mockResolvedValueOnce({ ok: true, json: async () => ({ success: true,
    owis_sample: { state: 'ON', axis_state: 'ON', position_mm: 13 } }) })
    .mockResolvedValueOnce({ ok: true, json: async () => ({ success: true, position_mm: water }) })
    .mockResolvedValueOnce({ ok: true, json: async () => ({ success: true, token: 'run' }) })
    .mockResolvedValueOnce({ ok: true, json: async () => ({ success: true, ...pulse }) })
    .mockResolvedValueOnce({ ok: true, json: async () => result })
    .mockResolvedValueOnce({ ok: true, json: async () => ({ success: true, position_mm: 13 }) });
  if (startCapture) fetchVd2.mockResolvedValueOnce({ ok: true, json: async () => ({ success: true, measurement: { job_id: 'pair' } }) });
  function Setup() {
    const [run, setRun] = useState(null);
    return <VD2AutomaticReference run={run} setRun={setRun} referenceKey="calibrated"
      referenceContext="context" canMeasure live={startCapture} onLive={onLive} continuous waterAtZero={atZero} onWaterAtZero={() => {}}
      onBegin={() => setRun({ stage: 'position', context: 'context', waterPosition: atZero ? '0' : '',
        fromDisplay: !startCapture,
        measurementDraft: startCapture ? { sample_name: 'sample', band: { precision_axis: 'kinetics' } } : null })}
      onReference={onReference} onMeasurement={onMeasurement} />;
  }
  render(<Setup />);

  fireEvent.click(screen.getByRole('button', { name: 'Find reference automatically' }));
  expect(fetchVd2).not.toHaveBeenCalled();
  const positionDialogs = screen.queryAllByRole('dialog', { name: 'Water position' });
  expect(positionDialogs).toHaveLength(atZero && startCapture ? 0 : 1);
  positionDialogs.forEach(dialog => expect(dialog).toBeVisible());
  if (!atZero) {
    fireEvent.change(screen.getByLabelText('Water position (mm)'), { target: { value: '4.5' } });
  }
  fireEvent.click(screen.getByRole('button', { name: 'Faraday closed · Move to water' }));
  fireEvent.click(await screen.findByRole('button', { name: 'Probe blocked · Faraday closed' }));
  expect(onLive).toHaveBeenCalledTimes(startCapture ? 0 : 1);
  expect(screen.queryByRole('button', { name: 'Start Live on water' })).not.toBeInTheDocument();
  const beam = await screen.findByRole('button', { name: 'Faraday open · Probe blocked' });
  expect(fetchVd2).toHaveBeenCalledTimes(3);
  fireEvent.click(beam);
  const finish = await screen.findByRole('button', { name: 'Faraday closed · Probe restored' });
  expect(screen.getByText(/460.0–714.0 nm/)).toBeInTheDocument();
  expect(fetchVd2).toHaveBeenCalledTimes(4);
  fireEvent.click(finish);
  await waitFor(() => expect(onReference).toHaveBeenCalledWith(result));
  await screen.findByRole('button', { name: 'Find reference automatically' });
  expect(onMeasurement.mock.calls).toEqual(startCapture ? [[undefined, { job_id: 'pair' }]] : []);
  const calls = fetchVd2.mock.calls.slice(1).map(([url, request]) => [url, JSON.parse(request.body)]);
  expect(calls[0]).toEqual(['/vd2/spectral-reference/sample-position', { target_mm: water, expected_mm: 13, faraday_closed: true }]);
  expect(calls.slice(1, 4).map(([, request]) => [request.action, request.water_mm])).toEqual(
    [['dark', water], ['beam', water], ['finish', water]],
  );
  expect(calls[4]).toEqual(['/vd2/spectral-reference/sample-position', { target_mm: 13, expected_mm: water, faraday_closed: true }]);
  expect(calls.slice(5)).toEqual(startCapture ? [['/vd2/paired/measurement/start', { sample_name: 'sample',
    band: { ...expectedBand, precision_axis: 'kinetics' }, reference_calibration_key: 'calibrated' }]] : []);
});
