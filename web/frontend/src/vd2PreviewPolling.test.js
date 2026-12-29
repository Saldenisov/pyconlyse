import { TextDecoder, TextEncoder } from 'util';
import { cameraFrameRate, readPreviewResponse, startPreviewPolling, VD2_PREVIEW_TYPE,
  VD2_PREVIEW_PNG_TYPE } from './vd2PreviewPolling';

afterEach(() => jest.restoreAllMocks());

test('reads lossless preview pixels without base64', async () => {
  const savedDecoder = global.TextDecoder;
  global.TextDecoder = TextDecoder;
  try {
    const metadata = new TextEncoder().encode(JSON.stringify({ width: 3, height: 1, frame_stamp: 7 }));
    const buffer = new ArrayBuffer(4 + metadata.length + 3);
    new DataView(buffer).setUint32(0, metadata.length, true);
    new Uint8Array(buffer, 4).set(metadata);
    new Uint8Array(buffer, 4 + metadata.length).set([0, 123, 255]);
    const response = { headers: { get: () => VD2_PREVIEW_TYPE }, arrayBuffer: async () => buffer };
    const frame = await readPreviewResponse(response);
    expect(frame.frame_stamp).toBe(7);
    expect(Array.from(frame.pixels)).toEqual([0, 123, 255]);
  } finally {
    global.TextDecoder = savedDecoder;
  }
});

test('camera rate counts frames skipped by the browser and resets with the next acquisition', () => {
  const samples = [];
  expect(cameraFrameRate(samples, { frame_stamp: 7, camera_timestamp_us: 2_000_000 })).toBe(null);
  expect(cameraFrameRate(samples, { frame_stamp: 12, camera_timestamp_us: 2_500_000 })).toBe(null);
  expect(cameraFrameRate(samples, { frame_stamp: 17, camera_timestamp_us: 3_000_000 })).toBe(10);
  expect(cameraFrameRate(samples, { frame_stamp: 1, camera_timestamp_us: 4_000_000 })).toBe(null);
});

test('reads grayscale PNG bytes as the same display and ROI values', async () => {
  const savedDecoder = global.TextDecoder;
  const savedCreateBitmap = global.createImageBitmap;
  const bitmap = { width: 3, height: 1, close: jest.fn() };
  global.TextDecoder = TextDecoder;
  global.createImageBitmap = jest.fn().mockResolvedValue(bitmap);
  jest.spyOn(HTMLCanvasElement.prototype, 'getContext').mockImplementation(function getContext() {
    return { canvas: this, drawImage: jest.fn(), getImageData: () => ({
      data: new Uint8ClampedArray([0, 0, 0, 255, 123, 123, 123, 255, 255, 255, 255, 255]),
    }) };
  });
  try {
    const metadata = new TextEncoder().encode(JSON.stringify({ width: 3, height: 1, frame_stamp: 7 }));
    const buffer = new ArrayBuffer(4 + metadata.length + 8);
    new DataView(buffer).setUint32(0, metadata.length, true);
    new Uint8Array(buffer, 4).set(metadata);
    new Uint8Array(buffer, 4 + metadata.length).set([137, 80, 78, 71, 13, 10, 26, 10]);
    const response = { headers: { get: () => VD2_PREVIEW_PNG_TYPE }, arrayBuffer: async () => buffer };
    const frame = await readPreviewResponse(response);
    expect(frame.frame_stamp).toBe(7);
    expect(Array.from(frame.pixels)).toEqual([0, 123, 255]);
    expect(global.createImageBitmap.mock.calls[0][0].type).toBe('image/png');
    expect(bitmap.close).toHaveBeenCalled();
  } finally {
    global.TextDecoder = savedDecoder;
    global.createImageBitmap = savedCreateBitmap;
  }
});

test('PNG readback uses bounded strips and frees both surfaces even on failure', async () => {
  const savedDecoder = global.TextDecoder;
  const savedCreateBitmap = global.createImageBitmap;
  const width = 1024, height = 257;
  const bitmap = { width, height, close: jest.fn() };
  global.TextDecoder = TextDecoder;
  global.createImageBitmap = jest.fn().mockResolvedValue(bitmap);
  let sourceY;
  const context = {
    drawImage: jest.fn((image, x, y) => { sourceY = y; }),
    getImageData: jest.fn((x, y, w, h) => ({ data: new Uint8ClampedArray(w * h * 4).fill(sourceY ? 99 : 1) })),
  };
  const getContext = jest.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(context);
  try {
    const metadata = new TextEncoder().encode(JSON.stringify({ width, height }));
    const buffer = new ArrayBuffer(4 + metadata.length + 1);
    new DataView(buffer).setUint32(0, metadata.length, true);
    new Uint8Array(buffer, 4).set(metadata);
    const response = { headers: { get: () => VD2_PREVIEW_PNG_TYPE }, arrayBuffer: async () => buffer };
    const frame = await readPreviewResponse(response);
    expect(context.getImageData.mock.calls).toEqual([[0, 0, width, 256], [0, 0, width, 1]]);
    expect(frame.pixels[width * 256 - 1]).toBe(1);
    expect(frame.pixels[width * 256]).toBe(99);
    context.getImageData.mockImplementationOnce(() => { throw new Error('readback failed'); });
    await expect(readPreviewResponse(response)).rejects.toThrow('readback failed');
    expect(bitmap.close).toHaveBeenCalledTimes(2);
    expect(getContext.mock.instances.map(canvas => canvas.width)).toEqual([0, 0]);
  } finally {
    global.TextDecoder = savedDecoder;
    global.createImageBitmap = savedCreateBitmap;
  }
});

function clock() {
  let now = 0;
  const pending = [];
  jest.spyOn(performance, 'now').mockImplementation(() => now);
  jest.spyOn(window, 'setTimeout').mockImplementation((callback, delay) => {
    pending.push({ callback, delay });
    return pending.length;
  });
  jest.spyOn(window, 'clearTimeout').mockImplementation(() => {});
  return { pending, set: value => { now = value; }, advance: value => { now += value; } };
}

test('late timer wakeups do not accumulate drift beyond the 200 ms cadence', async () => {
  const time = clock();
  const read = jest.fn(async () => { time.advance(35); });
  const stop = startPreviewPolling(read, 200);
  await Promise.resolve();
  expect(time.pending[0].delay).toBe(165);
  time.set(207); // Browser woke seven milliseconds late.
  await time.pending[0].callback();
  expect(time.pending[1].delay).toBe(158); // Next request remains due at 400.
  time.set(400);
  await time.pending[1].callback();
  expect(time.pending[2].delay).toBe(165);
  stop();
  expect(window.clearTimeout).toHaveBeenCalledWith(3);
});

test('Live uses a 190 ms period to leave headroom below the 200 ms camera cycle', async () => {
  const time = clock();
  const stop = startPreviewPolling(async () => { time.advance(40); });
  await Promise.resolve();
  expect(time.pending[0].delay).toBe(150);
  stop();
});

test('slow transfer has one outstanding read and never queues catch-up requests', async () => {
  const time = clock();
  let finish;
  const read = jest.fn(() => new Promise(resolve => { finish = resolve; }));
  const stop = startPreviewPolling(read);
  time.set(450);
  expect(read).toHaveBeenCalledTimes(1);
  expect(time.pending).toHaveLength(0);
  finish();
  await Promise.resolve();
  expect(time.pending).toHaveLength(1);
  expect(time.pending[0].delay).toBe(0);
  const running = time.pending[0].callback();
  expect(read).toHaveBeenCalledTimes(2);
  stop();
  finish();
  await running;
  expect(time.pending).toHaveLength(1);
});

test('a cached frame is retried promptly without shifting the next normal deadline', async () => {
  const time = clock();
  let calls = 0;
  const stop = startPreviewPolling(async () => { calls += 1; return calls === 1; });
  await Promise.resolve();
  expect(time.pending[0].delay).toBe(20);
  time.set(20);
  await time.pending[0].callback();
  expect(time.pending[1].delay).toBe(170);
  stop();
});

test('repeated cached responses cannot create an unbounded fast retry loop', async () => {
  const time = clock();
  const stop = startPreviewPolling(async () => true);
  await Promise.resolve();
  for (const [index, at] of [[0, 20], [1, 60], [2, 120]]) {
    time.set(at);
    await time.pending[index].callback();
  }
  expect(time.pending.map(item => item.delay)).toEqual([20, 40, 60, 70]);
  stop();
});

test.each([100, 200])('paces a %i ms detector without losing frames or polling three times per frame', async spacing => {
  const time = clock();
  let at = 0;
  const stamps = [];
  let last = -1;
  const read = jest.fn(async () => {
    const stamp = Math.floor(at / spacing);
    const wait = stamp === last;
    time.advance(wait ? 4 : 15);
    at += wait ? 4 : 15;
    if (wait) return 'waiting_for_frame';
    last = stamp;
    stamps.push(stamp);
    return { frame_stamp: stamp, camera_timestamp_us: stamp * spacing * 1000 };
  });
  const stop = startPreviewPolling(read, spacing / 2, true, { paceCamera: true });
  await Promise.resolve();
  while (last < 49 && read.mock.calls.length < 200) {
    const next = time.pending.shift();
    at += next.delay;
    time.set(at);
    await next.callback();
  }
  stop();
  expect(stamps).toEqual(Array.from({ length: 50 }, (_, i) => i));
  expect(read.mock.calls.length).toBeLessThan(70);
});

test('a clock reset clears camera pacing and a skipped stamp does not halve the target rate', async () => {
  const time = clock();
  const frames = [[8, 800000], [10, 1000000], [1, 0]];
  const stop = startPreviewPolling(async () => {
    const [frame_stamp, camera_timestamp_us] = frames.shift();
    return { frame_stamp, camera_timestamp_us };
  }, 50, true, { paceCamera: true });
  await Promise.resolve();
  time.set(50);
  await time.pending[0].callback();
  expect(time.pending[1].delay).toBe(100);
  time.set(50 + time.pending[1].delay);
  await time.pending[1].callback();
  expect(time.pending[2].delay).toBe(50);
  stop();
});

test('hidden Live suspends preview and resumes once without racing an outstanding request', async () => {
  const time = clock();
  const hidden = jest.spyOn(document, 'hidden', 'get').mockReturnValue(true);
  const toggle = value => {
    hidden.mockReturnValue(value);
    document.dispatchEvent(new Event('visibilitychange'));
  };
  let finish;
  const read = jest.fn(() => new Promise(resolve => { finish = resolve; }));
  const stop = startPreviewPolling(read, 50, true, { pauseHidden: true });
  expect(read).not.toHaveBeenCalled();
  toggle(false);
  toggle(true);
  toggle(false);
  expect(read).toHaveBeenCalledTimes(1);
  toggle(true);
  finish();
  await Promise.resolve();
  expect(time.pending).toHaveLength(0);
  toggle(false);
  expect(read).toHaveBeenCalledTimes(2);
  stop();
  finish();
  await Promise.resolve();
  toggle(true);
  toggle(false);
  expect(read).toHaveBeenCalledTimes(2);
  expect(time.pending).toHaveLength(0);
});

test('a rejected read releases the scheduler and waits a full period before retrying', async () => {
  const time = clock();
  const failure = new Error('transport failed');
  const onError = jest.fn();
  const read = jest.fn(async () => false).mockImplementationOnce(async () => { throw failure; });
  const stop = startPreviewPolling(read, 100, true, { onError });
  time.advance(350);
  await Promise.resolve();
  expect(onError).toHaveBeenCalledWith(failure);
  expect(time.pending.map(item => item.delay)).toEqual([100]);
  time.advance(100);
  await time.pending[0].callback();
  expect(read).toHaveBeenCalledTimes(2);
  expect(time.pending[1].delay).toBe(100);
  stop();
});

test('one fresh read follows a hidden to visible transition during an outstanding read', async () => {
  const time = clock();
  const hidden = jest.spyOn(document, 'hidden', 'get').mockReturnValue(false);
  let finish;
  const read = jest.fn(async () => ({ frame_stamp: 2, camera_timestamp_us: 200000 }))
    .mockImplementationOnce(() => new Promise(resolve => { finish = resolve; }));
  const stop = startPreviewPolling(read, 50, true, { paceCamera: true, pauseHidden: true });
  for (const value of [true, false, true, false]) {
    hidden.mockReturnValue(value);
    document.dispatchEvent(new Event('visibilitychange'));
  }
  expect(read).toHaveBeenCalledTimes(1);
  finish({ frame_stamp: 1, camera_timestamp_us: 100000 });
  await Promise.resolve();
  await Promise.resolve();
  expect(read).toHaveBeenCalledTimes(2);
  expect(time.pending.map(item => item.delay)).toEqual([50]);
  stop();
});
