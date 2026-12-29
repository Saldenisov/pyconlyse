// Pure codec for the separately published SuperVision NI1409 image.
// The raw geometry remains the coordinate system even for a reduced preview.
export const MAX_U8_BYTES = 512 * 1024;
export const VIDEO_STALE_SECONDS = 2;
const ENCODING = 'base64_raw_row_major';
const SESSION = /^[0-9a-f]{32}$/;
const SOURCES = ['python_supervision_ni1409', 'labview_supervision_ni1409'];
const PROCESSING = 'raw_grab_before_legacy_interlace_bcg_profiles';
const nonnegative = (value) => typeof value === 'number' && Number.isFinite(value) && value >= 0;
const positiveInteger = (value) => Number.isSafeInteger(value) && value > 0;
// Preserve observed U32 channel metadata without inferring a physical input range.
const uint32 = (value) => Number.isInteger(value) && value >= 0 && value <= 0xFFFFFFFF;
const object = (value) => value !== null && typeof value === 'object' && !Array.isArray(value);

const alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/';
const digits = new Uint8Array(128);
for (let i = 0; i < alphabet.length; i += 1) digits[alphabet.charCodeAt(i)] = i;

function validateBase64(data, count) {
  const encodedLength = 4 * Math.ceil(count / 3);
  if (typeof data !== 'string' || data.length !== encodedLength) {
    throw new Error('Taille de l’image U8 incompatible avec sa géométrie.');
  }
  const padding = (3 - (count % 3)) % 3;
  const end = data.length - padding;
  // Validate before allocating. Avoid a repeated-regex-group stack growing
  // with a maximum-size image, and reject whitespace/alternate encodings.
  const invalid = data.search(/[^A-Za-z0-9+/]/);
  if (invalid !== -1 && invalid < end) throw new Error('Image U8 : base64 invalide.');
  for (let index = end; index < data.length; index += 1) {
    if (data[index] !== '=') throw new Error('Image U8 : terminaison base64 invalide.');
  }
  const last = digits[data.charCodeAt(end - 1)];
  if ((padding === 2 && (last & 15) !== 0) || (padding === 1 && (last & 3) !== 0)) {
    throw new Error('Image U8 : base64 non canonique.');
  }
}

// Input starts on a complete base64 group. Only the last group can be padded.
function decodeBlock(data, start, count, pixels) {
  let output = 0;
  for (let index = start; output < count; index += 4) {
    const a = digits[data.charCodeAt(index)];
    const b = digits[data.charCodeAt(index + 1)];
    const c = digits[data.charCodeAt(index + 2)];
    const d = digits[data.charCodeAt(index + 3)];
    pixels[output++] = (a << 2) | (b >> 4);
    if (output < count) pixels[output++] = ((b & 15) << 4) | (c >> 2);
    if (output < count) pixels[output++] = ((c & 3) << 6) | d;
  }
}

function decodePixels({ data, width, height }, reduce) {
  const count = width * height;
  validateBase64(data, count);
  if (!reduce) {
    const pixels = new Uint8Array(count);
    decodeBlock(data, 0, count, pixels);
    return pixels;
  }
  // Six rows align both three-byte base64 groups and two-row box filters
  // for every image width. Keep just one strip of the legacy full-size feed.
  const strip = new Uint8Array(width * Math.min(6, height));
  const pixels = new Uint8Array(Math.ceil(width / 2) * Math.ceil(height / 2));
  let target = 0;
  for (let first = 0; first < height; first += 6) {
    const rows = Math.min(6, height - first);
    decodeBlock(data, first * width / 3 * 4, rows * width, strip);
    for (let y = 0; y < rows; y += 2) {
      const top = y * width;
      const bottom = Math.min(y + 1, rows - 1) * width;
      for (let x = 0; x < width; x += 2) {
        const right = Math.min(x + 1, width - 1);
        pixels[target++] = (strip[top + x] + strip[top + right]
          + strip[bottom + x] + strip[bottom + right] + 2) >> 2;
      }
    }
  }
  return pixels;
}

export function decodeSupervisionU8Frame(frame) {
  return decodeFrame(frame, false);
}

function decodeFrame(frame, requestPreview) {
  if (!object(frame) || !positiveInteger(frame.width) || !positiveInteger(frame.height)
    || frame.width > MAX_U8_BYTES || frame.height > MAX_U8_BYTES
    || frame.width * frame.height > MAX_U8_BYTES
    || frame.pixel_type !== 'U8' || frame.encoding !== ENCODING) {
    throw new Error('Géométrie ou format de l’image SuperVision incompatible.');
  }
  const bridge = frame.source === 'labview_supervision_ni1409';
  if (!SOURCES.includes(frame.source) || frame.simulated !== false
    || frame.hardware_acknowledged !== false || !SESSION.test(frame.capture_session_id)
    || (bridge && !SESSION.test(frame.source_session_id)) || !positiveInteger(frame.sequence)
    || !uint32(frame.channel)
    || frame.processing !== PROCESSING || !nonnegative(frame.sample_elapsed_seconds)
    || !nonnegative(frame.source_age_seconds)
    || frame.sequence_interpretation !== 'software grab observation, not hardware frame counter'
    || typeof frame.observed_utc !== 'string' || frame.observed_utc.length > 40
    || !frame.observed_utc.endsWith('+00:00') || !Number.isFinite(Date.parse(frame.observed_utc))) {
    throw new Error('Identité ou métadonnées de l’image SuperVision incompatibles.');
  }
  const preview = frame.preview;
  if (preview !== undefined && (!object(preview) || frame.data !== undefined
    || preview.width !== Math.ceil(frame.width / 2) || preview.height !== Math.ceil(frame.height / 2))) {
    throw new Error('Géométrie de l’aperçu SuperVision incompatible.');
  }
  const reduce = requestPreview && preview === undefined;
  const isPreview = reduce || preview !== undefined;
  return { width: frame.width, height: frame.height, sequence: frame.sequence,
    captureSessionId: frame.capture_session_id, sourceSessionId: frame.source_session_id || null,
    source: frame.source, channel: frame.channel, observedUtc: frame.observed_utc,
    displayWidth: isPreview ? Math.ceil(frame.width / 2) : frame.width,
    displayHeight: isPreview ? Math.ceil(frame.height / 2) : frame.height, isPreview,
    pixels: decodePixels(preview ?? frame, reduce) };
}

export function decodeSupervisionVideo(payload, { preview = false } = {}) {
  if (!object(payload) || payload.schema_version !== 1 || payload.owner !== 'supervision'
    || typeof payload.available !== 'boolean') {
    throw new Error('Contrat vidéo SuperVision incompatible.');
  }
  if (!payload.available) {
    if (payload.frame !== null) throw new Error('Image indisponible accompagnée de pixels inattendus.');
    return { state: payload.stale === true && positiveInteger(payload.sequence) ? 'STALE' : 'UNAVAILABLE',
      frame: null, age: nonnegative(payload.age_seconds) ? payload.age_seconds : null,
      stream: null, identity: null };
  }
  if (payload.stale !== false || !nonnegative(payload.age_seconds) || !SESSION.test(payload.session_id)) {
    throw new Error('Fraîcheur ou session vidéo SuperVision incompatible.');
  }
  const frame = decodeFrame(payload.frame, preview);
  const matching = ['capture_session_id', 'sequence', 'width', 'height', 'pixel_type',
    'encoding', 'channel', 'processing', 'observed_utc', 'source'];
  if (matching.some((key) => payload[key] !== payload.frame[key])
    || payload.hardware_acknowledged !== false
    || payload.source_mode !== (frame.source === 'labview_supervision_ni1409' ? 'LABVIEW_BRIDGE' : 'PYTHON_NATIVE')
    || (frame.sourceSessionId !== null && payload.source_session_id !== frame.sourceSessionId)) {
    throw new Error('Identité externe de l’image SuperVision incompatible.');
  }
  const stream = `${payload.session_id}:${frame.captureSessionId}:${frame.source}:${frame.sourceSessionId || ''}:${frame.channel}`;
  const age = Math.max(payload.age_seconds, payload.frame.source_age_seconds);
  return { state: age < VIDEO_STALE_SECONDS ? 'CURRENT' : 'STALE', frame, age, stream,
    identity: `${stream}:${frame.sequence}` };
}

export function grayscaleRgba(pixels, destination) {
  if (!(pixels instanceof Uint8Array) || pixels.length === 0 || pixels.length > MAX_U8_BYTES) {
    throw new Error('Tableau U8 borné requis pour l’affichage.');
  }
  const rgba = destination ?? new Uint8ClampedArray(pixels.length * 4);
  if (!(rgba instanceof Uint8ClampedArray) || rgba.length !== pixels.length * 4) {
    throw new Error('Tampon RGBA incompatible avec la taille de l’image.');
  }
  for (let index = 0; index < pixels.length; index += 1) {
    const offset = index * 4;
    rgba[offset] = pixels[index];
    rgba[offset + 1] = pixels[index];
    rgba[offset + 2] = pixels[index];
    rgba[offset + 3] = 255;
  }
  return rgba;
}
