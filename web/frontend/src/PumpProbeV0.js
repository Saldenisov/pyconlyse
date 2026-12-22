import { useState } from 'react';
import { useV0HardwareAndFiles } from "./PumpProbeV0.useV0HardwareAndFiles";
import { useV0Configuration } from "./PumpProbeV0.useV0Configuration";
import { useV0PlotState } from "./PumpProbeV0.useV0PlotState";
import { renderV0Workspace } from "./PumpProbeV0.renderV0Workspace";
import useAlignmentOdAverage from './pump-probe-v0/useAlignmentOdAverage';
import useV0DaqCounter from './pump-probe-v0/useV0DaqCounter';
import { useV0CompletionSound } from './pump-probe-v0/RecordingBrowser';
import RealZeroCalibration from './pump-probe-v0/RealZeroCalibration';

import './css/PumpProbeV0.css';


// Coordinates V0 state, API calls, and data selection. Panels live in pump-probe-v0/components.
function PumpProbeV0() {
  const [qualityFilter, setQualityFilter] = useState({ enabled: false, maxMod: '5', archive: false });
  const {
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
    setSelectedDelayRange, plotRevision, setPlotRevision, hardwareInitStatus, hardwareInitLoading, sampleName, setSampleName,
    dataTopPath, dataFolderName, setDataFolderName, selectRunFolder,
    dataLoading, dataError, loadedOdDataset, setLoadedOdDataset, odDisplayOwner,
    setOdDisplayOwner, odDisplayEpochRef, sourceOdDataset, setSourceOdDataset,
    treatmentPreview, setTreatmentPreview, treatmentOpen, setTreatmentOpen, rawDataset,
    setRawDataset, derivedSources, deriveBusy, setDeriveBusy, deriveError, setDeriveError,
    deriveControllerRef, spectraViewMode, setSpectraViewMode, savedKinetics,
    setSavedKinetics, kineticCounter, setKineticCounter, savedOdSpectra, setSavedOdSpectra,
    odSpectrumCounter, setOdSpectrumCounter, refreshRequestRef, configQueueRef,
    configRequestRef, desiredConfigRef, stateMutationRevisionRef,
    refreshState, postAndRefresh, runHardwareInitialization,
    createRunFolder, loadDataFile, updateDerivedSources,
  } = useV0HardwareAndFiles();
  const {
    deriveDatasets, handleSettingChange, handleDelayPointsLoad,
    handleConfigLoad, handleConfigSave, moveSampleStage, setSampleMarker, stopSampleStage,
    treatmentRequestEpoch, displayedOdDataset, fileOdLoaded, liveWavelengths, wavelengths,
    visibleRawDataset, delays, heatmap, liveOd, currentIndex, activeCurrentIndex, running,
    handleRun, diagnosticDark, setDiagnosticDark, configureRealZero,
  } = useV0Configuration({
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
  });
  const {
    realTime, faradayClosed, electronState, positionMm, setPositionMm, activeControlMode,
    hardwareChecks, failedHardwareChecks,
    sampleDisplayPositionMm, sampleDisplayTargetMm, delayStats,
    activeWavelengthRange, activeDelayRange, safeWavelengthIndexes, safeDelayIndexes,
    selectedWavelengthLabel, selectedDelayLabel, currentOdSource, addKineticTrace,
    removeKineticTrace, addOdSpectrumTrace, removeOdSpectrumTrace, spectraData,
    spectraTitle, spectraLayout, odSpectrumData, odSpectrumLayout, kineticsData,
    acquisitionCurrentOd, acquisitionOdSpectra, acquisitionOdLayout, acquisitionOdAvailable,
    kineticsLayout, heatmapData, heatmapLayout, heatmapConfig, delayPreviewData,
    delayPreviewLayout, delayPreviewConfig, chartConfig, plotInteractionProps,
  } = useV0PlotState({
    settings, hardwareConfig, samplePositionMm, sampleTargetMm, backendState,
    localPositionMm, setLocalPositionMm, localElectronState, localFaradayClosed,
    selectedWavelengthRange, selectedDelayRange,
    plotRevision, hardwareInitStatus, treatmentPreview, spectraViewMode,
    savedKinetics, setSavedKinetics, kineticCounter, setKineticCounter, savedOdSpectra,
    setSavedOdSpectra, odSpectrumCounter, setOdSpectrumCounter, displayedOdDataset,
    fileOdLoaded, liveWavelengths, wavelengths, visibleRawDataset, delays, heatmap, liveOd,
    currentIndex, activeCurrentIndex,
  });

  const alignmentAverage = useAlignmentOdAverage(backendState, qualityFilter, activeTab === 'alignment');
  const daqCounter = useV0DaqCounter(
    activeTab === 'acquisition' && backendState?.control_mode === 'tango',
    backendState?.hardware_config?.daqmx_device,
    backendState?.hardware_config?.daqmx_counter_channel,
  );
  const completionSound = useV0CompletionSound(backendState?.run);
  const realZeroControl = <RealZeroCalibration disabled={runBusy} running={running}
    runningStatus={backendState?.run?.status}
    ready={hardwareConfigReady && backendState?.control_mode === 'tango' && preparationJob?.status !== 'running'}
    estimatedZero={Number(settings.realZeroPs)} createFolder={createRunFolder} configure={configureRealZero}
    runBusyRef={runBusyRef} setRunBusy={setRunBusy} onApply={value => handleSettingChange('realZeroPs', value)}
    onComplete={session => completionSound.announce(`real-zero:${session}`)} />;

  return renderV0Workspace({
    activeTab, setActiveTab, hardwareConfigReady, preparationJob,
    settings, deviceConfig, setDeviceConfig, deviceConfigKey,
    setDeviceConfigKey, samplePositionsMm, setSamplePositionsMm, backendState,
    setBackendState, backendError, configurationError, actionError, runBusy,
    tangoRunPreview, delayImportError, setLocalIndex, stepPs, setStepPs, zeroMm, setZeroMm,
    setLocalElectronState, setLocalFaradayClosed, setSelectedWavelengthRange,
    setSelectedDelayRange, setPlotRevision, hardwareInitStatus,
    hardwareInitLoading, sampleName, setSampleName, dataTopPath,
    dataFolderName, setDataFolderName, selectRunFolder, dataLoading, dataError,
    loadedOdDataset, setLoadedOdDataset, odDisplayOwner, setOdDisplayOwner,
    odDisplayEpochRef, sourceOdDataset, treatmentPreview, setTreatmentPreview,
    treatmentOpen, setTreatmentOpen, derivedSources, deriveBusy, deriveError,
    spectraViewMode, setSpectraViewMode, savedKinetics, setSavedKinetics, savedOdSpectra,
    setSavedOdSpectra, postAndRefresh, runHardwareInitialization, loadDataFile,
    updateDerivedSources, deriveDatasets, handleSettingChange, handleDelayPointsLoad,
    handleConfigLoad, handleConfigSave, moveSampleStage,
    setSampleMarker, stopSampleStage, treatmentRequestEpoch, fileOdLoaded,
    visibleRawDataset, delays, activeCurrentIndex, running, handleRun, diagnosticDark, setDiagnosticDark, realTime,
    faradayClosed, electronState, positionMm, setPositionMm, activeControlMode, daqCounter, completionSound,
    hardwareChecks, failedHardwareChecks,
    sampleDisplayPositionMm, sampleDisplayTargetMm, delayStats,
    activeWavelengthRange, activeDelayRange, safeWavelengthIndexes, safeDelayIndexes,
    selectedWavelengthLabel, selectedDelayLabel, currentOdSource, addKineticTrace,
    removeKineticTrace, addOdSpectrumTrace, removeOdSpectrumTrace, spectraData,
    spectraTitle, spectraLayout, odSpectrumData, odSpectrumLayout, kineticsData,
    acquisitionCurrentOd, acquisitionOdSpectra, acquisitionOdLayout, acquisitionOdAvailable,
    kineticsLayout, heatmapData, heatmapLayout, heatmapConfig, delayPreviewData,
    delayPreviewLayout, delayPreviewConfig, chartConfig, plotInteractionProps, alignmentAverage,
    qualityFilter, setQualityFilter, realZeroControl,
  });
}

export default PumpProbeV0;
