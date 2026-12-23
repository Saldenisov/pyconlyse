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

// Keep at most 1 MiB of RGBA scratch (or one row) per canvas. The canvas
// itself and the detector bytes used for ROI calculations stay full size.
export function previewStripRows(width, height) {
  return Math.min(height, Math.max(1, Math.floor(262144 / width)));
}

export function releasePreview(canvas) {
  if (canvas && previewSurfaces.delete(canvas)) {
    canvas.width = 0;
    canvas.height = 0;
  }
}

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
    const rows = previewStripRows(width, height);
    const image = context.createImageData(width, rows);
    surface = { context, rows, image, rgba: new Uint32Array(image.data.buffer),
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
  const { rows, rgba, colors, context, image } = surface;
  for (let y = 0; y < height; y += rows) {
    const offset = y * width;
    const count = Math.min(rows, height - y) * width;
    for (let index = 0; index < count; index += 1) rgba[index] = colors[pixels[offset + index]];
    // putImageData clips the final partial strip at the canvas edge.
    context.putImageData(image, 0, y);
  }
  return true;
}

// Hardware shows a 158 CSS-pixel thumbnail. Average complete detector bins
// at about twice that resolution without constructing a detector-sized canvas.
// The full frame remains unchanged for measurements, ROIs and the main view.
export function cameraThumbnail(preview) {
  const pixels = decodePreviewPixels(preview);
  if (!pixels) return null;
  const { width, height } = preview;
  const scale = Math.max(width, height) / 320;
  if (scale <= 1) return preview;
  const w = Math.max(1, Math.round(width / scale));
  const h = Math.max(1, Math.round(height / scale));
  const reduced = new Uint8Array(w * h);
  for (let y = 0; y < h; y += 1) {
    const top = Math.floor(y * height / h);
    const bottom = Math.floor((y + 1) * height / h);
    for (let x = 0; x < w; x += 1) {
      const left = Math.floor(x * width / w);
      const right = Math.floor((x + 1) * width / w);
      let total = 0;
      for (let row = top; row < bottom; row += 1) {
        const offset = row * width;
        for (let col = left; col < right; col += 1) total += pixels[offset + col];
      }
      reduced[y * w + x] = Math.round(total / ((bottom - top) * (right - left)));
    }
  }
  return { width: w, height: h, pixels: reduced };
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
