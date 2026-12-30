import VD2TranslationStages, { VD2SampleHolder } from './components/VD2TranslationStages';
import ServerSessionPicker from './components/ServerSessionPicker';
import VD2PDUControl from './components/VD2PDUControl';
import VD2RoiEditor from './components/VD2RoiEditor';
import VD2ImageStage from './components/VD2ImageStage';
import VD2LiveAverage from './components/VD2LiveAverage';
import VD2LiveSettings from './components/VD2LiveSettings';
import VD2CameraServer from './components/VD2CameraServer';
import VD2OdDisplayToggle from './components/VD2OdDisplayToggle';
import VD2Dg645Output from './components/VD2Dg645Output';
import VD2FlashLamp from './components/VD2FlashLamp';
import VD2Reconnect from './components/VD2Reconnect';
import VD2ArduinoStatus from './components/VD2ArduinoStatus';
import { hasVd2Preview } from './vd2AlignmentMath';
import VD2AcquisitionReference from './components/VD2AcquisitionReference';
import VD2PairedCapture from './components/VD2PairedCapture';
import PumpProbeHelp from './components/PumpProbeHelp';
import HelpLink from './operator-help/HelpLink';
import VD2AcquisitionProfiles from './components/VD2AcquisitionProfiles';
import VD2AcquisitionSection from './components/VD2AcquisitionSection';
import VD2AutomaticReference from './components/VD2AutomaticReference';
import VD2ReadDiagnostics from './components/VD2ReadDiagnostics';
import FrameDisplayRate from './components/FrameDisplayRate';
import { alignmentRegionFromBounds, DEFAULT_CCD_REFERENCE_BANDWIDTH_NM, DEFAULT_PAIRED_CORRECTION,
  pairedSpectralRegion, uncalibratedReferenceBounds, VD2_AUTO_REFERENCE_PROTOCOL } from './vd2RoiMath';
import { AlignmentKinetics, AlignmentOdKinetics, AlignmentRegion } from './components/VD2Alignment';
import VD2AlignmentControls from './components/VD2AlignmentControls';
import NeutralDensityFilter from './components/NeutralDensityFilter';
import { InstrumentPicker, LayoutOptions, PanelTools } from './components/VD2OperatorWorkspace';
import { DeskIcon } from './components/VD2DeskGraphics';
import { CARDS, guidedMeasurementActive, usesContinuousLamp } from "./PumpProbeVD2.API_BASE";
import { ParameterCard, directVd2Card, VD2_CAMERA_SETTINGS_AFTER_KYMERA_MOVE, VD2_HEAD_CONTROLS } from "./PumpProbeVD2.API_BASE";
import { ROI_TOOLS, roiBounds, roiColor, updateRoisFromBounds } from './vd2Roi';
import { clamp } from './vd2PreviewPixels';
import { LutControl } from './components/VD2LutControl';
import { RoiProfiles } from './components/VD2RoiProfiles';
import { Vd2PhaseProtocol } from "./PumpProbeVD2.API_BASE";
import { Vd2PhaseDialog } from "./PumpProbeVD2.API_BASE";
import { Vd2RepeatDialog } from "./PumpProbeVD2.API_BASE";
import { Vd2ErrorTray } from "./PumpProbeVD2.Vd2ErrorTray";

export function renderVd2Acquisition({
  desk, account, setSampleMoving, onStageSample,
  measurementRate, setMeasurementRate, pairedCorrection, setPairedCorrection, referenceRun, setReferenceRun,
  waterAtZero, changeWaterAtZero, odReferenceSetup, setOdReferenceSetup,
  pairedStopMode, setPairedStopMode,
  confirmShutters, setConfirmShutters,
  lampSwitch, confirmLampSwitch, cancelLampSwitch,
  showMaximum, setShowMaximum,
  state, preview, previewAvailable, liveDisplay, errors, activeErrorId, previewError,
  setAlignmentAverage, setLiveAverageReadError, setPreviewEnabled, busy, liveStarting, activeTab,
  setActiveTab, calibration, calibrationUpdating, calibrationError, previewStream,
  alignmentRegion, setAlignmentRegion, alignmentMemoryError, imageRight, setImageRight,
  imageWidth, setImageWidth, dragPanel, setDragPanel, lutPalette, setLutPalette,
  lutRange, roiTool, setRoiTool, rois, setRois, roiMemoryError, linkRois, setLinkRois,
  selectedRoiId, setSelectedRoiId, drawingRoi, setDrawingRoi, protocol,
  protocolHardwareActive, protocolSaving, projectError, protocolSettings, project,
  serverWorkspace, preparedPhase, protocolStarting, repeatConflict, setRepeatConflict,
  alignmentMeasurements, setAlignmentRunning, previewPaused, previewCanvas, previewOverlay, loadPreview,
  previewTiming, previewFresh, previewStride, previewHz, cameraHz, alignment, alignmentContext,
  resizeImage, writeParameter, kymeraActivity, runCommand, reconnect, refreshAll, updateProtocolSetting,
  startProtocolPhase, cancelPreparedPhase, phaseDiode, setPhaseDiode,
  prepareProtocolPhase, startProtocolPhaseImmediately, preparationRemaining,
  updateLutRange, autoscaleLut, previewPoint, beginRoi, updateRoi, completeRoi,
  removeRoi, values, alignmentControlsBlocked, acquisitionIdle, acquisitionReadError,
  acquisitionReadDeferred, awaitingCameraState, readIssues, statusClass,
  showPreviousError, showNextError, dismissError, clearErrors, copyError, updatePairedCapture,
}) {
  const liveTab = activeTab === 'live';
  const acquisitionTab = activeTab === 'acquisition';
  const roiView = liveTab || acquisitionTab;
  const directTango = state?.readout_backend === 'tango';
  const hardwareCheck = {
    label: 'Camera link', value: directTango ? 'VD2 reports prepared' : 'Camera application connected',
    issue: !state?.connected || !state.application_running || acquisitionReadError ? 'Check the latest camera status.'
      : directTango && (!state.coordinator?.prepared || state.coordinator.dark_checkout) ? 'Check preparation and dark checkout.' : '',
    topic: 'vd2-connection',
  };
  const lima = directTango && state.coordinator?.camera_backend === 'lima';
  const pairedActive = Boolean(protocol?.paired?.active);
  const measurement = protocol?.paired_measurement;
  const guidedPaired = guidedMeasurementActive(measurement?.status) || measurement?.close_faraday;
  const pairedMode = pairedActive || guidedPaired || (!lima && protocol?.paired_available && (measurementRate === '10'
    || (measurementRate == null && directTango && state.values?.trigger_rate_hz === 10 && !state.coordinator?.dark_checkout)));
  const fluorescence = acquisitionTab && directTango && !lima && !pairedMode && measurementRate === 'fluorescence';
  const selectedMode = pairedMode ? '10' : fluorescence ? 'fluorescence' : '5';
  const analysisRoi = rois.find(roi => roi.id === selectedRoiId) ?? rois.at(-1);
  const displayedRoiId = acquisitionTab || liveDisplay.odView ? analysisRoi?.id : selectedRoiId;
  const live = state?.acquisition_status === 'busy' && String(state?.acquisition_mode).toLowerCase() === 'live';
  const cameraEditsDuringKymeraMove =
    kymeraActivity && state?.connected && state.application_running && (acquisitionIdle || live)
      && !protocolHardwareActive && !protocolStarting && !preparedPhase
      ? VD2_CAMERA_SETTINGS_AFTER_KYMERA_MOVE : undefined;
  const enabledWhileBusy = cameraEditsDuringKymeraMove || (
    directTango && !busy && !protocolStarting && state?.connected && state.application_running
      ? VD2_HEAD_CONTROLS : undefined);
  const manualOutput = state?.coordinator && {
    disabled: busy || protocolHardwareActive || protocolStarting || Boolean(preparedPhase)
      || (state.coordinator.state === 'RUNNING' && !live),
    enableBlocked: !state.coordinator.prepared || state.coordinator.dark_checkout
      || (state.coordinator.state !== 'ON' && !live),
  };
  const flashLamp = state?.coordinator && {
    continuous: usesContinuousLamp(values.time_range),
    disabled: busy || protocolHardwareActive || protocolStarting || Boolean(preparedPhase),
    enableBlocked: lima || Boolean(state.coordinator.dark_checkout),
  };
  const burstControls = {
    burstMode: values.delay_burst_mode,
    burstEnableBlocked: !live || values.streak_mode !== 'Operate' ? 'Start Operate Live to enable Burst' : '',
    burstBlocked: !state?.coordinator?.prepared || state?.coordinator?.dark_checkout,
    onBurst: enabled => writeParameter('alignment_burst', enabled),
  };
  const timingControls = {
    ...manualOutput,
    ...burstControls,
    lamp: flashLamp && <VD2FlashLamp compact keepBulb {...flashLamp}
      enableBlocked={flashLamp.enableBlocked || !state.coordinator.prepared} />,
  };
  const dg645Controls = {
    ...timingControls,
    onBurst: enabled => writeParameter(state?.dg645_manual_burst ? 'dg645_burst' : 'alignment_burst', enabled),
    onTriggerSource: source => writeParameter('dg645_trigger_source', source),
    allowIdleBurst: state?.coordinator?.state === 'ON',
  };
  const sweepLamp = values.time_range ? (flashLamp?.continuous ? 'Continuous lamp' : 'Flash lamp') : null;
  const stageLocked = busy || protocolStarting || protocolHardwareActive || Boolean(referenceRun || preparedPhase || repeatConflict);
  const sampleMap = {
    folder:protocolSettings.outputRoot, account, onSelection:onStageSample, setMoving:setSampleMoving,
    voiceEnabled:protocol?.sample_notes_version === 1,
    locked:!serverWorkspace.ready || Boolean(protocolSettings.noteBusy),
  };
  const timingProfile = state?.coordinator?.timing_profile;
  const timingReady = Boolean(state?.coordinator?.prepared && timingProfile?.ready);
  const calibratedDelayE = timingProfile?.calibrated_delay_e_us;
  const calibrationLabel = Number.isFinite(calibratedDelayE) ? ' · E ' + calibratedDelayE + ' µs' : '';
  let timingStatus = 'Calibrated timing available' + calibrationLabel;
  if (timingReady) {
    if (timingProfile.edited) timingStatus = 'Unsaved timing changes';
    else if (timingProfile.saved_at) timingStatus = 'Sweep timing saved';
    else timingStatus = 'Calibrated timing loaded' + calibrationLabel;
  }
  const maximum = previewFresh && Number.isFinite(preview?.peak_counts) ? preview.peak_counts : null;
  const maximumToggle = (
    <button data-help="Show or hide the maximum value measured in the displayed region."
      type="button" className="vd2-maximum-toggle" aria-pressed={showMaximum}
      onClick={() => setShowMaximum(current => !current)}>Show maximum value</button>
  );
  const setCaptureRate = async rate => (
    state.values?.trigger_rate_hz === rate || Boolean(await writeParameter('measurement_rate', rate))
  );
  const changeMeasurementRate = async (rate) => {
    const previous = selectedMode;
    if (previous === rate && rate !== 'fluorescence') return;
    setMeasurementRate(rate);
    if (directTango && !(await setCaptureRate(rate === '10' ? 10 : 5))) setMeasurementRate(previous);
  };
  const startLive = async () => {
    if (directTango && values.streak_mode === 'Operate') {
      if (!(await setCaptureRate(pairedMode ? 10 : 5))) return;
      if (lima) runCommand('StartLive');
      else setConfirmShutters(true);
    } else {
      runCommand('StartLive');
    }
  };
  const { fixed, confirmedReference } = pairedCorrection;
  const calibrationKey = preview?.calibration_key;
  const referenceKey = directTango ? calibration?.reference_calibration_key : calibrationKey;
  const referenceContext = directTango && state?.coordinator?.prepared && !state.coordinator.dark_checkout
    ? JSON.stringify([values.wavelength_nm, values.grating_index, values.time_range, values.delay_a, values.delay_e])
    : null;
  const liveRange = (pairedMode || fluorescence) && calibration ? pairedSpectralRegion(calibration, pairedCorrection, directTango) : null;
  const referenceMatches = directTango
    ? Boolean(!preview?.calibration_error && referenceContext && confirmedReference?.context === referenceContext
        && (!referenceKey || confirmedReference.key === referenceKey))
    : Boolean(calibrationKey && confirmedReference?.key === calibrationKey);
  const pairedRange = (referenceMatches && confirmedReference.range) || liveRange || {};
  const correctionFixed = Boolean(calibrationKey && fixed?.key === calibrationKey && pairedRange.bounds);
  const referenceConfirmed = referenceMatches && Boolean(pairedRange.band)
    && confirmedReference.rows === pairedRange.referenceRows && confirmedReference.start === pairedRange.referenceStart;
  const canReview = Boolean(live && previewFresh && calibrationKey && calibration?.calibration_key === calibrationKey);
  const canFixCorrection = canReview && Boolean(pairedRange.bounds);
  const canConfirmReference = canReview && Boolean(pairedRange.band) && (!directTango
    || Boolean(referenceContext && referenceKey && pairedRange.bounds.x1 - pairedRange.bounds.x0 + 1 >= 4));
  const supportsAutomaticReference = state?.spectral_reference_protocol === VD2_AUTO_REFERENCE_PROTOCOL;
  const referenceBlocked = busy || protocolHardwareActive || protocolStarting || Boolean(preparedPhase)
    || liveDisplay.background.pending;
  const referencePreparationNeeded = directTango && !referenceContext;
  const referencePreparation = referencePreparationNeeded
    ? <p><a data-help="Open the VD2 preparation page in a new tab."
      href="/experiment-preparation?experiment=VD2" target="_blank" rel="noreferrer">Prepare VD2</a> to use an illuminated water reference.</p>
    : null;
  const beginReference = (fromDisplay = false) => setReferenceRun({
    stage: 'position', fromDisplay, waterPosition: waterAtZero ? '0' : '', context: referenceContext,
  });
  const chooseOdMethod = (method, activate = false) => {
    if (method === 'spectral' && !referenceConfirmed) {
      setOdReferenceSetup('spectral');
    } else {
      liveDisplay.setOdMethod(method);
      if (activate) liveDisplay.setView('od');
    }
  };
  const showSpectralOd = () => {
    liveDisplay.setOdMethod('spectral');
    liveDisplay.setView('od');
    setOdReferenceSetup(null);
  };
  const toggleOdView = () => {
    if (liveDisplay.odView) {
      liveDisplay.setView('counts');
    } else if (liveDisplay.odMethod === 'spectral' && !referenceConfirmed && !referenceBlocked) {
      setOdReferenceSetup('spectral');
    } else {
      liveDisplay.setView('od');
    }
  };
  const beginDisplayReference = () => {
    if (referenceBlocked) return;
    liveDisplay.setView('counts');
    setOdReferenceSetup(null);
    beginReference(true);
  };
  const cancelOdReferenceSetup = () => {
    liveDisplay.setView('counts');
    setOdReferenceSetup(null);
  };
  const applyAutomaticReference = result => {
    if (!referenceContext || !referenceKey || result.key !== referenceKey) throw new Error('Reference calibration changed. Restart detection.');
    const { wavelength_min_nm: low, wavelength_max_nm: high } = result;
    const settings = { ...DEFAULT_PAIRED_CORRECTION, center: String((low + high) / 2),
      bandwidth: String(high - low), monitorStart: String(result.start), monitorRows: String(result.stop) };
    const range = pairedSpectralRegion(calibration, settings, true);
    if (!range.band || range.bounds.x1 - range.bounds.x0 + 1 < 4) {
      throw new Error('No valid pre-pulse reference. Restart detection.');
    }
    setPairedCorrection({ ...settings, confirmedReference: { key: referenceKey, context: referenceContext,
      start: result.start, rows: result.stop, range, arrivalUs: result.arrival_us,
      automaticProtocol: VD2_AUTO_REFERENCE_PROTOCOL } });
  };
  const correctionBounds = pairedActive && !directTango ? fixed?.bounds : pairedRange.bounds;
  const displayedRows = pairedActive ? protocol.paired.band?.monitor_rows : pairedRange.referenceRows;
  const showCorrection = (pairedMode || fluorescence) && activeTab === 'acquisition' && preview;
  const showSpectralBounds = correctionBounds?.width === preview?.width && correctionBounds?.height === preview?.height;
  const referenceGuide = showCorrection && directTango && previewAvailable && !calibration && !referenceConfirmed
    ? uncalibratedReferenceBounds(preview, pairedCorrection) : null;
  const referenceBounds = (showSpectralBounds && pairedRange.referenceBounds) || referenceGuide;
  const fixCorrection = () => {
    if (correctionFixed || canFixCorrection) {
      setPairedCorrection(current => correctionFixed ? { ...current, fixed: null } : ({
        ...current, center: pairedRange.center, bandwidth: pairedRange.bandwidth,
        fixed: { key: calibrationKey, bounds: pairedRange.bounds },
      }));
    }
  };
  const confirmReference = () => {
    if (referenceConfirmed || canConfirmReference) {
      setPairedCorrection(current => ({ ...current, confirmedReference: referenceConfirmed ? null
        : { key: referenceKey, context: referenceContext, start: pairedRange.referenceStart,
          rows: pairedRange.referenceRows, range: directTango ? pairedRange : null,
          defaultBandwidth: directTango ? DEFAULT_CCD_REFERENCE_BANDWIDTH_NM : null } }));
    }
  };
  const editSpectralReference = bounds => {
    const [first, last] = (!directTango && calibration.spectral_calibration?.[1]) || [0, calibration.width - 1];
    const x0 = clamp(bounds.x0, first, last - 3);
    const x1 = clamp(bounds.x1, x0 + 3, last);
    const [low, high] = [calibration.wavelengths[x0], calibration.wavelengths[x1]].sort((a, b) => a - b);
    const stop = clamp(bounds.y1 + 1, 2, calibration.height - 1);
    setPairedCorrection(current => ({
      ...current, center: String((low + high) / 2), bandwidth: String(high - low),
      monitorStart: String(clamp(bounds.y0, 0, stop - 2)), monitorRows: String(stop), confirmedReference: null,
    }));
  };
  const automaticReference = supportsAutomaticReference && <VD2AutomaticReference
    run={referenceRun} setRun={setReferenceRun} referenceKey={referenceKey} referenceContext={referenceContext}
    waterAtZero={waterAtZero} onWaterAtZero={changeWaterAtZero}
    onBegin={() => beginReference()} canMeasure={canReview && Boolean(referenceKey)} live={live}
    onLive={startLive} liveStarting={liveStarting} continuous={usesContinuousLamp(values.time_range)}
    blocked={referenceBlocked || referencePreparationNeeded} preparationNotice={referencePreparation}
    onReference={result => {
      applyAutomaticReference(result);
      if (referenceRun?.fromDisplay) showSpectralOd();
    }} />;
  const referenceInPairedCapture = (pairedMode || fluorescence) && activeTab === 'acquisition';
  const referenceControls = {
    correction: pairedCorrection, correctionRange: pairedRange, referenceConfirmed, referenceRun,
    automaticReference, canConfirmReference, onConfirmReference: confirmReference,
    onResetReference: () => setPairedCorrection(DEFAULT_PAIRED_CORRECTION),
    onChangeCorrection: (key, value) => setPairedCorrection(current => ({
      ...current, [key]: value, ...(directTango ? { confirmedReference: null }
        : { [key === 'monitorRows' ? 'confirmedReference' : 'fixed']: null }),
    })),
  };
  const startAlignment = () => {
    if (!directTango) return startLive();
    if (!lima && values.streak_mode === 'Operate') setConfirmShutters('alignment');
    else runCommand('StartAlignment');
  };
  const alignmentLiveControls = <>
    <button data-help="Start the live alignment preview with the current settings."
      type="button" onClick={startAlignment} disabled={alignmentControlsBlocked || !acquisitionIdle}>
      {liveStarting ? 'Starting Live…' : 'Live'}
    </button>
    <button data-help="Request a stop on the current camera acquisition."
      type="button" className="vd2-stop" onClick={() => runCommand('StopAcquisition')} disabled={alignmentControlsBlocked || acquisitionIdle}>Stop</button>
    {manualOutput && <VD2Dg645Output {...timingControls} />}
  </>;
  const acquisitionValues = directTango && state?.coordinator ? { ...values,
    idle_gain_available: Boolean(state.coordinator.prepared && !state.coordinator.dark_checkout && !lima),
  } : values;
  const liveCameraSettings = <VD2LiveSettings alignment={activeTab === 'alignment'}
    paired={Boolean(desk && acquisitionTab && !lima)} cameraOnly={!desk || lima}
    manualOutput={manualOutput && acquisitionTab && !lima && { ...dg645Controls, lamp: null, onTriggerSource: undefined }}
    values={acquisitionValues} onApply={writeParameter}
    live={live} directTango={directTango} enabledWhileBusy={enabledWhileBusy}
    disabled={alignmentControlsBlocked || Boolean(preparedPhase) || (!acquisitionIdle && !live)} />;
  const rollingAverage = <label title="1 = no averaging. Higher values apply automatically.">
    Rolling average
    <input type="number" aria-label="Rolling average window" min="1" max={liveDisplay.maxAverageWindow}
      step="1" value={liveDisplay.averageInput}
      onChange={event => liveDisplay.setAverageInput(event.target.value)}
      onBlur={() => { if (liveDisplay.averageInput === '') liveDisplay.setAverageInput('1'); }} />
  </label>;
  const previewStatus = liveStarting ? 'Starting camera…'
    : live && state.coordinator?.phase === 'waiting_for_trigger' && !previewFresh ? 'Waiting for a trigger'
    : previewStream === 'no_valid_image' ? (preview ? 'No current image · Previous frame' : acquisitionTab ? '' : 'Waiting for first frame')
    : protocolSaving ? protocol.status
    : preview && previewStream === 'acquiring' && !previewFresh ? 'Waiting for a new frame'
    : state?.acquisition_status === 'busy' || previewStream === 'acquiring' ? 'Acquiring'
    : preview || !acquisitionTab ? 'Last frame' : '';
  const displayToggle = !fluorescence && liveDisplay.enabled && <VD2OdDisplayToggle od={liveDisplay.odView}
    method={liveDisplay.methodsAvailable ? liveDisplay.odMethod : null}
    disabled={!liveDisplay.odToggleAvailable || Boolean(referenceRun?.fromDisplay)}
    onToggle={toggleOdView} onMethod={method => chooseOdMethod(method, true)} />;
  const framesPerHisControl = (
    <label><span>Frames / HIS</span><input data-help="Number of frames in one HIS recording. Check it before starting each phase."
      aria-label="Frames / HIS" type="number" min="1" max="100000" step="1"
      value={protocolSettings.framesPerHis}
      disabled={!serverWorkspace.ready || busy || protocolStarting || Boolean(repeatConflict) || protocolHardwareActive}
      onChange={event => updateProtocolSetting('framesPerHis', event.target.value)} /></label>
  );
  return (
    <PumpProbeHelp className={desk ? 'vd2-page vd2-personal' + (desk.theme === 'light' ? ' vd2-light' : '') : 'vd2-page'}>
      <header className="vd2-header" aria-label="VD2 header">
        <div>
          <h1>{desk ? <><span className="vd2-brand"><DeskIcon name="pulse" size={25} />VD2</span>Pump probe</> : 'Pump probe VD2'}</h1>
          <p className="vd2-subtitle">Streak-camera control and timing configuration</p>
        </div>
        <div className="vd2-statuses" aria-live="polite">
          {state?.coordinator?.dark_checkout && <span className="vd2-status">Dark checkout</span>}
          {awaitingCameraState ? <span className="vd2-status">Camera status deferred</span> : <>
            <span className={`vd2-status ${statusClass}`}>Tango {state?.state || 'OFFLINE'}</span>
            {state && !directTango && <>
              <span className={`vd2-status ${state.connected ? 'online' : 'offline'}`}>RemoteEx {state.connected ? 'connected' : 'disconnected'}</span>
              <span className={`vd2-status ${state.connected && state.application_running ? 'online' : 'offline'}`}>HPD-TA {!state.connected ? 'status unknown' : state.application_running ? 'running' : 'stopped'}</span>
            </>}
          </>}
        </div>
        <div className="vd2-header-actions">
          {desk && hasVd2Preview(activeTab) && <button data-help="Arrange the image, controls and analysis plots for this workspace."
            type="button" aria-expanded={desk.editing}
            onClick={() => desk.setEditing(!desk.editing)}><DeskIcon name="layout" />Layout</button>}
          {directTango && state.coordinator?.camera_backend && <VD2CameraServer
            backend={state.coordinator.camera_backend} switchable={state.coordinator.camera_switchable}
            disabled={busy || protocolHardwareActive || protocolStarting || Boolean(preparedPhase) || !state.connected}
            onChange={value => writeParameter('camera_backend', value)} />}
          <button data-help="Read the latest VD2 status and settings."
            type="button" onClick={refreshAll} disabled={busy || protocolHardwareActive}>Refresh</button>
        </div>
      </header>

      <Vd2ErrorTray
        errors={errors}
        activeErrorId={activeErrorId}
        onPrevious={showPreviousError}
        onNext={showNextError}
        onCopy={copyError}
        onDismiss={dismissError}
        onClear={clearErrors}
      />

      {state?.status && <div className="vd2-startup-error" role="alert">{state.status}<HelpLink area="vd2" message={state.status} /></div>}
      {acquisitionReadError && (acquisitionReadDeferred
        ? <div className="vd2-read-deferred" role="status">Acquisition status check deferred: another VD2 operation is in progress.</div>
        : <div className="vd2-startup-error" role="alert">Acquisition status unavailable: {acquisitionReadError}<HelpLink area="vd2" message={acquisitionReadError} fallback="vd2-connection" /></div>)}
      {state && !awaitingCameraState && !state.connected && (!directTango || !state.status) &&
        <div className="vd2-startup-error" role="alert">{directTango
          ? 'VD2 Tango coordinator is unavailable. Refresh to check the camera state.'
          : 'RemoteEx control link is disconnected. HPD-TA may still be running; its acquisition state is unknown. Reconnect before sending camera commands.'}<HelpLink topic="vd2-connection" /></div>}
      <VD2ReadDiagnostics issues={readIssues} />
      {(alignmentMemoryError||roiMemoryError)&&<small role="alert">{alignmentMemoryError||roiMemoryError}</small>}

      <div className="vd2-tabs" role="tablist" aria-label="VD2 control views">
        <button type="button" role="tab" aria-selected={activeTab === 'acquisition'} className={activeTab === 'acquisition' ? 'is-active' : ''}
          data-help="Set the project, sample, and recording method for VD2." onClick={() => setActiveTab('acquisition')}>Acquisition</button>
        <button type="button" role="tab" aria-selected={liveTab} className={liveTab ? 'is-active' : ''}
          data-help="Inspect the live streak image and adjust the detector, spectrograph, and timing."
          onClick={() => {
            previewPaused.current = false;
            setPreviewEnabled(true);
            setActiveTab('live');
          }}>Live</button>
        <button type="button" role="tab" aria-selected={activeTab === 'hardware'} className={activeTab === 'hardware' ? 'is-active' : ''}
          data-help="Check the streak camera, Kymera, DG645 and Arduino status." onClick={() => setActiveTab('hardware')}>Hardware setup</button>
        <button type="button" role="tab" aria-selected={activeTab === 'delay-lines'} className={activeTab === 'delay-lines' ? 'is-active' : ''}
          data-help="Read or move the sample and lamp mirror stages." onClick={() => setActiveTab('delay-lines')}>Delay Lines</button>
        <button type="button" role="tab" aria-selected={activeTab === 'pdu'} className={activeTab === 'pdu' ? 'is-active' : ''}
          data-help="Inspect the hardware power outlets." onClick={() => setActiveTab('pdu')}>PDU</button>
        <button type="button" role="tab" aria-selected={activeTab === 'alignment'} className={activeTab === 'alignment' ? 'is-active' : ''}
          data-help="Inspect signal and alignment with or without the shutters open." onClick={() => setActiveTab('alignment')}>Alignment</button>
        {!desk && !lima && <a data-help="Open the separate DCAM dark readout test." href="/pump-probe-vd2?readout=dcam">DCAM dark readout</a>}
      </div>
      {hasVd2Preview(activeTab) && <LayoutOptions desk={desk} />}

      {hasVd2Preview(activeTab) && (
        <div className={liveTab ? 'vd2-live-workspace'
            : `vd2-acquisition-workspace ${imageRight ? 'is-image-right' : ''} ${activeTab === 'alignment' ? 'is-alignment' : ''}`}
          data-focus={desk?.focused || undefined}
          style={{ '--vd2-image-width': `${imageWidth}px` }}
          onDragOver={event => { if (dragPanel) event.preventDefault(); }}
          onDrop={event => { if (dragPanel) { event.preventDefault(); const box = event.currentTarget.getBoundingClientRect(); setImageRight(event.clientX > box.left + box.width / 2); setDragPanel(false); } }}
          {...desk?.frame} data-view={desk?.tab}>
          {liveTab ? <VD2LiveSettings values={values} onApply={writeParameter} live={live}
            directTango={directTango}
            flashLamp={flashLamp}
            manualOutput={manualOutput && dg645Controls}
            kymeraActivity={kymeraActivity} enabledWhileBusy={enabledWhileBusy}
            disabled={alignmentControlsBlocked || (!acquisitionIdle && !live)} />
            : <div className="vd2-acquisition-sidebar" {...desk?.pane('settings')}>
            {desk && <div className="vd2-dock-title"><PanelTools name="settings" />
              <strong>{desk.alignment ? 'Alignment' : 'Measurement'}</strong>
              {!desk.alignment && <ServerSessionPicker load={serverWorkspace.history} onRestore={serverWorkspace.restore}
                disabled={!serverWorkspace.ready || busy || protocolStarting || protocolHardwareActive || Boolean(repeatConflict || preparedPhase)} />}
              <span>{desk.alignment ? (liveDisplay.odView ? 'ΔOD' : 'Photons') : fluorescence ? 'Fluorescence' : pairedMode ? 'ABS / BASE' : 'Manual'}</span></div>}
            {activeTab === 'alignment' ? <>
              <AlignmentRegion region={alignmentRegion} onChange={(key, value) => setAlignmentRegion(current => ({ ...current, [key]: value }))}
                calibrationUpdating={calibrationUpdating} calibrated={Boolean(calibration) && previewAvailable}
                calibrationError={previewStream === 'no_valid_image' ? '' : calibrationError || preview?.calibration_error || ''} />
              {state && !directTango
                ? <VD2LiveAverage onReadError={setLiveAverageReadError} onReadback={setAlignmentAverage} disabled={alignmentControlsBlocked}>
                  {alignmentLiveControls}
                </VD2LiveAverage>
                : <div className="vd2-live-average">{alignmentLiveControls}</div>}
              {liveCameraSettings}
              <VD2AlignmentControls measurements={alignmentMeasurements} onRunning={setAlignmentRunning} live={live && !liveDisplay.odView}
                readOnly={alignmentControlsBlocked || Boolean(preparedPhase) || (!acquisitionIdle && !live)} />
            </> : <>
            {!lima && protocol?.paired_available && (desk
              ? <div className="vd2-desk-rates" role="group" aria-label="Measurement rate">
                {['10', '5'].map(rate => <button key={rate} type="button" aria-pressed={selectedMode === rate}
                  data-help={rate === '10' ? 'Record alternating ABS and BASE frames. Two frames make one pair.' : 'Record Bruit, ABS and BASE in separate phases at 5 Hz.'}
                  disabled={busy || protocolStarting || protocolHardwareActive || Boolean(preparedPhase || repeatConflict)}
                  onClick={() => changeMeasurementRate(rate)}>{rate} Hz <span>{rate === '10' ? 'Paired' : 'Manual'}</span></button>)}
                {directTango && <button type="button" aria-pressed={fluorescence}
                  data-help="Record fluorescence at 5 Hz. Choose integrations and a background. The result is in counts."
                  disabled={busy || protocolStarting || protocolHardwareActive || Boolean(preparedPhase || repeatConflict || guidedPaired)}
                  onClick={() => changeMeasurementRate('fluorescence')}>Fluorescence</button>}
              </div> : <label className="vd2-control-strip vd2-measurement-rate"
              data-help={directTango ? "Choose 10 Hz pairs, separate 5 Hz phases or 5 Hz fluorescence." : "Choose separate ABS and BASE recording at 5 Hz or alternating ABS/BASE pairs at 10 Hz."}>
              <span>Measurement rate</span>
              <select value={selectedMode} disabled={busy || protocolStarting || protocolHardwareActive || Boolean(preparedPhase || repeatConflict)}
                onChange={event => changeMeasurementRate(event.target.value)}>
                <option value="5">5 Hz · separate ABS and BASE</option>
                <option value="10">10 Hz · paired ABS/BASE</option>
                {directTango && <option value="fluorescence" disabled={Boolean(guidedPaired)}>Fluorescence · 5 Hz</option>}
              </select>
            </label>)}
            {!pairedMode && !fluorescence && <section className="vd2-control-strip" aria-label="Acquisition controls">
              <div className="vd2-acquisition-actions">
                {!desk && <button data-help="Start a live preview with the current camera settings."
                  type="button"
                  onClick={startLive}
                  disabled={busy || protocolHardwareActive || !state?.application_running || state?.remoteex_status === 'starting'}
                >
                  {liveStarting ? 'Starting Live…' : 'Live'}
                </button>}
                {!lima && <>
                  <button data-help="Request a single acquisition from the camera."
                    type="button" onClick={() => runCommand('AcquireSingle')} disabled={busy || protocolHardwareActive}>Single</button>
                  <button data-help="Send the Acquire command using the current camera settings."
                    type="button" onClick={() => runCommand('Acquire')} disabled={busy || protocolHardwareActive}>Acquire</button>
                  <button data-help="Start a sequence of camera acquisitions."
                    type="button" onClick={() => runCommand('StartSequence')} disabled={busy || protocolHardwareActive}>Sequence</button>
                </>}
                <button data-help="Ask the camera to stop the active acquisition."
                  type="button" className="vd2-stop" onClick={() => runCommand('StopAcquisition')}
                  disabled={busy || (protocolHardwareActive && (protocol?.stop_requested || protocol?.status === 'saving'))}>
                  {protocolHardwareActive ? protocol?.stop_requested ? 'Stopping…' : 'Stop measurement' : 'Stop'}</button>
              </div>
              <div className="vd2-live-average">{framesPerHisControl}</div>
            </section>}
            {!pairedMode && !fluorescence && liveCameraSettings}
            {directTango && !pairedMode && !lima && !fluorescence && <div className="vd2-diode-mode">
              <label title="Save synchronized C1 and C2 for 5 Hz flash BASE and ABSORPTION when WaveSurfer is ready.">
                Photodiode <select value={phaseDiode} disabled={busy || protocolHardwareActive || protocolStarting || Boolean(preparedPhase)}
                  onChange={event => setPhaseDiode(event.target.value)}>
                  <option value="auto">Auto · save if available</option>
                  <option value="off">Off</option>
                </select>
              </label>
              {protocol?.photodiode && <small title={protocol.photodiode.detail}>
                {protocol.phase} · {protocol.photodiode.status} · {protocol.photodiode.frames} traces
              </small>}
            </div>}
            <Vd2PhaseProtocol
              pairedMode={pairedMode}
              hardwareCheck={hardwareCheck}
              fluorescence={fluorescence ? {
                sampleMap, values: acquisitionValues,
                output: <VD2Dg645Output compact {...manualOutput} />,
                panels: locked => <>
                  <VD2AcquisitionReference {...referenceControls} live={live} preview={preview}
                    locked={locked || referenceBlocked} />
                  <VD2LiveSettings fluorescence values={acquisitionValues} onApply={writeParameter}
                    live={live} directTango={directTango} disabled={locked || alignmentControlsBlocked || !state.coordinator?.prepared
                      || state.coordinator.dark_checkout || (!acquisitionIdle && !live)} />
                </>,
                onRecord: startProtocolPhase,
                stop: () => runCommand('StopAcquisition'),
                ready: state.coordinator?.prepared && !state.coordinator.dark_checkout && state.coordinator.accelerator_sync
                  && values.streak_mode === 'Operate' && values.trigger_rate_hz === 5,
                continuous: flashLamp?.continuous,
              } : null}
              showNoiseSource={!fluorescence && (!pairedMode || !directTango)}
              triggerRate={directTango ? state.values?.trigger_rate_hz : 5}
              protocol={protocol}
              project={project}
              settings={protocolSettings}
              disabled={protocolSettings.noteBusy || !serverWorkspace.ready || busy || protocolStarting || Boolean(repeatConflict) || !state?.application_running || (state?.remoteex_status === 'busy' && !(fluorescence && live))}
              settingsDisabled={!serverWorkspace.ready || busy || protocolStarting || Boolean(repeatConflict || preparedPhase)}
              serverWorkspace={serverWorkspace}
              onChange={updateProtocolSetting}
              onPhaseClick={prepareProtocolPhase}
              onPhaseDoubleClick={startProtocolPhaseImmediately}
              flashLamp={flashLamp && <VD2FlashLamp compact {...flashLamp}
                enableBlocked={flashLamp.enableBlocked || !state.coordinator.prepared} />}
              sampleHolder={!pairedMode && <VD2SampleHolder sampleMap={sampleMap} disabled={stageLocked} measurement mirror sweepLamp={sweepLamp} />}
            />
            {pairedMode && <VD2PairedCapture sampleMap={sampleMap} available={protocol?.paired_available} run={protocol?.paired} settings={protocolSettings}
              hardwareCheck={hardwareCheck}
              directTango={directTango} mode={pairedStopMode} onModeChange={setPairedStopMode}
              protocol={protocol} onBruit={() => prepareProtocolPhase('BRUIT')}
              onBruitFrames={value => updateProtocolSetting('framesPerHis', value)}
              disabled={!serverWorkspace.ready || busy || protocolStarting || protocolHardwareActive || Boolean(preparedPhase)}
              cameraIdle={acquisitionIdle} live={live} liveStarting={liveStarting} liveBlocked={alignmentControlsBlocked}
              sampleHolder={locked => <VD2SampleHolder sampleMap={sampleMap} disabled={locked || stageLocked} mirror sweepLamp={sweepLamp} />}
              flashLamp={flashLamp && {
                ...flashLamp, enableBlocked: flashLamp.enableBlocked || !state.coordinator.prepared,
                continuousReason: `${values.time_range?.replace('us', 'µs')} sweep uses continuous-lamp timing`,
              }}
              dg645={manualOutput && { ...dg645Controls, onTriggerSource: undefined }}
              instrumentSettings={{ values: acquisitionValues, onApply: writeParameter, disabled: alignmentControlsBlocked, enabledWhileBusy }}
              onLive={() => live ? runCommand('StopAcquisition') : startLive()}
              {...referenceControls} correctionFixed={correctionFixed}
              referenceCalibrationKey={referenceConfirmed ? confirmedReference.key : null}
              canFixCorrection={canFixCorrection} onFixCorrection={fixCorrection}
              roi={analysisRoi} preview={preview} onUpdate={updatePairedCapture}
              onStop={() => runCommand('StopAcquisition')} />}
            {!pairedMode && protocol?.status === 'stopped' && <p role="status">Stopped. Check the setup and repeat the measurement.</p>}
            {projectError && <p role="alert" className="vd2-stage-error">{projectError}</p>}
            <VD2AcquisitionSection title="Regions" label="ROI analysis" className="vd2-roi-selector" badge={rois.length}
              reveal={Boolean(desk && rois.length)}>
              <aside className="vd2-roi-list">
                <label className="vd2-roi-link"><input data-help="Move the analysis regions together when repositioning them."
                  type="checkbox" checked={linkRois} onChange={event => setLinkRois(event.target.checked)} />Move together</label>
                {rois.length === 0 && <p>No regions</p>}
                {rois.map((roi, index) => {
                  const definition = ROI_TOOLS[roi.type];
                  return (
                    <div className={`vd2-roi-row ${roi.id === displayedRoiId ? 'is-selected' : ''}`} key={roi.id}>
                      <button data-help="Select this region to review or edit its boundaries."
                        type="button" className="vd2-roi-select" aria-pressed={roi.id === displayedRoiId}
                        onClick={() => setSelectedRoiId(roi.id)}>
                        <i style={{ background: roiColor(index) }} />
                        <span>{index + 1}. {definition.label}</span>
                      </button>
                      <button type="button" className="vd2-roi-remove" title={`Remove ROI ${index + 1}`} aria-label={`Remove ROI ${index + 1}`} onClick={() => removeRoi(roi.id)}>×</button>
                    </div>
                  );
                })}
              </aside>
            </VD2AcquisitionSection>
            </>}
          </div>}

        {(!liveTab || desk) && <div className="vd2-panel-splitter" role="separator" aria-label="Resize live image" aria-orientation="vertical" tabIndex="0"
          aria-valuemin="320" aria-valuemax="760" aria-valuenow={imageWidth} onPointerDown={resizeImage}
          onKeyDown={event => { if (['ArrowLeft', 'ArrowRight'].includes(event.key)) { event.preventDefault(); setImageWidth(clamp(imageWidth + (event.key === 'ArrowRight' ? 20 : -20) * (imageRight ? -1 : 1), 320, 760)); } }}
          {...desk?.splitter} />}
        <div className="vd2-image-column">
        <section className="vd2-preview" aria-label="Live streak-camera preview" {...desk?.pane('map')} data-open-tool={desk?.mapTool}>
          {desk && <div className="vd2-desk-toolbar">
            <PanelTools name="map" />
            {displayToggle || <strong>Photons</strong>}
            {acquisitionTab && pairedMode && <span className="vd2-live-slot" ref={desk.setLiveSlot} />}
            {roiView && !(acquisitionTab && pairedMode) &&
              <button data-help={live ? "Stop the camera preview." : "Start the live camera preview."}
                type="button" className="vd2-desk-live" aria-pressed={live}
                disabled={liveTab ? alignmentControlsBlocked || (!live && !acquisitionIdle)
                  : busy || protocolHardwareActive || (!live && (!state?.application_running || state?.remoteex_status === 'starting'))}
                onClick={() => live ? runCommand('StopAcquisition') : startLive()}>
                <DeskIcon name={live ? 'stop' : 'play'} />{liveStarting ? 'Starting…' : live ? 'Stop Live' : 'Live'}
              </button>}
            <button data-help="Adjust display range and palette without changing recorded values."
              type="button" className="vd2-desk-scale" aria-label="Display scale"
              aria-expanded={desk.mapTool === 'scale'} onClick={() => desk.toggleTool('scale')}>
              <i className={liveDisplay.odView ? 'od' : lutPalette} />
              {liveDisplay.odView ? '±' + liveDisplay.odSpan + ' mOD' : 'LUT'}
            </button>
            {roiView && <button data-help="Edit the analysis region and frame averaging."
              type="button" aria-label="ROI and averaging" aria-expanded={desk.mapTool === 'roi'}
              onClick={() => desk.toggleTool('roi')}><DeskIcon name="roi" />ROI{liveDisplay.averaging && ' · ×' + liveDisplay.averageInput}</button>}
          </div>}
          {desk && <div className="vd2-desk-caption">
            {preview && <span>{preview.width} × {preview.height}</span>}
            {previewStatus && <span role={liveStarting ? 'status' : undefined}>{previewStatus}</span>}
            {directTango && live && previewFresh && cameraHz != null && <span>Camera {cameraHz.toFixed(1)} Hz</span>}
            {preview && !liveDisplay.odView && Number.isFinite(preview.peak_counts) && <span>Peak {preview.peak_counts} counts</span>}
          </div>}
          {!liveDisplay.odView && <LutControl
            palette={lutPalette}
            range={lutRange}
            preview={preview}
            onPaletteChange={setLutPalette}
            onRangeChange={updateLutRange}
            onAutoscale={autoscaleLut}
          />}
          {referenceRun && !referenceInPairedCapture && automaticReference}
          {(liveDisplay.odView || (!roiView && liveDisplay.available)) && <div className="vd2-live-average" role="group" aria-label="Image display settings" hidden={Boolean(desk && roiView && desk.mapTool !== 'scale')}>
            {!roiView && rollingAverage}
            {liveDisplay.useBackground && <>
              <label>Method
                <select data-help="Choose how the live ABS and BASE signals are converted to OD."
                  aria-label="OD calculation method" value={liveDisplay.odMethod}
                  onChange={event => chooseOdMethod(event.target.value)}>
                  <option value="mean">Average ABS/BASE</option>
                  <option value="spectral">Spectral correction</option>
                </select>
              </label>
            </>}
            {liveDisplay.odView && <>
              <label><input data-help="Treat the first frame in each pair as ABS. Clear to start with BASE."
                type="checkbox" checked={liveDisplay.firstAbs} disabled={liveDisplay.phaseLocked}
                onChange={event => liveDisplay.setFirstAbs(event.target.checked)} /> First frame with electrons</label>
              <label>Scale
                <select data-help="Adjust the OD display range without changing the calculated values."
                  aria-label="OD color range" value={liveDisplay.odSpan}
                  onChange={event => liveDisplay.setOdSpan(Number(event.target.value))}>
                  {[10, 25, 50, 100, 250, 500].map(span => <option key={span} value={span}>±{span} mOD</option>)}
                </select>
              </label>
              <span className="vd2-live-od-scale" title={liveDisplay.useBackground ? 'Optical density after Bruit subtraction' : 'Raw log₁₀(BASE / ABS)'}
                aria-label={'OD scale −' + liveDisplay.odSpan + ' to +' + liveDisplay.odSpan + ' mOD'}>− · 0 · +</span>
            </>}
          </div>}
          {liveDisplay.useBackground && <div className="vd2-live-average" role="group" aria-label="Optical density background">
            {liveDisplay.background.pending ? <span role="status">Measuring background · 10 dark frames…</span> : <>
              {liveDisplay.background.stage === 'block_light' && <>
                <span>Block the continuous light, then confirm.</span>
                <button data-help="Confirm that light is physically blocked for the background recording."
                  type="button" onClick={liveDisplay.background.confirmDark}>Light is blocked</button>
              </>}
              {liveDisplay.background.stage === 'restore_light' &&
                <button data-help="Confirm the light path is restored before continuing."
                  type="button" onClick={liveDisplay.background.confirmLight}>Light is restored</button>}
              {(liveDisplay.background.stage === 'pause_flash' || (liveDisplay.background.stage === 'measure_flash' && liveDisplay.background.error)) &&
                <button data-help="Pause the flash and collect ten dark frames for the OD display."
                  type="button" onClick={liveDisplay.background.retry}>Pause flash for 10 dark frames</button>}
              {liveDisplay.background.stage === 'ready' && liveDisplay.background.canMeasure &&
                <button type="button" title="Measure 10 dark frames. Flash pulses will pause if active."
                  onClick={liveDisplay.background.remeasure}>Remeasure background</button>}
              {liveDisplay.background.error && <small role="alert">{liveDisplay.background.error}</small>}
            </>}
          </div>}
          {!desk && !liveTab && <header className={acquisitionTab ? 'vd2-preview-compact' : undefined}>
            {(!acquisitionTab || liveDisplay.odView) && <div>
              <h2 draggable onDragStart={() => setDragPanel(true)} onDragEnd={() => setDragPanel(false)}
                  title="Drag image panel to either side">{liveDisplay.odView ? '↔ Live OD map' : '↔ Live image'}</h2>
            </div>}
            <div className="vd2-preview-meta">
              {(preview || !acquisitionTab) && <span>{preview ? `${preview.width} x ${preview.height}` : 'Waiting for frame'}</span>}
              {previewStatus && <span role={liveStarting ? 'status' : undefined}>{previewStatus}</span>}
              {directTango && live && previewFresh && cameraHz != null &&
                <span title="Measured from camera frame numbers and timestamps">Camera {cameraHz.toFixed(1)} Hz</span>}
              {preview && !liveDisplay.odView && (directTango && Number.isInteger(preview.peak_counts)
                ? <span>Peak {preview.peak_counts} counts</span>
                : <span>{preview.minimum} - {preview.maximum}</span>)}
              {!acquisitionTab && <button data-help="Request a fresh preview of the current camera frame."
                type="button" onClick={() => { previewPaused.current = false; setPreviewEnabled(true); loadPreview(); }}
                disabled={busy}>Refresh frame</button>}
              <button type="button" onClick={() => setImageRight(current => !current)}
                aria-label="Swap image and controls" title="Move image to the other side">↔</button>
            </div>
          </header>}
          {previewError && <div className="vd2-preview-error" role="alert">{previewError}</div>}
          {liveDisplay.enabled && liveDisplay.message &&
            <div className="vd2-preview-status" role="status">{liveDisplay.message}</div>}
          {!desk && !roiView && !previewError && previewStream === 'no_valid_image' && <div className="vd2-preview-status" role="status">
            {state?.acquisition_status === 'busy' ? 'Waiting for a camera image.' : 'No image available yet. Start Live or acquire a frame.'}
          </div>}
          {roiView && <div className="vd2-roi-tools" aria-label="ROI tools">
            <span title="Choose a tool, then drag on the image to draw a region.">
              {acquisitionTab || liveDisplay.odView ? 'OD region' : 'ROI integration'}
            </span>
            <div className="vd2-roi-selection">
              {Object.entries(ROI_TOOLS).map(([tool, definition]) => (
                <button
                  type="button"
                  key={tool}
                  className={roiTool === tool ? 'is-active' : ''}
                  aria-pressed={roiTool === tool}
                  onClick={() => setRoiTool(tool)}
                  data-help={`Drag on the image to select ${tool === 'rectangle' ? 'kinetics and spectrum' : definition.profile.toLowerCase()}.`}
                >
                  {definition.label}
                </button>
              ))}
              {liveDisplay.enabled
                ? <div className="vd2-roi-average" role="group" aria-label="Live rolling average">
                  {rollingAverage}
                </div>
                : state && !directTango && (liveTab || !pairedMode) && <VD2LiveAverage onReadError={setLiveAverageReadError}
                  disabled={liveTab ? alignmentControlsBlocked || (!acquisitionIdle && !live)
                    : busy || !state.connected || !state.application_running || protocolHardwareActive} />}
            </div>
            <button type="button" className="vd2-roi-clear" data-help="Remove all analysis regions from this image."
              onClick={() => { setRois([]); setSelectedRoiId(null); }} disabled={!rois.length}>Clear</button>
            {(acquisitionTab || desk) && !liveDisplay.odView && maximumToggle}
            {liveTab && !desk && <div className="vd2-live-actions" role="group" aria-label="Live controls">
              <button data-help="Begin live image acquisition." type="button" className={live ? 'is-live' : ''} aria-pressed={live}
                disabled={alignmentControlsBlocked || !acquisitionIdle}
                onClick={startLive}>{liveStarting ? 'Starting Live…' : 'Live On'}</button>
              <button data-help="Stop the camera preview." type="button" className="vd2-stop" disabled={alignmentControlsBlocked || !live}
                onClick={() => runCommand('StopAcquisition')}>Live Off</button>
              {!liveDisplay.odView && maximumToggle}
            </div>}
            {liveTab && directTango && live && previewFresh && cameraHz != null &&
              <span title="Measured from camera frame numbers and timestamps">Camera {cameraHz.toFixed(1)} Hz</span>}
          </div>}
          <div className="vd2-preview-canvas-wrap">
            <VD2ImageStage enabled={Boolean(preview)}>
              <canvas ref={previewCanvas} className="vd2-preview-canvas" />
              {!desk && displayToggle}
              {showMaximum && live && !liveDisplay.odView && <span className="vd2-live-maximum" role="img"
                aria-label={maximum === null ? 'Maximum detector counts unavailable' : `Maximum detector counts ${maximum}`}>
                {maximum ?? '—'}
              </span>}
              <FrameDisplayRate hz={previewStride > 1 && !previewFresh ? 0 : previewHz} />
              {preview && (
                <svg
                  ref={previewOverlay}
                  className="vd2-roi-overlay"
                  viewBox={`0 0 ${preview.width} ${preview.height}`}
                  onPointerDown={roiView ? beginRoi : undefined}
                  onPointerMove={roiView ? updateRoi : undefined}
                  onPointerUp={roiView ? completeRoi : undefined}
                  onPointerCancel={() => setDrawingRoi(null)}
                >
                  {showCorrection && directTango && referenceBounds
                    && (canReview && !referenceGuide && !referenceConfirmed && !referenceBlocked
                      ? <VD2RoiEditor bounds={referenceBounds} width={preview.width} height={preview.height}
                          pointFromEvent={previewPoint} label="Spectral reference" onChange={editSpectralReference} />
                      : <g className="vd2-correction-overlay">
                          <rect className={referenceConfirmed ? 'is-fixed' : ''}
                            x={referenceBounds.x0} y={referenceBounds.y0}
                            width={referenceBounds.x1 - referenceBounds.x0 + 1}
                            height={referenceBounds.y1 - referenceBounds.y0 + 1}
                            strokeDasharray={referenceGuide ? '5 3' : undefined}>
                            <title>{referenceGuide ? 'Uncalibrated reference guide' : 'Spectral reference'}</title>
                          </rect>
                        </g>)}
                  {showCorrection && !directTango && <g className="vd2-correction-overlay">
                    {displayedRows > 0 && displayedRows < preview.height &&
                      <rect className={referenceConfirmed || pairedActive ? 'is-fixed' : ''}
                        x={0} y={0} width={preview.width} height={displayedRows}>
                        <title>Lamp reference rows</title>
                      </rect>}
                    {showSpectralBounds && <rect className={correctionFixed || pairedActive ? 'is-fixed' : ''}
                      x={correctionBounds.x0} y={displayedRows || 0}
                      width={correctionBounds.x1 - correctionBounds.x0 + 1}
                      height={preview.height - (displayedRows || 0)}>
                      <title>Spectral Correction Range</title>
                    </rect>}
                  </g>}
                  {activeTab === 'alignment' && alignment.bounds && <VD2RoiEditor bounds={alignment.bounds}
                    width={preview.width} height={preview.height} pointFromEvent={previewPoint} label="Alignment ROI"
                    onChange={bounds => setAlignmentRegion(alignmentRegionFromBounds(bounds, calibration))} />}
                  {(roiView ? [...rois, ...(drawingRoi ? [{ ...drawingRoi, id: 'drawing' }] : [])] : []).map((roi, index) => {
                    const bounds = roiBounds(roi, preview.width, preview.height);
                    const definition = ROI_TOOLS[roi.type];
                    const selected = roi.id === displayedRoiId;
                    return (
                      <g key={roi.id} className={selected ? 'is-selected' : ''}>
                        {roi.id === 'drawing' ? <rect x={bounds.x0} y={bounds.y0}
                          width={Math.max(1, bounds.x1 - bounds.x0 + 1)} height={Math.max(1, bounds.y1 - bounds.y0 + 1)} stroke={definition.color} />
                          : <VD2RoiEditor bounds={bounds} width={preview.width} height={preview.height}
                            pointFromEvent={previewPoint} selected={selected} type={roi.type} color={roiColor(index)}
                            label={`${definition.profile} ROI ${index + 1}`} onSelect={() => setSelectedRoiId(roi.id)}
                            onChange={next => setRois(current => updateRoisFromBounds(current, roi.id, next, linkRois, preview.width, preview.height))} />}
                        {roi.id !== 'drawing' && <text x={bounds.x0 + 4} y={bounds.y0 + 15} fill={roiColor(index)}>{index + 1}</text>}
                      </g>
                    );
                  })}
                </svg>
              )}
            </VD2ImageStage>
          </div>
        </section>
        {acquisitionTab && !fluorescence && <VD2AcquisitionProfiles preview={preview} rois={rois} selectedId={displayedRoiId}
          run={pairedMode ? protocol?.paired : null} live={live} odView={liveDisplay.odView} background={liveDisplay.background} />}
        {(liveTab || fluorescence) && <section className="vd2-live-roi-profiles" aria-label="Live ROI profiles">
          <RoiProfiles preview={preview} rois={rois} selectedId={displayedRoiId} onSelect={setSelectedRoiId}
            calibratedAxes odView={liveDisplay.odView} />
        </section>}
        {activeTab === 'alignment' && (liveDisplay.odView
          ? <AlignmentOdKinetics preview={preview} geometry={alignment} fresh={previewFresh} />
          : <AlignmentKinetics geometry={alignment} region={alignmentRegion} context={alignmentContext}
              frameId={preview?.display_mode === 'counts' ? preview?.alignment_frame_id : preview?.received_at}
              fresh={previewFresh} freshnessMessage={previewError || previewTiming.reason} measurements={alignmentMeasurements} />)}
        </div>
        </div>
      )}

      {activeTab === 'hardware' && (
        <>
          <div className="vd2-hardware-actions">
            <button data-help="Read the latest hardware settings and connection state."
              type="button"
              onClick={directTango ? refreshAll : () => runCommand('RefreshStatus')}
              disabled={busy || !state?.application_running || state?.remoteex_status === 'busy'}
            >
              Refresh hardware
            </button>
            {kymeraActivity && <small role="status">{kymeraActivity}</small>}
          </div>
          <VD2Reconnect onReconnect={directTango ? reconnect : null} lima={lima}
            coordinator={state?.coordinator} lastError={errors?.at(-1)} live={live}
            disabled={busy || !acquisitionIdle || protocolHardwareActive || protocolStarting || Boolean(preparedPhase)}>
            <section className="vd2-grid vd2-hardware-grid" aria-label="Hardware setup" data-instrument={desk?.instrument}>
              {desk && <InstrumentPicker desk={desk} values={values} />}
              {CARDS.map((card) => (
                <ParameterCard card={directTango ? directVd2Card(
                  card.tone === 'timing' && manualOutput
                    ? { ...card, fields: card.fields.filter(field => field.key !== 'delay_burst_mode') } : card,
                  values, live,
                ) : card}
                  values={values} preview={desk ? preview : undefined}
                  onApply={writeParameter} busy={busy || protocolHardwareActive}
                  enabledWhileBusy={enabledWhileBusy} key={card.title}>
                  {card.tone === 'timing' && <>
                    {manualOutput && <VD2Dg645Output {...dg645Controls} />}
                    {directTango && <div className="vd2-control-strip">
                      <button data-help="Save the current timing profile for this streak camera time range."
                        type="button" disabled={alignmentControlsBlocked || !timingReady}
                        onClick={() => writeParameter('save_timing_profile', values.time_range)}>
                        Save sweep timing · {values.time_range}
                      </button>
                      <small role="status">{timingStatus}</small>
                      <button type="button"
                        title="M9 is reserved for the prepared 1 µs sweep"
                        disabled={alignmentControlsBlocked || !acquisitionIdle || !timingReady || values.time_range !== '1 us'}
                        onClick={() => {
                          if (window.confirm('Overwrite DG645 memory 9 with the current instrument settings?')) {
                            runCommand('SaveDg645M9');
                          }
                        }}>Save to M9</button>
                      {state.coordinator.m9_saved_at && <small role="status">1 µs saved to M9</small>}
                    </div>}
                  </>}
                </ParameterCard>
              ))}
              <VD2ArduinoStatus checkOnOpen showControlLink
                simmerBlocked={!state?.coordinator?.prepared || state.coordinator.dark_checkout ? 'Prepare VD2 first'
                  : flashLamp.continuous ? 'Continuous lamp selected'
                  : flashLamp.disabled || flashLamp.enableBlocked ? 'Flash lamp control unavailable' : ''} />
            </section>
          </VD2Reconnect>
        </>
      )}
      {activeTab === 'delay-lines' && (
        <section className="vd2-delay-lines" aria-label="VD2 delay lines">
          <h2>Delay Lines</h2>
          <VD2TranslationStages showHeading={false} workspace={Boolean(desk)}
            locked={alignmentControlsBlocked || protocolHardwareActive || Boolean(preparedPhase)}>
            {desk && <NeutralDensityFilter workspace readOnly={alignmentControlsBlocked || protocolHardwareActive || Boolean(preparedPhase)} />}
          </VD2TranslationStages>
        </section>
      )}
      {activeTab === 'pdu' && <VD2PDUControl compact={Boolean(desk)} workspace={Boolean(desk)} />}
      <Vd2PhaseDialog
        prepared={preparedPhase}
        remaining={preparationRemaining}
        starting={protocolStarting}
        automaticBruit={directTango && !flashLamp?.continuous}
        onCancel={cancelPreparedPhase}
        onStart={startProtocolPhase}
      />
      {odReferenceSetup && <div className="vd2-modal-backdrop">
        <section role="dialog" aria-modal="true" aria-labelledby="vd2-od-reference-title" className="vd2-phase-dialog vd2-od-reference-dialog"
          onKeyDown={event => { if (event.key === 'Escape') cancelOdReferenceSetup(); }}>
          <header><h2 id="vd2-od-reference-title">Spectral reference on water</h2></header>
          <p>There is no fixed reference for these settings.</p>
          {referenceBlocked && <p>Reference setup is available after the acquisition finishes.</p>}
          <footer>
            <button data-help="Return to photon counts without choosing a reference." type="button" onClick={cancelOdReferenceSetup}>Cancel</button>
            <button data-help="Use the first 30 image rows for the spectral reference. Verify that they precede the signal."
              type="button" autoFocus onClick={showSpectralOd}>Use default (first 30 rows)</button>
            <button data-help="Open the guided water-reference search. Check the stage position before continuing."
              type="button" disabled={referenceBlocked || !supportsAutomaticReference}
              onClick={beginDisplayReference}>Find automatically on water</button>
          </footer>
        </section>
      </div>}
      {confirmShutters && !lima && <div className="vd2-modal-backdrop">
        <section role="dialog" aria-modal="true" aria-label="Open shutters for Live" className="vd2-phase-dialog"
          onKeyDown={event => { if (event.key === 'Escape') setConfirmShutters(false); }}>
          <h2>Open shutters for Live?</h2>
          <p>Confirm it is safe to expose the streak camera before opening both shutters.</p>
          <footer>
            <button data-help="Leave the shutters unchanged and cancel the Live request."
              type="button" autoFocus onClick={() => setConfirmShutters(false)}>Cancel</button>
            <button data-help="Request shutter opening and start Live. Check the optical path before confirming."
              type="button" disabled={alignmentControlsBlocked || !acquisitionIdle || values.streak_mode !== 'Operate'}
              onClick={() => {
                setConfirmShutters(false);
                runCommand(confirmShutters === 'alignment' ? 'StartAlignmentWithShutters' : 'StartLiveWithShutters');
              }}>Open shutters and start Live</button>
          </footer>
        </section>
      </div>}
      {lampSwitch && <div className="vd2-modal-backdrop">
        <section role="dialog" aria-modal="true" aria-labelledby="vd2-lamp-switch-title"
          className="vd2-phase-dialog"
          onKeyDown={event => { if (event.key === 'Escape' && !busy) cancelLampSwitch(); }}>
          <h2 id="vd2-lamp-switch-title">{lampSwitch.step === 'deactivate'
            ? 'Deactivate flash lamp?' : 'Move mirror to continuous lamp?'}</h2>
          {lampSwitch.step === 'deactivate'
            ? <p>Block flash pulses and set the time range to {lampSwitch.value}.{live && ' This stops Live.'}</p>
            : <p>The flash gate is blocked. Move the Zaber mirror to the continuous-lamp position at 50 mm.</p>}
          {lampSwitch.error && <p role="alert">{lampSwitch.error}</p>}
          <footer>
            <button
              data-help={lampSwitch.step === 'deactivate' ? "Cancel the pending time-range change." : "Leave the mirror in its current position for now."} type="button" autoFocus disabled={busy} onClick={cancelLampSwitch}>
              {lampSwitch.step === 'deactivate' ? 'Cancel' : 'Later'}
            </button>
            <button
              data-help={lampSwitch.step === 'deactivate' ? "Block flash pulses and change the time range. This can stop Live." : "Move the mirror to the continuous-lamp position at 50 mm."} type="button" disabled={busy || protocolHardwareActive} onClick={confirmLampSwitch}>
              {lampSwitch.step === 'deactivate' ? 'Deactivate and change range' : 'Move mirror'}
            </button>
          </footer>
        </section>
      </div>}
      <Vd2RepeatDialog conflict={repeatConflict} starting={protocolStarting} onCancel={()=>setRepeatConflict(null)}
        onChoose={choice=>startProtocolPhase(repeatConflict.body.phase,{body:repeatConflict.body,choice,onAccepted:repeatConflict.onAccepted})} />
    </PumpProbeHelp>
  );
}
