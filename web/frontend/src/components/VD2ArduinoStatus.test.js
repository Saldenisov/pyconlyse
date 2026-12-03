import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import VD2ArduinoStatus from './VD2ArduinoStatus';

const API = '/api/pump-probe-vd2/arduino/status';
const reply = (mode, level) => ({
  ok: true,
  json: async () => ({ success: true, connected: true, configured: true, mode,
    input_d2: level, relay_requested: false }),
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
