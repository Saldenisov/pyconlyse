// Per-frame pixel decoding and per-canvas LUT caches are shared across VD2 views.
const LUT_PALETTES = {
  rainbow: 'Rainbow',
  grayscale: 'Grayscale',
};

function clamp(value, minimum, maximum) {
  return Math.min(Math.max(value, minimum), maximum);
}

function rainbowColor(value) {
  const anchors = [
    [0, [0, 0, 44]],
    [0.18, [0, 0, 255]],
    [0.38, [0, 220, 255]],
    [0.56, [0, 255, 80]],
    [0.76, [255, 245, 0]],
    [1, [255, 32, 0]],
  ];
  const upperIndex = anchors.findIndex(([stop]) => value <= stop);
  const upper = anchors[Math.max(1, upperIndex)];
  const lower = anchors[Math.max(0, anchors.indexOf(upper) - 1)];
  const mix = (value - lower[0]) / (upper[0] - lower[0]);
  return lower[1].map((component, index) => Math.round(component + mix * (upper[1][index] - component)));
}

function buildLut(palette, minimum, maximum) {
  const lut = new Uint8ClampedArray(256 * 3);
  const span = Math.max(1, maximum - minimum);
  for (let intensity = 0; intensity < 256; intensity += 1) {
    const normalized = clamp((intensity - minimum) / span, 0, 1);
    let color;
    if (palette === 'od') {
      const zero = [242, 242, 242];
      const edge = intensity < 128 ? [38, 89, 190] : [192, 34, 57];
      const amount = Math.abs(intensity - 128) / 127;
      color = intensity === 0 ? [25, 27, 32]
        : zero.map((component, index) => Math.round(component + amount * (edge[index] - component)));
    } else {
      color = palette === 'grayscale' ? Array(3).fill(Math.round(normalized * 255)) : rainbowColor(normalized);
    }
    const index = intensity * 3;
    lut[index] = color[0];
    lut[index + 1] = color[1];
    lut[index + 2] = color[2];
  }
  return lut;
}

const previewSurfaces = new WeakMap();
const decodedPreviewPixels = new WeakMap();

function drawPreview(canvas, preview, palette, minimum, maximum) {
  const pixels = decodePreviewPixels(preview);
  if (!canvas || !pixels) return false;
  const { width, height } = preview;
  let surface = previewSurfaces.get(canvas);
  if (!surface || canvas.width !== width || canvas.height !== height) {
    canvas.width = width;
    canvas.height = height;
    const context = canvas.getContext('2d', { alpha: false });
    if (!context) return false;
    const image = context.createImageData(width, height);
    surface = { context, image, rgba: new Uint32Array(image.data.buffer),
      colors: new Uint32Array(256) };
    previewSurfaces.set(canvas, surface);
  }
  if (surface.palette !== palette || surface.minimum !== minimum || surface.maximum !== maximum) {
    const lut = buildLut(palette, minimum, maximum);
    const bytes = new Uint8Array(surface.colors.buffer);
    for (let index = 0; index < 256; index += 1) {
      const color = index * 3;
      bytes.set(lut.subarray(color, color + 3), index * 4);
      bytes[index * 4 + 3] = 255;
    }
    Object.assign(surface, { palette, minimum, maximum });
  }
  for (let index = 0; index < pixels.length; index += 1) surface.rgba[index] = surface.colors[pixels[index]];
  surface.context.putImageData(surface.image, 0, 0);
  return true;
}

function decodePreviewPixels(preview) {
  if (preview?.pixels) return preview.pixels;
  if (!preview?.pixels_b64) return null;
  const cached = decodedPreviewPixels.get(preview);
  if (cached) return cached;
  const encoded = window.atob(preview.pixels_b64);
  if (encoded.length !== preview.width * preview.height) return null;
  const pixels = new Uint8Array(encoded.length);
  for (let index = 0; index < encoded.length; index += 1) {
    pixels[index] = encoded.charCodeAt(index);
  }
  decodedPreviewPixels.set(preview, pixels);
  return pixels;
}

export { LUT_PALETTES, clamp, rainbowColor, buildLut, drawPreview, decodePreviewPixels };
