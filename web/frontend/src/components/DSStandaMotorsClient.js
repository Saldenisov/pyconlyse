// DSStandaMotorsClient.js - Multi-motor Standa web client with config selection
import React, { useState, useEffect, useMemo, useRef } from 'react';
import io from 'socket.io-client';
import { fetchWithHardwareApproval } from '../api/csrfRequest';
import useStageJog from './useStageJog';
import './DSStandaMotorsClient.css';

// Layout configurations from DS_STANDA_client.py
const MOTOR_CONFIGS = {
  "ELYSE": {
    "selection": [
      "elyse/motorized_devices/de1",
      "manip/V0/F1",
      "elyse/motorized_devices/mme_x",
      "elyse/motorized_devices/mme_y",
      "elyse/motorized_devices/mm1_x",
      "elyse/motorized_devices/mm1_y",
      "elyse/motorized_devices/mm2_x",
      "elyse/motorized_devices/mm2_y",
    ],
    "width": 4,
  },
  "V0": {
    "selection": [
      "manip/V0/mm3_x",
      "manip/V0/mm3_y",
      "manip/V0/mm4_x",
      "manip/V0/mm4_y",
      "manip/V0/dv01",
      "manip/V0/dv02",
      "manip/V0/dv03",
      "manip/V0/dv04",
      "manip/V0/s1",
      "manip/V0/s2",
      "manip/V0/s3",
      "manip/V0/L-2_1",
      "manip/V0/opa_x",
      "manip/V0/opa_y",
      "manip/v0/ts_sc_m",
      "manip/v0/ts_opa_m",
    ],
    "width": 4,
  },
  "V0_short": {
    "selection": ["manip/V0/dv04", "manip/V0/L-2_1"],
    "width": 2
  },
  "alignment": {
    "selection": [
      "elyse/motorized_devices/de1",
      "elyse/motorized_devices/de2",
      "manip/V0/dv01",
      "manip/V0/dv02",
      "elyse/motorized_devices/mm1_x",
      "elyse/motorized_devices/mm1_y",
      "elyse/motorized_devices/mm2_x",
      "elyse/motorized_devices/mm2_y",
      "manip/V0/mm3_x",
      "manip/V0/mm3_y",
      "manip/V0/mm4_x",
      "manip/V0/mm4_y",
      "manip/V0/s1",
      "manip/V0/s2",
      "manip/V0/L-2_1",
      "manip/V0/dv03",
    ],
    "width": 4,
  },
  "OPA": {
    "selection": ["manip/v0/opa_x", "manip/v0/opa_y"],
    "width": 2
  },
  "test": {
    "selection": [
      "elyse/motorized_devices/mm1_x",
      "elyse/motorized_devices/mm1_y",
    ],
    "width": 4,
  },
};

async function readMotorPayload(response) {
  const payload = await response.json();
  if (!response.ok || payload.success === false) {
    throw new Error(payload.error || `HTTP ${response.status}`);
  }
  return payload;
}

async function readMotorPosition(motorName, signal) {
  const response = await fetch(`/api/device/${motorName}/attribute/position`, {
    credentials: 'include', cache: 'no-store', signal,
  });
  const { value } = await readMotorPayload(response);
  if (value == null || value === '' || !Number.isFinite(Number(value))) {
    throw new Error('Position readback unavailable');
  }
  return Number(value);
}

async function readMotorState(motorName, signal) {
  const response = await fetch(`/api/device/${motorName}/state`, {
    credentials: 'include', cache: 'no-store', signal,
  });
  return String((await readMotorPayload(response)).state || 'UNKNOWN').split('.').pop().toUpperCase();
}

async function sendMotorCommand(motorName, command, target) {
  const response = await fetchWithHardwareApproval(`/api/device/${motorName}/command/${command}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    credentials: 'include',
    body: JSON.stringify(target === undefined ? {} : { args: target }),
  });
  return readMotorPayload(response);
}

async function fetchMotorDetails(motorNames) {
  const motorsData = {};
  const stepsData = {};

  for (const motorName of motorNames) {
    try {
      const position = await readMotorPosition(motorName).catch(() => null);
      let state = 'UNKNOWN';
      let unit = 'mm';
      let limitMin = -100;
      let limitMax = 100;
      let limitsVerified = false;
      let friendlyName = motorName.split('/').pop();
      let presetPositions = [];

      try {
        state = await readMotorState(motorName);
      } catch (_err) {
        console.warn(`Could not fetch state for ${motorName}`);
      }

      try {
        const propsResponse = await fetch(`/api/device/${motorName}/properties`, {
          credentials: 'include'
        });
        if (propsResponse.ok) {
          const propsData = await propsResponse.json();
          unit = propsData.unit?.[0] || 'mm';
          limitMin = parseFloat(propsData.limit_min?.[0] || -100);
          limitMax = parseFloat(propsData.limit_max?.[0] || 100);
          limitsVerified = Boolean(propsData.unit?.[0]) && Number.isFinite(parseFloat(propsData.limit_min?.[0]))
            && Number.isFinite(parseFloat(propsData.limit_max?.[0])) && limitMin < limitMax;
          friendlyName = propsData.friendly_name?.[0] || friendlyName;
          presetPositions = (propsData.preset_pos || []).map((value) => parseFloat(value));
        }
      } catch (_err) {
        console.warn(`Could not fetch properties for ${motorName}`);
      }

      motorsData[motorName] = {
        name: motorName,
        friendlyName,
        position,
        state,
        unit,
        limitMin,
        limitMax,
        limitsVerified,
        presetPositions
      };
      stepsData[motorName] = 1;
    } catch (err) {
      console.error(`Error fetching ${motorName}:`, err);
      motorsData[motorName] = {
        name: motorName,
        friendlyName: motorName.split('/').pop(),
        position: null,
        state: 'FAULT',
        unit: 'mm',
        limitMin: -100,
        limitMax: 100,
        presetPositions: [],
        error: err.message
      };
      stepsData[motorName] = 1;
    }
  }

  return { motorsData, stepsData };
}

function CompactMotor({motor, label, target, setTarget, ready, busy, move, stop, refresh}) {
  const {name, position, unit, limitMin, limitMax, limitsVerified, state} = motor;
  const jog = useStageJog({
    axis: name, label, position, min: limitMin, max: limitMax, ready, move, unit, precision: 3,
    choices: ['0.1', '0.5', '1', '2', '5', '10', '20', '50', '100'], defaultStep: '0.1',
    actions: [['Refresh', refresh, busy || state === 'MOVING']],
  });
  const valid = ready && target.trim() && Number(target) >= limitMin && Number(target) <= limitMax;
  return <div className="motion-card" onContextMenu={jog.open}>
    <header>
      <span title={name}>{label}</span>
      <span title={state}>{busy ? 'Moving' : state}</span>
      <strong><span>{position == null ? '—' : position.toFixed(2)}</span> {limitsVerified ? unit : ''}</strong>
    </header>
    <form className="motion-row" onSubmit={event => {
      event.preventDefault();
      if (valid) move(Number(target));
    }}>
      <input type="number" step="0.001" min={limitMin} max={limitMax}
        aria-label={label + ' target'} aria-haspopup="menu" disabled={!ready}
        title={limitsVerified ? limitMin + '–' + limitMax + ' ' + unit + ' · Right-click for step and refresh' : 'Limits unavailable'}
        value={target} onChange={event => setTarget(event.target.value)} onKeyDown={jog.targetKeyDown}/>
      {jog.controls}
      <button data-help="Move this axis to the entered absolute position."
        type="submit" disabled={!valid} aria-label={'Move ' + label + ' to target'}>Move</button>
      <button data-help="Request a stop on this axis and check the position readback."
        type="button" className="motion-stop" disabled={!busy && state !== 'MOVING'} onClick={stop}>Stop</button>
    </form>
    {(!limitsVerified || motor.error) && <small role="alert">{motor.error || 'Limits unavailable'}</small>}
  </div>;
}

const DSStandaMotorsClient = ({ defaultConfig = "V0_short", motorOverride = null, compact = false, motorLabels = {} }) => {
  const [selectedConfig, setSelectedConfig] = useState(defaultConfig);
  const [motors, setMotors] = useState({});
  const [connected, setConnected] = useState(false);
  const [monitoring, setMonitoring] = useState(false);
  const [error, setError] = useState(null);
  const [loading, setLoading] = useState(true);
  const [relativeSteps, setRelativeSteps] = useState({});
  const [targets, setTargets] = useState({});
  const [moving, setMoving] = useState({});
  
  const socketRef = useRef(null);
  const pendingMoves = useRef(new Map());
  const overrideMotors = Array.isArray(motorOverride) ? motorOverride.filter(Boolean) : [];
  const usingOverride = overrideMotors.length > 0;
  const motorNamesKey = JSON.stringify(usingOverride
    ? overrideMotors
    : (MOTOR_CONFIGS[selectedConfig]?.selection || []));
  const currentMotorNames = useMemo(() => JSON.parse(motorNamesKey), [motorNamesKey]);
  const singleCompact = compact && usingOverride && currentMotorNames.length === 1;
  const gridWidth = usingOverride
    ? Math.max(1, Math.min(currentMotorNames.length, 2))
    : (MOTOR_CONFIGS[selectedConfig]?.width || 4);

  useEffect(() => {
    const motorNames = currentMotorNames;
    const activeMoves = pendingMoves.current;
    let disposed = false;
    let timer;
    let readback;

    const pollCompactMotor = async () => {
      const name = motorNames[0];
      if (!activeMoves.has(name)) {
        readback = new AbortController();
        const timeout = window.setTimeout(() => readback.abort(), 4000);
        try {
          const [position, state] = await Promise.all([
            readMotorPosition(name, readback.signal), readMotorState(name, readback.signal),
          ]);
          if (!disposed && !activeMoves.has(name)) {
            setMotors(previous => previous[name] ? { ...previous, [name]: { ...previous[name], position, state } } : previous);
          }
        } catch (_error) {
          if (!disposed && !activeMoves.has(name)) {
            setMotors(previous => previous[name]
              ? { ...previous, [name]: { ...previous[name], position: null, state: 'UNKNOWN' } } : previous);
          }
        } finally {
          window.clearTimeout(timeout);
        }
      }
      if (!disposed) timer = window.setTimeout(pollCompactMotor, 1500);
    };

    setMonitoring(false);
    setTargets({});

    const refreshInitialData = async () => {
      if (motorNames.length === 0) {
        setMotors({});
        setRelativeSteps({});
        setLoading(false);
        return;
      }

      try {
        setLoading(true);
        const { motorsData, stepsData } = await fetchMotorDetails(motorNames);
        if (!disposed) {
          setMotors(motorsData);
          setRelativeSteps(singleCompact ? { [motorNames[0]]: 0.1 } : stepsData);
          setError(null);
        }
      } catch (err) {
        if (!disposed) {
          setError(err.message);
        }
      } finally {
        if (!disposed) {
          setLoading(false);
          if (singleCompact) timer = window.setTimeout(pollCompactMotor, 1500);
        }
      }
    };

    refreshInitialData();

    if (socketRef.current) {
      socketRef.current.disconnect();
      socketRef.current = null;
    }

    if (motorNames.length > 0 && !singleCompact) {
      const socket = io('/', {
        withCredentials: true,
      });
      socketRef.current = socket;

      socket.on('connect', () => {
        setConnected(true);
      });

      socket.on('disconnect', () => {
        setConnected(false);
        setMonitoring(false);
      });

      socket.on('device_update', (data) => {
        setMotors((prev) => {
          if (!data.device || !prev[data.device]) {
            return prev;
          }

          return {
            ...prev,
            [data.device]: {
              ...prev[data.device],
              position: Number.isFinite(data.position) ? data.position : prev[data.device].position,
              state: data.state || prev[data.device].state
            }
          };
        });
      });

      socket.on('device_error', (data) => {
        if (data.device && motorNames.includes(data.device)) {
          setError(`${data.device}: ${data.error}`);
        }
      });
    } else {
      setConnected(false);
    }

    return () => {
      disposed = true;
      window.clearTimeout(timer);
      readback?.abort();
      activeMoves.forEach(move => { move.cancelled = true; });
      if (socketRef.current) {
        socketRef.current.disconnect();
        socketRef.current = null;
      }
    };
  }, [currentMotorNames, singleCompact]);

  const fetchAllMotorsData = async () => {
    try {
      setLoading(true);
      const { motorsData, stepsData } = await fetchMotorDetails(currentMotorNames);
      setMotors(motorsData);
      if (!singleCompact) setRelativeSteps(stepsData);
      setError(null);
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  };

  const toggleMonitoring = () => {
    if (!socketRef.current || !connected) return;

    if (monitoring) {
      currentMotorNames.forEach(motorName => {
        socketRef.current.emit('unsubscribe_device', { device: motorName });
      });
      setMonitoring(false);
    } else {
      currentMotorNames.forEach(motorName => {
        socketRef.current.emit('subscribe_device', { device: motorName });
      });
      setMonitoring(true);
    }
  };

  const moveMotorAbsolute = async (motorName, targetPosition) => {
    const motor = motors[motorName];
    if (!motor || !['ON', 'STANDBY'].includes(motor.state) || pendingMoves.current.has(motorName)) return;
    if (singleCompact && (!motor.limitsVerified || motor.position == null)) return;
    if (!Number.isFinite(targetPosition) || targetPosition < motor.limitMin || targetPosition > motor.limitMax) {
      setError(`${motor.friendlyName}: target must be within ${motor.limitMin}–${motor.limitMax} ${motor.unit}`);
      return;
    }
    const move = { cancelled: false };
    pendingMoves.current.set(motorName, move);
    setMoving(prev => ({ ...prev, [motorName]: true }));
    setError(null);
    try {
      await sendMotorCommand(motorName, 'move_axis_abs', targetPosition);
      const deadline = Date.now() + 20000;
      // The command response can precede the next position sample in Tango.
      while (!move.cancelled) {
        const position = await readMotorPosition(motorName);
        if (move.cancelled) return;
        setMotors(prev => prev[motorName] ? {
          ...prev, [motorName]: { ...prev[motorName], position },
        } : prev);
        if (Math.abs(position - targetPosition) <= 0.05) {
          setTargets(prev => {
            const next = { ...prev };
            delete next[motorName];
            return next;
          });
          return;
        }
        if (Date.now() >= deadline) {
          throw new Error(`Requested ${targetPosition} ${motor.unit}, read back ${position} ${motor.unit}`);
        }
        await new Promise(resolve => setTimeout(resolve, 500));
      }
    } catch (err) {
      if (!move.cancelled) setError(`${motor.friendlyName}: ${err.message}`);
    } finally {
      pendingMoves.current.delete(motorName);
      setMoving(prev => ({ ...prev, [motorName]: false }));
    }
  };

  const moveMotorRelative = async (motorName, direction) => {
    const motor = motors[motorName];
    if (!motor || motor.position == null) return;

    const step = relativeSteps[motorName] || 1;
    const newPosition = motor.position + (step * direction);
    
    // Clamp to limits
    const clampedPosition = Math.max(motor.limitMin, Math.min(motor.limitMax, newPosition));
    
    await moveMotorAbsolute(motorName, clampedPosition);
  };

  const turnMotorOn = async (motorName) => {
    try {
      await sendMotorCommand(motorName, 'turn_on');
      await fetchAllMotorsData();
    } catch (err) {
      setError(err.message);
    }
  };

  const stopMotor = async (motorName) => {
    try {
      await sendMotorCommand(motorName, 'stop_movement');
      const motion = pendingMoves.current.get(motorName);
      if (motion) motion.cancelled = true;
      await fetchAllMotorsData();
    } catch (err) {
      setError(err.message);
    }
  };

  const setRelativeStep = (motorName, step) => {
    setRelativeSteps(prev => ({
      ...prev,
      [motorName]: step
    }));
  };

  const renderMotor = (motorName) => {
    const motor = motors[motorName];
    if (!motor) return null;
    const label = motorLabels[motorName] || motor.friendlyName;
    const target = targets[motorName] ?? (motor.position == null ? '' : String(motor.position));
    const canMove = ['ON', 'STANDBY'].includes(motor.state) && !moving[motorName]
      && (!singleCompact || (motor.limitsVerified && motor.position != null));

    if (singleCompact) return <CompactMotor key={motorName} motor={motor} label={label}
      target={target} setTarget={value=>setTargets(prev=>({...prev,[motorName]:value}))}
      ready={canMove} busy={Boolean(moving[motorName])}
      move={value=>moveMotorAbsolute(motorName,value)} stop={()=>stopMotor(motorName)} refresh={fetchAllMotorsData}/>;

    const stateClass = motor.state === 'ON' ? 'on' : 
                      motor.state === 'MOVING' ? 'moving' : 
                      motor.state === 'FAULT' ? 'fault' : 'off';

    return (
      <div key={motorName} className={`motor-card ${stateClass}`}>
        <div className="motor-header">
          <h3 title={motorName}>{label}</h3>
          <div className="motor-state">
            <span className={`state-badge ${stateClass}`}>
              {motor.state}
            </span>
          </div>
        </div>
        
        {motor.error && (
          <div className="motor-error">
            Error: {motor.error}
          </div>
        )}
        
        <div className="motor-position">
          <label>Position:</label>
          <div className="position-display">
            <span className="position-value">{motor.position == null ? '—' : motor.position.toFixed(3)}</span>
            <span className="position-unit">{motor.unit}</span>
          </div>
        </div>

        <div className="motor-limits">
          <small>{`Limits: ${motor.limitMin} to ${motor.limitMax} ${motor.unit}`}</small>
        </div>

        <form className="motor-controls" onSubmit={(e) => {
          e.preventDefault();
          if (target.trim()) void moveMotorAbsolute(motorName, Number(target));
        }}>
          <button 
            type="button"
            className="motor-btn move-left"
            onClick={() => moveMotorRelative(motorName, -1)}
            disabled={!canMove || motor.position == null}
            title={`Move -${relativeSteps[motorName]} ${motor.unit}`}
          >
            ◄◄
          </button>
          
          <input data-help="Enter an absolute target. Press Enter or Move to send it."
            type="number"
            aria-label={`${label} target`}
            className="position-input"
            step="0.001"
            min={motor.limitMin}
            max={motor.limitMax}
            value={target}
            onChange={(e) => {
              const value = e.target.value;
              setTargets(prev => ({ ...prev, [motorName]: value }));
            }}
            disabled={!canMove}
          />
          <button data-help="Request an absolute move to this target." type="submit" className="motor-btn" disabled={!canMove || !target.trim()}
            aria-label={`Move ${label} to target`}>{moving[motorName] ? 'Moving…' : 'Move'}</button>
          
          <button 
            type="button"
            className="motor-btn move-right"
            onClick={() => moveMotorRelative(motorName, 1)}
            disabled={!canMove || motor.position == null}
            title={`Move +${relativeSteps[motorName]} ${motor.unit}`}
          >
            ►►
          </button>
        </form>

        <div className="step-selector">
          <label>Step size:</label>
          <select data-help="Choose the distance for each relative movement."
            value={relativeSteps[motorName] || 1}
            onChange={(e) => setRelativeStep(motorName, parseFloat(e.target.value))}
          >
            <option value={0.1}>0.1 {motor.unit}</option>
            <option value={0.5}>0.5 {motor.unit}</option>
            <option value={1}>1 {motor.unit}</option>
            <option value={2}>2 {motor.unit}</option>
            <option value={5}>5 {motor.unit}</option>
            <option value={10}>10 {motor.unit}</option>
            <option value={20}>20 {motor.unit}</option>
            <option value={50}>50 {motor.unit}</option>
            <option value={100}>100 {motor.unit}</option>
          </select>
        </div>

        {motor.presetPositions.length > 0 && (
          <div className="preset-positions">
            <label>Presets:</label>
            <div className="preset-buttons">
              {motor.presetPositions.map((pos, idx) => (
                <button
                  key={idx}
                  className="preset-btn"
                  onClick={() => moveMotorAbsolute(motorName, pos)}
                  disabled={!canMove}
                  title={`Move to ${pos} ${motor.unit}`}
                >
                  {pos}
                </button>
              ))}
            </div>
          </div>
        )}

        <div className="motor-actions">
          <button
            className="action-btn on"
            onClick={() => turnMotorOn(motorName)}
            title="Turn motor ON"
          >
            ON
          </button>
          <button 
            className="action-btn stop"
            onClick={() => stopMotor(motorName)}
            title="Stop motor movement"
          >
            STOP
          </button>
        </div>
        
        <div className="motor-name-full">
          <small>{motorName}</small>
        </div>
      </div>
    );
  };

  if (loading) {
    return <div className={`standa-client loading${singleCompact ? ' standa-client-single' : ''}`}>Loading Standa Motors...</div>;
  }

  return (
    <div className={`standa-client${compact ? ' standa-client-compact' : ''}${singleCompact ? ' standa-client-single' : ''}`}>
      {compact ? (!singleCompact && <button data-help="Read the current states and positions of the optical components."
        type="button" onClick={fetchAllMotorsData}>Refresh optics</button>) : (
      <div className="client-header">
        <h2>Standa Motorized Stages</h2>
        <div className="header-controls">
          <div className="config-selector">
            {!usingOverride && (
              <>
                <label>Configuration:</label>
                <select data-help="Choose which motor configuration to display."
                  value={selectedConfig}
                  onChange={(e) => setSelectedConfig(e.target.value)}
                >
                  {Object.keys(MOTOR_CONFIGS).map(configName => (
                    <option key={configName} value={configName}>
                      {configName} ({MOTOR_CONFIGS[configName].selection.length} motors)
                    </option>
                  ))}
                </select>
              </>
            )}
          </div>

          <div className="connection-status">
            <span className={`status ${connected ? 'connected' : 'disconnected'}`}>
              {connected ? '🟢 Connected' : '🔴 Disconnected'}
            </span>
            <button data-help="Start or pause position monitoring without stopping a motor."
              className={`monitor-btn ${monitoring ? 'active' : ''}`}
              onClick={toggleMonitoring}
              disabled={!connected}
            >
              {monitoring ? 'Stop Monitoring' : 'Start Monitoring'}
            </button>
          </div>
          
          <div className="motor-count">
            <span>{currentMotorNames.length} motors loaded</span>
          </div>
        </div>
      </div>)}

      {error && (
        <div className="error-alert">
          <strong>Error:</strong> {error}
          <button data-help="Read motor states and positions again." onClick={fetchAllMotorsData}>Retry</button>
        </div>
      )}

      <div className="motors-grid" style={{ gridTemplateColumns: `repeat(${gridWidth}, 1fr)` }}>
        {currentMotorNames.map(motorName => renderMotor(motorName))}
      </div>
      
      {!compact && <div className="info-section">
        <small>
          • Select a configuration from the dropdown to load different motor sets<br/>
          • Use ◄◄ / ►► buttons for relative movement with selected step size<br/>
          • Enter a target and press Move or Enter for absolute positioning<br/>
          • Click preset buttons to move to predefined positions<br/>
          • Enable monitoring for real-time position updates<br/>
          • Use STOP button to halt any ongoing movement
        </small>
      </div>}
    </div>
  );
};

export default DSStandaMotorsClient;
