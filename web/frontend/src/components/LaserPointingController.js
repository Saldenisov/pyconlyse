import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { fetchWithHardwareApproval } from '../api/csrfRequest';
import { CameraPreview } from './LaserPointingCameraPreview';
import { CompactActuator, DiaphragmControl, ManualDevice, OpticalPointState } from './LaserPointingControls';
import { ApertureCaptureTrace, ConvergenceChart, SourceStageResults } from './LaserPointingDiagnostics';
import LaserPointPresetEditor from './LaserPointPresetEditor';
import {
  API_BASE, actuatorGroupForPoint, actuatorGroupForRole, actuatorVisualState,
  cameraVisibilityWarning, centeringError, componentVisualState, finiteNumber,
  laserSnapshotErrorMessage, pointNumber, roundnessError, symmetryError,
} from './laserPointingShared';
import './LaserPointingController.css';

export {
  pointNumber, actuatorGroupForPoint, actuatorGroupForRole, actuatorVisualState,
  pointAperture, roundnessError, centeringError, symmetryError, formatOpticalStatusValue,
  laserSnapshotErrorMessage, cameraVisibilityWarning,
} from './laserPointingShared';
export { ComponentStatusPanel } from './LaserPointingControls';
export {
  ApertureCaptureTrace, alignmentActivityText, measuredProfileSnapshot,
  ConvergenceChart, measuredImageDelta, DeltaVectorChart,
} from './LaserPointingDiagnostics';
export {
  gaussianPrincipalAxes, gaussianModelEllipses, drawBeamOverlays, CameraPreview,
} from './LaserPointingCameraPreview';

const SOURCE_STAGED_MODE = 'source_staged';
const CAPTURE_STAGES = [
  { key: 'capture', points: 'P1 / P4', steps: [15, 10, 5] },
  { key: 'medium', points: 'P2 / P5', steps: [8, 5, 2] },
  { key: 'sensitive', points: 'P3 / P6', steps: [2, 1] },
];

const validSteps = steps => steps.every((value, index) => (
  Number.isFinite(value) && value >= 0.1 && value <= 50 && (index === 0 || value < steps[index - 1])
));

const LaserPointingController = ({ deviceName, compact=false }) => {
  const [wide,setWide]=useState(()=>Boolean(window.matchMedia?.('(min-width: 1650px)').matches));
  const [layoutSelected,setLayoutSelected]=useState(true);
  useEffect(()=>{
    if(!compact || !window.matchMedia)return;
    const size=window.matchMedia('(min-width: 1650px)');
    const update=()=>setWide(size.matches);
    size.addEventListener('change',update);
    return ()=>size.removeEventListener('change',update);
  },[compact]);
  const [snapshot, setSnapshot] = useState(null);
  const [config, setConfig] = useState(null);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const [tool, setTool] = useState('automatic');
  const layoutTab=compact && !wide;
  const activeTab=layoutTab && layoutSelected ? 'layout' : tool;
  const setActiveTab=name=>{
    setLayoutSelected(name==='layout');
    if(name!=='layout')setTool(name);
  };
  const [pointTransition, setPointTransition] = useState(null);
  const [editingPoint, setEditingPoint] = useState(null);
  const [captureDraft, setCaptureDraft] = useState({});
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
    let stageStepSchedules;
    if (useCaptureStageSteps) {
      stageStepSchedules = {};
      for (const stage of CAPTURE_STAGES) {
        const steps = captureSchedule(stage).split(',').map(step => Number(step.trim()));
        if (!validSteps(steps)) {
          setError(`${stage.points} steps must be comma-separated, decreasing and between 0.1 and 50.`);
          return;
        }
        stageStepSchedules[stage.key] = steps;
      }
    } else if (!validSteps(schedule)) {
      setError('Coarse, middle and fine steps must be decreasing and between 0.1 and 50.');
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
    const motorSteps = stageStepSchedules?.capture ?? schedule;
    execute(
      'start_automatic_search',
      JSON.stringify({
        ...searchConfig,
        step_schedule: motorSteps,
        initial_step: motorSteps[0],
        minimum_step: motorSteps[motorSteps.length - 1],
        ...(stageStepSchedules && { stage_step_schedules: stageStepSchedules }),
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
  const useCaptureStageSteps = config?.mode === 'capture_staged'
    && snapshot?.automatic_search?.config?.stage_step_schedules !== undefined;
  const captureSchedule = stage => captureDraft[stage.key]
    ?? (config.stage_step_schedules?.[stage.key] ?? stage.steps).join(', ');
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

  const searchActions=(
              <div className="laser-search-actions">
                <button data-help="Start the selected search sequence. The controller will move the optics."
                  type="button" className="start" onClick={startSearch} disabled={Boolean(busy) || running || pointApplying || manualActive || axisStopUnconfirmed || hasPendingReference || snapshot.camera?.ambient_light_high || !snapshot.capabilities?.automatic_search || !snapshot.capabilities?.automatic_preparation || (sourceStaged && !sourceStagedSupported)}>
                  Start automatic search
                </button>
                {!paused ? (
                  <button data-help="Pause the running search. Check its reported state before manual adjustments."
                    type="button" onClick={() => execute('pause_automatic_search', undefined, 'Pausing')} disabled={Boolean(busy) || !running || cancelling || !snapshot.capabilities?.pause_search}>
                    Pause
                  </button>
                ) : (
                  <button data-help="Resume the paused search from the current step."
                    type="button" className="start" onClick={() => execute('resume_automatic_search', undefined, 'Continuing')} disabled={Boolean(busy) || cancelling || !snapshot.capabilities?.resume_search}>
                    Continue
                  </button>
                )}
                <button data-help="End the search and keep the current alignment without restoring the start positions."
                  type="button"
                  onClick={cancelMotion}
                  disabled={Boolean(busy)
                    || (!running && !hasPendingReference)
                    || cancelling
                    || !snapshot.capabilities?.cancel_search_keep_current}
                >
                  {hasPendingReference ? 'Keep current alignment' : 'Cancel — keep current'}
                </button>
                <button data-help="End the search and request a return to the initial settings."
                  type="button" className="stop" onClick={() => execute('stop_automatic_search', undefined, 'Cancelling and restoring initial state')} disabled={Boolean(busy) || (!running && !hasPendingReference) || cancelling || !snapshot.capabilities?.automatic_search}>
                  {hasPendingReference ? 'Discard and restore' : 'Cancel + restore'}
                </button>
              </div>
  );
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
        {compact && (running || hasPendingReference) && searchActions}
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
        <button data-help="Request cancellation of motion. Verify the reported axis states."
          type="button" className="stop" onClick={cancelMotion} disabled={Boolean(busy) || cancelling}>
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
          compact={compact}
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

        {compact && wide && renderOpticalPointSelector()}
        <div className="laser-optical-column">
          {!compact && renderOpticalPointSelector()}
      <div className="laser-mode-tabs" role="tablist" aria-label="LaserPointing operating mode">
        {layoutTab && <button data-help="Show the optical path and position controls." type="button" role="tab" aria-selected={activeTab==='layout'}
          className={activeTab==='layout'?'active':''} onClick={()=>setActiveTab('layout')}>Layout</button>}
        <button data-help="Review objectives and settings for an automatic search."
          type="button"
          role="tab"
          aria-selected={activeTab === 'automatic'}
          className={activeTab === 'automatic' ? 'active' : ''}
          onClick={() => setActiveTab('automatic')}
        >
          Automatic
        </button>
        <button data-help="Adjust the optics directly and inspect the camera image."
          type="button"
          role="tab"
          aria-selected={activeTab === 'manual'}
          className={activeTab === 'manual' ? 'active' : ''}
          onClick={() => setActiveTab('manual')}
        >
          Manual
        </button>
        <button data-help="Open additional pointing tools and diagnostics."
          type="button"
          role="tab"
          aria-selected={activeTab === 'other'}
          className={activeTab === 'other' ? 'active' : ''}
          onClick={() => setActiveTab('other')}
        >
          Other
        </button>
      </div>

        {layoutTab && <div role="tabpanel" aria-label="Optical layout" hidden={activeTab!=='layout'}>
          {renderOpticalPointSelector()}
        </div>}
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
                  <select data-help="Choose how the search scores the beam at each trial position."
                    value={sourceStaged ? 'centering' : config.alignment_objective || 'roundness'}
                    disabled={running || sourceStaged || snapshot?.automatic_search?.config?.alignment_objective === undefined}
                    onChange={(event) => updateConfig('alignment_objective', event.target.value)}>
                    <option value="roundness">Roundness</option>
                    <option value="centering">{fastCentering ? 'Gaussian centre displacement' : 'Centering with repeat confirmation'}</option>
                  </select>
                </label>
                {snapshot.capabilities?.elliptical_symmetry_alignment && <label>
                  Intensity symmetry
                  <input data-help="Include the distribution of intensity across the spot in the shape score."
                    type="checkbox" checked={symmetryRefinement} disabled={running || Boolean(busy)}
                    onChange={(event) => setConfig((current) => ({ ...current,
                      shape_metric: event.target.checked ? 'elliptical_intensity' : 'none',
                      ...(event.target.checked ? { alignment_objective: 'centering', centering_strategy: 'learned_response' } : {}),
                    }))} />
                </label>}
                {useCaptureStageSteps ? CAPTURE_STAGES.map(stage => (
                  <label key={stage.key}>
                    {stage.points} steps
                    <input type="text" value={captureSchedule(stage)} disabled={running}
                      title="Comma-separated steps in motor units"
                      onChange={event => setCaptureDraft(current => ({ ...current, [stage.key]: event.target.value }))} />
                  </label>
                )) : ['coarse', 'middle', 'fine'].map((level) => (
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
                  <input data-help="Set the search radius around the starting point."
                    type="number" min="0.1" max="100" value={config.radius} onChange={(event) => updateConfig('radius', Number(event.target.value))} />
                </label>
                <label>
                  {centeringMode ? 'Centering tolerance (px)' : 'Roundness error (%)'}
                  <input data-help={centeringMode ? "Allowed distance from the center in pixels." : "Allowed roundness error in percent."}
                    type="number" min="0" max="100" step="0.1" value={centeringMode ? centeringTolerance : roundnessTolerance}
                    onChange={(event) => updateConfig(centeringMode ? 'centering_tolerance_px' : 'roundness_tolerance_pct', Number(event.target.value))} />
                </label>
                {centeringMode && !fastCentering && <label>
                  Repeat measurements
                  <input data-help="Number of repeated measurements used to assess centering."
                    type="number" min="3" max="5" step="1" value={config.measurement_repetitions ?? 3}
                    onChange={(event) => updateConfig('measurement_repetitions', Number(event.target.value))} />
                </label>}
                <label>
                  Evaluations
                  <input data-help="Limit how many trial evaluations the search can make."
                    type="number" min="1" max="500" value={config.max_evaluations} onChange={(event) => updateConfig('max_evaluations', Number(event.target.value))} />
                </label>
                <label>
                  Samples
                  <input data-help="Number of samples requested for the search."
                    type="number" min="1" max="5" value={config.samples} onChange={(event) => updateConfig('samples', Number(event.target.value))} />
                </label>
                {!sourceStaged && <label>
                  DM for search (%)
                  <input data-help="Set the source diaphragm opening for automatic alignment, in percent."
                    aria-label="DM opening for automatic search" type="number" min="0.1" max="100" step="0.1"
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
              {!(compact && (running || hasPendingReference)) && searchActions}
              <label className="laser-search-sequence">
                Sequence
                <select data-help="Choose the order of the alignment points." value={config.mode} disabled={Boolean(busy) || running}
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
                  <button data-help="Store the accepted alignment as a reference for a later session."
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
              <OptionalTools compact={compact} label="Stored reference">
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
              </OptionalTools>
            </section>

            <OptionalTools compact={compact} label="Convergence over time">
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
            </OptionalTools>
          </div>
        )}

        {activeTab === 'manual' && (
          <div className="laser-manual-tab" role="tabpanel" aria-label="Manual hardware controls">
          <div className="laser-reference-card" aria-label="Save current alignment reference">
            <strong>Current manual alignment</strong>
            <span>Store the present actuator and optical state as tomorrow's reference.</span>
            <button data-help="Store the current manual alignment as a reference for the next session."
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

function OptionalTools({compact,label,children}) {
  return compact ? <details className="pp-pointing-tools"><summary data-help="Expand this group of pointing tools.">{label}</summary>{children}</details> : children;
}

export default LaserPointingController;
