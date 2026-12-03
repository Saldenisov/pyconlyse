import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import useFrameDisplayRate from '../useFrameDisplayRate';
import FrameDisplayRate from './FrameDisplayRate';
import LaserPointPresetEditor from './LaserPointPresetEditor';
import LaserOpticalDiagram from './LaserOpticalDiagram';
import BeamOverlaySettings, { gaussianDisplayEllipses, useBeamOverlaySettings } from './BeamOverlaySettings';
import BeamSymmetryDiagnostic from './BeamSymmetryDiagnostic';
import { fetchWithHardwareApproval } from '../api/csrfRequest';
import './LaserPointingController.css';

const API_BASE = (process.env.REACT_APP_API_BASE || '/api').replace(/\/$/, '');
const SOURCE_STAGED_MODE = 'source_staged';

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

const pointSensitivity = (name) => {
  const number = pointNumber(name);
  if ([1, 4].includes(number)) return 'Wide';
  if ([2, 5].includes(number)) return 'Medium';
  if ([3, 6].includes(number)) return 'Fine';
  return 'Preset';
};

const formatOpticalValue = (value) => {
  const numeric = Number(value);
  if (!Number.isFinite(numeric)) return '—';
  return Number.isInteger(numeric) ? numeric.toFixed(0) : numeric.toFixed(1);
};

const finiteNumber = (value) => {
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

const stateName = (value) => String(value || 'UNKNOWN').toUpperCase().split('.').pop();

const componentVisualState = (component = {}) => {
  const state = stateName(component.state);
  if (component.disconnected || ['FAULT', 'OFF', 'UNKNOWN', 'UNREACHABLE'].includes(state)) {
    return 'disconnected';
  }
  if (state === 'MOVING') return 'moving';
  if (component.ready || ['ON', 'RUNNING'].includes(state)) return 'ready';
  return actuatorVisualState(component);
};

export const ComponentStatusPanel = ({ snapshot = {} }) => {
  const cards = [];
  const camera = snapshot.camera || {};
  if (camera.device) {
    cards.push({
      key: 'camera',
      caption: 'Camera',
      indicators: [{
        label: stateName(camera.state),
        visualState: componentVisualState(camera),
        title: camera.device,
      }],
    });
  }

  Object.entries(snapshot.groups || {})
    .filter(([name, roles]) => /^actuators/i.test(name) && Array.isArray(roles))
    .forEach(([name, roles], index) => {
      const indicators = roles.map((role) => {
        const actuator = (snapshot.actuators || []).find((item) => item.role === role) || {};
        return {
          label: /x/i.test(role) ? 'X' : (/y/i.test(role) ? 'Y' : role),
          visualState: componentVisualState(actuator),
          title: actuator.device || role,
        };
      });
      cards.push({ key: name, caption: `Standa ${index + 1}`, indicators });
    });

  (snapshot.other_devices || snapshot.diaphragms || []).forEach((device) => {
    cards.push({
      key: device.role,
      caption: device.role,
      value: formatOpticalStatusValue(
        device.role,
        device.control_type === 'flipper'
          ? device.commanded_flipper_state : device.position,
      ),
      title: device.device,
    });
  });

  (snapshot.manual_devices || []).forEach((device) => {
    const value = (device.axes || []).map((axis) => (
      `A${axis.axis} ${formatOpticalStatusValue(device.role, axis.position)}`
    )).join(' · ') || stateName(device.state);
    cards.push({
      key: device.role,
      caption: device.role,
      value,
      title: device.device,
    });
  });

  return (
    <section className="laser-component-status-panel" aria-label="Main components live status">
      <div className="laser-section-heading">
        <strong>Main components · live status</strong>
        <span>Readback / flipper command</span>
      </div>
      <div className="laser-component-status-grid">
        {cards.map((card) => (
          <div className="laser-component-status-card" key={card.key} title={card.title || ''}>
            <span className="laser-component-status-caption">{card.caption}</span>
            {card.indicators ? (
              <span className="laser-component-indicators">
                {card.indicators.map((indicator) => (
                  <span key={`${card.key}-${indicator.label}`} title={indicator.title}>
                    <i className={`laser-state-dot state-${indicator.visualState}`} />
                    {indicator.label}
                  </span>
                ))}
              </span>
            ) : (
              <strong className="laser-component-status-value">{card.value}</strong>
            )}
          </div>
        ))}
      </div>
    </section>
  );
};

const OpticalPointState = ({ point, points, snapshot, onEdit, onApplyPoint, onMoveOptic, onMoveAxis,
  onMoveStage, onStopStage, disabled, pointDisabled, movableAxisRoles }) => {
  if (!point) return null;

  return (
    <div className="laser-point-state" aria-label={`${point.name} optical state`}>
      <div className="laser-point-state-heading">
        <strong>Layout</strong>
      </div>
      <div className="laser-aperture-list">
        <LaserOpticalDiagram point={point} points={points} snapshot={snapshot}
          onEdit={onEdit} onApplyPoint={onApplyPoint} onMoveOptic={onMoveOptic}
          onMoveAxis={onMoveAxis} onMoveStage={onMoveStage} onStopStage={onStopStage}
          disabled={disabled} pointDisabled={pointDisabled} movableAxisRoles={movableAxisRoles} />
      </div>
    </div>
  );
};

const CAMERA_NUMERIC_PARAMETERS = [
  {
    name: 'center_gravity_threshold',
    label: 'Threshold CG',
    minValue: 0,
    maxValue: 255,
  },
  { name: 'offsetX', label: 'Offset X' },
  { name: 'offsetY', label: 'Offset Y' },
  { name: 'exposure_time', label: 'Exposure (µs)', min: 'exposure_min', max: 'exposure_max', step: 'any' },
  { name: 'gain', label: 'Gain', min: 'gain_min', max: 'gain_max', step: 'any' },
  { name: 'width', label: 'Width', min: 'width_min', max: 'width_max' },
  { name: 'height', label: 'Height', min: 'height_min', max: 'height_max' },
];

const CAMERA_PARAMETER_NAMES = CAMERA_NUMERIC_PARAMETERS.map(({ name }) => name);
const CAMERA_ADVANCED_PARAMETERS = CAMERA_NUMERIC_PARAMETERS.filter(
  ({ name }) => name !== 'center_gravity_threshold'
);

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

export const ApertureCaptureTrace = ({ capture = {}, progress = {} }) => {
  const points = Object.values(capture).filter((item) => item && typeof item === 'object' && item.role);
  if (!points.length) return null;
  return <section className="laser-capture-trace" aria-label="Automatic aperture capture trace">
    <strong>{capture.stage || 'Coarse'} · aperture capture</strong>
    {progress.message && <div role="status">{progress.message}</div>}
    {points.map((point) => <details key={point.point} open={point.phase === 'scanning'}>
      <summary>{point.role.replace('CrimpingDiaphragm', 'D')} · {point.point} · {' '}
        {Number.isFinite(point.closed) ? `${point.closed.toFixed(2)}%`
          : (point.phase === 'interrupted' ? 'stopped at open-beam check' : 'scanning from 100%')}
        {' '}→ target {point.nominal}% · {point.target_reached ? 'target reached' : 'target not reached'}</summary>
      <table><thead><tr><th>Opening (%)</th><th>Beam</th><th>Area (px)</th><th>X / Y (px)</th></tr></thead>
        <tbody>{(point.samples || []).map((sample, index) => <tr key={index}>
          <td>{sample.position.toFixed(2)}</td><td>{sample.visible ? 'visible' : 'lost'}</td>
          <td>{sample.area ?? '—'}</td><td>{sample.centroid?.map((v) => Number(v).toFixed(2)).join(' / ') || '—'}</td>
        </tr>)}</tbody></table>
    </details>)}
  </section>;
};

const PROFILE_COLORS = [
  '#39d0ff', '#35e0a1', '#7be04b', '#c8e43d', '#ffd23d',
  '#ff9f31', '#ff6b45', '#f0447d', '#c05cff',
];

const signedMotorDelta = (value) => {
  const numeric = finiteNumber(value);
  if (numeric === null) return '—';
  return `${numeric >= 0 ? '+' : ''}${numeric.toFixed(2)}`;
};

export const alignmentActivityText = (progress = {}) => {
  const phase = String(progress.phase || '').toLowerCase();
  const point = String(progress.point || progress.measured_point || '').replace(/^point/i, 'point ');
  if (!phase) return null;
  if (phase === 'confirming_centering') return {
    title: progress.fast_alignment ? 'Measuring open/closed displacement' : 'Confirming centering with independent repeats',
    detail: progress.fast_alignment ? 'One fresh image pair at the current position' : 'Rechecking reference and candidate after return; ellipticity is separate',
  };
  if (phase === 'centering_confirmed' || phase === 'centering_probe_rejected') return {
    title: phase === 'centering_confirmed' ? (progress.fast_alignment ? 'Measured improvement kept' : 'Centering confirmed') : 'Unconfirmed improvement rejected',
    detail: `Center spread ${centeringError(progress)?.toFixed(2) ?? '—'} px · ellipticity ${finiteNumber(progress.ellipticity_error_pct)?.toFixed(2) ?? '—'}% (diagnostic)`,
  };
  if (phase === 'finished' && progress.alignment_objective === 'centering') return {
    title: 'Centering verified for selected points',
    detail: progress.ellipticity_passed === false
      ? 'Repeated centering checks passed; ellipticity remains outside its separate tolerance'
      : 'Repeated centering checks passed; shape is reported separately',
  };
  if (phase === 'starting') {
    return { title: 'Preparing automatic alignment', detail: 'Checking camera and optical sequence' };
  }
  if (phase === 'preparing_axes') {
    return { title: 'Preparing alignment mounts', detail: progress.message || progress.role || '' };
  }
  if (phase === 'preparing_source_aperture') {
    return { title: 'Preparing DM source spot', detail: progress.message || '' };
  }
  if (phase === 'baseline_captured') {
    return {
      title: 'Initial alignment captured',
      detail: progress.message || 'Pre-search actuator and optical state is ready for restore',
    };
  }
  if (phase === 'applying_point') {
    const role = progress.optical_role ? ` · ${progress.optical_role}` : '';
    const target = progress.optical_target !== undefined
      ? ` → ${formatOpticalValue(progress.optical_target)}` : '';
    return { title: `Moving optics to ${point || 'the next point'}`, detail: `${role}${target}`.replace(/^ · /, '') };
  }
  if (phase === 'moving_actuators') {
    const roles = Array.isArray(progress.actuator_roles) ? progress.actuator_roles : [];
    const deltas = Array.isArray(progress.move_delta) ? progress.move_delta : [];
    const changes = roles.map((role, index) => `${role} ${signedMotorDelta(deltas[index])}`);
    return {
      title: `Adjusting ${progress.group || 'Standa pair'}`,
      detail: changes.filter(Boolean).join(' · ') || `Candidate ${JSON.stringify(progress.actuator_position || [])}`,
    };
  }
  if (phase === 'capturing_profiles') {
    return {
      title: `Capturing ${point || 'beam'} profile`,
      detail: `Frame ${progress.sample || '?'} of ${progress.samples || '?'}`,
    };
  }
  if (phase === 'calculating_profiles') {
    return {
      title: `Calculating profiles at ${point || 'current point'}`,
      detail: 'Fitting nine iso-intensity contours from the outer beam to the core',
    };
  }
  if (phase === 'measuring') {
    const error = roundnessError(progress);
    return {
      title: `${point || 'Beam'} profiles measured`,
      detail: error === null
        ? 'Evaluating roundness'
        : `Roundness error ${error.toFixed(2)}% · ${progress.group || 'active pair'}`,
    };
  }
  if (phase === 'verifying') {
    return { title: 'Verifying both optical planes', detail: `Motor step ${formatOpticalValue(progress.motor_step)}` };
  }
  if (phase === 'cycling_aperture') {
    const cycle = progress.aperture_cycle ? `Cycle ${progress.aperture_cycle}` : '';
    return {
      title: `Cycling ${progress.aperture_role || 'aperture'}`,
      detail: progress.message || cycle,
    };
  }
  if (phase === 'aperture_cycle_measured') {
    const error = roundnessError(progress);
    return {
      title: 'Aperture response measured',
      detail: progress.message || (error === null ? 'Evaluating drift and roundness' : `Roundness error ${error.toFixed(2)}%`),
    };
  }
  if (phase === 'probe_rejected') {
    return { title: 'Probe rejected — beam disappeared', detail: progress.message || 'Returning to the last visible position' };
  }
  if (phase === 'restoring_last_visible_position') {
    return { title: 'Restoring last visible position', detail: progress.message || 'Rejected actuator move is being reversed' };
  }
  if (phase === 'retaining_last_measured_good_position') {
    return { title: 'Keeping latest measured-good alignment', detail: progress.message || 'Cancellation will not restore the pre-search state' };
  }
  if (phase === 'stopped_no_improvement') {
    return { title: 'Stopped after no improvement', detail: progress.message || 'Latest measured-good alignment is retained' };
  }
  if (phase === 'cancelling_keep_current') {
    return { title: 'Stopping — keeping current positions', detail: progress.message || 'Confirming that motion has stopped' };
  }
  if (phase === 'cancelled_keep_current') {
    return { title: 'Stopped — current alignment kept', detail: progress.message || 'No pre-search restore was requested' };
  }
  if (phase === 'restoring_initial_state') {
    return { title: 'Restoring pre-search alignment', detail: progress.message || progress.restoring_role || 'Restoring actuators and optics' };
  }
  if (phase === 'restored_initial_state') {
    return { title: 'Pre-search alignment restored', detail: progress.message || 'Automatic alignment was discarded' };
  }
  if (phase === 'restore_failed') {
    return { title: 'Restore failed', detail: progress.message || 'Check hardware state before moving again' };
  }
  if (phase === 'saving_manual_reference') {
    return { title: 'Saving current manual alignment', detail: progress.message || 'Creating the next-day reference' };
  }
  if (phase === 'finished') return { title: 'Alignment converged', detail: 'Final verification passed' };
  if (phase === 'not_converged') return { title: 'Alignment did not converge', detail: 'Best measured positions were retained' };
  if (phase === 'stopped_source_beam_unavailable') return { title: 'DM search stopped · spot unavailable', detail: progress.message };
  if (phase === 'laser_not_visible') return { title: 'Laser not visible', detail: progress.message || 'Search stopped safely' };
  if (phase === 'cancelled') return { title: 'Alignment stopped', detail: 'No further movement will be issued' };
  if (phase === 'error') return { title: 'Alignment error', detail: progress.message || 'Search stopped' };
  return { title: progress.message || phase.replace(/_/g, ' '), detail: '' };
};

const SourceStageResults = ({ stages }) => {
  if (!stages.length) return null;
  const latest = stages.at(-1);
  const recovered = finiteNumber(latest.restored_pct);
  const phaseName = (stage) => ({ coarse_check: 'Coarse ≤10 px', capture: 'P1/P4',
    medium: 'P2/P5', sensitive: 'P3/P6' }[stage.stage] || stage.stage || 'Alignment');
  const labels = {
    checking_beam: 'Checking spot', aligning: 'Aligning', verifying: 'Rechecking',
    verified: 'Verified', not_converged: 'Not converged',
    beam_unavailable: 'Spot unavailable', interrupted: 'Interrupted',
    observing: 'Observing without mirror movement', observed: 'Diagnostic recorded',
    geometry_unidentified: 'Clipping unidentified', coarse_complete: 'Coarse pass complete',
  };
  const checkResult = (stage, diaphragm) => {
    const check = stage.verification?.find((item) => item.diaphragm === diaphragm);
    if (!check) return '—';
    const error = finiteNumber(check.centering_worst_px);
    if (stage.purpose === 'diagnostic') {
      return <span>{check.geometry_usable === false ? 'Unidentified' : 'Observed'}
        {error === null ? '' : ` · ${error.toFixed(2)} px`}
        {finiteNumber(check.aperture_closed) === null ? '' : ` · iris ${formatOpticalValue(check.aperture_closed)}%`}
      </span>;
    }
    return <span className={check.centering_passed ? 'passed' : 'failed'}>
      {check.centering_passed ? 'Passed' : 'Failed'}{error === null ? '' : ` · ${error.toFixed(2)} px`}
    </span>;
  };
  return (
    <section className="laser-source-stages" aria-label="DM stages and diaphragm rechecks">
      <div role="status">
        <strong>DM stage {latest.target_pct}% · {phaseName(latest)}</strong> · {labels[latest.status] || latest.status}
        {recovered !== null && ` · Returned to ${formatOpticalValue(recovered)}%${latest.recovered ? ', spot confirmed' : ', spot unconfirmed'}`}
      </div>
      <table aria-label="DM step results">
        <thead><tr><th scope="col">Phase</th><th scope="col">DM target</th><th scope="col">DM readback</th><th scope="col">D1</th><th scope="col">D2</th></tr></thead>
        <tbody>{stages.map((stage, index) => (
          <tr key={`${stage.purpose}-${stage.stage}-${stage.target_pct}-${index}`} aria-current={stage === latest ? 'step' : undefined}>
            <td>{stage.purpose === 'diagnostic' ? 'Diagnostic' : phaseName(stage)}</td>
            <th scope="row">{stage.target_pct}%</th>
            <td>{finiteNumber(stage.actual_pct) === null ? '—' : `${formatOpticalValue(stage.actual_pct)}%`}</td>
            <td>{checkResult(stage, 1)}</td><td>{checkResult(stage, 2)}</td>
          </tr>
        ))}</tbody>
      </table>
    </section>
  );
};

const BeamProfileSummary = ({ progress = {} }) => {
  const contours = Array.isArray(progress?.beam_shape?.contours)
    ? progress.beam_shape.contours : [];
  if (!contours.length) return null;
  return (
    <div className="laser-profile-summary" aria-label="Beam profiles at multiple thresholds">
      <div className="laser-profile-heading">
        <strong>Beam profiles · threshold sweep</strong>
        <span>{contours.length} fitted contours</span>
      </div>
      <div className="laser-profile-levels">
        {contours.map((contour, index) => (
          <div key={`${contour.relative_height}-${index}`}>
            <i style={{ backgroundColor: PROFILE_COLORS[index % PROFILE_COLORS.length] }} />
            <span>{`${Math.round(Number(contour.relative_height) * 100)}%`}</span>
            <strong>{`${finiteNumber(contour.axis_roundness_pct)?.toFixed(1) || '—'}% round`}</strong>
            <small>{`r ${finiteNumber(contour.radius_px)?.toFixed(1) || '—'} px`}</small>
          </div>
        ))}
      </div>
    </div>
  );
};

export const measuredProfileSnapshot = (progress = {}) => {
  const shape = progress?.beam_shape;
  const dataUrl = typeof shape?.preview_data_url === 'string'
    && shape.preview_data_url.startsWith('data:image/png;base64,')
    ? shape.preview_data_url : '';
  if (!dataUrl) return null;
  const centroid = Array.isArray(shape.preview_centroid)
    ? {
      X: finiteNumber(shape.preview_centroid[0]),
      Y: finiteNumber(shape.preview_centroid[1]),
    }
    : null;
  return {
    dataUrl,
    centroid: centroid?.X !== null && centroid?.Y !== null ? centroid : null,
    point: progress.measured_point || progress.point || '',
  };
};

export const gaussianPrincipalAxes = (fit) => {
  if (!fit?.valid && fit?.reason !== 'Gaussian model does not describe this spot reliably') return [];
  const [x, y] = fit.centre || [];
  const major = Number(fit.sigma_major_px);
  const minor = Number(fit.sigma_minor_px);
  const angle = Number(fit.major_axis_angle_deg) * Math.PI / 180;
  if (![x, y, major, minor, angle].every(Number.isFinite) || minor <= 0 || major < minor) return [];
  return [[2 * major, angle], [2 * minor, angle + Math.PI / 2]].map(([length, direction]) => ({
    from: [x - length * Math.cos(direction), y - length * Math.sin(direction)],
    to: [x + length * Math.cos(direction), y + length * Math.sin(direction)],
  }));
};

export const gaussianModelEllipses = (fit) => {
  return gaussianDisplayEllipses(fit, 3);
};

export const drawBeamOverlays = (context, width, marker, contours, gaussianSeed = null, gaussianFit = null, settings = {}) => {
  if (settings.enabled === false) return;
  (settings.axes === false ? [] : gaussianPrincipalAxes(gaussianFit)).forEach((axis, index) => {
    context.save();
    context.globalAlpha = 1;
    context.strokeStyle = index ? '#00e5ff' : '#ffdf59';
    context.lineWidth = 1.5;
    context.setLineDash([]);
    context.beginPath();
    context.moveTo(...axis.from);
    context.lineTo(...axis.to);
    context.stroke();
    context.restore();
  });
  (settings.ellipses === false ? [] : contours).forEach((contour, index) => {
    const centreX = finiteNumber(contour?.centre?.[0]);
    const centreY = finiteNumber(contour?.centre?.[1]);
    const radius = finiteNumber(contour?.radius_px);
    const axisRatio = Math.max(0.05, Math.min(1, (finiteNumber(contour?.axis_roundness_pct) ?? 100) / 100));
    if (centreX === null || centreY === null || radius === null || radius <= 0) return;
    const major = finiteNumber(contour?.semi_major_px) ?? radius / Math.sqrt(axisRatio);
    const minor = finiteNumber(contour?.semi_minor_px) ?? radius * Math.sqrt(axisRatio);
    const angle = ((finiteNumber(contour?.major_axis_angle_deg) ?? 0) * Math.PI) / 180;
    context.save();
    context.globalAlpha = settings.opacity ?? .12;
    context.strokeStyle = contour.model === 'gaussian_2d' ? '#d798ff' : contour.kind === 'dark' ? '#00e5ff'
      : contour.kind === 'bright' ? '#ffdf59' : PROFILE_COLORS[index % PROFILE_COLORS.length];
    context.lineWidth = Math.max(1.3, width / 500);
    context.setLineDash(contour.model === 'radial_profile'
      ? (contour.kind === 'dark' ? [5, 3] : []) : (index % 2 ? [5, 3] : []));
    context.beginPath();
    context.ellipse(centreX, centreY, major, minor, angle, 0, Math.PI * 2);
    context.stroke();
    context.restore();
  });
};

const RadialProfile = ({ fit }) => {
  const radii = fit?.profile_radii_px;
  const intensity = fit?.profile_intensity;
  if (!fit?.valid || !Array.isArray(radii) || radii.length < 2
    || !Array.isArray(intensity) || intensity.length !== radii.length) return null;
  const lower = Math.min(...intensity);
  const span = Math.max(1, Math.max(...intensity) - lower);
  const maxRadius = Math.max(1, radii[radii.length - 1]);
  const x = (radius) => 30 + 280 * radius / maxRadius;
  const y = (value) => 102 - 84 * (value - lower) / span;
  return (
    <details className="laser-radial-profile">
      <summary>Radial profile · {fit.profile_kind}</summary>
      <svg viewBox="0 0 330 128" role="img" aria-label="Measured radial intensity profile"
        style={{ width: '100%', maxHeight: 160 }}>
        <path d="M30 12 V102 H310" fill="none" stroke="currentColor" />
        <polyline points={radii.map((radius, i) => `${x(radius)},${y(intensity[i])}`).join(' ')}
          fill="none" stroke="#b26700" strokeWidth="1.5" />
        {['bright', 'dark'].flatMap((kind) => (fit[`${kind}_radii_px`] || []).map((radius) => (
          <line key={`${kind}-${radius}`} x1={x(radius)} x2={x(radius)} y1="12" y2="102"
            stroke={kind === 'dark' ? '#008ba3' : '#b26700'} strokeDasharray={kind === 'dark' ? '3 3' : '1 3'} />
        )))}
        <text x="170" y="121" textAnchor="middle" fontSize="10">Radius (px)</text>
        <text x="24" y="14" textAnchor="end" fontSize="9">{Math.max(...intensity).toFixed(0)}</text>
        <text x="24" y="103" textAnchor="end" fontSize="9">{lower.toFixed(0)}</text>
      </svg>
    </details>
  );
};

export const CameraPreview = ({
  camera,
  controllerName = '',
  enabled = true,
  state = 'UNKNOWN',
  history = [],
  progress = {},
  tolerance = 0,
  hasTranslation = false,
  showAutomaticContours = false,
  gaussianOverlay = false,
  radialOverlay = false,
  onRefresh,
  onFrame,
}) => {
  const canvasRef = useRef(null);
  const frameRequestsInFlight = useRef(0);
  const frameRequestNumber = useRef(0);
  const lastAcceptedFrame = useRef({ order: -Infinity, id: null, request: 0 });
  const displayedFrames = useRef({ id: null, count: 0 });
  const [frame, setFrame] = useState(null);
  const [centroid, setCentroid] = useState(null);
  const [liveContours, setLiveContours] = useState([]);
  const [liveGaussianFit, setLiveGaussianFit] = useState(null);
  const [liveSymmetry, setLiveSymmetry] = useState(null);
  const [overlaySettings, setOverlaySettings] = useBeamOverlaySettings(camera);
  const [liveBeamCentre, setLiveBeamCentre] = useState(null);
  const [gaussianFitError, setGaussianFitError] = useState('');
  const [frameError, setFrameError] = useState('');
  const [controlError, setControlError] = useState('');
  const [cameraAction, setCameraAction] = useState('');
  const [cameraInfo, setCameraInfo] = useState({});
  const [parameters, setParameters] = useState({});
  const [parameterBusy, setParameterBusy] = useState('');
  const [cameraControlsLoaded, setCameraControlsLoaded] = useState(false);
  const [cameraInfoLoading, setCameraInfoLoading] = useState(false);
  const [requestedGrabbing, setRequestedGrabbing] = useState(null);
  const previewEnabled = requestedGrabbing ?? enabled;
  const activity = alignmentActivityText(progress);
  const beamContours = useMemo(
    () => (Array.isArray(progress?.beam_shape?.contours)
      ? progress.beam_shape.contours : []),
    [progress]
  );
  const profileSnapshot = useMemo(
    () => measuredProfileSnapshot(progress),
    [progress]
  );
  const useGaussianOverlay = radialOverlay || gaussianOverlay || showAutomaticContours;
  const displayedContours = useMemo(() => {
    if (!overlaySettings.enabled || !overlaySettings.ellipses) return [];
    return useGaussianOverlay
      ? (radialOverlay ? liveContours : gaussianDisplayEllipses(liveGaussianFit, overlaySettings.count))
      : beamContours;
  }, [overlaySettings.enabled, overlaySettings.ellipses, overlaySettings.count,
    useGaussianOverlay, radialOverlay, liveGaussianFit, liveContours, beamContours]);
  const useMeasuredSnapshot = !useGaussianOverlay && profileSnapshot && beamContours.length > 0;
  const { hz, frameDisplayed } = useFrameDisplayRate(camera,
    Boolean(previewEnabled && !useMeasuredSnapshot));

  useEffect(() => {
    if (requestedGrabbing !== null
      && enabled === requestedGrabbing
      && !cameraAction) {
      setRequestedGrabbing(null);
    }
  }, [cameraAction, enabled, requestedGrabbing]);

  const loadCameraInfo = useCallback(async () => {
    if (!camera) return;
    try {
      const response = await fetch(
        `${API_BASE}/camera/${encodeURIComponent(camera)}/info`,
        { credentials: 'include' }
      );
      const payload = await response.json();
      if (!response.ok || !payload.success) {
        throw new Error(payload.error || `Camera information failed (${response.status})`);
      }
      const nextInfo = payload.camera_info || {};
      const nextParameters = {};
      CAMERA_PARAMETER_NAMES.forEach((name) => {
        if (nextInfo[name] !== undefined && nextInfo[name] !== null) {
          nextParameters[name] = nextInfo[name];
        }
      });
      setCameraInfo(nextInfo);
      setParameters(nextParameters);
    } catch (requestError) {
      setControlError(requestError.message);
    }
  }, [camera]);

  useEffect(() => {
    lastAcceptedFrame.current = { order: -Infinity, id: null, request: 0 };
    displayedFrames.current = { id: null, count: 0 };
    setFrame(null);
    setLiveGaussianFit(null);
    setLiveSymmetry(null);
    setLiveBeamCentre(null);
    setGaussianFitError('');
    setCameraInfo({});
    setParameters({});
    setCameraControlsLoaded(false);
    setCameraInfoLoading(false);
  }, [camera]);

  useEffect(() => {
    if (camera) loadCameraInfo();
  }, [camera, loadCameraInfo]);

  const handleCameraControlsToggle = async (event) => {
    if (!event.currentTarget.open || cameraControlsLoaded) return;
    setCameraControlsLoaded(true);
    setCameraInfoLoading(true);
    await loadCameraInfo();
    setCameraInfoLoading(false);
  };

  const loadFrame = useCallback(async (signal) => {
    // Keep transport moving while the previous PNG is decoded, with a bounded
    // window rather than a growing request/frame queue.
    if (!camera || frameRequestsInFlight.current >= 2) return;
    frameRequestsInFlight.current += 1;
    const requestNumber = ++frameRequestNumber.current;
    try {
      const requestedAt = performance.now();
      const response = await fetch(
        `${API_BASE}/camera/${encodeURIComponent(camera)}/image?format=png${useGaussianOverlay ? `&contours=${radialOverlay ? 'radial' : 'gaussian'}${radialOverlay ? '' : '&symmetry=1'}` : ''}`,
        { credentials: 'include', signal }
      );
      const binaryFrame = response.ok
        && response.headers?.get('Content-Type')?.includes('image/png');
      const payload = binaryFrame
        ? JSON.parse(response.headers.get('X-Camera-Metadata') || '{}')
        : await response.json();
      if (signal?.aborted) return;
      if (!response.ok || !payload.success) {
        if (response.status === 409 && payload.grabbing === false) {
          setFrame(null);
          setCentroid(null);
          setLiveContours([]);
          setLiveSymmetry(null);
          setFrameError('');
          return;
        }
        throw new Error(payload.error || `Image request failed (${response.status})`);
      }
      if (binaryFrame) {
        const blob = await response.blob();
        if (signal?.aborted) return;
        const id = response.headers.get('X-Camera-Frame-Id');
        const order = Number(payload.observed_at ?? requestNumber);
        if (!id || !Number.isFinite(order)) throw new Error('Camera frame identity is missing');
        if (order < lastAcceptedFrame.current.order) return;
        if (id === lastAcceptedFrame.current.id) {
          lastAcceptedFrame.current = { order, id, request: Math.max(requestNumber, lastAcceptedFrame.current.request) };
          return;
        }
        const receivedAt = performance.now();
        const bitmap = await createImageBitmap(blob);
        if (signal?.aborted || order < lastAcceptedFrame.current.order
          || id === lastAcceptedFrame.current.id) {
          bitmap.close();
          return;
        }
        lastAcceptedFrame.current = { order, id, request: Math.max(requestNumber, lastAcceptedFrame.current.request) };
        setFrame({ bitmap, id, width: bitmap.width, height: bitmap.height,
          transferMs: receivedAt - requestedAt, decodeMs: performance.now() - receivedAt,
          readyAt: performance.now(), serverTiming: response.headers.get('Server-Timing') || '' });
      } else {
        setFrame(payload.image);
      }
      const fit = radialOverlay ? payload.beam_centre : payload.gaussian_fit;
      setCentroid(useGaussianOverlay
        ? (fit?.valid ? { X: fit.centre[0], Y: fit.centre[1] } : null)
        : payload.cg_position || null);
      setLiveContours(useGaussianOverlay && fit?.valid && Array.isArray(payload.contours) ? payload.contours : []);
      setLiveGaussianFit(payload.gaussian_fit || null);
      setLiveSymmetry(payload.elliptical_symmetry || null);
      setLiveBeamCentre(payload.beam_centre || null);
      setGaussianFitError(useGaussianOverlay ? payload.contour_error || '' : '');
      setFrameError('');
    } catch (requestError) {
      if (signal?.aborted || requestNumber < lastAcceptedFrame.current.request) return;
      setFrameError(requestError.message);
    } finally {
      frameRequestsInFlight.current -= 1;
    }
  }, [camera, useGaussianOverlay, radialOverlay]);

  useEffect(() => {
    if (!previewEnabled) {
      lastAcceptedFrame.current = { order: -Infinity, id: null, request: 0 };
      setFrame(null);
      setCentroid(null);
      setLiveContours([]);
      setLiveGaussianFit(null);
      setLiveSymmetry(null);
      setLiveBeamCentre(null);
      setGaussianFitError('');
      setFrameError('');
      return undefined;
    }
    const controller = new AbortController();
    const poll = () => { loadFrame(controller.signal); };
    poll();
    const timer = setInterval(poll, 50);
    return () => { clearInterval(timer); controller.abort(); };
  }, [previewEnabled, loadFrame]);

  useEffect(() => () => frame?.bitmap?.close(), [frame]);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return undefined;

    if (useMeasuredSnapshot) {
      let active = true;
      const measuredImage = new Image();
      measuredImage.onload = () => {
        if (!active) return;
        canvas.width = measuredImage.naturalWidth;
        canvas.height = measuredImage.naturalHeight;
        const context = canvas.getContext('2d');
        context.drawImage(measuredImage, 0, 0);
        drawBeamOverlays(
          context,
          measuredImage.naturalWidth,
          profileSnapshot.centroid,
          beamContours, null, null, overlaySettings
        );
      };
      measuredImage.src = profileSnapshot.dataUrl;
      return () => {
        active = false;
      };
    }

    if (!frame?.bitmap
      && (!Array.isArray(frame) || !frame.length || !Array.isArray(frame[0]))) return undefined;
    const height = frame?.bitmap ? frame.height : Math.floor(frame.length / 3);
    const width = frame?.bitmap ? frame.width : frame[0].length;
    if (!height || !width) return undefined;

    canvas.width = width;
    canvas.height = height;
    const context = canvas.getContext('2d');
    if (frame.bitmap) {
      context.drawImage(frame.bitmap, 0, 0);
      if (displayedFrames.current.id !== frame.id) {
        displayedFrames.current = { id: frame.id, count: displayedFrames.current.count + 1 };
      }
      // Passive diagnostics: verify actual delivery/decode/draw timings without
      // adding controls or extra requests to the operator's live view.
      Object.assign(canvas.dataset, {
        previewFrameId: frame.id,
        previewFrameCount: String(displayedFrames.current.count),
        previewTransferMs: frame.transferMs.toFixed(2),
        previewDecodeMs: frame.decodeMs.toFixed(2),
        previewRenderWaitMs: (performance.now() - frame.readyAt).toFixed(2),
        previewServerTiming: frame.serverTiming,
      });
    } else {
      const image = context.createImageData(width, height);
      for (let y = 0; y < height; y += 1) {
        for (let x = 0; x < width; x += 1) {
          const offset = (y * width + x) * 4;
          image.data[offset] = frame[y][x];
          image.data[offset + 1] = frame[y + height][x];
          image.data[offset + 2] = frame[y + 2 * height][x];
          image.data[offset + 3] = 255;
        }
      }
      context.putImageData(image, 0, 0);
    }
    drawBeamOverlays(context, width, centroid, displayedContours,
      radialOverlay && liveBeamCentre?.valid ? liveBeamCentre.gaussian_centre : null,
      useGaussianOverlay ? liveGaussianFit : null, overlaySettings);
    frameDisplayed(frame.id || frame, camera);
    if (onFrame) onFrame(canvas.toDataURL('image/png'));
    return undefined;
  }, [frame, centroid, beamContours, displayedContours, profileSnapshot, useMeasuredSnapshot, frameDisplayed, camera, onFrame, radialOverlay, liveBeamCentre, liveGaussianFit, useGaussianOverlay, overlaySettings]);

  const setCameraGrabbing = async (action) => {
    if (!camera || cameraAction) return;
    const expectedGrabbing = action === 'start';
    if (!expectedGrabbing) {
      // Stop preview reads before sending StopGrabbing.  Reading the Tango
      // image attribute while stopped is active behavior: it starts grabbing.
      setRequestedGrabbing(false);
    }
    setCameraAction(action);
    setControlError('');
    try {
      const response = await fetchWithHardwareApproval(
        `${API_BASE}/camera/${encodeURIComponent(camera)}/grabbing`,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          credentials: 'include',
          body: JSON.stringify({ action }),
        }
      );
      const payload = await response.json();
      if (!response.ok || !payload.success) {
        throw new Error(payload.error || `Camera ${action} failed (${response.status})`);
      }
      if (Boolean(payload.grabbing) !== expectedGrabbing || payload.state_confirmed === false) {
        throw new Error(
          `${action === 'start' ? 'Start' : 'Stop'} command sent, but the camera still reports grabbing ${payload.grabbing ? 'ON' : 'OFF'}.`
        );
      }
      setRequestedGrabbing(expectedGrabbing);
      if (onRefresh) await onRefresh();
      await loadCameraInfo();
    } catch (requestError) {
      setRequestedGrabbing(null);
      setControlError(requestError.message);
    } finally {
      setCameraAction('');
    }
  };

  const writeParameter = async (name, nextValue) => {
    const rawValue = nextValue ?? parameters[name];
    if (!camera || parameterBusy || rawValue === undefined || rawValue === '') return;
    const value = name === 'format_pixel' ? rawValue : Number(rawValue);
    if (name !== 'format_pixel' && !Number.isFinite(value)) {
      setControlError(`${name} must be a number.`);
      return;
    }
    const definition = CAMERA_NUMERIC_PARAMETERS.find((item) => item.name === name);
    const minimum = finiteNumber(definition?.minValue ?? cameraInfo[definition?.min]);
    const maximum = finiteNumber(definition?.maxValue ?? cameraInfo[definition?.max]);
    if (name !== 'format_pixel' && minimum !== null && value < minimum) {
      setControlError(`${definition?.label || name} must be at least ${minimum}.`);
      return;
    }
    if (name !== 'format_pixel' && maximum !== null && value > maximum) {
      setControlError(`${definition?.label || name} must be at most ${maximum}.`);
      return;
    }
    if (String(value) === String(cameraInfo[name])) return;

    setParameterBusy(name);
    setControlError('');
    try {
      const response = await fetchWithHardwareApproval(
        `${API_BASE}/camera/${encodeURIComponent(camera)}/parameters`,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          credentials: 'include',
          body: JSON.stringify({ [name]: value }),
        }
      );
      const payload = await response.json();
      const result = payload.results?.[name];
      if (!response.ok || !payload.success || result?.success === false) {
        throw new Error(result?.error || payload.error || `${name} update failed (${response.status})`);
      }
      const confirmedValue = result?.value ?? value;
      setCameraInfo((current) => ({ ...current, [name]: confirmedValue }));
      setParameters((current) => ({ ...current, [name]: confirmedValue }));
      if (onRefresh) await onRefresh();
    } catch (requestError) {
      setControlError(requestError.message);
    } finally {
      setParameterBusy('');
    }
  };

  return (
    <section className="laser-camera-panel" aria-label="Camera preview">
      {camera && (
        <div className="laser-camera-toolbar">
          <span>{previewEnabled ? 'Grabbing' : `Acquisition stopped · device ${state}`}</span>
          <div className="laser-camera-actions">
            <button
              type="button"
              onClick={() => setCameraGrabbing(previewEnabled ? 'stop' : 'start')}
              disabled={Boolean(cameraAction)}
            >
              {['start', 'stop'].includes(cameraAction)
                ? `${cameraAction === 'start' ? 'Starting' : 'Stopping'} camera…`
                : `${previewEnabled ? 'Stop' : 'Start'} camera`}
            </button>
          </div>
        </div>
      )}
      <div className="laser-camera-frame">
        <canvas ref={canvasRef} />
        <FrameDisplayRate hz={hz} />
        {radialOverlay && liveBeamCentre?.valid && (
          <div className="laser-profile-frame-label">
            Radial profile · {liveBeamCentre.profile_kind}
            {liveBeamCentre.profile_kind === 'oscillatory' && ` · ${liveBeamCentre.dark_radii_px.length} dark rings`}
          </div>
        )}
        {!radialOverlay && useGaussianOverlay && liveGaussianFit?.valid && displayedContours.length > 0 && (
          <div className="laser-profile-frame-label">
            Gaussian fit · residual {(100 * liveGaussianFit.relative_rmse).toFixed(1)}%
          </div>
        )}
        {useMeasuredSnapshot && (
          <div className="laser-profile-frame-label">
            {`Measured profile frame${profileSnapshot.point ? ` · ${String(profileSnapshot.point).replace(/point/i, 'point ')}` : ''}`}
          </div>
        )}
        {activity && (
          <div className={`laser-camera-activity phase-${String(progress.phase || '').replace(/_/g, '-')}`}>
            <strong>{activity.title}</strong>
            {activity.detail && <span>{activity.detail}</span>}
          </div>
        )}
        {!useGaussianOverlay && displayedContours.length > 0 && (
          <div className="laser-profile-legend" aria-hidden="true">
            {displayedContours.map((contour, index) => (
              <span key={`${contour.relative_height}-${index}`}>
                <i style={{ backgroundColor: contour.model === 'gaussian_2d' ? '#d798ff' : contour.kind === 'dark' ? '#00e5ff' : contour.kind === 'bright' ? '#ffdf59' : PROFILE_COLORS[index % PROFILE_COLORS.length] }} />
                {contour.model === 'radial_profile' ? `${contour.kind} ${Number(contour.radius_px).toFixed(1)} px`
                  : `${contour.model === 'gaussian_2d' ? 'G ' : ''}${Math.round(Number(contour.relative_height) * 100)}%`}
              </span>
            ))}
          </div>
        )}
        {!frame && !profileSnapshot && (
          <div className="laser-camera-placeholder">
            <span>{previewEnabled
              ? 'Waiting for camera frame…'
              : `Acquisition stopped · device ${state}`}</span>
          </div>
        )}
      </div>
      {controlError && <div className="laser-inline-error">{controlError}</div>}
      {frameError && <div className="laser-inline-error">{frameError}</div>}
      {gaussianFitError && <div className="laser-fit-note" role="status">{radialOverlay ? 'Centre unavailable' : 'Gaussian overlay unavailable'}: {gaussianFitError}</div>}
      <BeamOverlaySettings settings={overlaySettings} setSettings={setOverlaySettings} />
      {radialOverlay ? <RadialProfile fit={liveBeamCentre} /> : <BeamProfileSummary progress={progress} />}
      {camera && (
        <details className="laser-camera-controls" onToggle={handleCameraControlsToggle}>
          <summary>Camera controls</summary>
          <div className="laser-camera-actions">
            <label className="laser-threshold-control">
              <span>Threshold CG</span>
              <input
                aria-label={`${controllerName || camera} threshold CG`}
                type="number"
                value={parameters.center_gravity_threshold ?? ''}
                min={0}
                max={255}
                step={1}
                disabled={Boolean(parameterBusy) || cameraInfoLoading}
                onChange={(event) => setParameters((current) => ({
                  ...current,
                  center_gravity_threshold: event.target.value,
                }))}
                onBlur={() => writeParameter('center_gravity_threshold')}
                onKeyDown={(event) => {
                  if (event.key === 'Enter') event.currentTarget.blur();
                }}
              />
            </label>
            <button
              type="button"
              aria-label="Apply beam detection threshold"
              title="Detection threshold, 0–255. Lower values include weaker pixels."
              onMouseDown={(event) => event.preventDefault()}
              onClick={() => writeParameter('center_gravity_threshold')}
              disabled={Boolean(parameterBusy) || cameraInfoLoading}
            >
              Apply threshold
            </button>

          </div>
          {cameraInfoLoading && (
            <div className="laser-camera-saving">Loading camera settings…</div>
          )}
          {cameraControlsLoaded && !cameraInfoLoading && (
            <div className="laser-camera-parameter-grid">
            {CAMERA_ADVANCED_PARAMETERS.map((parameter) => (
              <label key={parameter.name}>
                <span>{parameter.label}</span>
                <input
                  aria-label={parameter.label}
                  type="number"
                  value={parameters[parameter.name] ?? ''}
                  min={parameter.minValue ?? cameraInfo[parameter.min]}
                  max={parameter.maxValue ?? cameraInfo[parameter.max]}
                  step={parameter.step || 1}
                  disabled={Boolean(parameterBusy)}
                  onChange={(event) => setParameters((current) => ({
                    ...current,
                    [parameter.name]: event.target.value,
                  }))}
                  onBlur={() => writeParameter(parameter.name)}
                />
              </label>
            ))}
            </div>
          )}
          {parameterBusy && <div className="laser-camera-saving">Saving {parameterBusy}…</div>}
        </details>
      )}
      <div className="laser-diagnostics-grid">
      <section aria-label="Centre displacement diagnostic">
      <div className="laser-delta-heading">
        <strong>Centroid diagnostic</strong>
          <span>{useGaussianOverlay && !radialOverlay ? (liveGaussianFit?.valid
            ? `X ${liveGaussianFit.centre[0].toFixed(2)} px · Y ${liveGaussianFit.centre[1].toFixed(2)} px`
            : 'Gaussian centre unavailable')
            : radialOverlay ? 'Absolute camera position is diagnostic · alignment compares open/closed radial centres'
            : progress.score_metric === 'centering_error_px'
            ? 'Absolute camera position is diagnostic · alignment compares contour and aperture centers'
            : 'Display only · automatic alignment minimizes beam roundness error'}</span>
      </div>
      <DeltaVectorChart
        history={history}
        progress={progress}
        tolerance={tolerance}
        hasTranslation={hasTranslation}
      />
      </section>
      <BeamSymmetryDiagnostic measurement={liveSymmetry} />
      </div>
    </section>
  );
};

export const ConvergenceChart = ({ history = [], tolerance = 0, hasTranslation = false, objective = 'roundness' }) => {
  const centering = objective === 'centering';
  const symmetry = objective === 'symmetry';
  const observations = history
    .map((item) => ({
      elapsed: Number(item.elapsed_s),
      error: symmetry ? symmetryError(item) : centering ? centeringError(item) : roundnessError(item),
      group: Number(item.actuator_group),
      confirmed: item.confirmed,
    }))
    .filter((item) => Number.isFinite(item.elapsed) && Number.isFinite(item.error));

  if (!observations.length) {
    return (
      <div className="laser-convergence-empty">
        {symmetry ? 'The first measured intensity symmetry value will appear here during alignment.' : centering ? 'The first centering measurement will appear here when automatic alignment starts.' : 'The first beam-roundness measurement will appear here when automatic alignment starts.'}
      </div>
    );
  }

  const width = 640;
  const height = 210;
  const margin = { left: 48, right: 14, top: 14, bottom: 34 };
  const plotWidth = width - margin.left - margin.right;
  const plotHeight = height - margin.top - margin.bottom;
  const maxTime = Math.max(1, ...observations.map((item) => item.elapsed));
  const maxError = Math.max(1, Number(tolerance) || 0, ...observations.map((item) => item.error));
  const x = (value) => margin.left + (value / maxTime) * plotWidth;
  const y = (value) => margin.top + plotHeight - (value / maxError) * plotHeight;
  const polyline = observations.map((item) => `${x(item.elapsed)},${y(item.error)}`).join(' ');
  const toleranceY = y(Math.max(0, Math.min(maxError, Number(tolerance) || 0)));
  const group1Label = hasTranslation ? 'Near plane · Standa pair 1' : 'Diaphragm 1 · Standa pair 1';
  const group2Label = hasTranslation ? 'Far plane · Standa pair 2' : 'Diaphragm 2 · Standa pair 2';

  return (
    <div className="laser-convergence-wrap">
      <svg
        className="laser-convergence-chart"
        viewBox={`0 0 ${width} ${height}`}
        role="img"
        aria-label={symmetry ? 'Intensity symmetry convergence in percent' : centering ? 'Centering error convergence in pixels' : 'Beam roundness error convergence over elapsed time'}
      >
        {[0, 0.5, 1].map((fraction) => (
          <line
            key={`grid-${fraction}`}
            x1={margin.left}
            x2={width - margin.right}
            y1={margin.top + fraction * plotHeight}
            y2={margin.top + fraction * plotHeight}
            className="laser-chart-grid"
          />
        ))}
        <line x1={margin.left} x2={margin.left} y1={margin.top} y2={height - margin.bottom} className="laser-chart-axis" />
        <line x1={margin.left} x2={width - margin.right} y1={height - margin.bottom} y2={height - margin.bottom} className="laser-chart-axis" />
        {!symmetry && <line x1={margin.left} x2={width - margin.right} y1={toleranceY} y2={toleranceY} className="laser-chart-tolerance" />}
        <polyline points={polyline} className="laser-chart-line" />
        {observations.map((item, index) => (
          <circle
            key={`${item.elapsed}-${index}`}
            cx={x(item.elapsed)}
            cy={y(item.error)}
            r="4"
            className={`laser-chart-point group-${item.group}`}
          >
            <title>{`${item.elapsed.toFixed(1)} s · ${item.error.toFixed(2)}${symmetry ? '% intensity deviation' : centering ? ' px center spread' : '% roundness error'} · ${item.group === 1 ? group1Label : group2Label}${item.confirmed === false ? ' · rejected: not confirmed' : ''}`}</title>
          </circle>
        ))}
        <text x="8" y={margin.top + plotHeight / 2} className="laser-chart-label" transform={`rotate(-90 8 ${margin.top + plotHeight / 2})`}>{symmetry ? 'Intensity deviation (%)' : centering ? 'Center spread (px)' : 'Roundness error (%)'}</text>
        <text x={margin.left + plotWidth / 2} y={height - 7} className="laser-chart-label">Elapsed time (s)</text>
        <text x={margin.left - 7} y={margin.top + 4} textAnchor="end" className="laser-chart-tick">{maxError.toFixed(1)}</text>
        <text x={margin.left - 7} y={height - margin.bottom + 4} textAnchor="end" className="laser-chart-tick">0</text>
        <text x={margin.left} y={height - margin.bottom + 17} textAnchor="middle" className="laser-chart-tick">0</text>
        <text x={width - margin.right} y={height - margin.bottom + 17} textAnchor="middle" className="laser-chart-tick">{maxTime.toFixed(0)}</text>
      </svg>
      <div className="laser-convergence-legend">
        <span><i className="group-1" />{group1Label}</span>
        <span><i className="group-2" />{group2Label}</span>
        {!symmetry && <span><i className="tolerance" />{centering ? 'Centering tolerance' : 'Roundness tolerance'}</span>}
      </div>
    </div>
  );
};

export const measuredImageDelta = (item) => {
  const delta = item?.residual_px ?? item?.delta_px ?? item?.beam_shape?.residual_px;
  if (!Array.isArray(delta) || delta.length < 2) return null;
  const deltaX = finiteNumber(delta[0]);
  const deltaY = finiteNumber(delta[1]);
  if (deltaX === null || deltaY === null) return null;
  return { deltaX, deltaY, error: Math.hypot(deltaX, deltaY),
    group: Number(item.actuator_group) || actuatorGroupForPoint(item.point || item.measured_point) };
};

export function DeltaVectorChart({
  history = [],
  progress = {},
  tolerance = 0,
  hasTranslation = false,
}) {
  // Only measured image-pixel vectors belong here. Motor positions and a
  // scalar centring error cannot reconstruct a signed XY displacement.
  const observations = history.map(measuredImageDelta).filter(Boolean);
  const current = measuredImageDelta(progress);
  if (current) observations.push(current);
  else (progress.verification || progress.points || []).forEach((item) => {
    const verified = measuredImageDelta(item);
    if (verified) observations.push(verified);
  });

  const latest = observations[observations.length - 1];
  const safeTolerance = Math.max(0, Number(tolerance) || 0);
  const limit = Math.max(
    5,
    safeTolerance * 1.25,
    ...observations.flatMap((item) => [Math.abs(item.deltaX) * 1.15, Math.abs(item.deltaY) * 1.15])
  );
  const width = 360;
  const height = 310;
  const plotSize = 250;
  const left = 55;
  const top = 14;
  const centreX = left + plotSize / 2;
  const centreY = top + plotSize / 2;
  const scale = plotSize / (2 * limit);
  const x = (value) => centreX + value * scale;
  const y = (value) => centreY - value * scale;
  const trajectory = observations
    .map((item) => `${x(item.deltaX)},${y(item.deltaY)}`)
    .join(' ');
  const group1Label = hasTranslation ? 'Near plane · pair 1' : 'Diaphragm 1 · pair 1';
  const group2Label = hasTranslation ? 'Far plane · pair 2' : 'Diaphragm 2 · pair 2';
  const metric = (value, signed = false) => {
    if (!Number.isFinite(value)) return '— px';
    return `${signed && value >= 0 ? '+' : ''}${value.toFixed(2)} px`;
  };

  return (
    <div className="laser-delta-wrap">
      <div className="laser-convergence-legend">Open/closed displacement · latest recorded comparison</div>
      <div className="laser-delta-metrics" aria-label="Current XY delta values">
        <div><span>ΔX</span><strong>{metric(latest?.deltaX, true)}</strong></div>
        <div><span>ΔY</span><strong>{metric(latest?.deltaY, true)}</strong></div>
        <div><span>|Δ|</span><strong>{metric(latest?.error)}</strong></div>
      </div>
      <svg
        className="laser-delta-chart"
        viewBox={`0 0 ${width} ${height}`}
        role="img"
        aria-label="XY delta vector and trajectory centred on zero"
      >
        <rect x={left} y={top} width={plotSize} height={plotSize} className="laser-delta-background" />
        {[-0.5, 0.5].map((fraction) => (
          <React.Fragment key={fraction}>
            <line x1={x(limit * fraction)} x2={x(limit * fraction)} y1={top} y2={top + plotSize} className="laser-chart-grid" />
            <line x1={left} x2={left + plotSize} y1={y(limit * fraction)} y2={y(limit * fraction)} className="laser-chart-grid" />
          </React.Fragment>
        ))}
        <line x1={centreX} x2={centreX} y1={top} y2={top + plotSize} className="laser-delta-zero" />
        <line x1={left} x2={left + plotSize} y1={centreY} y2={centreY} className="laser-delta-zero" />
        <circle cx={centreX} cy={centreY} r={safeTolerance * scale} className="laser-chart-tolerance" />
        {observations.length > 1 && <polyline points={trajectory} className="laser-chart-line" />}
        {latest && (
          <line
            x1={centreX}
            y1={centreY}
            x2={x(latest.deltaX)}
            y2={y(latest.deltaY)}
            className="laser-delta-vector"
          />
        )}
        {observations.map((item, index) => (
          <circle
            key={`${item.deltaX}-${item.deltaY}-${index}`}
            cx={x(item.deltaX)}
            cy={y(item.deltaY)}
            r={index === observations.length - 1 ? 6 : 4}
            className={`laser-chart-point group-${item.group} ${index === observations.length - 1 ? 'current' : ''}`}
          >
            <title>{`ΔX ${item.deltaX.toFixed(2)} px · ΔY ${item.deltaY.toFixed(2)} px · ${item.group === 1 ? group1Label : group2Label}`}</title>
          </circle>
        ))}
        {!observations.length && (
          <text x={centreX} y={centreY - 12} className="laser-delta-empty">
            No measured open/closed comparison yet
          </text>
        )}
        <text x={centreX} y={height - 7} className="laser-chart-label">ΔX (px)</text>
        <text x="13" y={centreY} className="laser-chart-label" transform={`rotate(-90 13 ${centreY})`}>ΔY (px)</text>
        <text x={left} y={top + plotSize + 16} textAnchor="middle" className="laser-chart-tick">{(-limit).toFixed(1)}</text>
        <text x={centreX} y={top + plotSize + 16} textAnchor="middle" className="laser-chart-tick">0</text>
        <text x={left + plotSize} y={top + plotSize + 16} textAnchor="middle" className="laser-chart-tick">{limit.toFixed(1)}</text>
        <text x={left - 7} y={top + 4} textAnchor="end" className="laser-chart-tick">{limit.toFixed(1)}</text>
        <text x={left - 7} y={centreY + 4} textAnchor="end" className="laser-chart-tick">0</text>
        <text x={left - 7} y={top + plotSize + 4} textAnchor="end" className="laser-chart-tick">{(-limit).toFixed(1)}</text>
      </svg>
      <div className="laser-convergence-legend laser-delta-legend">
        <span><i className="group-1" />{group1Label}</span>
        <span><i className="group-2" />{group2Label}</span>
        <span><i className="tolerance" />{safeTolerance.toFixed(1)} px display guide</span>
      </div>
    </div>
  );
}

const CompactActuator = ({ actuator, disabled, active, lockReason, onMove }) => {
  const [step, setStep] = useState(1);
  const position = Number(actuator.position);
  const visualState = actuatorVisualState(actuator);
  const disconnected = visualState === 'disconnected';
  const ready = visualState === 'ready';
  const badge = disconnected ? 'DISCONNECTED' : (ready ? (active ? 'SELECTED' : 'READY') : 'NOT READY');
  const move = (direction) => {
    if (Number.isFinite(position)) onMove(actuator, position + direction * step);
  };

  return (
    <div
      className={`laser-actuator-row ${ready ? 'active' : 'locked'} ${active ? 'selected' : ''} ${disconnected ? 'disconnected' : ''}`}
      title={actuator.hardware_lifecycle_status || lockReason || ''}
    >
      <span className={`laser-state-dot state-${visualState}`} />
      <strong title={actuator.device}>{actuator.role}</strong>
      <span className={`laser-mount-lock ${ready ? 'active' : (disconnected ? 'disconnected' : 'locked')}`}>
        {badge}
      </span>
      <span className="laser-position">
        {Number.isFinite(position) ? position.toFixed(3) : '—'}
      </span>
      <button
        type="button"
        aria-label={`Decrease ${actuator.role} by ${step}`}
        onClick={() => move(-1)}
        disabled={disabled}
      >−</button>
      <label className="laser-actuator-step">
        <span>Step</span>
        <select
          aria-label={`${actuator.role} step size`}
          value={step}
          onChange={(event) => setStep(Number(event.target.value))}
        >
          {[0.5, 1, 2, 5].map((value) => (
            <option key={value} value={value}>{value}</option>
          ))}
        </select>
      </label>
      <button
        type="button"
        aria-label={`Increase ${actuator.role} by ${step}`}
        onClick={() => move(1)}
        disabled={disabled}
      >+</button>
    </div>
  );
};

const CompactManualAxis = ({ hardware, axis, disabled, onMove }) => {
  const [step, setStep] = useState(1);
  const position = Number(axis.position);
  const visualState = actuatorVisualState(hardware);
  const disconnected = visualState === 'disconnected';
  const move = (direction) => {
    if (Number.isFinite(position)) {
      onMove(hardware, axis.axis, position + direction * step);
    }
  };

  return (
    <div className={`laser-manual-axis ${disconnected ? 'disconnected' : ''}`}>
      <span className={`laser-state-dot state-${visualState}`} />
      <strong>Axis {axis.axis}</strong>
      <span className="laser-position">
        {Number.isFinite(position) ? position.toFixed(3) : '—'}
      </span>
      <button type="button" onClick={() => move(-1)} disabled={disabled || disconnected}>−</button>
      <select
        value={step}
        disabled={disabled || disconnected}
        onChange={(event) => setStep(Number(event.target.value))}
      >
        {[0.1, 0.5, 1, 2, 5, 10].map((value) => (
          <option key={value} value={value}>{value}</option>
        ))}
      </select>
      <button type="button" onClick={() => move(1)} disabled={disabled || disconnected}>+</button>
    </div>
  );
};

const ManualDevice = ({ hardware, disabled, onMove }) => (
  <section className={`laser-panel laser-manual-device ${hardware.disconnected ? 'disconnected' : ''}`}>
    <div className="laser-section-heading">
      <strong>{hardware.role}</strong>
      <span>{hardware.device} · {String(hardware.state || 'UNKNOWN').split('.').pop()}</span>
    </div>
    {(hardware.axes || []).map((axis) => (
      <CompactManualAxis
        key={axis.axis}
        hardware={hardware}
        axis={axis}
        disabled={disabled || !hardware.move_supported}
        onMove={onMove}
      />
    ))}
  </section>
);

const DiaphragmControl = ({ diaphragm, disabled, onMove, onStop }) => {
  const position = Number(diaphragm.position);
  const [target, setTarget] = useState(Number.isFinite(position) ? String(position) : '');
  const [step, setStep] = useState(1);
  const visualState = actuatorVisualState(diaphragm);
  const disconnected = visualState === 'disconnected';
  const controlsDisabled = disabled || disconnected || !diaphragm.move_supported;
  const unit = diaphragm.unit || '%';
  const isHalfWavePlate = diaphragm.control_type === 'half_wave_plate';
  const isFlipper = diaphragm.control_type === 'flipper';
  const controlTitle = isHalfWavePlate
    ? `λ/2 plate · ${diaphragm.role}`
    : (isFlipper ? `Camera flipper · ${diaphragm.role}` : diaphragm.role);
  const presetLabel = isHalfWavePlate
    ? 'λ/2 presets' : (isFlipper ? 'Flipper positions' : 'Opening presets');
  const formatPreset = (value) => (
    Number.isInteger(Number(value)) ? Number(value).toFixed(0) : String(Number(value))
  );

  useEffect(() => {
    if (Number.isFinite(position)) setTarget(String(position));
  }, [position]);

  const moveTo = (value) => {
    const numericTarget = Number(value);
    if (Number.isFinite(numericTarget)) onMove(diaphragm, numericTarget);
  };

  if (isFlipper) {
    return (
      <section className={`laser-panel laser-diaphragm-card ${disconnected ? 'disconnected' : ''}`}>
        <div className="laser-section-heading">
          <strong>{controlTitle}</strong>
          <span>{diaphragm.device} · {String(diaphragm.state || 'UNKNOWN').split('.').pop()}</span>
        </div>
        <div className="laser-diaphragm-readback">
          <span className={`laser-state-dot state-${visualState}`} />
          <span>Last completed command</span>
          <strong>{formatOpticalStatusValue(diaphragm.role, diaphragm.commanded_flipper_state)}</strong>
        </div>
        <div className="laser-diaphragm-controls laser-flipper-controls">
          <button type="button" onClick={() => moveTo(-1)} disabled={controlsDisabled}>
            −1 · Raise / block
          </button>
          <button type="button" onClick={() => moveTo(1)} disabled={controlsDisabled}>
            +1 · Lower / clear
          </button>
          <button type="button" className="stop" onClick={() => onStop(diaphragm)}
            disabled={disabled || disconnected || !diaphragm.stop_supported}>
            Stop motion
          </button>
        </div>
      </section>
    );
  }

  return (
    <section className={`laser-panel laser-diaphragm-card ${disconnected ? 'disconnected' : ''}`}>
      <div className="laser-section-heading">
        <strong>{controlTitle}</strong>
        <span>
          {diaphragm.friendly_name ? `${diaphragm.friendly_name} · ` : ''}
          {diaphragm.device} · {String(diaphragm.state || 'UNKNOWN').split('.').pop()}
        </span>
      </div>
      <div className="laser-diaphragm-readback">
        <span className={`laser-state-dot state-${visualState}`} />
        <span>Current position</span>
        <strong>{Number.isFinite(position) ? `${position.toFixed(2)} ${unit}` : 'Unavailable'}</strong>
      </div>
      <div className="laser-diaphragm-controls">
        <label>
          Target ({unit})
          <input
            type="number"
            aria-label={`${diaphragm.role} target`}
            value={target}
            min={diaphragm.minimum ?? undefined}
            max={diaphragm.maximum ?? undefined}
            step="any"
            disabled={controlsDisabled}
            onChange={(event) => setTarget(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === 'Enter') moveTo(target);
            }}
          />
        </label>
        <button
          type="button"
          aria-label={`Move ${diaphragm.role} to target`}
          onClick={() => moveTo(target)}
          disabled={controlsDisabled}
        >
          Move to target
        </button>
        <label>
          Step ({unit})
          <select
            aria-label={`${diaphragm.role} step`}
            value={step}
            disabled={controlsDisabled}
            onChange={(event) => setStep(Number(event.target.value))}
          >
            {[0.1, 0.5, 1, 2, 5, 10].map((value) => (
              <option key={value} value={value}>{value}</option>
            ))}
          </select>
        </label>
        <button
          type="button"
          aria-label={`Decrease ${diaphragm.role}`}
          onClick={() => moveTo(position - step)}
          disabled={controlsDisabled || !Number.isFinite(position)}
        >
          −
        </button>
        <button
          type="button"
          aria-label={`Increase ${diaphragm.role}`}
          onClick={() => moveTo(position + step)}
          disabled={controlsDisabled || !Number.isFinite(position)}
        >
          +
        </button>
        <button
          type="button"
          className="stop"
          onClick={() => onStop(diaphragm)}
          disabled={disabled || disconnected || !diaphragm.stop_supported}
        >
          Stop motion
        </button>
      </div>
      {(diaphragm.preset_positions || []).length > 0 && (
        <div className="laser-other-presets">
          <strong>{presetLabel} ({unit})</strong>
          <div>
            {diaphragm.preset_positions.map((preset) => (
              <button
                type="button"
                key={preset}
                className={Number.isFinite(position) && Math.abs(position - Number(preset)) < 0.01
                  ? 'selected' : ''}
                aria-label={`Set ${diaphragm.role} to ${formatPreset(preset)} ${unit}`}
                aria-pressed={Number.isFinite(position)
                  && Math.abs(position - Number(preset)) < 0.01}
                onClick={() => moveTo(preset)}
                disabled={controlsDisabled}
              >
                {formatPreset(preset)}{unit}
              </button>
            ))}
          </div>
        </div>
      )}
      {!diaphragm.move_supported && (
        <div className="laser-inline-error">This device does not expose move_axis_abs.</div>
      )}
    </section>
  );
};

const LaserPointingController = ({ deviceName }) => {
  const [snapshot, setSnapshot] = useState(null);
  const [config, setConfig] = useState(null);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const [activeTab, setActiveTab] = useState('automatic');
  const [pointTransition, setPointTransition] = useState(null);
  const [editingPoint, setEditingPoint] = useState(null);
  const snapshotRequestInFlight = useRef(false);

  const loadSnapshot = useCallback(async () => {
    if (snapshotRequestInFlight.current) return;
    snapshotRequestInFlight.current = true;
    try {
      const response = await fetch(
        `${API_BASE}/laser-pointing/${encodeURIComponent(deviceName)}/snapshot`,
        { credentials: 'include' }
      );
      const payload = await response.json();
      if (!response.ok || !payload.success) {
        throw new Error(payload.error || `Snapshot failed (${response.status})`);
      }
      setSnapshot(payload.snapshot);
      setConfig((current) => current || payload.snapshot.automatic_search?.config || {});
      setError('');
    } catch (requestError) {
      setError(laserSnapshotErrorMessage(requestError));
    } finally {
      snapshotRequestInFlight.current = false;
    }
  }, [deviceName]);

  useEffect(() => {
    loadSnapshot();
    const timer = setInterval(loadSnapshot, 1500);
    return () => clearInterval(timer);
  }, [loadSnapshot]);

  const executeDeviceCommand = async (targetDevice, command, args, busyLabel) => {
    setBusy(busyLabel);
    setError('');
    try {
      const body = args === undefined ? {} : { args };
      const response = await fetchWithHardwareApproval(
        `${API_BASE}/device/${encodeURIComponent(targetDevice)}/command/${command}`,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          credentials: 'include',
          body: JSON.stringify(body),
        }
      );
      const payload = await response.json();
      if (!response.ok || !payload.success) {
        throw new Error(payload.error || `${command} failed (${response.status})`);
      }
      await loadSnapshot();
      return true;
    } catch (requestError) {
      setError(requestError.message);
      return false;
    } finally {
      setBusy('');
    }
  };

  const execute = (command, args, busyLabel) => (
    executeDeviceCommand(deviceName, command, args, busyLabel)
  );

  const applyPoint = async (name) => {
    if (!snapshot?.capabilities?.apply_point) {
      setError('Restart DS_LaserPointing to activate controller-owned point presets.');
      return;
    }
    await execute('apply_controller_point', name, `Applying ${name}`);
  };

  const savePoint = async (settings, apply) => {
    const saved = await execute('update_controller_point', JSON.stringify({
      point: editingPoint.name,
      settings,
      expected_settings: editingPoint.settings,
    }), `Saving ${editingPoint.name}`);
    if (saved) {
      setEditingPoint(null);
      if (apply && editingPoint.role) {
        const optic = (snapshot.other_devices || snapshot.diaphragms || [])
          .find((item) => item.role === editingPoint.role);
        if (optic) await moveOtherDevice(optic, settings[editingPoint.role]);
      } else if (apply) await applyPoint(editingPoint.name);
    }
  };

  const editPoint = (event, point) => {
    event.preventDefault();
    setError('');
    setEditingPoint({ ...point, settings: { ...point.settings } });
  };

  const activateOpticalPoint = (point) => {
    const before = {};
    const liveOptics = snapshot?.other_devices || snapshot?.diaphragms || [];
    liveOptics.forEach((device) => {
      before[device.role] = device.position;
    });
    (snapshot?.manual_devices || []).forEach((device) => {
      const configured = point.settings?.[device.role];
      const axisNumber = Array.isArray(configured) ? Number(configured[0]) : null;
      const axis = (device.axes || []).find((item) => axisNumber === null
        || Number(item.axis) === axisNumber);
      if (axis) before[device.role] = axis.position;
    });
    setPointTransition({ name: point.name, before });
    applyPoint(point.name);
  };

  const startSearch = () => {
    if (!snapshot?.capabilities?.automatic_search || !snapshot.capabilities?.automatic_preparation) {
      setError('Restart DS_LaserPointing to activate automatic startup preparation.');
      return;
    }
    if (sourceStaged && !sourceStagedSupported) {
      setError('DM stages require the updated Laser Pointing 1 controller and Web server.');
      return;
    }
    const searchConfig = sourceStaged ? {
      ...config,
      alignment_objective: 'centering',
      centering_strategy: 'learned_response',
      source_aperture_role: 'MainLaserDiaphragm1',
      source_aperture_target_pct: null,
      restore_point: '',
      groups: [],
      point_pairs: {},
    } : config;
    const configuredSchedule = config.step_schedule || [10, 6, 2];
    const schedule = ['coarse', 'middle', 'fine'].map(
      (level, index) => Number(config[`step_${level}`] ?? configuredSchedule[index])
    );
    if (schedule.some((value) => !Number.isFinite(value) || value < 0.1 || value > 50)) {
      setError('Coarse, middle and fine steps must be between 0.1 and 50.');
      return;
    }
    if (!(schedule[0] > schedule[1] && schedule[1] > schedule[2])) {
      setError('Coarse, middle and fine steps must be strictly decreasing.');
      return;
    }
    const boundedInputs = [
      ['Radius', Number(config.radius), 0.1, 100],
      ...(!sourceStaged ? [['Roundness error', Number(config.roundness_tolerance_pct), 0, 100]] : []),
      ['Evaluations', Number(config.max_evaluations), 1, 500],
      ['Samples', Number(config.samples), 1, 5],
      ...(searchConfig.source_aperture_target_pct != null ? [
        ['DM opening', Number(searchConfig.source_aperture_target_pct), 0.1, 100],
      ] : []),
      ...(centeringMode ? [
        ['Centering tolerance', Number(config.centering_tolerance_px ?? 1), 0, 100],
        ['Repeat measurements', Number(config.measurement_repetitions ?? 3), 3, 5],
      ] : []),
    ];
    const invalidInput = boundedInputs.find(([, value, minimum, maximum]) => (
      !Number.isFinite(value) || value < minimum || value > maximum
    ));
    if (invalidInput) {
      const [label, , minimum, maximum] = invalidInput;
      setError(`${label} must be between ${minimum} and ${maximum}.`);
      return;
    }
    if (!Number.isInteger(Number(config.max_evaluations))
      || !Number.isInteger(Number(config.samples))
      || (centeringMode && !Number.isInteger(Number(config.measurement_repetitions ?? 3)))) {
      setError('Evaluations and samples must be whole numbers.');
      return;
    }
    execute(
      'start_automatic_search',
      JSON.stringify({
        ...searchConfig,
        step_schedule: schedule,
        initial_step: schedule[0],
        minimum_step: schedule[2],
        roundness_tolerance_pct: finiteNumber(config.roundness_tolerance_pct) ?? 7,
      }),
      'Starting automatic search'
    );
  };

  const moveActuator = async (actuator, target) => {
    if (actuatorVisualState(actuator) !== 'ready') {
      setError(`${actuator.role} is not ready for movement.`);
      return;
    }
    await execute(
      'move_active_actuator',
      JSON.stringify({ role: actuator.role, target: Number(target) }),
      `Moving ${actuator.role}`
    );
  };

  const moveManualAxis = async (hardware, axis, target) => {
    return executeDeviceCommand(
      hardware.device,
      'move_axis',
      [Number(axis), Number(target)],
      `Moving ${hardware.role} axis ${axis}`
    );
  };

  const stopManualAxis = async (hardware, axis) => executeDeviceCommand(
    hardware.device, 'stop_axis', Number(axis), `Stopping ${hardware.role} axis ${axis}`
  );

  const moveOtherDevice = async (hardware, target) => {
    return executeDeviceCommand(
      hardware.device,
      'move_axis_abs',
      Number(target),
      `Moving ${hardware.role} to ${Number(target)}`
    );
  };

  const stopOtherDevice = async (hardware) => {
    await executeDeviceCommand(
      hardware.device,
      'stop_movement',
      undefined,
      `Stopping ${hardware.role}`
    );
  };

  const numberedPoints = useMemo(() => Object.entries(snapshot?.rules || {})
    .map(([name, settings]) => ({ name, number: pointNumber(name), settings }))
    .filter((point) => point.number !== null)
    .sort((a, b) => a.number - b.number), [snapshot]);
  const workingPoint = Object.entries(snapshot?.rules || {})
    .find(([name]) => pointNumber(name) === null);
  const hasTranslation = numberedPoints.some(
    (point) => Object.prototype.hasOwnProperty.call(point.settings, 'TranslationStage1')
  );
  const searchStatus = snapshot?.automatic_search?.status || 'loading';
  const running = [
    'running', 'pausing', 'paused', 'cancelling', 'restoring',
    'cancelling; keeping current',
  ].includes(searchStatus);
  const paused = searchStatus === 'paused' || searchStatus === 'pausing';
  const cancelling = [
    'cancelling', 'restoring', 'cancelling; keeping current',
  ].includes(searchStatus);
  const progress = snapshot?.automatic_search?.progress || {};
  const pointApplying = progress.phase === 'manual_point'
    || snapshot?.pair_initialization?.phase === 'point_applying';
  const axisStopUnconfirmed = progress.phase === 'axis_stop_unconfirmed';
  const pointApplicationError = progress.phase === 'manual_point_error'
    ? progress.message : '';
  const convergenceHistory = snapshot?.automatic_search?.history || [];
  const acceptedReference = snapshot?.automatic_search?.reference || {};
  const pendingReference = snapshot?.automatic_search?.pending_reference || {};
  const hasAcceptedReference = Object.keys(acceptedReference).length > 0;
  const hasPendingReference = Object.keys(pendingReference).length > 0;
  const mode = snapshot?.alignment_mode || (
    pointApplying ? 'manual' : (running || hasPendingReference ? 'automatic' : 'idle')
  );
  const modeLabel = { manual: 'Manual alignment', automatic: 'Automatic alignment', idle: 'Idle' }[mode] || 'Unknown';
  const manualActive = mode === 'manual';
  const showSearchDiagnostics = mode === 'automatic' || (!manualActive && activeTab === 'automatic');
  const referenceSource = acceptedReference.source
    || (acceptedReference.manual_reference === true ? 'manual'
      : typeof acceptedReference.converged === 'boolean' ? 'automatic' : '');
  const referenceRevision = snapshot?.automatic_search?.reference_revision || 0;
  const roundnessTolerance = finiteNumber(config?.roundness_tolerance_pct) ?? 7;
  const sourceStagedSupported = snapshot?.capabilities?.source_staged_alignment === true;
  const sourceStaged = config?.mode === SOURCE_STAGED_MODE;
  const fastCentering = sourceStaged || (config?.alignment_objective === 'centering'
    && config?.centering_strategy === 'learned_response');
  const sourceStages = Array.isArray(progress.source_stages) ? progress.source_stages : [];
  const centeringMode = sourceStaged || config?.alignment_objective === 'centering';
  const centeringRun = centeringMode || sourceStages.length > 0;
  const symmetryRefinement = config?.shape_metric === 'elliptical_intensity';
  const centeringTolerance = finiteNumber(config?.centering_tolerance_px) ?? 1;
  const centroidGuidePx = finiteNumber(config?.tolerance_px) ?? 2;
  const progressRoundnessError = roundnessError(progress);
  const referenceRoundness = finiteNumber(progress.reference_roundness_pct);
  const testRoundness = finiteNumber(progress.test_roundness_pct);
  const activePoint = snapshot?.active_point || '';
  const activeActuatorGroup = actuatorGroupForPoint(activePoint);
  const activePairActuators = (snapshot?.actuators || []).filter(
    (actuator) => actuatorGroupForRole(actuator.role, snapshot?.groups || {}) === activeActuatorGroup
  );
  const activePairReady = activeActuatorGroup > 0
    && activePairActuators.length === 2
    && activePairActuators.every((actuator) => actuatorVisualState(actuator) === 'ready');
  const activeOpticalLabel = activeActuatorGroup
    ? (hasTranslation
      ? (activeActuatorGroup === 1 ? 'Near plane' : 'Far plane')
      : `Diaphragm ${activeActuatorGroup}`)
    : '';
  const controlsDisabled = Boolean(busy)
    || running
    || hasPendingReference
    || pointApplying
    || manualActive
    || axisStopUnconfirmed
    || !snapshot?.capabilities?.interlocked_motion;
  const pointControlsDisabled = controlsDisabled || !snapshot?.capabilities?.apply_point;
  const cancelMotion = () => execute(
    'cancel_automatic_search', undefined, 'Stopping and keeping current positions'
  );

  useEffect(() => {
    if (!config) return;
    const schedule = Array.isArray(config.step_schedule) && config.step_schedule.length === 3
      ? config.step_schedule : [10, 6, 2];
    if (config.step_coarse === undefined) {
      setConfig({
        ...config,
        step_coarse: schedule[0],
        step_middle: schedule[1],
        step_fine: schedule[2],
      });
    }
  }, [config]);

  if (!snapshot || !config) {
    return (
      <div className="laser-controller-card">
        <h2>{deviceName}</h2>
        <p>{error || 'Loading LaserPointing controller…'}</p>
      </div>
    );
  }

  const updateConfig = (name, value) => setConfig((current) => ({
    ...current,
    [name]: value,
  }));

  const selectedPointName = pointTransition?.name || activePoint;
  const selectedOpticalPoint = numberedPoints.find(
    (point) => point.name === selectedPointName
  ) || (workingPoint?.[0] === selectedPointName
    ? { name: workingPoint[0], settings: workingPoint[1], number: 'working' }
    : numberedPoints[0] || null);

  const renderOpticalPointSelector = () => (
    <section className="laser-panel laser-table-panel">
      <OpticalPointState
        point={selectedOpticalPoint} points={numberedPoints} snapshot={snapshot}
        transition={pointTransition} onEdit={editPoint} onApplyPoint={activateOpticalPoint}
        onMoveOptic={moveOtherDevice} onMoveAxis={moveActuator}
        onMoveStage={moveManualAxis} onStopStage={stopManualAxis}
        disabled={controlsDisabled}
        pointDisabled={pointControlsDisabled}
        movableAxisRoles={activePairReady ? activePairActuators.map(actuator => actuator.role) : []}
      />
    </section>
  );

  return (
    <article className="laser-controller-card">
      {editingPoint && (
        <LaserPointPresetEditor
          key={`${deviceName}/${editingPoint.name}`}
          point={editingPoint}
          optics={snapshot.other_devices || snapshot.diaphragms || []}
          disabled={controlsDisabled || !snapshot.capabilities?.edit_point}
          applyDisabled={Boolean(editingPoint.role) && !(snapshot.other_devices || snapshot.diaphragms || [])
            .some((optic) => optic.role === editingPoint.role
              && componentVisualState(optic) === 'ready' && optic.move_supported !== false)}
          error={!snapshot.capabilities?.edit_point
            ? 'Point editing requires the updated LaserPointing server.' : error}
          onSave={savePoint}
          onClose={() => setEditingPoint(null)}
        />
      )}
      <header className="laser-controller-header">
        <div>
          <h2 title={deviceName}>{deviceName.split('/').pop()}</h2>
        </div>
        <div className={`laser-search-badge status-${searchStatus.split(':')[0]}`} title={searchStatus} role="status" aria-label="Current alignment mode">
          {modeLabel}{mode === 'automatic' ? ` · ${searchStatus}` : ''}
        </div>
      </header>

      {error && <div className="laser-error-banner">{error}</div>}
      {!error && pointApplicationError && (
        <div className="laser-error-banner">{pointApplicationError}</div>
      )}
      {axisStopUnconfirmed && <div className="laser-error-banner" role="alert">{progress.message}</div>}
      {(pointApplying || axisStopUnconfirmed) && snapshot.capabilities?.cancel_search_keep_current && (
        <button type="button" className="stop" onClick={cancelMotion} disabled={Boolean(busy) || cancelling}>
          {axisStopUnconfirmed ? 'Retry axis stop' : 'Cancel point — keep current'}
        </button>
      )}
      {cameraVisibilityWarning(snapshot.camera) && (
        <div
          className="laser-warning-banner"
          role={snapshot.camera?.ambient_light_high ? 'alert' : undefined}
        >
          {cameraVisibilityWarning(snapshot.camera)}
        </div>
      )}
      {(!snapshot.capabilities?.automatic_search
        || !snapshot.capabilities?.automatic_preparation
        || !snapshot.capabilities?.apply_point
        || !snapshot.capabilities?.manual_point_selection
        || !snapshot.capabilities?.cancel_search_keep_current
        || !snapshot.capabilities?.save_current_alignment_reference
        || !snapshot.capabilities?.interlocked_motion) && (
        <div className="laser-warning-banner">
          Reload DS_LaserPointing to enable one-button startup preparation, optical routing,
          automatic search, and reference saving.
        </div>
      )}

      <div className="laser-controller-grid">
        <CameraPreview
          camera={snapshot.camera?.device}
          controllerName={snapshot.device}
          state={snapshot.camera?.state}
          enabled={snapshot.camera?.grabbing ?? !['OFF', 'FAULT', 'UNKNOWN'].includes(
            String(snapshot.camera?.state || 'UNKNOWN').toUpperCase()
          )}
          history={showSearchDiagnostics ? convergenceHistory : []}
          progress={showSearchDiagnostics || pointApplying || axisStopUnconfirmed ? progress : {}}
          tolerance={centroidGuidePx}
          hasTranslation={hasTranslation}
          showAutomaticContours={mode === 'automatic' && ['running', 'pausing', 'paused'].includes(searchStatus)}
          gaussianOverlay
          onRefresh={loadSnapshot}
        />

        <div className="laser-optical-column">
          {renderOpticalPointSelector()}
      <div className="laser-mode-tabs" role="tablist" aria-label="LaserPointing operating mode">
        <button
          type="button"
          role="tab"
          aria-selected={activeTab === 'automatic'}
          className={activeTab === 'automatic' ? 'active' : ''}
          onClick={() => setActiveTab('automatic')}
        >
          Automatic
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={activeTab === 'manual'}
          className={activeTab === 'manual' ? 'active' : ''}
          onClick={() => setActiveTab('manual')}
        >
          Manual
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={activeTab === 'other'}
          className={activeTab === 'other' ? 'active' : ''}
          onClick={() => setActiveTab('other')}
        >
          Other
        </button>
      </div>

        {activeTab === 'automatic' && (
          <div className="laser-control-column" role="tabpanel" aria-label="Automatic alignment">
            <section className="laser-panel">
              <div className="laser-section-heading">
                <strong>Automatic alignment</strong>
                <span>
                  {busy || (centeringRun
                    ? (centeringError(progress) !== null
                      ? `${progress.stage || progress.phase || 'Measuring'} · center spread ${centeringError(progress).toFixed(2)} px`
                      : (progress.message || progress.phase || 'Ready'))
                    : progressRoundnessError !== null
                    ? `${progress.stage || progress.phase || 'Measuring'} · roundness error ${progressRoundnessError.toFixed(2)}%`
                    : (progress.message || progress.phase || 'Ready'))}
                </span>
              </div>
              <div className="laser-search-form">
                <label>
                  Objective
                  <select value={sourceStaged ? 'centering' : config.alignment_objective || 'roundness'}
                    disabled={running || sourceStaged || snapshot?.automatic_search?.config?.alignment_objective === undefined}
                    onChange={(event) => updateConfig('alignment_objective', event.target.value)}>
                    <option value="roundness">Roundness (legacy)</option>
                    <option value="centering">{fastCentering ? 'Gaussian centre displacement' : 'Centering with repeat confirmation'}</option>
                  </select>
                </label>
                {snapshot.capabilities?.elliptical_symmetry_alignment && <label>
                  Intensity symmetry
                  <input type="checkbox" checked={symmetryRefinement} disabled={running || Boolean(busy)}
                    onChange={(event) => setConfig((current) => ({ ...current,
                      shape_metric: event.target.checked ? 'elliptical_intensity' : 'none',
                      ...(event.target.checked ? { alignment_objective: 'centering', centering_strategy: 'learned_response' } : {}),
                    }))} />
                </label>}
                {['coarse', 'middle', 'fine'].map((level) => (
                  <label key={level}>
                    {['P1 / P4', 'P2 / P5', 'P3 / P6'][['coarse', 'middle', 'fine'].indexOf(level)]} step
                    <input
                      type="number"
                      min="0.1"
                      max="50"
                      step="0.1"
                      aria-label={`${level[0].toUpperCase() + level.slice(1)} step`}
                      title="Maximum correction in native motor units; the image response is measured during search."
                      value={config[`step_${level}`] ?? ''}
                      onChange={(event) => updateConfig(`step_${level}`, Number(event.target.value))}
                    />
                  </label>
                ))}
                <label>
                  Radius
                  <input type="number" min="0.1" max="100" value={config.radius} onChange={(event) => updateConfig('radius', Number(event.target.value))} />
                </label>
                <label>
                  {centeringMode ? 'Centering tolerance (px)' : 'Roundness error (%)'}
                  <input type="number" min="0" max="100" step="0.1" value={centeringMode ? centeringTolerance : roundnessTolerance}
                    onChange={(event) => updateConfig(centeringMode ? 'centering_tolerance_px' : 'roundness_tolerance_pct', Number(event.target.value))} />
                </label>
                {centeringMode && !fastCentering && <label>
                  Repeat measurements
                  <input type="number" min="3" max="5" step="1" value={config.measurement_repetitions ?? 3}
                    onChange={(event) => updateConfig('measurement_repetitions', Number(event.target.value))} />
                </label>}
                <label>
                  Evaluations
                  <input type="number" min="1" max="500" value={config.max_evaluations} onChange={(event) => updateConfig('max_evaluations', Number(event.target.value))} />
                </label>
                <label>
                  Samples
                  <input type="number" min="1" max="5" value={config.samples} onChange={(event) => updateConfig('samples', Number(event.target.value))} />
                </label>
                {!sourceStaged && <label>
                  DM for search (%)
                  <input aria-label="DM opening for automatic search" type="number" min="0.1" max="100" step="0.1"
                    placeholder="Keep current" value={config.source_aperture_target_pct ?? ''}
                    disabled={running}
                    onChange={(event) => updateConfig('source_aperture_target_pct', event.target.value === '' ? null : Number(event.target.value))} />
                </label>}
              </div>
              {centeringRun && <div className="laser-roundness-metrics" aria-label="Separate centering and ellipticity metrics">
                <span>Center spread <strong>{centeringError(progress)?.toFixed(2) ?? '—'} px</strong></span>
                {symmetryRefinement && <span>Intensity deviation <strong>{symmetryError(progress)?.toFixed(2) ?? '—'}%</strong></span>}
                <span>Ellipticity <strong>{finiteNumber(progress.ellipticity_error_pct)?.toFixed(2) ?? '—'}%</strong> · diagnostic only</span>
                {!sourceStages.length && (progress.verification || []).map((item) => <span key={`${item.group}-${item.point}`}>
                  {item.point}: centers {item.centering_passed ? 'verified' : 'not verified'} · ellipse {item.ellipticity_passed ? 'within tolerance' : 'outside tolerance'}
                </span>)}
              </div>}
              {(referenceRoundness !== null || testRoundness !== null || progressRoundnessError !== null) && (
                <div className="laser-roundness-metrics" aria-label="Current beam roundness metrics">
                  <span>Reference <strong>{referenceRoundness === null ? '—' : `${referenceRoundness.toFixed(2)}%`}</strong></span>
                  <span>Test <strong>{testRoundness === null ? '—' : `${testRoundness.toFixed(2)}%`}</strong></span>
                  <span>Error <strong>{progressRoundnessError === null ? '—' : `${progressRoundnessError.toFixed(2)}%`}</strong></span>
                </div>
              )}
              <div className="laser-search-actions">
                <button type="button" className="start" onClick={startSearch} disabled={Boolean(busy) || running || pointApplying || manualActive || axisStopUnconfirmed || hasPendingReference || snapshot.camera?.ambient_light_high || !snapshot.capabilities?.automatic_search || !snapshot.capabilities?.automatic_preparation || (sourceStaged && !sourceStagedSupported)}>
                  Start automatic search
                </button>
                {!paused ? (
                  <button type="button" onClick={() => execute('pause_automatic_search', undefined, 'Pausing')} disabled={Boolean(busy) || !running || cancelling || !snapshot.capabilities?.pause_search}>
                    Pause
                  </button>
                ) : (
                  <button type="button" className="start" onClick={() => execute('resume_automatic_search', undefined, 'Continuing')} disabled={Boolean(busy) || cancelling || !snapshot.capabilities?.resume_search}>
                    Continue
                  </button>
                )}
                <button
                  type="button"
                  onClick={cancelMotion}
                  disabled={Boolean(busy)
                    || (!running && !hasPendingReference)
                    || cancelling
                    || !snapshot.capabilities?.cancel_search_keep_current}
                >
                  {hasPendingReference ? 'Keep current alignment' : 'Cancel — keep current'}
                </button>
                <button type="button" className="stop" onClick={() => execute('stop_automatic_search', undefined, 'Cancelling and restoring initial state')} disabled={Boolean(busy) || (!running && !hasPendingReference) || cancelling || !snapshot.capabilities?.automatic_search}>
                  {hasPendingReference ? 'Discard and restore' : 'Cancel + restore'}
                </button>
              </div>
              <label className="laser-search-sequence">
                Sequence
                <select value={config.mode} disabled={Boolean(busy) || running}
                  onChange={(event) => updateConfig('mode', event.target.value)}>
                  {sourceStagedSupported && <option value={SOURCE_STAGED_MODE}>Learned DM · 20% check → 9% align</option>}
                  {sourceStaged && !sourceStagedSupported && <option value={SOURCE_STAGED_MODE} disabled>DM stages unavailable</option>}
                  {snapshot.capabilities?.coarse_aperture_capture && <option value="capture_staged">Points 1 ↔ 4 → 2 ↔ 5 → 3 ↔ 6</option>}
                  <option value="staged">2 ↔ 5, then 3 ↔ 6</option>
                  <option value="sensitive">Points 3 ↔ 6 (sensitive)</option>
                  <option value="medium">Points 2 ↔ 5 (medium)</option>
                </select>
              </label>
              <SourceStageResults stages={sourceStages} />
              <ApertureCaptureTrace capture={snapshot.automatic_search?.aperture_capture} progress={progress} />
              {hasPendingReference && (
                <div className="laser-reference-card" role="status" aria-label="Alignment awaiting acceptance">
                  <strong>Alignment finished — operator confirmation required</strong>
                  <span>
                    {pendingReference.converged
                      ? 'Search converged.'
                      : 'Tolerance was not reached; accept only after checking the beam.'}
                  </span>
                  <button
                    type="button"
                    className="start"
                    onClick={() => execute(
                      'accept_alignment_reference',
                      JSON.stringify({ client: 'web' }),
                      'Saving next-day reference'
                    )}
                    disabled={Boolean(busy) || running || !snapshot.capabilities?.accept_alignment_reference}
                  >
                    Accept as next-day reference
                  </button>
                </div>
              )}
              <div className="laser-reference-card" aria-label="Accepted alignment reference">
                <strong>Stored reference</strong>
                {hasAcceptedReference ? (
                  <span>
                    Revision {referenceRevision} · {referenceSource === 'manual' ? 'Manual' : referenceSource === 'automatic' ? 'Automatic' : 'Source unknown'} · {acceptedReference.accepted_at_utc || 'saved'} · {' '}
                    {Object.entries(acceptedReference.actuators || {}).map(
                      ([role, state]) => `${role} ${Number(state.position).toFixed(3)}`
                    ).join(', ')}
                  </span>
                ) : (
                  <span>No accepted reference has been stored yet.</span>
                )}
              </div>
            </section>

            <section className="laser-panel">
              <div className="laser-section-heading">
                <strong>Convergence over time</strong>
                <span>{centeringRun ? (fastCentering ? 'Gaussian centres in pixels · fresh peer check after corrections' : 'Center spread in pixels; accepted improvements require repeat confirmation') : 'Closed-aperture beam-shape error after each Standa correction'}</span>
              </div>
              <ConvergenceChart
                history={convergenceHistory}
                tolerance={centeringRun ? centeringTolerance : roundnessTolerance}
                objective={centeringRun ? 'centering' : 'roundness'}
                hasTranslation={hasTranslation}
              />
              {symmetryRefinement && <>
                <div className="laser-section-heading"><strong>Intensity symmetry over time</strong><span>Local minimum · lower deviation is better</span></div>
                <ConvergenceChart history={convergenceHistory} objective="symmetry" hasTranslation={hasTranslation} />
              </>}
            </section>
          </div>
        )}

        {activeTab === 'manual' && (
          <div className="laser-manual-tab" role="tabpanel" aria-label="Manual hardware controls">
          <div className="laser-reference-card" aria-label="Save current alignment reference">
            <strong>Current manual alignment</strong>
            <span>Store the present actuator and optical state as tomorrow's reference.</span>
            <button
              type="button"
              onClick={() => execute(
                'save_current_alignment_reference',
                JSON.stringify({ client: 'web' }),
                'Saving current manual alignment'
              )}
              disabled={controlsDisabled || !snapshot.capabilities?.save_current_alignment_reference}
            >
              Save current manual alignment as next-day reference
            </button>
          </div>
          <section className="laser-panel">
            <div className="laser-section-heading">
              <strong>Standa alignment mounts</strong>
              <span>
                {activeActuatorGroup
                  ? `${activeOpticalLabel} · pair ${activeActuatorGroup} selected`
                  : 'Direct manual controls · point selection is optional'}
              </span>
            </div>
            <div className="laser-actuator-list">
              {(snapshot.actuators || []).map((actuator) => {
                const roleGroup = actuatorGroupForRole(actuator.role, snapshot.groups);
                const active = Boolean(activeActuatorGroup) && roleGroup === activeActuatorGroup;
                const lockReason = active
                  ? (activePairReady
                    ? `Standa pair ${activeActuatorGroup} is active`
                    : `Standa pair ${activeActuatorGroup} is not ready`)
                  : `Manual control available · Standa pair ${roleGroup || '?'}`;
                return (
                  <CompactActuator
                    key={actuator.role}
                    actuator={actuator}
                    active={active}
                    lockReason={lockReason}
                    disabled={controlsDisabled
                      || actuatorVisualState(actuator) !== 'ready'
                      || actuator.move_supported === false}
                    onMove={moveActuator}
                  />
                );
              })}
            </div>
          </section>

          {(snapshot.manual_devices || []).map((hardware) => (
            <ManualDevice
              key={hardware.role}
              hardware={hardware}
              disabled={controlsDisabled}
              onMove={moveManualAxis}
            />
          ))}
          </div>
        )}

        {activeTab === 'other' && (
          <div className="laser-diaphragm-tab" role="tabpanel" aria-label="Other optical controls">
            <section className="laser-panel laser-diaphragm-intro">
              <div className="laser-section-heading">
                <strong>Other optical controls</strong>
                <span>Diaphragms, λ/2 plate, and controller-owned flippers</span>
              </div>
              <p>
                Use the configured percentage presets or move each optic directly. These
                controls do not require selecting or initializing a Standa pair.
              </p>
            </section>
            {workingPoint && <button type="button" className="laser-working-button"
              disabled={pointControlsDisabled}
              title="DS sequence: set λ/2 working target, apply all Working optics, then lower and verify all shutters"
              onClick={() => activateOpticalPoint({ name: workingPoint[0], settings: workingPoint[1], number: 'working' })}>
              Working / open beam
            </button>}
            {(snapshot.other_devices || snapshot.diaphragms || []).map((diaphragm) => (
              <DiaphragmControl
                key={diaphragm.role}
                diaphragm={diaphragm}
                disabled={controlsDisabled}
                onMove={moveOtherDevice}
                onStop={stopOtherDevice}
              />
            ))}
            {!(snapshot.other_devices || snapshot.diaphragms || []).length && (
              <section className="laser-panel">
                No diaphragm, λ/2, or flipper devices are configured for this controller.
              </section>
            )}
          </div>
        )}
        </div>
      </div>
    </article>
  );
};

export default LaserPointingController;
