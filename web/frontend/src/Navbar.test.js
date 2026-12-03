import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import Navbar from './Navbar';

const originalFetch = global.fetch;
const originalLocation = Object.getOwnPropertyDescriptor(window, 'location');

function showNavbar() {
  render(
    <MemoryRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
      <Navbar />
    </MemoryRouter>
  );
}

afterEach(() => {
  global.fetch = originalFetch;
  Object.defineProperty(window, 'location', originalLocation);
});

test('links to the signed-in account and signs out from Home', async () => {
  const replace = jest.fn();
  Object.defineProperty(window, 'location', { configurable: true, value: { replace } });
  global.fetch = jest.fn()
    .mockResolvedValueOnce({
      ok: true,
      json: async () => ({
        authenticated: true, username: 'Saldenisov', account_url: '/account/password',
      }),
    })
    .mockResolvedValueOnce({ ok: true });

  showNavbar();

  expect(await screen.findByRole('link', { name: 'Account: Saldenisov' }))
    .toHaveAttribute('href', '/account/password');
  for (const name of ['Dashboard', 'Settings', 'Device Clients']) {
    expect(screen.queryByRole('link', { name })).not.toBeInTheDocument();
  }
  fireEvent.click(screen.getByRole('button', { name: 'Sign out' }));
  await waitFor(() => expect(replace).toHaveBeenCalledWith('/login'));
  expect(global.fetch).toHaveBeenCalledWith('/api/logout', { method: 'POST' });
});
