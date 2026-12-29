import { render, screen } from '@testing-library/react';
import App from './App';

const mockLoad = jest.fn();
jest.mock('./Navbar', () => () => <nav>Navigation</nav>);
jest.mock('./Home', () => () => <main>Home</main>);
jest.mock('./DataTreatment', () => {
  mockLoad('treatment');
  return () => <main>Treatment</main>;
});
jest.mock('./PumpProbeV0', () => {
  mockLoad('v0');
  return () => <main>Direct</main>;
});
jest.mock('./VacuumClients', () => {
  mockLoad('vacuum');
  throw new Error('Chunk unavailable');
});

afterEach(() => window.history.replaceState(null, '', '/'));

test('home loads no plot routes', () => {
  render(<App />);
  expect(screen.getByText('Home')).toBeVisible();
  expect(mockLoad).not.toHaveBeenCalled();
});

test.each([['/datatreatment', 'treatment', 'Treatment'], ['/pump-probe-v0', 'v0', 'Direct']])(
  '%s only imports its own page', async (path, name, title) => {
    window.history.replaceState(null, '', path);
    render(<App />);
    expect(screen.getByRole('status')).toBeVisible();
    expect(await screen.findByText(title)).toBeVisible();
    expect(mockLoad.mock.calls).toEqual([[name]]);
  },
);

test('a missing chunk leaves navigation available and recovery explicit', async () => {
  window.history.replaceState(null, '', '/vacuum-clients');
  render(<App />);
  expect(await screen.findByRole('alert')).toHaveTextContent('Could not load Vacuum');
  expect(screen.getByRole('button', { name: 'Reload page' })).toBeVisible();
  expect(screen.getByRole('navigation')).toBeVisible();
  expect(mockLoad.mock.calls).toEqual([['vacuum']]);
});
