export const VD2_PREVIEW_TYPE = 'application/vnd.pyconlyse.vd2-preview';
export const VD2_PREVIEW_PNG_TYPE = 'application/vnd.pyconlyse.vd2-preview+png';

let pngReadback;
async function decodePreviewPng(bytes, width, height) {
  const bitmap = await createImageBitmap(new Blob([bytes], { type: 'image/png' }),
    { colorSpaceConversion: 'none' });
  try {
    if (bitmap.width !== width || bitmap.height !== height) throw new Error('Invalid live PNG dimensions.');
    if (!pngReadback || pngReadback.canvas.width !== width || pngReadback.canvas.height !== height) {
      const canvas = document.createElement('canvas');
      canvas.width = width;
      canvas.height = height;
      pngReadback = canvas.getContext('2d', { willReadFrequently: true, alpha: false });
    }
    pngReadback.drawImage(bitmap, 0, 0);
    const rgba = pngReadback.getImageData(0, 0, width, height).data;
    const pixels = new Uint8Array(width * height);
    for (let index = 0; index < pixels.length; index += 1) pixels[index] = rgba[index * 4];
    return pixels;
  } finally {
    bitmap.close();
  }
}

export async function readPreviewResponse(response) {
  const type = response.headers?.get?.('Content-Type')?.split(';')[0];
  if (type !== VD2_PREVIEW_TYPE && type !== VD2_PREVIEW_PNG_TYPE) {
    return response.json();
  }
  const buffer = await response.arrayBuffer();
  const metadataLength = new DataView(buffer).getUint32(0, true);
  const pixelsOffset = 4 + metadataLength;
  if (pixelsOffset > buffer.byteLength) throw new Error('Incomplete live frame metadata.');
  const payload = JSON.parse(new TextDecoder().decode(new Uint8Array(buffer, 4, metadataLength)));
  const bytes = new Uint8Array(buffer, pixelsOffset);
  if (!payload.width || !payload.height || !bytes.length
      || (type === VD2_PREVIEW_TYPE && bytes.length !== payload.width * payload.height)) {
    throw new Error('Incomplete live frame pixels.');
  }
  const pixels = type === VD2_PREVIEW_PNG_TYPE ? await decodePreviewPng(bytes, payload.width, payload.height) : bytes;
  return { ...payload, pixels };
}

export function cameraFrameRate(samples, frame) {
  const { frame_stamp: stamp, camera_timestamp_us: timestamp } = frame;
  if (!Number.isSafeInteger(stamp) || !Number.isSafeInteger(timestamp)) {
    samples.length = 0;
    return null;
  }
  const last = samples[samples.length - 1];
  if (last && (stamp <= last.stamp || timestamp <= last.timestamp || timestamp - last.timestamp > 2_000_000)) {
    samples.length = 0;
  }
  samples.push({ stamp, timestamp });
  while (samples.length > 2 && timestamp - samples[1].timestamp >= 1_000_000) samples.shift();
  const first = samples[0];
  const elapsed = timestamp - first.timestamp;
  return elapsed >= 800_000 ? (stamp - first.stamp) * 1_000_000 / elapsed : null;
}

// One request at a time; absolute deadlines prevent timer/rendering delays
// accumulating on every cycle. Slow reads never create a catch-up queue.
export function startPreviewPolling(readFrame, period = 190, retryWaiting = false) {
  let stopped = false;
  let timer;
  let due = performance.now();
  let retries = 0;
  const poll = async (retry = false) => {
    const result = await readFrame();
    if (stopped) return;
    const now = performance.now();
    if (!retry) {
      due = Math.max(due + period, now);
      retries = 0;
    }
    const remaining = Math.max(0, due - now);
    const backoff = 20 * (retries + 1);
    const retryable = result === true || (retryWaiting && result === 'waiting_for_frame');
    if (retryable && retries < 3 && backoff < remaining) {
      retries += 1;
      timer = window.setTimeout(() => poll(true), backoff);
    } else {
      timer = window.setTimeout(poll, remaining);
    }
  };
  poll();
  return () => { stopped = true; window.clearTimeout(timer); };
}
