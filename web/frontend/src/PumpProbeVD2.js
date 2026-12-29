import { useEffect, useState } from "react";
import { DEFAULT_CCD_REFERENCE_BANDWIDTH_NM, DEFAULT_PAIRED_CORRECTION, VD2_AUTO_REFERENCE_PROTOCOL } from './vd2RoiMath';
import { useVd2AcquisitionState } from "./PumpProbeVD2.useVd2AcquisitionState";
import { useVd2AcquisitionActions } from "./PumpProbeVD2.useVd2AcquisitionActions";
import { renderVd2Acquisition } from "./PumpProbeVD2.renderVd2Acquisition";
import { usesContinuousLamp } from "./PumpProbeVD2.API_BASE";

import VD2DcamReadout from './components/VD2DcamReadout';
import './css/PumpProbeVD2.css';
import { useOperatorSession, VD2WorkspaceContext } from './components/VD2OperatorWorkspace';
import './css/VD2OperatorWorkspace.css';
import './css/VD2DeskControls.css';
import './css/VD2Light.css';

const PAIRED_REFERENCE_KEY = 'pyconlyse.vd2.pairedReference';
const MEASUREMENT_RATE_KEY = 'pyconlyse.vd2.measurementRate';
const REFERENCE_SAMPLE_POSITION_KEY = 'pyconlyse.vd2.referenceSamplePosition';

function readMeasurementRate() {
  try {
    const saved = window.localStorage.getItem(MEASUREMENT_RATE_KEY);
    if (['5', '10', 'fluorescence'].includes(saved)) return saved;
  } catch { /* Use the current workflow when storage is unavailable. */ }
  return null;
}

function readPairedReference() {
  try {
    const saved = JSON.parse(window.localStorage.getItem(PAIRED_REFERENCE_KEY));
    const confirmed = saved?.confirmedReference;
    if (confirmed?.context
        && (!Number.isFinite(confirmed.arrivalUs) || confirmed.automaticProtocol === VD2_AUTO_REFERENCE_PROTOCOL)
        && (confirmed.defaultBandwidth === DEFAULT_CCD_REFERENCE_BANDWIDTH_NM
          || (saved.center != null && saved.bandwidth != null))) {
      return { ...DEFAULT_PAIRED_CORRECTION, ...saved };
    }
  } catch {
    // The operator can fix a fresh reference if storage is unavailable.
  }
  return DEFAULT_PAIRED_CORRECTION;
}

function PumpProbeVD2() {
  const [measurementRate, setMeasurementRate] = useState(readMeasurementRate);
  useEffect(() => {
    if (measurementRate === null) return;
    try {
      window.localStorage.setItem(MEASUREMENT_RATE_KEY, measurementRate);
    } catch { /* Keep the selection in memory. */ }
  }, [measurementRate]);
  const [sampleMoving, setSampleMoving] = useState(false);
  const [pairedStopMode, setPairedStopMode] = useState('fixed');
  const [odReferenceSetup, setOdReferenceSetup] = useState(null);
  const [pairedCorrection, setPairedCorrection] = useState(readPairedReference);
  const [referenceRun, setReferenceRun] = useState(() => {
    try {
      const origin = JSON.parse(window.sessionStorage.getItem(REFERENCE_SAMPLE_POSITION_KEY));
      return Number.isFinite(origin) ? { stage: 'recover', origin } : null;
    } catch { return null; }
  });
  const referenceOrigin = referenceRun?.origin;
  useEffect(() => {
    try {
      if (Number.isFinite(referenceOrigin)) {
        window.sessionStorage.setItem(REFERENCE_SAMPLE_POSITION_KEY, JSON.stringify(referenceOrigin));
      } else {
        window.sessionStorage.removeItem(REFERENCE_SAMPLE_POSITION_KEY);
      }
    } catch { /* Keep the sample position in memory. */ }
  }, [referenceOrigin]);
  const [waterAtZero, setWaterAtZero] = useState(() => {
    try { return window.localStorage.getItem('pyconlyse.vd2.waterAtZero') === 'true'; }
    catch { return false; }
  });
  const changeWaterAtZero = value => {
    setWaterAtZero(value);
    try { window.localStorage.setItem('pyconlyse.vd2.waterAtZero', String(value)); }
    catch { /* Keep the setting for this session. */ }
  };
  useEffect(() => {
    try {
      if (pairedCorrection.confirmedReference?.context) {
        window.localStorage.setItem(PAIRED_REFERENCE_KEY, JSON.stringify(pairedCorrection));
      } else {
        window.localStorage.removeItem(PAIRED_REFERENCE_KEY);
      }
    } catch { /* Keep the reference in memory. */ }
  }, [pairedCorrection]);
  const [confirmShutters, setConfirmShutters] = useState(false);
  const [lampSwitch, setLampSwitch] = useState(null);
  const [showMaximum, setShowMaximum] = useState(false);
  const {
    state, setState, preview, previewAvailable, liveDisplay, errors, setErrors, readFailures,
    activeErrorId, setActiveErrorId, previewError, setPreviewError, setAlignmentAverage,
    liveAverageReadError, setLiveAverageReadError, setPreviewEnabled, busy, setBusy, liveStarting, setLiveStarting,
    activeTab, setActiveTab, calibration, calibrationUpdating, calibrationError,
    setCalibrationAttempt, previewStream, setPreviewStream, alignmentRegion,
    setAlignmentRegion, alignmentMemoryError, imageRight, setImageRight, imageWidth,
    setImageWidth, dragPanel, setDragPanel, lutPalette, setLutPalette, lutRange,
    setLutRange, roiTool, setRoiTool, rois, setRois, roiMemoryError, linkRois, setLinkRois,
    selectedRoiId, setSelectedRoiId, drawingRoi, setDrawingRoi, protocol, setProtocol,
    protocolHardwareActive, protocolSaving, projectError, protocolSettings,
    setProtocolSettings, project, serverWorkspace, preparedPhase, setPreparedPhase,
    preparationTick, setPreparationTick, protocolStarting,
    setProtocolStarting, protocolStartActive, protocolAlive, phasePlanAbort,
    repeatConflict, setRepeatConflict, alignmentMeasurements, setAlignmentRunning, stateReadEpoch,
    previewPaused, previewReadComplete, previewController, previewCanvas, previewOverlay,
    nextRoiId, phaseClickTimer, lastPollError, reportError, resolveReadErrors, loadPreview,
    previewTiming, previewFresh, previewStride, previewHz, cameraHz, alignment, alignmentContext,
    resizeImage,
  } = useVd2AcquisitionState(measurementRate, pairedCorrection);
  const { desk, account } = useOperatorSession(activeTab);

  const currentClockIsPaired = state?.readout_backend === 'tango'
    && state.values?.trigger_rate_hz === 10 && !state.coordinator?.dark_checkout;
  const pairedAvailable = protocol?.paired_available;
  useEffect(() => {
    if (measurementRate === null && pairedAvailable && currentClockIsPaired) setMeasurementRate('10');
  }, [measurementRate, pairedAvailable, currentClockIsPaired]);

  const {
    writeParameter, kymeraActivity, moveContinuousLamp, reconnect, runCommand, refreshAll, updateProtocolSetting, startProtocolPhase,
    cancelPreparedPhase, prepareProtocolPhase, phaseDiode, setPhaseDiode,
    startProtocolPhaseImmediately, preparationRemaining, updateLutRange, autoscaleLut,
    previewPoint, beginRoi, updateRoi, completeRoi, removeRoi, values,
    alignmentControlsBlocked, acquisitionIdle, acquisitionReadError,
    acquisitionReadDeferred, awaitingCameraState, readIssues, statusClass,
    showPreviousError, showNextError, dismissError, clearErrors, copyError, updatePairedCapture,
  } = useVd2AcquisitionActions({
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
  });

  function requestParameter(name, value) {
    if (name === 'time_range' && state?.readout_backend === 'tango'
        && state.coordinator?.prepared && !state.coordinator.dark_checkout
        && values.time_range && !usesContinuousLamp(values.time_range) && usesContinuousLamp(value)) {
      setLampSwitch({ step: 'deactivate', value });
      return;
    }
    return writeParameter(name, value);
  }

  async function confirmLampSwitch() {
    if (lampSwitch.step === 'deactivate') {
      const updated = await writeParameter('time_range', lampSwitch.value, { deactivate_flash: true });
      if (usesContinuousLamp(updated?.values?.time_range)) {
        setLampSwitch({ ...lampSwitch, step: 'move' });
      } else {
        setLampSwitch(null);
      }
    } else {
      const moved = await moveContinuousLamp();
      if (moved?.success) {
        setLampSwitch(null);
        setActiveTab('delay-lines');
      } else {
        setLampSwitch({ ...lampSwitch, error: moved?.error || 'Mirror move was not confirmed' });
      }
    }
  }

  return <VD2WorkspaceContext.Provider value={desk}>{renderVd2Acquisition({
    desk, account,
    kymeraActivity,
    confirmShutters, setConfirmShutters,
    lampSwitch, confirmLampSwitch, cancelLampSwitch: () => setLampSwitch(null),
    showMaximum, setShowMaximum,
    measurementRate, setMeasurementRate, pairedCorrection, setPairedCorrection, referenceRun, setReferenceRun,
    waterAtZero, changeWaterAtZero, odReferenceSetup, setOdReferenceSetup,
    pairedStopMode, setPairedStopMode,
    state, preview, previewAvailable, liveDisplay, errors, activeErrorId, previewError,
    setAlignmentAverage, setLiveAverageReadError, setPreviewEnabled, busy, liveStarting, activeTab,
    setActiveTab, calibration, calibrationUpdating, calibrationError, previewStream,
    alignmentRegion, setAlignmentRegion, alignmentMemoryError, imageRight, setImageRight,
    imageWidth, setImageWidth, dragPanel, setDragPanel, lutPalette, setLutPalette,
    lutRange, roiTool, setRoiTool, rois, setRois, roiMemoryError, linkRois, setLinkRois,
    selectedRoiId, setSelectedRoiId, drawingRoi, setDrawingRoi, protocol,
    protocolHardwareActive, protocolSaving, projectError, protocolSettings, project,
    serverWorkspace, preparedPhase, protocolStarting:protocolStarting || sampleMoving, repeatConflict, setRepeatConflict,
    setSampleMoving, onStageSample: (folder, fields) => setProtocolSettings(previous =>
      previous.outputRoot === folder ? {...previous, ...fields} : previous),
    alignmentMeasurements, setAlignmentRunning, previewPaused, previewCanvas, previewOverlay, loadPreview,
    previewTiming, previewFresh, previewStride, previewHz, cameraHz, alignment, alignmentContext,
    resizeImage, writeParameter: requestParameter, runCommand, reconnect, refreshAll, updateProtocolSetting,
    startProtocolPhase, cancelPreparedPhase, phaseDiode, setPhaseDiode,
    prepareProtocolPhase, startProtocolPhaseImmediately, preparationRemaining,
    updateLutRange, autoscaleLut, previewPoint, beginRoi, updateRoi, completeRoi,
    removeRoi, values, alignmentControlsBlocked, acquisitionIdle, acquisitionReadError,
    acquisitionReadDeferred, awaitingCameraState, readIssues, statusClass,
    showPreviousError, showNextError, dismissError, clearErrors, copyError, updatePairedCapture,
  })}</VD2WorkspaceContext.Provider>;
}

export default function PumpProbeVD2Page() {
  const readout = new URLSearchParams(window.location.search).get('readout');
  return readout === 'dcam' ? <VD2DcamReadout /> : <PumpProbeVD2 />;
}

export { Vd2PhaseProtocol } from "./PumpProbeVD2.API_BASE";

export { RoiProfiles } from "./PumpProbeVD2.API_BASE";

export { updateRoisFromBounds } from "./PumpProbeVD2.API_BASE";

export { EditableField } from "./PumpProbeVD2.API_BASE";

export { TIME_RANGES } from "./PumpProbeVD2.API_BASE";

export { refreshVd2Passive } from "./PumpProbeVD2.API_BASE";

export { fetchVd2 } from "./PumpProbeVD2.API_BASE";
