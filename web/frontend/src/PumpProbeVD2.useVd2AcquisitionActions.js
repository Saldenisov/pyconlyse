import { confirmExperimentFolder } from './experimentFolders';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { fetchWithCsrfToken } from './api/csrfRequest';
import { DEFERRED_ACQUISITION_READ } from './components/VD2ReadDiagnostics';
import { deadlineAfter, withinPlanDeadline } from './components/vd2PlanIO';
import { API_BASE } from "./PumpProbeVD2.API_BASE";
import { fetchVd2, guidedMeasurementActive, VD2_CAMERA_SETTINGS_AFTER_KYMERA_MOVE } from "./PumpProbeVD2.API_BASE";
import { PHASE_PROTOCOLS } from "./PumpProbeVD2.API_BASE";
import { clamp } from "./PumpProbeVD2.API_BASE";
import { roiBounds } from "./PumpProbeVD2.API_BASE";

export function useVd2AcquisitionActions({
  state, setState, preview, errors, setErrors, readFailures, activeErrorId,
  setActiveErrorId, previewError, setPreviewError, liveAverageReadError,
  setPreviewEnabled, busy, setBusy, setLiveStarting, calibrationError, setCalibrationAttempt,
  setPreviewStream, setLutRange, roiTool, rois, setRois, setSelectedRoiId, drawingRoi,
  setDrawingRoi, protocol, setProtocol, protocolHardwareActive, protocolSettings,
  setProtocolSettings, preparedPhase, setPreparedPhase, preparationTick, setPreparationTick,
  protocolStarting, setProtocolStarting, protocolStartActive, protocolAlive,
  phasePlanAbort, setRepeatConflict, stateReadEpoch, previewPaused, previewReadComplete,
  previewController, previewOverlay, nextRoiId, phaseClickTimer, lastPollError,
  reportError, resolveReadErrors, loadPreview, setMeasurementRate,
}) {
  const kymeraCameraQueue = useRef(null);
  const [kymeraActivity, setKymeraActivity] = useState('');
  const [phaseDiode, setPhaseDiode] = useState('auto');
  const directTango = state?.readout_backend === 'tango';
  const updatePairedCapture = useCallback((paired, measurement) => {
    if (measurement) setMeasurementRate('10');
    setProtocol(current => {
      const active = paired?.active || guidedMeasurementActive(measurement?.status);
      return { ...current, ...(paired && { paired }), ...(measurement && { paired_measurement: measurement }),
        acquisition_active: active, acquisition_phase: paired?.status || (active ? 'preparing' : 'idle') };
    });
    if (paired?.active) {
      previewPaused.current = false;
      setPreviewEnabled(true);
    }
  }, [setProtocol, setPreviewEnabled, previewPaused, setMeasurementRate]);

  const runRequest = useCallback(async (path, body) => {
    const startingLive = ['/command/StartLive', '/command/StartLiveWithShutters',
      '/alignment/start', '/alignment/confirmed-start'].includes(path);
    const stopping = ['/command/StopAcquisition', '/command/StopSequence', '/command/StopApplication',
      '/command/ShutdownRemoteEx', '/command/Disconnect'].includes(path);
    const wasPaused = previewPaused.current;
    if (stopping) {
      previewPaused.current = true;
      previewController.current?.abort();
    }
    if (startingLive) {
      stateReadEpoch.current += 1;
      setLiveStarting(true);
    }
    setBusy(true);
    try {
      const url = `${API_BASE}${path}`;
      const response = await fetchVd2(url, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'include',
        body: body ? JSON.stringify(body) : undefined,
      });
      const payload = await response.json().catch(() => {
        if (response.redirected && response.url && new URL(response.url, window.location.origin).pathname === '/login') {
          throw new Error('Your Web session expired. Sign in again.');
        }
        throw new Error(`VD2 returned an invalid response for ${path} (HTTP ${response.status}).`);
      });
      if (!response.ok || !payload.success) {
        const failure = new Error(payload.error || 'Control request failed');
        if (payload.code === 'READBACK_UNAVAILABLE' && payload.command_acknowledged === true) failure.scope = 'state';
        throw failure;
      }
      if (path.startsWith('/reconnect/')) {
        stateReadEpoch.current += 1;
        setState(payload);
        if (path === '/reconnect/spectrograph') setCalibrationAttempt(n=>n+1);
        return payload;
      }
      if (path === '/protocol/stop') {
        setProtocol(current => current?.job_id === payload.job_id && current.acquisition_active
          ? {...current, stop_requested:true} : current);
        return payload;
      }
      if (payload.paired) {
        updatePairedCapture(payload.paired);
        return;
      }
      if (path === '/alignment/continuous-lamp') return payload;
      if (path.startsWith('/parameter/')) {
        stateReadEpoch.current += 1;
        setState(previous => {
          // A parameter response reports cached device values, not a new AcqStatus.
          if (!payload.connected || !payload.application_running || payload.acquisition_status != null) {
            return payload;
          }
          return {
            ...payload,
            acquisition_status: previous?.acquisition_status,
            acquisition_mode: previous?.acquisition_mode,
            remoteex_status: previous?.remoteex_status === 'busy' ? 'busy' : payload.remoteex_status,
          };
        });
      } else {
        if (startingLive) stateReadEpoch.current += 1;
        setState(payload);
      }
      if (startingLive || ['/command/StartSequence', '/command/Acquire', '/command/AcquireSingle'].includes(path)) {
        previewPaused.current = false;
        setPreviewEnabled(true);
        setPreviewError('');
      }
      if (stopping || (body?.deactivate_flash && payload.acquisition_status === 'idle')) {
        previewPaused.current = true;
        previewController.current?.abort();
        stateReadEpoch.current += 1;
        setPreviewEnabled(false);
        setPreviewStream('last_frame');
        setPreviewError('');
      }
      return payload;
    } catch (requestError) {
      if (stopping) {
        if (requestError.scope === 'state') {
          stateReadEpoch.current += 1;
          setPreviewEnabled(false);
          setPreviewStream('last_frame');
        } else {
          previewPaused.current = wasPaused;
        }
      }
      if (path.startsWith('/reconnect/') || path === '/alignment/continuous-lamp') return { success: false, error: requestError.message };
      reportError(requestError.message, 'Control', requestError.scope || null);
    } finally {
      if (startingLive) setLiveStarting(false);
      setBusy(false);
    }
  }, [reportError, updatePairedCapture]);

  const writeParameter = useCallback(async (name, value, options = {}) => {
    const body = { value, ...options };
    const pending = kymeraCameraQueue.current;
    if (pending && VD2_CAMERA_SETTINGS_AFTER_KYMERA_MOVE.has(name)) {
      pending.set(name, body);
      setKymeraActivity('Camera settings queued until Kymera finishes.');
      return;
    }
    if (!directTango || (name !== 'grating_index' && name !== 'wavelength_nm')) {
      return runRequest(`/parameter/${name}`, body);
    }
    if (pending) return;

    const queued = new Map();
    kymeraCameraQueue.current = queued;
    setKymeraActivity('Kymera is moving.');
    let updated;
    try {
      updated = await runRequest(`/parameter/${name}`, body);
    } finally {
      kymeraCameraQueue.current = null;
      setKymeraActivity('');
    }
    if (!updated) {
      if (queued.size) reportError('Queued camera settings were discarded because Kymera did not verify.', 'Control');
      return;
    }
    for (const [parameter, changes] of queued) {
      if (!(await runRequest(`/parameter/${parameter}`, changes))) break;
    }
    return updated;
  }, [directTango, reportError, runRequest]);
  const reconnect = useCallback(instrument=>runRequest('/reconnect/'+instrument,{}),[runRequest]);
  const moveContinuousLamp = useCallback(() => runRequest('/alignment/continuous-lamp', {}), [runRequest]);
  const runCommand = useCallback((name) => {
    if (name === 'StopAcquisition' && protocol?.paired?.active) {
      return runRequest('/paired/stop', { job_id: protocol.paired.job_id });
    }
    if (name === 'StopAcquisition' && protocol?.phase_stop_available && protocol.acquisition_active) {
      if (protocol.job_id && !protocol.stop_requested && ['preparing','acquiring'].includes(protocol.status)) {
        return runRequest('/protocol/stop', {job_id:protocol.job_id});
      }
      return;
    }
    if (name === 'StartAlignment') return runRequest('/alignment/start');
    if (name === 'StartAlignmentWithShutters') return runRequest('/alignment/confirmed-start');
    return runRequest('/command/' + name);
  }, [protocol, runRequest]);
  const refreshAll = useCallback(async () => {
    setBusy(true);
    try {
      const response = await fetchVd2(`${API_BASE}/refresh`, { method: 'POST', credentials: 'include' });
      const payload = await response.json();
      if (!response.ok || !payload.success) throw new Error(payload.error || 'Could not reconnect VD2');
      // Ignore state reads started before this verified reconnection. Their
      // late failures must not restore a notification that Refresh resolved.
      stateReadEpoch.current += 1;
      setState(payload);
      lastPollError.current.state = '';
      if (!Object.keys(payload.attribute_errors || {}).length) resolveReadErrors('state');
      resolveReadErrors('connection');
      previewPaused.current = false;
      setPreviewEnabled(true);
      // A connected control link does not prove that the image/axes recovered.
      // Let their own successful reads clear their respective errors.
      await previewReadComplete.current;
      if (payload.connected && payload.application_running) await loadPreview();
      setCalibrationAttempt(value => value + 1);
    } catch (error) {
      reportError(error.message, 'Refresh connection', 'connection');
    } finally {
      setBusy(false);
    }
  }, [loadPreview, reportError, resolveReadErrors]);
  const updateProtocolSetting = useCallback((name, value) => {
    setProtocolSettings(current => ({
      ...current, [name]: value,
      ...((name === 'runName' || name === 'outputRoot') && current[name] !== value && {sampleVoice:null}),
      ...(name === 'outputRoot' && value !== current.outputRoot && current.reuseBruit !== 'none'
        && { reuseBruit: 'latest' }),
    }));
  }, []);

  const startProtocolPhase = useCallback(async (phase,resolution=null) => {
    if(protocolStartActive.current || protocolSettings.noteBusy)return;
    protocolStartActive.current=true;
    setProtocolStarting(true);
    try {
      const folder = resolution?.body?.output_root ?? await confirmExperimentFolder('vd2', protocolSettings.outputRoot);
      if (!folder || !protocolAlive.current) return;
      const body=resolution?.body||{
        phase,frames_per_his:resolution?.frames ?? protocolSettings.framesPerHis,output_root:folder,run_name:protocolSettings.runName,
        sample_description:protocolSettings.sampleDescription||'',
        ...(directTango && ['BASE','ABSORPTION'].includes(phase) && {photodiode_mode:phaseDiode}),
        ...(protocolSettings.sampleVoice && {sample_voice:protocolSettings.sampleVoice}),
        reuse_bruit:resolution?.bruit ?? protocolSettings.reuseBruit ?? 'latest',
      };
      const planSignal = resolution?.signal;
      const checkPlan = () => {
        if (planSignal?.aborted) throw new Error('Plan stopped.');
        resolution?.checkPlan?.();
      };
      checkPlan();
      let choice=resolution?.choice;
      if(!choice) {
        const abort=new AbortController();phasePlanAbort.current=abort;
        const cancel = () => abort.abort();
        planSignal?.addEventListener('abort',cancel);
        let planned, plan;
        try {
          [planned, plan] = await withinPlanDeadline(async signal => {
            const response = await fetchWithCsrfToken(`${API_BASE}/protocol/plan`, {
              method:'POST',credentials:'include',signal,headers:{'Content-Type':'application/json'},body:JSON.stringify(body),
            });
            if (response.status === 404) throw new Error('Measurement overwrite options need Web reload. No acquisition was started.');
            return [response, await response.json()];
          }, abort.signal, deadlineAfter(10000), 'Timed out reviewing the measurement folder.');
          checkPlan();
        } finally {
          planSignal?.removeEventListener('abort',cancel);
          phasePlanAbort.current=null;
        }
        if(!protocolAlive.current)return;
        if(!planned.ok||!plan.success)throw new Error(plan.error||'Unable to review the measurement folder');
        if(plan.conflict && ['FLUORESCENCE_BRUIT','FLUORESCENCE'].includes(body.phase)) {
          choice=plan.choices?.new_folder;
        }
        else if(plan.conflict) {setPreparedPhase(null);setRepeatConflict({body,plan,onAccepted:resolution?.onAccepted});return;}
        else choice=plan.choices?.record;
      }
      if(!choice?.token)throw new Error('A reviewed acquisition destination is required');
      const url = `${API_BASE}/protocol/start`;
      const requestId = resolution?.beforeStart?.();
      const options = {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        credentials: 'include',
        body: JSON.stringify({...body,destination_token:choice.token, ...(requestId && {request_id:requestId})}),
      };
      const send = async signal => {
        const response = await fetchVd2(url, signal ? {...options, signal} : options);
        return [response, await response.json()];
      };
      let response, payload;
      for (let attempt = 0; attempt <= 3; attempt += 1) {
        if (!protocolAlive.current) return;
        checkPlan();
        [response, payload] = planSignal
          ? await withinPlanDeadline(send, planSignal, deadlineAfter(60000)) : await send();
        checkPlan();
        // The server emits this code before consuming the plan or calling Tango.
        if (response.status !== 409 || payload.code !== 'VD2_CONTROL_LOCKED' || attempt === 3) break;
        await new Promise(resolve => window.setTimeout(resolve, 250 * (attempt + 1)));
      }
      if (!protocolAlive.current) return;
      if (response.status >= 400 && response.status < 500 && payload.success === false
          && payload.code !== 'VD2_START_ALREADY_SEEN') resolution?.onRejected?.();
      if (response.status === 409 && payload.code === 'VD2_CONTROL_LOCKED') {
        reportError(payload.error, `Start ${phase}`);
        return;
      }
      if (!response.ok || !payload.success) throw new Error(payload.error || `Could not start ${phase}`);
      setProtocol(current => ({ ...current, ...payload }));
      setProtocolSettings(current=>({...current,runName:payload.sample_name||choice.run_name}));
      resolution?.onAccepted?.(payload);
      setRepeatConflict(null);
      setPreparedPhase(null);
      previewPaused.current = false;
      setPreviewEnabled(true);
      setPreviewError('');
    } catch (requestError) {
      if(!protocolAlive.current)return;
      if (resolution?.checkPlan) throw requestError;
      setRepeatConflict(null);setPreparedPhase(null);
      reportError(requestError.message, `Start ${phase}`);
    } finally {
      protocolStartActive.current=false;
      if(protocolAlive.current)setProtocolStarting(false);
    }
  }, [protocolSettings, reportError, directTango, phaseDiode]);

  const cancelPreparedPhase = () => setPreparedPhase(null);

  const prepareProtocolPhase = useCallback((phase) => {
    window.clearTimeout(phaseClickTimer.current);
    phaseClickTimer.current = window.setTimeout(() => {
      setPreparedPhase({ phase, readyAt: Date.now() + PHASE_PROTOCOLS[phase].preparationSeconds * 1000 });
    }, 230);
  }, []);

  const startProtocolPhaseImmediately = useCallback((phase) => {
    window.clearTimeout(phaseClickTimer.current);
    startProtocolPhase(phase);
  }, [startProtocolPhase]);

  useEffect(() => () => window.clearTimeout(phaseClickTimer.current), []);

  useEffect(() => {
    if (!preparedPhase) return undefined;
    setPreparationTick(Date.now());
    window.requestAnimationFrame(() => document.querySelector('.vd2-phase-dialog')?.focus());
    const interval = window.setInterval(() => setPreparationTick(Date.now()), 200);
    return () => window.clearInterval(interval);
  }, [preparedPhase]);

  const preparationRemaining = preparedPhase
    ? Math.max(0, Math.ceil((preparedPhase.readyAt - preparationTick) / 1000))
    : 0;

  useEffect(() => {
    if (!preparedPhase || protocolStarting) return undefined;
    const onKeyDown = (event) => {
      const dialog = event.target?.closest?.('.vd2-phase-dialog');
      if (event.code !== 'Space' || !dialog || (event.target !== dialog && !event.target.hasAttribute('data-vd2-phase-start'))) return;
      event.preventDefault();
      if (!event.repeat) startProtocolPhase(preparedPhase.phase);
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [preparedPhase, protocolStarting, startProtocolPhase]);

  const updateLutRange = useCallback((bound, value) => {
    setLutRange((previous) => {
      if (bound === 'minimum') {
        return { ...previous, minimum: Math.min(value, previous.maximum - 1) };
      }
      return { ...previous, maximum: Math.max(value, previous.minimum + 1) };
    });
  }, []);
  const autoscaleLut = useCallback(() => {
    if (!preview) return;
    setLutRange({
      minimum: clamp(Number(preview.minimum) || 0, 0, 254),
      maximum: clamp(Number(preview.maximum) || 255, 1, 255),
    });
  }, [preview]);
  const previewPoint = useCallback((event) => {
    const box = previewOverlay.current?.getBoundingClientRect();
    if (!box || !preview) return null;
    const scale = Math.min(box.width / preview.width, box.height / preview.height);
    return {
      x: clamp(Math.round((event.clientX - box.left - (box.width - preview.width * scale) / 2) / scale), 0, preview.width - 1),
      y: clamp(Math.round((event.clientY - box.top - (box.height - preview.height * scale) / 2) / scale), 0, preview.height - 1),
    };
  }, [preview]);
  const constrainRoi = useCallback((roi) => {
    if (!preview) return roi;
    if (roi.type === 'vertical') return { ...roi, y0: 0, y1: preview.height - 1 };
    if (roi.type === 'horizontal') return { ...roi, x0: 0, x1: preview.width - 1 };
    return roi;
  }, [preview]);
  const beginRoi = useCallback((event) => {
    if (!preview || event.button !== 0) return;
    const selected = event.target.dataset.roiId;
    if (selected) {
      setSelectedRoiId(selected);
      return;
    }
    const point = previewPoint(event);
    if (!point) return;
    event.preventDefault();
    event.currentTarget.setPointerCapture(event.pointerId);
    setDrawingRoi(constrainRoi({ type: roiTool, x0: point.x, y0: point.y, x1: point.x, y1: point.y }));
  }, [constrainRoi, preview, previewPoint, roiTool]);
  const updateRoi = useCallback((event) => {
    if (!drawingRoi) return;
    const point = previewPoint(event);
    if (point) setDrawingRoi((roi) => constrainRoi({ ...roi, x1: point.x, y1: point.y }));
  }, [constrainRoi, drawingRoi, previewPoint]);
  const completeRoi = useCallback((event) => {
    if (!drawingRoi || !preview) return;
    const point = previewPoint(event);
    const roi = constrainRoi({ ...drawingRoi, x1: point?.x ?? drawingRoi.x1, y1: point?.y ?? drawingRoi.y1 });
    const bounds = roiBounds(roi, preview.width, preview.height);
    const tooSmall = roi.type === 'vertical'
      ? bounds.x1 - bounds.x0 < 2
      : roi.type === 'horizontal'
        ? bounds.y1 - bounds.y0 < 2
        : bounds.x1 - bounds.x0 < 2 || bounds.y1 - bounds.y0 < 2;
    setDrawingRoi(null);
    if (tooSmall) return;
    while(rois.some(roi=>roi.id===`roi-${nextRoiId.current}`))nextRoiId.current+=1;
    const id = `roi-${nextRoiId.current++}`;
    setRois((current) => [...current, { ...roi, id }]);
    setSelectedRoiId(id);
  }, [constrainRoi, drawingRoi, preview, previewPoint,rois,setRois]);
  const removeRoi = useCallback((id) => {
    setRois((current) => current.filter((roi) => roi.id !== id));
    setSelectedRoiId((current) => current === id ? null : current);
  }, [setRois]);
  const values = state?.values || {};
  const alignmentControlsBlocked = busy || protocolStarting || !state?.connected || !state?.application_running
    || protocolHardwareActive;
  const acquisitionIdle = state?.acquisition_status === 'idle';
  const acquisitionReadError = state?.attribute_errors?.acquisition_status || '';
  const acquisitionReadDeferred = acquisitionReadError === DEFERRED_ACQUISITION_READ;
  const awaitingCameraState = state?.state_deferred && !state?.state;
  const readIssues = useMemo(() => ({
    status: { label: 'Camera status', message: state?.status || '' },
    acquisition: { label: 'Acquisition status', message: state?.attribute_errors?.acquisition_status || '' },
    preview: { label: 'Frame preview', message: previewError },
    calibration: { label: 'Calibration', message: calibrationError },
    averaging: { label: 'Rolling average read', message: liveAverageReadError },
    state: { label: 'State read', message: readFailures.state || '' },
    protocol: { label: 'Protocol read', message: readFailures.protocol || '' },
  }), [state, previewError, calibrationError, liveAverageReadError, readFailures]);
  const statusClass = state?.state === 'ON' || state?.state === 'RUNNING' ? 'online' : 'offline';
  const showPreviousError = () => {
    if (errors.length < 2) return;
    const activeIndex = Math.max(0, errors.findIndex((entry) => entry.id === activeErrorId));
    setActiveErrorId(errors[(activeIndex - 1 + errors.length) % errors.length].id);
  };
  const showNextError = () => {
    if (errors.length < 2) return;
    const activeIndex = Math.max(0, errors.findIndex((entry) => entry.id === activeErrorId));
    setActiveErrorId(errors[(activeIndex + 1) % errors.length].id);
  };
  const dismissError = (id) => setErrors((current) => current.filter((entry) => entry.id !== id));
  const clearErrors = () => setErrors([]);
  const copyError = async (message) => {
    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(message);
        return;
      }
      const textarea = document.createElement('textarea');
      textarea.value = message;
      textarea.setAttribute('readonly', '');
      textarea.style.position = 'fixed';
      textarea.style.opacity = '0';
      document.body.append(textarea);
      textarea.select();
      const copied = document.execCommand('copy');
      textarea.remove();
      if (!copied) throw new Error('Browser refused clipboard access');
    } catch (clipboardError) {
      reportError(`Could not copy error: ${clipboardError.message}`, 'Copy error');
    }
  };

  return {
    writeParameter, kymeraActivity, moveContinuousLamp, reconnect, runCommand, refreshAll, updateProtocolSetting, startProtocolPhase,
    cancelPreparedPhase, prepareProtocolPhase, phaseDiode, setPhaseDiode,
    startProtocolPhaseImmediately, preparationRemaining, updateLutRange, autoscaleLut,
    previewPoint, beginRoi, updateRoi, completeRoi, removeRoi, values,
    alignmentControlsBlocked, acquisitionIdle, acquisitionReadError,
    acquisitionReadDeferred, awaitingCameraState, readIssues, statusClass,
    showPreviousError, showNextError, dismissError, clearErrors, copyError, updatePairedCapture,
  };
}
