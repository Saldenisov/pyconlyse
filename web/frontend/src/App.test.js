import { fireEvent, render, screen, within } from '@testing-library/react';
import App from './App';

const previousFetch = global.fetch;
beforeEach(() => {
  global.fetch = jest.fn(async () => ({ ok: false }));
});
afterEach(() => {
  global.fetch = previousFetch;
});

test('renders the PyConlyse home page', () => {
  render(<App />);
  expect(
    screen.getByRole('heading', { name: /welcome to pyconlyse/i })
  ).toBeInTheDocument();
  expect(screen.queryByLabelText('Hardware approval')).not.toBeInTheDocument();
});

test('Help follows Prepare Experiment and lists VD2 before V0', async () => {
  const originalPath = window.location.pathname;
  try {
    render(<App />);
    const navigation = within(screen.getByRole('navigation', { name: 'Main navigation' }));
    const help = navigation.getByRole('link', { name: 'Help' });
    const prepare = navigation.getByRole('link', { name: 'Prepare Experiment' });
    const links = navigation.getAllByRole('link');
    expect(links[links.indexOf(prepare) + 1]).toBe(help);
    fireEvent.click(help);

    const guide = within(await screen.findByRole('main'));
    expect(guide.getByRole('heading', { name: 'Pyconlyse Web help' })).toBeVisible();
    expect(guide.getAllByRole('heading', { level: 2, name: /^Pump-Probe / }).map(heading => heading.textContent))
      .toEqual(['Pump-Probe VD2', 'Pump-Probe V0']);
    expect(guide.getByRole('link', { name: 'Prepare or unprepare VD2' }))
      .toHaveAttribute('href', '/experiment-preparation?experiment=VD2');
    expect(guide.getByRole('link', { name: 'Prepare or unprepare V0' }))
      .toHaveAttribute('href', '/experiment-preparation?experiment=V0');
    expect(guide.getByRole('img', { name: /^VD2 return-to dialog/ })).toBeVisible();
    const example = within(guide.getByRole('group', { name: 'Preparation status' }));
    fireEvent.click(example.getByRole('button', { name: 'Ready' }));
    expect(guide.getByText('Stages completed: 3 / 3')).toBeVisible();
    fireEvent.click(example.getByRole('button', { name: 'Check failed' }));
    expect(guide.getByText('Kymera did not confirm its shutter state.')).toBeVisible();
  } finally {
    window.history.replaceState(null, '', originalPath);
  }
});
