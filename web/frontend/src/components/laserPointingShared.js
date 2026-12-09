export const API_BASE = (process.env.REACT_APP_API_BASE || '/api').replace(/\/$/, '');

export const pointNumber = (name) => {
  const match = String(name || '').match(/^point(\d+)$/i);
  return match ? Number(match[1]) : null;
};

export const actuatorGroupForPoint = (name) => {
  const number = pointNumber(name);
  if (number >= 1 && number <= 3) return 1;
  if (number >= 4 && number <= 6) return 2;
  return 0;
};

export const actuatorGroupForRole = (role, groups = {}) => {
  const actuatorGroups = Object.entries(groups)
    .filter(([name, roles]) => /^actuators/i.test(name) && Array.isArray(roles));
  const index = actuatorGroups.findIndex(([, roles]) => roles.includes(role));
  return index < 0 ? 0 : index + 1;
};

export const actuatorVisualState = (actuator = {}) => {
  const connection = String(actuator.hardware_connection_state || '').toUpperCase();
  const state = String(actuator.state || 'UNKNOWN').toUpperCase().split('.').pop();
  if (actuator.disconnected || [
    'DISCONNECTED', 'POWER_OFF', 'POWER_STATUS_UNAVAILABLE',
  ].includes(connection) || ['FAULT', 'OFF', 'UNKNOWN', 'UNREACHABLE'].includes(state)) {
    return 'disconnected';
  }
  if (actuator.ready
    || connection === 'READY'
    || String(actuator.initialization_state || '').toUpperCase() === 'SUCCEEDED') {
    return 'ready';
  }
  if (state === 'MOVING') return 'moving';
  return 'standby';
};

export const pointAperture = (settings = {}) => {
  const candidates = Object.entries(settings)
    .filter(([role]) => role.includes('CrimpingDiaphragm'))
    .map(([, value]) => Number(value))
    .filter((value) => Number.isFinite(value) && value >= 0);
  // The inactive diaphragm is parked at its measured open plateau. The
  // smaller opening is therefore the diaphragm that defines this point.
  return candidates.length ? Math.min(...candidates) : null;
};

export const formatOpticalValue = (value) => {
  const numeric = Number(value);
  if (!Number.isFinite(numeric)) return '—';
  return Number.isInteger(numeric) ? numeric.toFixed(0) : numeric.toFixed(1);
};

export const finiteNumber = (value) => {
  if (value === null || value === undefined || value === '') return null;
  const numeric = Number(value);
  return Number.isFinite(numeric) ? numeric : null;
};

export const roundnessError = (observation = {}) => (
  finiteNumber(observation.roundness_error_pct)
  ?? finiteNumber(observation.error_px)
);

export const centeringError = (observation = {}) => finiteNumber(observation.centering_error_px);

export const symmetryError = (observation = {}) => finiteNumber(observation.symmetry_error_pct);

export const formatOpticalStatusValue = (role, value) => {
  const normalized = String(role || '').toLowerCase().replace(/[ -]/g, '_');
  if (/shutter|flipper/.test(normalized)) {
    const state = String(value || '').toUpperCase();
    if (state === 'UP_BLOCKED') return 'UP · BLOCKED';
    if (state === 'DOWN_CLEAR') return 'DOWN · CLEAR';
    if (state === 'RIGHT') return 'DOWN';
    if (state === 'LEFT') return 'UP · BLOCKED';
    if (['BETWEEN', 'CONFLICT', 'UNKNOWN'].includes(state)) return state;
  }
  const numeric = finiteNumber(value);
  if (numeric === null) return '—';
  if (/shutter|flipper/.test(normalized)) {
    if (Math.abs(numeric + 1) <= 0.2) return '−1';
    if (Math.abs(numeric - 1) <= 0.2) return '+1';
    return 'UNKNOWN';
  }
  if (/diaphragm|halfwaveplate|half_wave_plate|lambda/.test(normalized)) {
    return `${Number.isInteger(numeric) ? numeric.toFixed(0) : numeric.toFixed(1)}%`;
  }
  return formatOpticalValue(numeric);
};

export const stateName = (value) => String(value || 'UNKNOWN').toUpperCase().split('.').pop();

export const componentVisualState = (component = {}) => {
  const state = stateName(component.state);
  if (component.disconnected || ['FAULT', 'OFF', 'UNKNOWN', 'UNREACHABLE'].includes(state)) {
    return 'disconnected';
  }
  if (state === 'MOVING') return 'moving';
  if (component.ready || ['ON', 'RUNNING'].includes(state)) return 'ready';
  return actuatorVisualState(component);
};

export const laserSnapshotErrorMessage = (error) => {
  const message = String(error?.message || error || 'Snapshot failed');
  if (/API_CommandTimedOut|not able to acquire serialization/i.test(message)) {
    return 'LaserPointing controller is busy; retrying automatically…';
  }
  return message;
};

export const cameraVisibilityWarning = (camera = {}) => {
  if (camera.ambient_light_high) {
    const rawName = String(camera.device || 'Camera').split('/').pop();
    const cameraName = rawName.replace(/_V0$/i, '').replace(/^Cam(\d+)$/i, 'Camera $1');
    const background = finiteNumber(camera.beam_background);
    const brightFraction = finiteNumber(camera.beam_foreground_fraction);
    const measurement = background !== null && brightFraction !== null
      ? ` Background is ${background.toFixed(0)}/255 and ${(100 * brightFraction).toFixed(0)}% of the image is bright.`
      : '';
    return `${cameraName} cannot be used for alignment: external room light is blocking beam detection.${measurement} Switch off the room light or shield ${cameraName}. Automatic alignment is blocked until a distinct beam is visible.`;
  }
  if (!camera.centroid_valid) {
    const diagnosis = camera.beam_visibility_message || 'Laser centroid is not visible.';
    return `${diagnosis} Start automatic search prepares the optical route and checks the beam before adjusting mirrors.`;
  }
  return '';
};
