import { render, screen } from '@testing-library/react';
import App from './App';

afterEach(() => jest.restoreAllMocks());

test('renders the PyConlyse home page', () => {
  const fetchStatus = jest.spyOn(global, 'fetch').mockResolvedValue({
    ok: true,
    json: async () => ({ authenticated: false }),
  });
  render(<App />);
  expect(
    screen.getByRole('heading', { name: /welcome to pyconlyse/i })
  ).toBeInTheDocument();
  expect(screen.queryByLabelText('Hardware approval')).not.toBeInTheDocument();
  expect(fetchStatus).toHaveBeenCalledTimes(1);
  const [path, { method = 'GET' } = {}] = fetchStatus.mock.calls[0];
  expect(path).toBe('/api/status');
  expect(method).toBe('GET');
});
