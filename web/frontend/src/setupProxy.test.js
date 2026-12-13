import { createProxyMiddleware } from 'http-proxy-middleware';
import setupProxy from './setupProxy';

jest.mock('http-proxy-middleware', () => ({ createProxyMiddleware: jest.fn() }));

test('registers a shared backend proxy for API and Socket.IO routes', () => {
  const middleware = jest.fn();
  const app = { use: jest.fn() };
  createProxyMiddleware.mockReturnValue(middleware);

  setupProxy(app);

  expect(createProxyMiddleware).toHaveBeenCalledTimes(1);
  expect(createProxyMiddleware).toHaveBeenCalledWith({
    target: 'http://localhost:5000',
    changeOrigin: true,
    ws: true,
  });
  expect(app.use.mock.calls).toEqual([
    ['/api', middleware],
    ['/socket.io', middleware],
  ]);
  expect(middleware).not.toHaveBeenCalled();
});
