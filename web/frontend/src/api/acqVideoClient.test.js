import { acqVideoClient, VIDEO_READ_DEADLINE_MS, MAX_VIDEO_JSON_CHARS } from './acqVideoClient';

const body = { schema_version: 1, owner: 'supervision', available: false, frame: null };
const response = (value = body) => ({ ok: true, text: async () => JSON.stringify(value) });
afterEach(() => { delete global.fetch; delete global.EventSource; jest.useRealTimers(); });

test('uses only fixed same-origin read-only endpoint with authenticated JWT cookies', async () => {
  global.fetch = jest.fn().mockResolvedValue(response());
  expect(await acqVideoClient.video()).toEqual(body);
  expect(fetch).toHaveBeenCalledTimes(1);
  expect(fetch).toHaveBeenCalledWith('/api/elyse/acquisition/telemetry/video', {
    method: 'GET', credentials: 'include', cache: 'no-store', signal: expect.any(AbortSignal),
  });
});

test('bounds a hung fetch and never overlaps or retries it implicitly', async () => {
  jest.useFakeTimers();
  global.fetch = jest.fn().mockImplementation(() => new Promise(() => {}));
  const waiting = acqVideoClient.video().catch((error) => error);
  jest.advanceTimersByTime(VIDEO_READ_DEADLINE_MS);
  expect((await waiting).message).toContain('5 s');
  expect(fetch).toHaveBeenCalledTimes(1);
  expect(fetch.mock.calls[0][1].signal.aborted).toBe(true);
});

test('deadline includes response-body reading', async () => {
  jest.useFakeTimers();
  global.fetch = jest.fn().mockResolvedValue({ ok: true, text: () => new Promise(() => {}) });
  const waiting = acqVideoClient.video().catch((error) => error);
  await Promise.resolve();
  jest.advanceTimersByTime(VIDEO_READ_DEADLINE_MS);
  expect((await waiting).message).toContain('5 s');
});

test('external cancellation settles promptly even when an injected fetch ignores abort', async () => {
  jest.useFakeTimers();
  global.fetch = jest.fn().mockImplementation(() => new Promise(() => {}));
  const controller = new AbortController();
  const waiting = acqVideoClient.video(controller.signal).catch((error) => error);
  controller.abort();
  expect((await waiting).name).toBe('AbortError');
  expect(fetch.mock.calls[0][1].signal.aborted).toBe(true);
  expect(jest.getTimerCount()).toBe(0);
});

test('an already-aborted caller never sends a request', async () => {
  global.fetch = jest.fn();
  const controller = new AbortController(); controller.abort();
  await expect(acqVideoClient.video(controller.signal)).rejects.toMatchObject({ name: 'AbortError' });
  expect(fetch).not.toHaveBeenCalled();
});

test('refuses oversized bodies/declared size before image decoding', async () => {
  const read = jest.fn();
  global.fetch = jest.fn().mockResolvedValue({ ok: true,
    headers: { get: () => String(MAX_VIDEO_JSON_CHARS + 1) }, text: read });
  await expect(acqVideoClient.video()).rejects.toThrow('volumineuse');
  expect(read).not.toHaveBeenCalled();
  fetch.mockResolvedValue({ ok: true, text: async () => 'x'.repeat(MAX_VIDEO_JSON_CHARS + 1) });
  await expect(acqVideoClient.video()).rejects.toThrow('volumineuse');
});

test('unauthorized or unavailable server response cannot become a current image', async () => {
  global.fetch = jest.fn().mockResolvedValue({ ok: false, status: 503,
    text: async () => JSON.stringify({ error: 'Video source unavailable' }) });
  await expect(acqVideoClient.video()).rejects.toThrow('Video source unavailable');
  expect(fetch).toHaveBeenCalledTimes(1);
});

test('channel selection is a bounded passive read and cannot select a device or URL', async () => {
  global.fetch = jest.fn().mockResolvedValue(response());
  await acqVideoClient.video(undefined, { channel: 0 });
  expect(fetch.mock.calls[0][0]).toBe('/api/elyse/acquisition/telemetry/video?channel=0');
  expect(() => acqVideoClient.video(undefined, { channel: 'http://other' })).toThrow('Canal');
  expect(() => acqVideoClient.video(undefined, { channel: true })).toThrow('Canal');
});

test('SSE delivers frame/status events, retains one connection and closes on cancellation', () => {
  const listeners = {};
  const close = jest.fn();
  global.EventSource = jest.fn().mockImplementation(() => ({
    addEventListener: (name, action) => { listeners[name] = action; },
    removeEventListener: jest.fn(), close,
  }));
  const onFrame = jest.fn(); const onError = jest.fn();
  const controller = new AbortController();
  const stop = acqVideoClient.subscribe({ onFrame, onError, signal: controller.signal,
    channel: 2, targetFps: 12.5 });
  expect(EventSource).toHaveBeenCalledWith('/api/elyse/acquisition/telemetry/video/stream?fps=12.5&channel=2',
    { withCredentials: true });
  listeners.frame({ data: JSON.stringify(body) });
  listeners.status({ data: JSON.stringify(body) });
  expect(onFrame).toHaveBeenCalledTimes(2);
  listeners.error();
  expect(onError).toHaveBeenCalledTimes(1);
  controller.abort(); stop();
  expect(close).toHaveBeenCalledTimes(1);
  listeners.frame({ data: JSON.stringify(body) });
  expect(onFrame).toHaveBeenCalledTimes(2);
});

test('SSE rejects oversized event and permits explicit25Hz without a one-second timer', () => {
  const listeners = {};
  global.EventSource = jest.fn().mockImplementation(() => ({
    addEventListener: (name, action) => { listeners[name] = action; },
    removeEventListener: jest.fn(), close: jest.fn(),
  }));
  const onFrame = jest.fn(); const onError = jest.fn();
  const stop = acqVideoClient.subscribe({ onFrame, onError, targetFps: 25 });
  listeners.frame({ data: 'x'.repeat(MAX_VIDEO_JSON_CHARS + 1) });
  expect(onFrame).not.toHaveBeenCalled();
  expect(onError).toHaveBeenCalledTimes(1);
  expect(EventSource).toHaveBeenCalledTimes(1);
  stop();
});

test.each([[{}, ''], [{ preview_scale: 2 }, '&scale=2']])(
  'preview negotiates one format for both fallback reads and SSE from %j',
  async (capabilities, suffix) => {
    let client;
    jest.isolateModules(() => { client = require('./acqVideoClient').acqVideoClient; });
    global.fetch = jest.fn().mockResolvedValueOnce(response(capabilities)).mockResolvedValue(response());
    global.EventSource = jest.fn().mockImplementation(() => ({
      addEventListener: jest.fn(), removeEventListener: jest.fn(), close: jest.fn(),
    }));
    const root = '/api/elyse/acquisition/telemetry/video';
    const stop = client.subscribe({ onFrame: jest.fn(), channel: 2, preview: true });
    await client.video(undefined, { channel: 2, preview: true });
    expect(fetch.mock.calls.map(([url]) => url)).toEqual([
      `${root}/channels`, `${root}?channel=2${suffix}`,
    ]);
    expect(EventSource).toHaveBeenCalledWith(`${root}/stream?fps=25&channel=2${suffix}`,
      { withCredentials: true });
    stop();
  },
);

describe('scaled preview reader lifetime', () => {
  let client;
  beforeEach(() => {
    jest.isolateModules(() => { client = require('./acqVideoClient').acqVideoClient; });
    global.EventSource = jest.fn(() => ({
      addEventListener: jest.fn(), removeEventListener: jest.fn(), close: jest.fn(),
    }));
  });

  test('a cancelled stream leaves the shared capability read alive for a snapshot', async () => {
    let finish;
    global.fetch = jest.fn().mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }))
      .mockResolvedValue(response());
    const onError = jest.fn();
    const close = client.subscribe({ onFrame: jest.fn(), onError, preview: true });
    const waiting = client.video(undefined, { preview: true });
    close();
    expect(fetch).toHaveBeenCalledTimes(1);
    expect(fetch.mock.calls[0][1].signal.aborted).toBe(false);
    finish(response({ preview_scale: 2 }));
    await waiting;
    expect(fetch.mock.calls[1][0]).toMatch(/\?scale=2$/);
    expect(EventSource).not.toHaveBeenCalled();
    expect(onError).not.toHaveBeenCalled();
  });

  test('last reader cancels a hung probe and a new connection starts independently', async () => {
    jest.useFakeTimers();
    global.fetch = jest.fn().mockImplementationOnce(() => new Promise(() => {}))
      .mockResolvedValueOnce(response({ preview_scale: 2 })).mockResolvedValue(response());
    const controller = new AbortController();
    const cancelled = client.video(controller.signal, { preview: true });
    const close = client.subscribe({ onFrame: jest.fn(), preview: true });
    controller.abort();
    await expect(cancelled).rejects.toMatchObject({ name: 'AbortError' });
    expect(fetch.mock.calls[0][1].signal.aborted).toBe(false);
    close();
    expect(fetch.mock.calls[0][1].signal.aborted).toBe(true);
    await client.video(undefined, { preview: true });
    expect(fetch.mock.calls.map(([url]) => url.split('/').pop())).toEqual([
      'channels', 'channels', 'video?scale=2',
    ]);
    expect(EventSource).not.toHaveBeenCalled();
    expect(jest.getTimerCount()).toBe(0);
  });

  test('a transient failure only selects full size for current readers', async () => {
    global.fetch = jest.fn().mockRejectedValueOnce(new Error('offline'))
      .mockResolvedValueOnce(response()).mockResolvedValueOnce(response({ preview_scale: 2 }))
      .mockResolvedValue(response());
    for (let i = 0; i < 3; i += 1) await client.video(undefined, { preview: true });
    expect(fetch.mock.calls.map(([url]) => url.split('/').pop())).toEqual([
      'channels', 'video', 'channels', 'video?scale=2', 'video?scale=2',
    ]);
  });
});
