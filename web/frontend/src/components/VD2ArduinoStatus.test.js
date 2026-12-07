import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import VD2ArduinoPage from '../VD2ArduinoPage';
import VD2ArduinoStatus from './VD2ArduinoStatus';

const API = '/api/pump-probe-vd2/arduino/status';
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
