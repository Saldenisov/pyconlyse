import React from 'react';
import { render, screen, within } from '@testing-library/react';
import { fetchWithHardwareApproval } from './api/csrfRequest';
import ZaberStagePage from './ZaberStagePage';

jest.mock('./api/csrfRequest', () => ({ fetchWithHardwareApproval: jest.fn() }));

const originalFetch = global.fetch;

afterEach(() => {
  global.fetch = originalFetch;
  jest.clearAllMocks();
});

test('the standalone page presents the Zaber mirror readback and omits the OWIS sample stage', async () => {
  global.fetch = jest.fn().mockResolvedValue({
    ok: true,
    json: async () => ({
      success: true,
      zaber_mirror: { state: 'ON', position_mm: 0.02, minimum_mm: 0, maximum_mm: 50.8 },
      owis_sample: { state: 'ON', axis_state: 'ON', axis: 2, position_mm: 36 },
    }),
  });
  render(<ZaberStagePage />);

  const page = within(screen.getByRole('main'));
  expect(page.getByRole('heading', { name: 'Zaber stage control' })).toBeVisible();
  expect(page.getByText('VD2 source-selection mirror on Elysium2. Commands and positions use millimetres.')).toBeVisible();

  const mirror = within(page.getByRole('region', { name: 'Zaber mirror translation stage' }));
  expect(await mirror.findByText('0.0200 mm')).toBeVisible();
  expect(mirror.getByRole('button', { name: /Flash lamp/ })).toHaveAttribute('aria-pressed', 'true');
  expect(mirror.getByRole('button', { name: /Continuous lamp/ })).toHaveAttribute('aria-pressed', 'false');
  expect(page.queryByRole('region', { name: 'OWIS sample translation stage' })).not.toBeInTheDocument();
  expect(global.fetch).toHaveBeenCalledWith('/api/pump-probe-vd2/stages/state', { credentials: 'include' });
  expect(fetchWithHardwareApproval).not.toHaveBeenCalled();
});
