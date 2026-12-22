import { useCallback, useEffect, useMemo, useState } from 'react';
import { resolveServerFolder } from './serverPaths';
import { qualityThreshold } from './pump-probe-v0/QualityFilterControls';
import { loadRealZeroManifest, REAL_ZERO_MANIFEST_SCHEMA, validateRealZeroForScan } from './pump-probe-v0/realZeroSettings';
import { SAMPLE_STAGE_MIN_MM, SAMPLE_STAGE_MAX_MM, pumpProbeRequest, clamp, parseDelayPointsText, settingsToApi, hardwareConfigToApi } from './pump-probe-v0/shared';

function matchesScanPreview(plan, settings) {
  const delays = settings.delay_points_ps ?? Array.from({ length: settings.point_count }, (_item, index) => (
    Number(settings.scan_start_ps) + index * Number(settings.delay_step_ps)
  ));
  return plan?.delays_ps?.length === delays.length
    && Number(settings.pulses_per_point) === plan.shots_per_point
    && Number(settings.real_zero_ps) === plan.real_zero_ps
    && delays.every((value, index) => Math.abs(plan.delays_ps[index] - value) < 1e-9);
}

export function useV0Configuration({
  hardwareConfigReady, setActiveTab,
  settings, setSettings, hardwareConfig, deviceConfig,
  setDeviceConfig, samplePositionMm, setSamplePositionMm, sampleTargetMm,
  setSampleTargetMm, samplePositionsMm, setSamplePositionsMm, fallbackRun, backendState,
  setBackendState, setBackendError, setConfigurationError, setActionError, setRunBusy,
  runBusyRef, setTangoRunPreview, setDelayImportError, localIndex, setLocalIndex,
  localRunning, setSelectedWavelengthRange, setSelectedDelayRange, setPlotRevision,
  sampleName, setSampleName, dataTopPath, dataFolderName, selectRunFolder, loadedOdDataset, setLoadedOdDataset, odDisplayOwner,
  setOdDisplayOwner, odDisplayEpochRef, setSourceOdDataset, treatmentPreview,
  setTreatmentPreview, setTreatmentOpen, rawDataset, setRawDataset, derivedSources,
  setDeriveBusy, setDeriveError, deriveControllerRef, setSpectraViewMode,
  refreshRequestRef, configQueueRef, configRequestRef, desiredConfigRef,
  stateMutationRevisionRef, refreshState, postAndRefresh, createRunFolder,
  qualityFilter, setQualityFilter,
}) {
  const [diagnosticDark, setDiagnosticDark] = useState(false);
  const deriveDatasets = useCallback(async (method) => {
    if (derivedSources.length < 2) return;
    deriveControllerRef.current?.abort();
    const controller = new AbortController(); deriveControllerRef.current = controller;
    const epoch = ++odDisplayEpochRef.current;
    setDeriveBusy(true); setDeriveError(''); setTreatmentOpen(false);
    try {
      const payload = await pumpProbeRequest('/data/derive', {
        method: 'POST', signal: controller.signal,
        body: JSON.stringify({ method, sources: derivedSources.map(({ path, source_sha256 }) => ({ path, source_sha256 })) }),
      });
      if (epoch !== odDisplayEpochRef.current) return;
      if (!payload.source_spec || !payload.heatmap?.length || payload.delays?.length !== payload.heatmap.length
          || !payload.heatmap.every((row) => row.length === payload.wavelengths?.length)) throw new Error('Derived result has inconsistent data or axes.');
      setSourceOdDataset(payload); setLoadedOdDataset(payload); setTreatmentPreview(null);
      setOdDisplayOwner('file'); setRawDataset(payload.channels?.length ? payload : null);
      setSpectraViewMode(payload.channels?.length ? 'raw' : 'current');
      setSelectedWavelengthRange(null); setSelectedDelayRange(null); setLocalIndex(0);
      setPlotRevision((value) => value + 1);
      setActiveTab('acquisition');
    } catch (error) {
      if (epoch === odDisplayEpochRef.current && error.name !== 'AbortError') setDeriveError(error.message);
    } finally {
      if (deriveControllerRef.current === controller) { deriveControllerRef.current = null; setDeriveBusy(false); }
    }
  }, [derivedSources]);

  const handleSettingChange = useCallback((key, value) => {
    setSettings((current) => {
      if (key === 'delayPointsPs') {
        if (!value?.length) {
          return {
            ...current,
            delayPointsPs: null,
            delayMode: 'generated',
          };
        }
        return {
          ...current,
          delayPointsPs: value,
          delayMode: 'custom',
          pointCount: value.length,
          scanStartPs: value[0],
          delayStepPs: value.length > 1 ? value[1] - value[0] : current.delayStepPs,
        };
      }
      const next = { ...current, [key]: value };
      if (key === 'pointCount') {
        next.pointCount = clamp(Number(value) || 2, 2, 400);
      }
      if (key === 'scanStartPs' || key === 'delayStepPs' || key === 'pointCount') {
        next.delayPointsPs = null;
        next.delayMode = 'generated';
      }
      return next;
    });
    if (key === 'pointCount') {
      setLocalIndex((index) => Math.min(index, Number(value) - 1));
    }
  }, []);

  const handleDelayPointsLoad = useCallback((text) => {
    try {
      const points = parseDelayPointsText(text, settings.realZeroPs);
      handleSettingChange('delayPointsPs', points);
      setDelayImportError('');
    } catch (error) {
      setDelayImportError(error.message);
    }
  }, [handleSettingChange, settings.realZeroPs]);

  const handleConfigLoad = useCallback((text) => {
    try {
      const parsed = JSON.parse(text);
      if (parsed.schema === REAL_ZERO_MANIFEST_SCHEMA) {
        if (backendState?.running || backendState?.run?.status === 'stopping' || runBusyRef.current) {
          throw new Error('Stop acquisition before loading Real Zero.');
        }
        const realZeroPs = loadRealZeroManifest(parsed, settings);
        setSettings((current) => ({ ...current, realZeroPs }));
        setBackendError('');
        return;
      }
      if (Array.isArray(parsed.runs)) {
        throw new Error('Choose a run’s .settings.json file listed in the project manifest.');
      }
      const restoredQuality = parsed.qualityFilter && {
        enabled: parsed.qualityFilter.enabled === true,
        maxMod: String(parsed.qualityFilter.maxMod ?? '5'),
        archive: parsed.qualityFilter.archive === true,
      };
      if (restoredQuality && qualityThreshold(restoredQuality) === null) {
        throw new Error('Invalid XGBoost threshold in the saved settings.');
      }
      const loadedSettings = parsed.settings || parsed;
      setSettings((current) => ({
        ...current,
        ...loadedSettings,
        delayMode: loadedSettings.delayPointsPs?.length ? 'custom' : 'generated',
      }));
      if (parsed.devices) {
        setDeviceConfig((current) => ({ ...current, ...parsed.devices }));
      }
      if (parsed.sampleStage) {
        setSamplePositionMm(clamp(Number(parsed.sampleStage.positionMm) || 0, SAMPLE_STAGE_MIN_MM, SAMPLE_STAGE_MAX_MM));
        setSampleTargetMm(clamp(Number(parsed.sampleStage.targetMm) || 0, SAMPLE_STAGE_MIN_MM, SAMPLE_STAGE_MAX_MM));
        const loadedPositions = parsed.sampleStage.positionsMm || parsed.sampleStage.markersMm;
        if (Array.isArray(loadedPositions)) {
          setSamplePositionsMm(loadedPositions.map((value) => (
            clamp(Number(value) || 0, SAMPLE_STAGE_MIN_MM, SAMPLE_STAGE_MAX_MM)
          )));
        }
      }
      if (parsed.data) {
        setSampleName(String(parsed.data.sampleName || ''));
        const { folderPath, folderName, topPath, selectedPath } = parsed.data;
        selectRunFolder(String(folderPath || resolveServerFolder(folderName, topPath || selectedPath) || topPath || selectedPath || ''));
      }
      if (restoredQuality) setQualityFilter(restoredQuality);
      if (typeof parsed.diagnosticDark === 'boolean') setDiagnosticDark(parsed.diagnosticDark);
      setBackendError('');
    } catch (error) {
      setBackendError(`Config load failed: ${error.message}`);
    }
  }, [backendState?.running, backendState?.run?.status, runBusyRef, settings,
    setQualityFilter, selectRunFolder, setBackendError, setDeviceConfig, setSampleName,
    setSamplePositionMm, setSamplePositionsMm, setSampleTargetMm, setSettings]);

  const handleConfigSave = useCallback(() => {
    const payload = {
      version: 1,
      experiment: 'pump-probe-v0',
      settings,
      qualityFilter,
      diagnosticDark,
      hardwareConfig,
      hardware: hardwareConfigToApi(hardwareConfig, deviceConfig),
      devices: deviceConfig,
      sampleStage: {
        positionMm: samplePositionMm,
        targetMm: sampleTargetMm,
        positionsMm: samplePositionsMm,
      },
      data: {
        sampleName,
        folderPath: dataFolderName || dataTopPath,
      },
    };
    const blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement('a');
    anchor.href = url;
    anchor.download = 'pump-probe-v0-config.json';
    anchor.click();
    URL.revokeObjectURL(url);
  }, [dataFolderName, dataTopPath, deviceConfig, hardwareConfig, sampleName, samplePositionMm, samplePositionsMm, sampleTargetMm, settings, qualityFilter, diagnosticDark]);

  const moveSampleStage = useCallback((positionMmValue) => {
    const next = clamp(Number(positionMmValue) || 0, SAMPLE_STAGE_MIN_MM, SAMPLE_STAGE_MAX_MM);
    setSampleTargetMm(next);
    setBackendState((current) => (current ? {
      ...current,
      sample_set_position_mm: next,
      sample_stage_moving: true,
    } : current));
    return postAndRefresh('/sample-stage/move', { position_mm: next });
  }, [postAndRefresh, setBackendState, setSampleTargetMm]);

  const setSampleMarker = useCallback((index, positionMmValue) => {
    setSamplePositionsMm((current) => current.map((marker, markerIndex) => (
      markerIndex === index ? clamp(positionMmValue, SAMPLE_STAGE_MIN_MM, SAMPLE_STAGE_MAX_MM) : marker
    )));
  }, []);

  const stopSampleStage = useCallback(() => {
    postAndRefresh('/sample-stage/stop');
  }, [postAndRefresh]);

  useEffect(() => {
    refreshState();
    const timerId = window.setInterval(refreshState, 250);
    return () => {
      window.clearInterval(timerId);
      refreshRequestRef.current.controller?.abort();
    };
  }, [refreshState]);

  const configurationPayload = useMemo(() => ({
    ...settingsToApi(settings),
    hardware_config: hardwareConfigToApi(hardwareConfig, deviceConfig),
  }), [settings, hardwareConfig, deviceConfig]);
  desiredConfigRef.current = configurationPayload;

  const queueConfiguration = useCallback((payload, refresh = false) => {
    const signature = JSON.stringify(payload);
    const previous = configRequestRef.current;
    if (previous?.signature === signature
      && (previous.status === 'pending' || (previous.status === 'fulfilled' && !refresh))) {
      return previous.promise;
    }
    const pending = { signature, status: 'pending', promise: null };
    // Serialize writes: an older request cannot finish after the latest ACK.
    pending.promise = configQueueRef.current.catch(() => {}).then(async () => {
      try {
        const state = await pumpProbeRequest('/config', {
          method: 'POST', body: JSON.stringify(payload),
        });
        pending.status = 'fulfilled';
        if (signature === JSON.stringify(desiredConfigRef.current)) {
          stateMutationRevisionRef.current += 1;
          setBackendState(state);
          setConfigurationError('');
        }
        return state;
      } catch (error) {
        pending.status = 'rejected';
        if (signature === JSON.stringify(desiredConfigRef.current)) setConfigurationError(error.message);
        throw error;
      }
    });
    configQueueRef.current = pending.promise;
    configRequestRef.current = pending;
    return pending.promise;
  }, []);

  const awaitLatestConfiguration = useCallback(async (refresh = false) => {
    // Settings may change while an older request is pending.
    while (true) {
      const payload = desiredConfigRef.current;
      const signature = JSON.stringify(payload);
      const state = await queueConfiguration(payload, refresh);
      if (signature === JSON.stringify(desiredConfigRef.current)) return state;
    }
  }, [queueConfiguration]);

  const configureRealZero = useCallback(async (overrides) => {
    if ('real_zero_ps' in overrides && !('delay_points_ps' in overrides)) {
      validateRealZeroForScan(overrides.real_zero_ps, settings);
    }
    const state = await queueConfiguration({ ...desiredConfigRef.current, ...overrides }, true);
    if (state?.control_mode !== 'tango') throw new Error('Tango hardware is unavailable.');
    return state;
  }, [desiredConfigRef, queueConfiguration, settings]);

  useEffect(() => {
    if (!hardwareConfigReady) return;
    queueConfiguration(configurationPayload).catch(() => {});
  }, [configurationPayload, hardwareConfigReady, queueConfiguration]);

  const treatmentRequestEpoch = odDisplayEpochRef.current;
  const displayedOdDataset = odDisplayOwner === 'file' ? (treatmentPreview || loadedOdDataset) : null;
  const fileOdLoaded = Boolean(displayedOdDataset?.heatmap);
  const liveWavelengths = backendState?.wavelengths || fallbackRun.wavelengths;
  const wavelengths = fileOdLoaded ? displayedOdDataset.wavelengths : liveWavelengths;
  const visibleRawDataset = fileOdLoaded ? displayedOdDataset : rawDataset;
  const delays = fileOdLoaded ? displayedOdDataset.delays : (backendState?.delays || fallbackRun.delays);
  const heatmap = fileOdLoaded ? displayedOdDataset.heatmap : (backendState?.heatmap || fallbackRun.heatmap);
  const liveOd = backendState?.live_od || null;
  const currentIndex = fileOdLoaded ? localIndex : (backendState?.current_index ?? localIndex);
  const activeCurrentIndex = clamp(currentIndex, 0, Math.max(0, delays.length - 1));
  const running = backendState?.running ?? localRunning;
  const handleRun = useCallback(async (action = 'new', resumePath = null) => {
    if (runBusyRef.current) return;
    setActionError('');
    if (running) {
      if (!resumePath) postAndRefresh('/run', { running: false });
      return;
    }
    runBusyRef.current = true;
    setRunBusy(true);
    try {
      const dark = !resumePath && diagnosticDark;
      const filterNewScan = action !== 'continue' && qualityFilter.enabled;
      const limit = filterNewScan ? qualityThreshold(qualityFilter) : null;
      if (filterNewScan && dark) throw new Error('Disable the quality filter for a dark checkout.');
      if (filterNewScan && limit === null) throw new Error('Enter a positive quality threshold up to 1000 mOD.');
      const current = await awaitLatestConfiguration();
      if (current?.control_mode !== 'tango') throw new Error('Tango hardware is unavailable.');
      if (filterNewScan && current.reference_quality_filter_supported !== true) {
        throw new Error('Quality filtering requires the updated Web backend.');
      }
      const savePath = action === 'continue' ? backendState?.run?.output_dir : await createRunFolder();
      if (action === 'new' && !savePath) return;
      const configured = await awaitLatestConfiguration(action === 'new');
      if (configured?.control_mode !== 'tango') throw new Error('Tango hardware is unavailable.');
      const requestedScan = desiredConfigRef.current;
      const payload = {
        running: true, run_action: action,
        ...(filterNewScan ? { reference_quality: { max_mod: limit } } : {}),
        ...(resumePath ? { resume_path: resumePath } : {
          ...(savePath ? { save_path: savePath } : {}), sample_name: sampleName,
        }),
      };
      if (dark) {
        const snapshot = await pumpProbeRequest('/commissioning/andor-snapshot', {
          method: 'POST', body: JSON.stringify({ diagnostic_dark: true }),
        });
        payload.diagnostic_dark = true;
        payload.diagnostic_snapshot_id = snapshot.diagnostic_snapshot_id;
      }
      const preview = await pumpProbeRequest('/run/plan', { method: 'POST', body: JSON.stringify(payload) });
      setTangoRunPreview(preview);
      if (Boolean(preview.diagnostic_dark) !== dark) throw new Error('Run mode changed; refresh the preview.');
      if (filterNewScan && preview.plan?.profile?.reference_quality?.max_mod !== limit) {
        throw new Error('The server did not include the requested quality filter in the scan plan.');
      }
      if (!preview.commissioned && !preview.diagnostic_dark) throw new Error('Tango RAW profile requires BG_level verification for the configured Andor readout.');
      if (action === 'new' && !matchesScanPreview(preview.plan?.scan_plan, requestedScan)) {
        throw new Error('The server scan plan differs from the requested delays or pulses per point.');
      }
      payload.plan_fingerprint = preview.fingerprint;
      const startedState = await postAndRefresh('/run', payload);
      if (startedState?.running) {
        if (resumePath) {
          const stored = startedState.settings;
          const recovered = {
            pointCount: stored.point_count, scanStartPs: stored.scan_start_ps,
            delayStepPs: stored.delay_step_ps, realZeroPs: stored.real_zero_ps,
            pulsesPerPoint: stored.pulses_per_point, delayPointsPs: stored.delay_points_ps,
            delayMode: stored.delay_points_ps?.length ? 'custom' : 'generated',
          };
          const acknowledged = { ...settingsToApi(recovered), hardware_config: desiredConfigRef.current.hardware_config };
          configRequestRef.current = {
            signature: JSON.stringify(acknowledged), status: 'fulfilled', promise: Promise.resolve(startedState),
          };
          setSettings(recovered);
          setSampleName(startedState.run.sample_name || '');
          setDiagnosticDark(false);
          setActiveTab('acquisition');
        }
        odDisplayEpochRef.current += 1;
        deriveControllerRef.current?.abort(); deriveControllerRef.current = null; setDeriveBusy(false);
        setOdDisplayOwner('live'); setSpectraViewMode('current'); setTreatmentOpen(false);
        setSelectedWavelengthRange(null); setSelectedDelayRange(null);
        setPlotRevision((value) => value + 1);
      }
    } catch (error) { setActionError(error.message); }
    finally { runBusyRef.current = false; setRunBusy(false); }
  }, [awaitLatestConfiguration, backendState, createRunFolder, postAndRefresh, running, sampleName, diagnosticDark, qualityFilter,
    configRequestRef, desiredConfigRef, setActiveTab, setSampleName, setSettings]);

  return {
    deriveDatasets, handleSettingChange, handleDelayPointsLoad,
    handleConfigLoad, handleConfigSave, moveSampleStage, setSampleMarker, stopSampleStage,
    treatmentRequestEpoch, displayedOdDataset, fileOdLoaded, liveWavelengths, wavelengths,
    visibleRawDataset, delays, heatmap, liveOd, currentIndex, activeCurrentIndex, running,
    handleRun, diagnosticDark, setDiagnosticDark, configureRealZero,
  };
}
