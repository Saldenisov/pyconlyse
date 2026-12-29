import { previewStripRows } from './vd2PreviewPixels';

export const VD2_PREVIEW_TYPE = 'application/vnd.pyconlyse.vd2-preview';
export const VD2_PREVIEW_PNG_TYPE = 'application/vnd.pyconlyse.vd2-preview+png';

async function decodePreviewPng(bytes, width, height) {
  const bitmap = await createImageBitmap(new Blob([bytes], { type: 'image/png' }),
    { colorSpaceConversion: 'none' });
  let canvas;
  try {
    if (bitmap.width !== width || bitmap.height !== height) throw new Error('Invalid live PNG dimensions.');
    const rows = previewStripRows(width, height);
    canvas = document.createElement('canvas');
    canvas.width = width;
    canvas.height = rows;
    const context = canvas.getContext('2d', { willReadFrequently: true, alpha: false });
    const pixels = new Uint8Array(width * height);
    for (let y = 0; y < height; y += rows) {
      const count = Math.min(rows, height - y);
      context.drawImage(bitmap, 0, y, width, count, 0, 0, width, count);
      const rgba = context.getImageData(0, 0, width, count).data;
      const offset = y * width;
      for (let index = 0; index < width * count; index += 1) pixels[offset + index] = rgba[index * 4];
    }
    return pixels;
  } finally {
    bitmap.close();
    if (canvas) canvas.width = 0;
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

// Use the measured spacing of the detector frames. A missed frame advances
// both counters. Unknown clocks and restarts fall back to the normal poll.
function detectorPeriod(last, next) {
  if (!last || !next) return 0;
  const count = next.frame_stamp - last.frame_stamp;
  const elapsed = next.camera_timestamp_us - last.camera_timestamp_us;
  if (!(count > 0 && elapsed > 0 && elapsed <= 2_000_000)) return 0;
  const ms = elapsed / (count * 1000);
  if (Math.abs(ms - 100) <= 5) return 100;
  if (Math.abs(ms - 200) <= 5) return 200;
  return 0;
}

// One request at a time, including when a hidden Live tab becomes visible.
export function startPreviewPolling(readFrame, period = 190, retryWaiting = false,
  { paceCamera = false, pauseHidden = false, onError = console.error } = {}) {
  let stopped = false;
  let reading = false;
  let generation = 0;
  let lastFrame;
  let timer;
  let due = performance.now();
  let retries = 0;
  const hidden = () => pauseHidden && document.hidden;
  const poll = async (retry = false) => {
    if (stopped || reading || hidden()) return;
    reading = true;
    const started = performance.now();
    const current = generation;
    let result;
    let failed = false;
    try {
      result = await readFrame();
    } catch (error) {
      failed = true;
      if (!stopped && current === generation) onError(error);
    } finally {
      reading = false;
    }
    if (stopped || hidden()) return;
    if (current !== generation) {
      // The tab became visible again while the old request was settling.
      due = performance.now();
      return poll();
    }
    if (failed) {
      lastFrame = null;
      retries = 0;
      due = performance.now() + period;
      timer = window.setTimeout(poll, period);
      return;
    }
    const now = performance.now();
    const frame = paceCamera && Number.isSafeInteger(result?.frame_stamp)
      && Number.isSafeInteger(result?.camera_timestamp_us) ? result : null;
    const spacing = detectorPeriod(lastFrame, frame);
    if (frame) lastFrame = { frame_stamp: frame.frame_stamp, camera_timestamp_us: frame.camera_timestamp_us };
    if (spacing) {
      // Keep the detector phase. Shaving milliseconds from every period
      // eventually forces a duplicate read even on an exactly periodic stream.
      due = Math.max(Math.min(due, started) + spacing, now);
      retries = 0;
    } else if (!retry || frame) {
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
  const visibility = () => {
    generation += 1;
    window.clearTimeout(timer);
    due = performance.now();
    retries = 0;
    lastFrame = null;
    if (!hidden()) poll();
  };
  if (pauseHidden) document.addEventListener('visibilitychange', visibility);
  poll();
  return () => {
    stopped = true;
    window.clearTimeout(timer);
    if (pauseHidden) document.removeEventListener('visibilitychange', visibility);
  };
}
