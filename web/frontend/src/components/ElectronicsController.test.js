import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { fetchWithHardwareApproval } from '../api/csrfRequest';
import ElectronicsController from './ElectronicsController';

jest.mock('../api/csrfRequest', () => ({ fetchWithHardwareApproval: jest.fn() }));

test('embedded DG645 controls switch burst independently and reload M8 readbacks', async () => {
  const originalFetch = global.fetch;
  const device = { name: 'manip/sync/DG645', class: 'DS_DG645' };
  const attributes = {
    trigger_source: 1, trigger_rate_hz: 5, burst_enabled: 1, burst_count: 3, burst_period_s: 0.05,
    delays_json: JSON.stringify({ A: '0,0.001', B: '2,0.000002' }),
  };
  const response = payload => Promise.resolve({ ok: true, json: async () => payload });
  global.fetch = jest.fn(url => {
    if (url.endsWith('/summary')) return response({ device_info: { state: 'ON' } });
    if (url.endsWith('/properties')) return response({});
    return response({ value: attributes[url.split('/').pop()] });
  });
  fetchWithHardwareApproval.mockImplementation((url, options) => {
    const body = JSON.parse(options.body);
    if (url.endsWith('/command/scpi_write')) {
      attributes.burst_enabled = 1;
      attributes.delays_json = JSON.stringify({ A: '0,0.002', B: '2,0.000003' });
      return response({ result: 'OK' });
    }
    if (url.endsWith('/command/set_delay')) return response({ result: '2,0.000004' });
    attributes[url.split('/').pop()] = body.value;
    return response({ value: body.value });
  });

  try {
    render(<ElectronicsController device={device} controlsOnly recallSlot={8} />);
    const burst = screen.getByRole('button', { name: 'Burst' });
    const output = screen.getByRole('button', { name: 'DG645 Output' });
    await waitFor(() => expect(burst).toHaveAttribute('aria-pressed', 'true'));
    fireEvent.click(burst);
    await waitFor(() => expect(burst).toHaveAttribute('aria-pressed', 'false'));
    expect(output).toHaveAttribute('aria-pressed', 'true');
    expect(fetchWithHardwareApproval.mock.calls[0][0].endsWith('/attribute/burst_enabled')).toBe(true);
    expect(JSON.parse(fetchWithHardwareApproval.mock.calls[0][1].body)).toEqual({ value: 0 });

    fireEvent.change(screen.getByLabelText('Channel'), { target: { value: 'B' } });
    expect(screen.getByLabelText('Reference')).toHaveValue('A');
    fireEvent.change(screen.getByLabelText('Delay (s)'), { target: { value: '0.000004' } });
    fireEvent.click(screen.getByRole('button', { name: 'Set delay' }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Recall M8' })).toBeEnabled());
    expect(fetchWithHardwareApproval.mock.calls[1][0].endsWith('/command/set_delay')).toBe(true);
    expect(JSON.parse(fetchWithHardwareApproval.mock.calls[1][1].body)).toEqual({ args: 'B,A,0.000004' });

    fireEvent.click(screen.getByRole('button', { name: 'Recall M8' }));
    await waitFor(() => expect(burst).toHaveAttribute('aria-pressed', 'true'));
    expect(fetchWithHardwareApproval.mock.calls[2][0].endsWith('/command/scpi_write')).toBe(true);
    expect(JSON.parse(fetchWithHardwareApproval.mock.calls[2][1].body)).toEqual({ args: '*RCL 8' });
    expect(screen.getByLabelText('Delay (s)')).toHaveValue(0.000003);

    fireEvent.click(output);
    await waitFor(() => expect(output).toHaveAttribute('aria-pressed', 'false'));
    expect(attributes.trigger_source).toBe(5);
    fireEvent.click(output);
    await waitFor(() => expect(output).toHaveAttribute('aria-pressed', 'true'));
    expect(attributes.trigger_source).toBe(1);
  } finally {
    global.fetch = originalFetch;
  }
});
