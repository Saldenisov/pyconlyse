const clamp = (value, minimum, maximum) => Math.max(minimum, Math.min(maximum, value));

export const DEFAULT_PAIRED_CORRECTION = {
  center: null, bandwidth: null, monitorStart: '0', monitorRows: '30', fixed: null, confirmedReference: null,
};
export const DEFAULT_CCD_REFERENCE_BANDWIDTH_NM = 225;
export const VD2_AUTO_REFERENCE_PROTOCOL = 3;

export function uncalibratedReferenceBounds(frame, settings) {
  const { width, height } = frame;
  const start = Number(settings.monitorStart ?? 0);
  const stop = Math.min(Number(settings.monitorRows), height);
  if (!width || !height || !Number.isInteger(start) || !Number.isInteger(stop)
      || start < 0 || stop - start < 2) return null;

  const margin = Math.floor(width * 0.05);
  return { x0: margin, x1: width - margin - 1, y0: start, y1: stop - 1 };
}

export function pairedSpectralRegion(calibration, settings, fullDetector = false) {
  const axis = calibration?.wavelengths;
  if (!axis || axis.length < 2) return {};
  const [first, last] = (!fullDetector && calibration.spectral_calibration?.[1]) || [0, axis.length - 1];
  const min = Math.min(axis[first], axis[last]);
  const max = Math.max(axis[first], axis[last]);
  if (!Number.isFinite(min) || !Number.isFinite(max) || min >= max) return {};

  const span = max - min;
  const nominal = clamp(calibration.center_wavelength_nm ?? (min + max) / 2, min, max);
  const defaultLow = Math.max(min, nominal - 75);
  const defaultHigh = Math.min(max, nominal + 75);
  const detectorBandwidth = Math.min(DEFAULT_CCD_REFERENCE_BANDWIDTH_NM, Math.floor(span) || span);
  const firstCenter = Math.ceil(min + detectorBandwidth / 2);
  const lastCenter = Math.floor(max - detectorBandwidth / 2);
  const detectorCenter = firstCenter <= lastCenter ? clamp(Math.round(nominal), firstCenter, lastCenter)
    : (min + max) / 2;
  const defaultCenter = fullDetector ? detectorCenter : (defaultLow + defaultHigh) / 2;
  const center = settings.center ?? String(defaultCenter);
  const capacity = 2 * Math.min(Number(center) - min, max - Number(center));
  const defaultBandwidth = fullDetector ? detectorBandwidth
    : Math.max(0, Math.min(defaultHigh - defaultLow, capacity));
  const bandwidth = settings.bandwidth ?? String(defaultBandwidth);
  const start = Number(settings.monitorStart ?? 0);
  const rows = Number(settings.monitorRows);
  const referenceRows = Number.isInteger(start) && start >= 0 && Number.isInteger(rows)
    && rows - start >= 2 && rows < calibration.height ? rows : null;
  const requestedLow = Number(center) - Number(bandwidth) / 2;
  const requestedHigh = Number(center) + Number(bandwidth) / 2;
  const low = fullDetector ? Math.max(min, requestedLow) : requestedLow;
  const high = fullDetector ? Math.min(max, requestedHigh) : requestedHigh;
  const available = { min, max, span, center, bandwidth, referenceRows, referenceStart: start };
  if (!(low >= min - 1e-8 && high <= max + 1e-8 && high > low)) return available;
  const spectralBand = { center_nm: (low + high) / 2, half_width_nm: (high - low) / 2 };

  const columns = axis.flatMap((wavelength, index) =>
    index >= first && index <= last && wavelength >= low - 1e-8 && wavelength <= high + 1e-8 ? [index] : []);
  if (!columns.length) return available;
  const bounds = { x0: columns[0], x1: columns.at(-1), width: axis.length, height: calibration.height };
  return { ...available, spectralBand,
    band: referenceRows ? { ...spectralBand, monitor_rows: referenceRows, ...(start > 0 && { monitor_start: start }) } : undefined,
    bounds, referenceBounds: referenceRows ? { ...bounds, y0: start, y1: referenceRows - 1 } : null };
}

// Bounds are inclusive camera-pixel indices, independent of screen scaling.
export function editRoiBounds(bounds, dx, dy, handle, width, height) {
  const next = { ...bounds };
  dx = Math.round(dx);
  dy = Math.round(dy);
  if (handle === 'move') {
    dx = clamp(dx, -bounds.x0, width - 1 - bounds.x1);
    dy = clamp(dy, -bounds.y0, height - 1 - bounds.y1);
    return { x0: bounds.x0 + dx, x1: bounds.x1 + dx, y0: bounds.y0 + dy, y1: bounds.y1 + dy };
  }
  if (handle.includes('w')) next.x0 = clamp(bounds.x0 + dx, 0, bounds.x1 - 1);
  if (handle.includes('e')) next.x1 = clamp(bounds.x1 + dx, bounds.x0 + 1, width - 1);
  if (handle.includes('n')) next.y0 = clamp(bounds.y0 + dy, 0, bounds.y1 - 1);
  if (handle.includes('s')) next.y1 = clamp(bounds.y1 + dy, bounds.y0 + 1, height - 1);
  return next;
}

export function alignmentRegionFromBounds(bounds, calibration) {
  const x0 = Math.min(bounds.x0, calibration.width - 2);
  const x1 = Math.max(bounds.x1, x0 + 1);
  const wavelengths = [calibration.wavelengths[x0], calibration.wavelengths[x1]];
  return { wavelengthMin: Math.min(...wavelengths), wavelengthMax: Math.max(...wavelengths),
    topPercent: 100 * bounds.y0 / calibration.height,
    bottomPercent: 100 * (bounds.y1 + 1) / calibration.height };
}


// Geometry for editing the overlay and remembering cursor positions. Pixel
// intensities and all measurement arithmetic stay on the server.
export function alignmentRegionGeometry(calibration, region) {
  const { wavelengthMin, wavelengthMax, topPercent, bottomPercent } = region;
  if (![wavelengthMin, wavelengthMax, topPercent, bottomPercent].every(Number.isFinite)
    || wavelengthMin < 0 || wavelengthMin >= wavelengthMax || topPercent < 0
    || topPercent >= bottomPercent || bottomPercent > 100) {
    return { error: 'Choose increasing wavelength and vertical limits (0–100%).' };
  }
  const { wavelengths, timedelays, width, height, time_unit: unit } = calibration || {};
  if (!width || !height || wavelengths?.length !== width || timedelays?.length !== height) {
    return { error: 'Waiting for calibrated axes from the Live image.' };
  }
  const columns = wavelengths.flatMap((wavelength, index) =>
    wavelength >= wavelengthMin && wavelength <= wavelengthMax ? [index] : []);
  if (!columns.length) return { error: 'Selected wavelengths are outside the calibrated camera image.' };
  const y0 = Math.min(height - 1, Math.floor(height * topPercent / 100 + 1e-9));
  const y1 = Math.min(height, Math.max(y0 + 1, Math.ceil(height * bottomPercent / 100 - 1e-9))) - 1;
  const times = timedelays.slice(y0, y1 + 1);
  return { bounds: { x0: columns[0], x1: columns[columns.length - 1], y0, y1 },
    timeUnit: unit, timeMin: Math.min(...times), timeMax: Math.max(...times) };
}
