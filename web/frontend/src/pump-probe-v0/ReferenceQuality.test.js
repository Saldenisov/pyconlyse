import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import ReferenceQuality, { cosineDistance, referencePair } from './ReferenceQuality';
import { pumpProbeRequest } from './shared';

jest.mock('./shared', () => ({ pumpProbeRequest: jest.fn() }));

const wavelengths = [350, 380, 450, 600, 690, 710];
const spectra = {
  reference: [10, 30, 50, 70, 90, 10],
  signal: [10, 20, 30, 40, 50, 10],
  background: [10, 10, 10, 10, 10, 10],
  background_available: true,
  sample_detector: {},
};

test('cosine compares only the illuminated, dark-corrected reference band', () => {
  const pair = referencePair(wavelengths, spectra);
  expect(cosineDistance(pair, 380, 700)).toBeCloseTo(0, 12);
  expect(cosineDistance(pair, 695, 720)).toBeNull();
  expect(referencePair(wavelengths, { ...spectra, background_available: false })).toBeNull();
});

test('XGBoost receives only the corrected reference pair and shows the threshold result', async () => {
  pumpProbeRequest.mockResolvedValue({ predicted_noise_mod: 6.4 });
  render(<ReferenceQuality open wavelengths={wavelengths} spectra={spectra} />);
  expect(screen.getByRole('status')).toHaveTextContent(/^Pass ·/);
  expect(pumpProbeRequest).not.toHaveBeenCalled();

  fireEvent.change(screen.getByLabelText('Method'), { target: { value: 'xgboost' } });
  await screen.findByText('Fail · 6.40 mOD predicted SD');
  expect(pumpProbeRequest).toHaveBeenCalledWith('/quality/predict', expect.objectContaining({
    method: 'POST',
    body: JSON.stringify({ wavelengths, without_electrons: [0, 20, 40, 60, 80, 0], with_electrons: [0, 10, 20, 30, 40, 0], method: 'xgboost' }),
  }));
  fireEvent.change(screen.getByLabelText('Max predicted SD (mOD)'), { target: { value: '7' } });
  expect(screen.getByText('Pass · 6.40 mOD predicted SD')).toBeTruthy();
  expect(pumpProbeRequest).toHaveBeenCalledTimes(1);
});

test('logistic uses the validated probability cutoff and allows an operator override', async () => {
  pumpProbeRequest.mockClear();
  pumpProbeRequest.mockResolvedValue({ probability: 0.62, target_mod: 5, accept_probability: 0.55 });
  render(<ReferenceQuality open wavelengths={wavelengths} spectra={spectra} />);
  fireEvent.change(screen.getByLabelText('Method'), { target: { value: 'logistic' } });
  await screen.findByText('Pass · 62% for SD ≤ 5 mOD');
  fireEvent.change(screen.getByLabelText('Min probability (%)'), { target: { value: '70' } });
  expect(screen.getByText('Fail · 62% for SD ≤ 5 mOD')).toBeTruthy();
  expect(pumpProbeRequest).toHaveBeenCalledTimes(1);
});
