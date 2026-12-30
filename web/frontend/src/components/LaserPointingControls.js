import { actuatorVisualState, componentVisualState, formatOpticalStatusValue, stateName } from './laserPointingShared';
import React, { useEffect, useState } from 'react';
import LaserOpticalDiagram from './LaserOpticalDiagram';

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

export const OpticalPointState = ({ point, points, snapshot, onEdit, onApplyPoint, onMoveOptic, onMoveAxis,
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

export const CompactActuator = ({ actuator, disabled, active, lockReason, onMove }) => {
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
      <button data-help="Move one step in the negative direction." type="button" onClick={() => move(-1)} disabled={disabled || disconnected}>−</button>
      <select data-help="Set the step used by the adjacent movement buttons."
        value={step}
        disabled={disabled || disconnected}
        onChange={(event) => setStep(Number(event.target.value))}
      >
        {[0.1, 0.5, 1, 2, 5, 10].map((value) => (
          <option key={value} value={value}>{value}</option>
        ))}
      </select>
      <button data-help="Move one step in the positive direction." type="button" onClick={() => move(1)} disabled={disabled || disconnected}>+</button>
    </div>
  );
};

export const ManualDevice = ({ hardware, disabled, onMove }) => (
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

export const DiaphragmControl = ({ diaphragm, disabled, onMove, onStop }) => {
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
          <button data-help="Move the flipper into the blocking position." type="button" onClick={() => moveTo(-1)} disabled={controlsDisabled}>
            −1 · Raise / block
          </button>
          <button data-help="Move the flipper out of the optical path." type="button" onClick={() => moveTo(1)} disabled={controlsDisabled}>
            +1 · Lower / clear
          </button>
          <button data-help="Request a stop on the flipper axis." type="button" className="stop" onClick={() => onStop(diaphragm)}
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
          <input data-help="Enter a diaphragm target. Pressing Enter sends the move."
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
        <button data-help="Move this diaphragm to the entered position."
          type="button"
          aria-label={`Move ${diaphragm.role} to target`}
          onClick={() => moveTo(target)}
          disabled={controlsDisabled}
        >
          Move to target
        </button>
        <label>
          Step ({unit})
          <select data-help="Choose the increment for relative diaphragm motion."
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
        <button data-help="Move this diaphragm back by one step."
          type="button"
          aria-label={`Decrease ${diaphragm.role}`}
          onClick={() => moveTo(position - step)}
          disabled={controlsDisabled || !Number.isFinite(position)}
        >
          −
        </button>
        <button data-help="Move this diaphragm forward by one step."
          type="button"
          aria-label={`Increase ${diaphragm.role}`}
          onClick={() => moveTo(position + step)}
          disabled={controlsDisabled || !Number.isFinite(position)}
        >
          +
        </button>
        <button data-help="Request a stop on the diaphragm axis."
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
              <button data-help="Move directly to this preset opening."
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
