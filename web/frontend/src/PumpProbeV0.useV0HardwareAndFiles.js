import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { DEFAULT_SAMPLE_POSITIONS_MM, pumpProbeRequest, buildPendingRun, DEFAULT_SETTINGS, DEFAULT_HARDWARE_CONFIG, DEFAULT_DEVICE_CONFIG, activeDelayPoints } from './pump-probe-v0/shared';
import { confirmExperimentFolder } from './experimentFolders';

export function useV0HardwareAndFiles() {
  const [activeTab, setActiveTab] = useState('acquisition');
  const [settings, setSettings] = useState(DEFAULT_SETTINGS);
  const hardwareConfig = DEFAULT_HARDWARE_CONFIG;
  const [hardwareConfigReady, setHardwareConfigReady] = useState(false);
  const [deviceConfig, setDeviceConfig] = useState(DEFAULT_DEVICE_CONFIG);
  const [deviceConfigKey, setDeviceConfigKey] = useState(null);
  const [samplePositionMm, setSamplePositionMm] = useState(0);
  const [sampleTargetMm, setSampleTargetMm] = useState(0);
  const [samplePositionsMm, setSamplePositionsMm] = useState(DEFAULT_SAMPLE_POSITIONS_MM);
  const plannedDelays = useMemo(() => activeDelayPoints(settings), [settings]);
  const fallbackRun = useMemo(() => buildPendingRun(plannedDelays), [plannedDelays]);
  const [reportedState, setBackendState] = useState(null);
  const backendState = reportedState?.control_mode === 'tango' ? reportedState : null;
  const [backendError, setBackendError] = useState('');
  const [configurationError, setConfigurationError] = useState('');
  const [actionError, setActionError] = useState('');
  const [runBusy, setRunBusy] = useState(false);
  const runBusyRef = useRef(false);
  const [tangoRunPreview, setTangoRunPreview] = useState(null);
  const [delayImportError, setDelayImportError] = useState('');
  const [localIndex, setLocalIndex] = useState(0);
  const localRunning = false;
  const [localPositionMm, setLocalPositionMm] = useState(0);
  const [stepPs, setStepPs] = useState(1);
  const [zeroMm, setZeroMm] = useState(0);
  const [localElectronState, setLocalElectronState] = useState('OFF');
  const [localFaradayClosed, setLocalFaradayClosed] = useState(true);
  const [selectedWavelengthRange, setSelectedWavelengthRange] = useState(null);
  const [selectedDelayRange, setSelectedDelayRange] = useState(null);
  const [plotRevision, setPlotRevision] = useState(0);
  const [hardwareInitStatus, setHardwareInitStatus] = useState(null);
  const [hardwareInitLoading, setHardwareInitLoading] = useState(false);
  const [preparationJob, setPreparationJob] = useState(null);
  const [sampleName, setSampleName] = useState('');
  const [dataTopPath, setDataTopPath] = useState('');
  const [dataFolderName, setDataFolderName] = useState('');
  const [dataLoading, setDataLoading] = useState(false);
  const [dataError, setDataError] = useState('');
  const [loadedOdDataset, setLoadedOdDataset] = useState(null);
  const loadDataFileRequestRef = useRef(null);
  const [odDisplayOwner, setOdDisplayOwner] = useState('live');
  const odDisplayEpochRef = useRef(0);
  const [sourceOdDataset, setSourceOdDataset] = useState(null);
  const [treatmentPreview, setTreatmentPreview] = useState(null);
  const [treatmentOpen, setTreatmentOpen] = useState(false);
  const [rawDataset, setRawDataset] = useState(null);
  const [derivedSources, setDerivedSources] = useState([]);
  const [deriveBusy, setDeriveBusy] = useState(false);
  const [deriveError, setDeriveError] = useState('');
  const deriveControllerRef = useRef(null);
  const [spectraViewMode, setSpectraViewMode] = useState('current');
  const [savedKinetics, setSavedKinetics] = useState([]);
  const [kineticCounter, setKineticCounter] = useState(1);
  const [savedOdSpectra, setSavedOdSpectra] = useState([]);
  const [odSpectrumCounter, setOdSpectrumCounter] = useState(1);
  const refreshRequestRef = useRef({ inFlight: false, controller: null });
  const configQueueRef = useRef(Promise.resolve());
  const configRequestRef = useRef(null);
  const desiredConfigRef = useRef(null);
  const stateMutationRevisionRef = useRef(0);
  useEffect(() => () => {
    odDisplayEpochRef.current += 1;
    deriveControllerRef.current?.abort();
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    pumpProbeRequest('/hardware-config', { signal: controller.signal }).then(() => {
      if (controller.signal.aborted) return;
      stateMutationRevisionRef.current += 1;
      setHardwareConfigReady(true);
    }).catch(error => {
      if (!controller.signal.aborted) setConfigurationError(error.message);
    });
    return () => controller.abort();
  }, []);



  const refreshState = useCallback(async () => {
    if (refreshRequestRef.current.inFlight) {
      return;
    }
    const controller = new AbortController();
    const mutationRevision = stateMutationRevisionRef.current;
    const timeoutId = window.setTimeout(() => controller.abort(), 2000);
    refreshRequestRef.current = { inFlight: true, controller };
    try {
      const state = await pumpProbeRequest('/state', { signal: controller.signal });
      if (mutationRevision === stateMutationRevisionRef.current) {
        setBackendState(state);
        setBackendError('');
      }
    } catch (error) {
      if (error.name !== 'AbortError' && mutationRevision === stateMutationRevisionRef.current) {
        setBackendError(error.message);
      }
    } finally {
      window.clearTimeout(timeoutId);
      if (refreshRequestRef.current.controller === controller) {
        refreshRequestRef.current = { inFlight: false, controller: null };
      }
    }
  }, []);

  const postAndRefresh = useCallback(async (path, payload = {}) => {
    setActionError('');
    try {
      const state = await pumpProbeRequest(path, {
        method: 'POST',
        body: JSON.stringify(payload),
      });
      stateMutationRevisionRef.current += 1;
      setBackendState(state);
      setBackendError('');
      return state;
    } catch (error) {
      setActionError(error.message);
      return null;
    }
  }, []);

  const runHardwareInitialization = useCallback(async (fix = true) => {
    setHardwareInitLoading(true);
    try {
      const status = await pumpProbeRequest(fix ? '/hardware/initialize?background=1' : '/hardware/preflight', {
        method: 'POST',
        body: JSON.stringify({}),
      });
      if (status.job) {
        setPreparationJob(status.job);
        return status;
      }
      setHardwareInitStatus(status);
      setBackendError(status.success ? '' : (status.recommendation || status.message || 'Hardware initialization failed'));
      await refreshState();
      return status;
    } catch (error) {
      setHardwareInitStatus({ success: false, message: error.message, checks: [] });
      setBackendError(error.message);
      return null;
    } finally {
      setHardwareInitLoading(false);
    }
  }, [refreshState]);

  useEffect(() => {
    const controller = new AbortController();
    let timer;
    async function poll() {
      try {
        const result = await pumpProbeRequest('/lifecycle', { signal: controller.signal });
        const job = result.job;
        if (controller.signal.aborted || !job || job.operation !== 'prepare') return;
        setPreparationJob(job);
        if (job.status === 'completed' && job.result) setHardwareInitStatus(job.result);
        if (['failed', 'interrupted'].includes(job.status)) {
          setHardwareInitStatus({ success: false, message: job.error || job.phase,
            checks: (job.steps || []).filter(step => step.label) });
        }
      } catch {
        // Keep the last confirmed job while a temporary connection is retried.
      } finally {
        if (!controller.signal.aborted) timer = window.setTimeout(poll, 2000);
      }
    }
    poll();
    return () => { controller.abort(); window.clearTimeout(timer); };
  }, []);

  const selectRunFolder = useCallback(path => {
    setDataFolderName(path);
    setDataTopPath(path);
  }, []);

  const createRunFolder = useCallback(async () => {
    const path = await confirmExperimentFolder('v0', dataFolderName);
    if (path) selectRunFolder(path);
    return path;
  }, [dataFolderName, selectRunFolder]);

  const loadDataFile = useCallback(async (filePath, { fromRecordings = false } = {}) => {
    if (!filePath) {
      return;
    }
    deriveControllerRef.current?.abort();
    deriveControllerRef.current = null;
    setDeriveBusy(false);
    loadDataFileRequestRef.current?.abort();
    const request = new AbortController();
    loadDataFileRequestRef.current = request;
    const loadEpoch = ++odDisplayEpochRef.current;
    setDataLoading(true);
    setDataError('');
    try {
      const payload = await pumpProbeRequest('/data/load', {
        method: 'POST',
        body: JSON.stringify({ path: filePath }),
        signal: request.signal,
      });
      if (loadEpoch !== odDisplayEpochRef.current) return;
      setTreatmentPreview(null);
      setTreatmentOpen(false);
      if (payload.heatmap) {
        setSourceOdDataset(payload);
        if (!fromRecordings && !payload.source_spec) {
          setDerivedSources((current) => current.some((item) => item.path === payload.path && item.source_sha256 === payload.source_sha256)
            ? current : [...current, { path: payload.path, source_sha256: payload.source_sha256, file_name: payload.file_name }]);
        }
        setLoadedOdDataset(payload);
        setOdDisplayOwner('file');
        setSelectedWavelengthRange(null);
        setSelectedDelayRange(null);
        setLocalIndex(0);
        setPlotRevision((value) => value + 1);
      } else {
        setSourceOdDataset(null);
        setLoadedOdDataset(null);
        setOdDisplayOwner('live');
      }
      setRawDataset(payload.channels?.length ? payload : null);
      setSpectraViewMode(!fromRecordings && payload.channels?.length ? 'raw' : 'current');
      setActiveTab('acquisition');
    } catch (error) {
      if (loadEpoch === odDisplayEpochRef.current) setDataError(error.message);
    } finally {
      if (loadDataFileRequestRef.current === request) {
        loadDataFileRequestRef.current = null;
        setDataLoading(false);
      }
    }
  }, []);

  const updateDerivedSources = (update) => {
    if (deriveControllerRef.current) {
      odDisplayEpochRef.current += 1;
      deriveControllerRef.current.abort();
      deriveControllerRef.current = null;
      setDeriveBusy(false);
    }
    setDerivedSources(update);
    setDeriveError('');
  };

  return {
    activeTab, setActiveTab, hardwareConfigReady, preparationJob,
    settings, setSettings, hardwareConfig, deviceConfig,
    setDeviceConfig, deviceConfigKey, setDeviceConfigKey, samplePositionMm,
    setSamplePositionMm, sampleTargetMm, setSampleTargetMm, samplePositionsMm,
    setSamplePositionsMm, fallbackRun, backendState, setBackendState, backendError,
    setBackendError, configurationError, setConfigurationError, actionError,
    setActionError, runBusy, setRunBusy, runBusyRef, tangoRunPreview, setTangoRunPreview,
    delayImportError, setDelayImportError, localIndex, setLocalIndex, localRunning,
    localPositionMm, setLocalPositionMm, stepPs, setStepPs, zeroMm, setZeroMm,
    localElectronState, setLocalElectronState, localFaradayClosed, setLocalFaradayClosed,
    selectedWavelengthRange, setSelectedWavelengthRange, selectedDelayRange,
    setSelectedDelayRange, plotRevision, setPlotRevision,
    hardwareInitStatus, hardwareInitLoading, sampleName, setSampleName,
    dataTopPath, dataFolderName, setDataFolderName, selectRunFolder,
    dataLoading, dataError, loadedOdDataset, setLoadedOdDataset, odDisplayOwner,
    setOdDisplayOwner, odDisplayEpochRef, sourceOdDataset, setSourceOdDataset,
    treatmentPreview, setTreatmentPreview, treatmentOpen, setTreatmentOpen, rawDataset,
    setRawDataset, derivedSources, deriveBusy, setDeriveBusy, deriveError, setDeriveError,
    deriveControllerRef, spectraViewMode, setSpectraViewMode, savedKinetics,
    setSavedKinetics, kineticCounter, setKineticCounter, savedOdSpectra, setSavedOdSpectra,
    odSpectrumCounter, setOdSpectrumCounter, refreshRequestRef, configQueueRef,
    configRequestRef, desiredConfigRef, stateMutationRevisionRef,
    refreshState, postAndRefresh, runHardwareInitialization, createRunFolder, loadDataFile, updateDerivedSources,
  };
}
