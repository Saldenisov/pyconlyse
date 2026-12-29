import { decodeSupervisionU8Frame, decodeSupervisionVideo, grayscaleRgba, MAX_U8_BYTES } from './acquisitionVideoU8';

function frame(values = [0, 17, 128, 255]) {
  return { source: 'python_supervision_ni1409', simulated: false, sequence: 1,
    sequence_interpretation: 'software grab observation, not hardware frame counter',
    capture_session_id: 'c'.repeat(32), observed_utc: '2026-10-26T12:00:00+00:00',
    sample_elapsed_seconds: 0.01, source_age_seconds: 0.1, width: values.length, height: 1,
    pixel_type: 'U8', encoding: 'base64_raw_row_major',
    data: Buffer.from(values).toString('base64'), channel: 2,
    processing: 'raw_grab_before_legacy_interlace_bcg_profiles', hardware_acknowledged: false };
}

function payload(value = frame()) {
  const { data, sample_elapsed_seconds, source_age_seconds, sequence_interpretation, simulated, ...metadata } = value;
  return { schema_version: 1, owner: 'supervision', available: true, stale: false,
    session_id: 'a'.repeat(32), source_mode: value.source.startsWith('labview') ? 'LABVIEW_BRIDGE' : 'PYTHON_NATIVE',
    age_seconds: 0.2, ...metadata, frame: value };
}

test('decodes raw row-major U8 and maps black/midtones/white to opaque grayscale exactly', () => {
  const raw = { ...frame(), width: 2, height: 2 };
  const value = decodeSupervisionU8Frame(raw);
  expect(value.width).toBe(2); expect(value.height).toBe(2);
  expect([...value.pixels]).toEqual([0, 17, 128, 255]);
  expect([...grayscaleRgba(value.pixels)]).toEqual([
    0, 0, 0, 255, 17, 17, 17, 255, 128, 128, 128, 255, 255, 255, 255, 255,
  ]);
});

test('fills a caller-owned RGBA buffer directly and rejects incompatible destinations', () => {
  const pixels = new Uint8Array([5, 230]);
  const rgba = new Uint8ClampedArray(8);
  expect(grayscaleRgba(pixels, rgba)).toBe(rgba);
  expect([...rgba]).toEqual([5, 5, 5, 255, 230, 230, 230, 255]);
  expect(() => grayscaleRgba(pixels, new Uint8ClampedArray(4))).toThrow('RGBA');
  expect(() => grayscaleRgba(pixels, new Uint8Array(8))).toThrow('RGBA');
});

test('actual channels cannot share a pixel-cache identity even within one capture/sequence', () => {
  const first = decodeSupervisionVideo(payload(frame()));
  const second = decodeSupervisionVideo(payload({ ...frame(), channel: 1 }));
  expect(second.stream).not.toBe(first.stream);
  expect(second.identity).not.toBe(first.identity);
});

test('accepts the complete 512KiB boundary without recursive regex or hidden rescaling', () => {
  const bytes = Uint8Array.from({ length: MAX_U8_BYTES }, (_, index) => index % 256);
  const value = decodeSupervisionU8Frame({ ...frame(bytes), width: 1024, height: 512 });
  expect(value.pixels.byteLength).toBe(MAX_U8_BYTES);
  expect(value.pixels[511]).toBe(255);
  expect(value.pixels[MAX_U8_BYTES - 1]).toBe(255);
  expect(grayscaleRgba(value.pixels).byteLength).toBe(MAX_U8_BYTES * 4);
  expect(() => decodeSupervisionU8Frame({ ...frame(), width: MAX_U8_BYTES + 1 })).toThrow('Géométrie');
});

test.each([0, -1, 1.5, NaN, Infinity, true, '2'])('rejects invalid geometry before decoding: %s', (width) => {
  expect(() => decodeSupervisionU8Frame({ ...frame(), width })).toThrow('Géométrie');
});

test.each([
  { pixel_type: 'U16' }, { encoding: 'base64' }, { data: 'ABGA/w=' },
  { data: 'ABGA w==' }, { data: 'ABGA_w==' }, { data: '====AAAA' },
  { data: 'ABGA/w==\n' }, { data: 123 },
])('rejects other pixel formats, malformed base64 and geometry/byte-count mismatches', (change) => {
  expect(() => decodeSupervisionU8Frame({ ...frame(), ...change })).toThrow();
});

test('validates canonical base64 padding bits rather than silently changing bytes', () => {
  expect([...decodeSupervisionU8Frame(frame([102])).pixels]).toEqual([102]);
  expect(() => decodeSupervisionU8Frame({ ...frame([102]), data: 'Zh==' })).toThrow('canonique');
  expect([...decodeSupervisionU8Frame(frame([102, 111])).pixels]).toEqual([102, 111]);
  expect(() => decodeSupervisionU8Frame({ ...frame([102, 111]), data: 'Zm9=' })).toThrow('canonique');
});

test.each([
  { source: 'arbitrary_camera' }, { simulated: true }, { hardware_acknowledged: true },
  { sequence: 0 }, { sequence: Number.MAX_SAFE_INTEGER + 1 }, { capture_session_id: 'other' },
  { sample_elapsed_seconds: Infinity }, { source_age_seconds: -1 },
  { observed_utc: 'not UTC' }, { processing: 'invented_processed_image' },
])('rejects unqualified or ambiguous image identity/metadata', (change) => {
  expect(() => decodeSupervisionU8Frame({ ...frame(), ...change })).toThrow();
});

test('retains separate native/VI source-run and camera capture identities', () => {
  const native = decodeSupervisionVideo(payload());
  const vi = { ...frame(), source: 'labview_supervision_ni1409', source_session_id: 'b'.repeat(32) };
  const bridged = decodeSupervisionVideo(payload(vi));
  expect(native.state).toBe('CURRENT');
  expect(bridged.frame.sourceSessionId).toBe('b'.repeat(32));
  expect(bridged.identity).not.toBe(native.identity);
  expect(() => decodeSupervisionU8Frame({ ...vi, source_session_id: undefined })).toThrow();
  expect(() => decodeSupervisionVideo({ ...payload(vi), source_session_id: 'd'.repeat(32) })).toThrow('externe');
});

describe.each(['python_supervision_ni1409', 'labview_supervision_ni1409'])('%s observed channel metadata', (source) => {
  const observed = (channel) => ({ ...frame(), source, channel,
    ...(source.startsWith('labview') ? { source_session_id: 'b'.repeat(32) } : {}) });

  test.each([0, 3, 4, 0x7FFFFFFF, 0x80000000, 0xFFFFFFFF])('preserves U32 channel %s without remapping', (channel) => {
    const raw = observed(channel);
    expect(decodeSupervisionU8Frame(raw).channel).toBe(channel);
    const video = decodeSupervisionVideo(payload(raw));
    expect(video.state).toBe('CURRENT');
    expect(video.frame.channel).toBe(channel);
    expect([...video.frame.pixels]).toEqual([0, 17, 128, 255]);
  });

  test.each([-1, 0.5, NaN, Infinity, -Infinity, true, false, '4', null, undefined,
    0x100000000, Number.MAX_SAFE_INTEGER])('rejects channel outside exact U32 metadata: %s', (channel) => {
    const raw = observed(channel);
    expect(() => decodeSupervisionU8Frame(raw)).toThrow('métadonnées');
    expect(() => decodeSupervisionVideo(payload(raw))).toThrow('métadonnées');
  });

  test('retains outer channel identity and freshness checks at the U32 boundary', () => {
    const raw = observed(0xFFFFFFFF);
    expect(() => decodeSupervisionVideo({ ...payload(raw), channel: 3 })).toThrow('externe');
    expect(decodeSupervisionVideo({ ...payload(raw), age_seconds: 2 }).state).toBe('STALE');
    expect(() => decodeSupervisionU8Frame({ ...raw, width: MAX_U8_BYTES + 1 })).toThrow('Géométrie');
  });
});

test('unavailable and stale snapshots have no decoded image; stale is never current', () => {
  expect(decodeSupervisionVideo({ schema_version: 1, owner: 'supervision', available: false, frame: null }).state)
    .toBe('UNAVAILABLE');
  expect(decodeSupervisionVideo({ schema_version: 1, owner: 'supervision', available: false,
    stale: true, sequence: 5, age_seconds: 2.4, frame: null }).state).toBe('STALE');
  expect(decodeSupervisionVideo({ ...payload(), age_seconds: 1.999 }).state).toBe('CURRENT');
  expect(decodeSupervisionVideo({ ...payload(), age_seconds: 2 }).state).toBe('STALE');
  expect(() => decodeSupervisionVideo({ ...payload(), available: false })).toThrow('indisponible');
});

test.each([
  { owner: 'acquisition' }, { schema_version: 0 }, { stale: true }, { available: 'yes' },
  { session_id: 'unknown' }, { width: 3 }, { sequence: 2 }, { capture_session_id: 'd'.repeat(32) },
  { age_seconds: Infinity }, { source_mode: 'LABVIEW_BRIDGE' },
])('rejects mismatched outer owner/capture/freshness metadata', (change) => {
  expect(() => decodeSupervisionVideo({ ...payload(), ...change })).toThrow();
});

test('RGBA conversion cannot allocate from arbitrary unbounded/non-U8 values', () => {
  expect(() => grayscaleRgba([])).toThrow();
  expect(() => grayscaleRgba(new Uint8Array())).toThrow();
  expect(() => grayscaleRgba(new Uint8Array(MAX_U8_BYTES + 1))).toThrow();
});

test.each([[1, 1], [1, 13], [2, 7], [5, 6], [7, 11], [8, 12], [13, 17], [1024, 512]])(
  'fallback preview is byte-identical to full-frame averaging at %i by %i', (width, height) => {
    const raw = Uint8Array.from({ length: width * height }, (_, i) => (i * 73 + (i >> 2)) & 255);
    const input = { ...frame(raw), width, height };
    const result = decodeSupervisionVideo(payload(input), { preview: true }).frame;
    const expected = new Uint8Array(Math.ceil(width / 2) * Math.ceil(height / 2));
    const pixel = (x, y) => raw[Math.min(y, height - 1) * width + Math.min(x, width - 1)];
    let index = 0;
    for (let y = 0; y < height; y += 2) {
      for (let x = 0; x < width; x += 2) {
        expected[index++] = Math.round((pixel(x, y) + pixel(x + 1, y)
          + pixel(x, y + 1) + pixel(x + 1, y + 1)) / 4);
      }
    }
    expect(result).toMatchObject({ width, height, isPreview: true,
      displayWidth: Math.ceil(width / 2), displayHeight: Math.ceil(height / 2) });
    expect(result.pixels.buffer.byteLength).toBe(expected.length);
    expect(Buffer.compare(Buffer.from(result.pixels), Buffer.from(expected))).toBe(0);
    const { data, ...metadata } = input;
    const scaled = { ...metadata, preview: {
      width: result.displayWidth, height: result.displayHeight, data: Buffer.from(expected).toString('base64'),
    } };
    const preview = decodeSupervisionVideo(payload(scaled), { preview: true }).frame;
    expect(Buffer.compare(Buffer.from(preview.pixels), Buffer.from(expected))).toBe(0);
  },
);
