import React from 'react';
import {
  actuatorGroupForPoint, centeringError, finiteNumber, formatOpticalValue, roundnessError, symmetryError,
} from './laserPointingShared';

export const ApertureCaptureTrace = ({ capture = {}, progress = {} }) => {
  const points = Object.values(capture).filter((item) => item && typeof item === 'object' && item.role);
  if (!points.length) return null;
  return <section className="laser-capture-trace" aria-label="Automatic aperture capture trace">
    <strong>{capture.stage || 'Coarse'} · aperture capture</strong>
    {progress.message && <div role="status">{progress.message}</div>}
    {points.map((point) => <details key={point.point} open={point.phase === 'scanning'}>
      <summary data-help="Show the diagnostics recorded for this alignment point.">{point.role.replace('CrimpingDiaphragm', 'D')} · {point.point} · {' '}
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

export const PROFILE_COLORS = [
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

export const SourceStageResults = ({ stages }) => {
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

export const BeamProfileSummary = ({ progress = {} }) => {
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
