/**
 * @jest-environment node
 */
import { withCsrfToken } from './csrfRequest';

test('rendering without a browser never tries to read cookies or replace request headers', () => {
  const request = { method: 'POST', headers: { 'X-Test': 'unchanged' } };
  expect(withCsrfToken('/api/example', request)).toBe(request);
  // A worker can expose a trusted origin without a document or cookie jar.
  const previous = Object.getOwnPropertyDescriptor(global, 'window');
  try {
    global.window = { location: { origin: 'https://test.invalid' } };
    expect(withCsrfToken('/api/example', request)).toBe(request);
  } finally {
    if (previous) Object.defineProperty(global, 'window', previous);
    else delete global.window;
  }
});
