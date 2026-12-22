import { activeDelayPoints, MM_PER_PS, parseDelayPointsText, STAGE_MIN_MM, STAGE_MAX_MM } from './shared';

export const REAL_ZERO_MANIFEST_SCHEMA = 'pyconlyse-v0-real-zero-v1';

export function validateRealZeroForScan(zero, settings) {
  if (!Number.isFinite(zero)) throw new Error('The saved Real Zero must be a finite number.');
  const delays = parseDelayPointsText(activeDelayPoints(settings).join('\n'), zero);
  for (const delay of [0, ...delays]) {
    const position = -(delay + zero) * MM_PER_PS;
    if (position < STAGE_MIN_MM || position > STAGE_MAX_MM) {
      throw new Error(`Real Zero puts delay ${delay} ps outside the V0 stage limits.`);
    }
  }
  return zero;
}

export function loadRealZeroManifest(manifest, settings) {
  if (manifest.status !== 'completed') throw new Error('Select a completed Real Zero calibration manifest.');
  return validateRealZeroForScan(manifest.real_zero?.real_zero_ps, settings);
}
