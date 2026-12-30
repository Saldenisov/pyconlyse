import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import Navbar from './Navbar';

const originalFetch = global.fetch;
const originalLocation = Object.getOwnPropertyDescriptor(window, 'location');

function showNavbar(path = '/') {
  render(
    <MemoryRouter initialEntries={[path]} future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
      <Navbar />
    </MemoryRouter>
  );
}

test.each([
  ['/pump-probe-vd2', 'vd2-record'], ['/pump-probe-v0', 'v0-record'],
  ['/experiment-preparation', 'help-prepare'], ['/elyse', 'help-elyse'],
  ['/datatreatment', 'treatment-load'],
])('Help keeps the workspace open for %s', async (path, topic) => {
  global.fetch = jest.fn().mockResolvedValue({ ok: false });
  showNavbar(path);
  const help = screen.getByRole('link', { name: 'Help' });
  expect(help).toHaveAttribute('href', '/help#' + topic);
  expect(help).toHaveAttribute('target', '_blank');
  expect(help).toHaveAttribute('rel', 'noopener noreferrer');
});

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

  const open = await screen.findByRole('button', { name: 'Account: Saldenisov' });
  const dialog = document.querySelector('dialog');
  dialog.showModal = () => dialog.setAttribute('open','');
  dialog.close = () => dialog.removeAttribute('open');
  fireEvent.click(open);
  expect(await screen.findByRole('link', { name: 'Change password' }))
    .toHaveAttribute('href', '/account/password');
  expect(screen.getByRole('radio',{name:'New dark'})).toBeChecked();
  fireEvent.click(screen.getByRole('radio',{name:'New light'}));
  fireEvent.click(screen.getByRole('button',{name:'Apply'}));
  expect(localStorage.getItem('pyconlyse.appearance.v1.saldenisov')).toBe('light');
  expect(localStorage.getItem('pyconlyse.appearance.v1.jplarbre')).toBeNull();
  localStorage.removeItem('pyconlyse.appearance.v1.saldenisov');
  for (const name of ['Dashboard', 'Settings', 'Device Clients']) {
    expect(screen.queryByRole('link', { name })).not.toBeInTheDocument();
  }
  fireEvent.click(screen.getByRole('button', { name: 'Sign out' }));
  await waitFor(() => expect(replace).toHaveBeenCalledWith('/login'));
  expect(global.fetch).toHaveBeenCalledWith('/api/logout', { method: 'POST' });
});
