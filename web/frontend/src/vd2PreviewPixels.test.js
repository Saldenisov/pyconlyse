import { buildLut, cameraThumbnail, drawPreview, releasePreview } from './vd2PreviewPixels';

test('full-size previews reuse one bounded RGBA strip across frames and LUT redraws', () => {
  const width = 1024;
  const height = 513;
  const pixels = Uint8Array.from({ length: width * height }, (_, i) => (i + Math.floor(i / width)) % 255);
  const output = new Uint8ClampedArray(pixels.length * 4);
  const context = {
    createImageData: jest.fn((w, h) => ({ data: new Uint8ClampedArray(w * h * 4) })),
    putImageData: ({ data }, x, y) => {
      const start = (y * width + x) * 4;
      output.set(data.subarray(0, output.length - start), start);
    },
  };
  const canvas = { getContext: () => context };
  const frame = { width, height, pixels };
  for (const palette of ['grayscale', 'rainbow', 'od']) {
    expect(drawPreview(canvas, frame, palette, 0, 255)).toBe(true);
    const lut = buildLut(palette, 0, 255);
    expect(output.every((value, i) => value === (i % 4 === 3 ? 255 : lut[3 * pixels[i >> 2] + i % 4]))).toBe(true);
  }
  expect(context.createImageData).toHaveBeenCalledTimes(1);
  expect(context.createImageData.mock.results[0].value.data.byteLength).toBeLessThanOrEqual(1024 * 1024);
  releasePreview(canvas);
  expect([canvas.width, canvas.height]).toEqual([0, 0]);
  expect(drawPreview(canvas, frame, 'grayscale', 0, 255)).toBe(true);
  expect(context.createImageData).toHaveBeenCalledTimes(2);
});

test('Hardware uses a bounded thumbnail without cropping the last sensor row or column', () => {
  const width = 641;
  const height = 509;
  const pixels = new Uint8Array(width * height);
  pixels[0] = 100;
  pixels[pixels.length - 1] = 180;
  const small = cameraThumbnail({ pixels, width, height });
  expect([small.width, small.height]).toEqual([320, 254]);
  expect(small.pixels).toHaveLength(320 * 254);
  expect(small.pixels[0]).toBe(25);
  expect(small.pixels[small.pixels.length - 1]).toBe(20);
  expect(pixels[0]).toBe(100);
  expect(pixels[pixels.length - 1]).toBe(180);
  expect(cameraThumbnail(small)).toBe(small);
  const large = cameraThumbnail({ width: 2048, height: 2048, pixels: new Uint8Array(2048 * 2048).fill(201) });
  expect(large.pixels).toHaveLength(320 * 320);
  expect(large.pixels.every(x => x === 201)).toBe(true);
});
