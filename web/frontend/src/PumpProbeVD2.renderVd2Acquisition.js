import VD2TranslationStages, { VD2SampleHolder } from './components/VD2TranslationStages';
import VD2PDUControl from './components/VD2PDUControl';
import VD2RoiEditor from './components/VD2RoiEditor';
import VD2LiveAverage from './components/VD2LiveAverage';
import VD2LiveSettings from './components/VD2LiveSettings';
import VD2Dg645Output from './components/VD2Dg645Output';
import VD2FlashLamp from './components/VD2FlashLamp';
import VD2ArduinoStatus from './components/VD2ArduinoStatus';
import { hasVd2Preview } from './vd2AlignmentMath';
import VD2PairedCapture from './components/VD2PairedCapture';
import VD2ReadDiagnostics from './components/VD2ReadDiagnostics';
import FrameDisplayRate from './components/FrameDisplayRate';
import { alignmentRegionFromBounds, DEFAULT_CCD_REFERENCE_BANDWIDTH_NM, DEFAULT_PAIRED_CORRECTION,
  pairedSpectralRegion, uncalibratedReferenceBounds } from './vd2RoiMath';
import { AlignmentKinetics, AlignmentRegion, VD2AlignmentMagnets } from './components/VD2Alignment';
import { CARDS, guidedMeasurementActive, usesContinuousLamp } from "./PumpProbeVD2.API_BASE";
import { ParameterCard, directVd2Card } from "./PumpProbeVD2.API_BASE";
import { ROI_TOOLS } from "./PumpProbeVD2.API_BASE";
import { clamp } from "./PumpProbeVD2.API_BASE";
import { LutControl } from "./PumpProbeVD2.API_BASE";
import { roiBounds } from "./PumpProbeVD2.API_BASE";
import { roiColor } from "./PumpProbeVD2.API_BASE";
import { updateRoisFromBounds } from "./PumpProbeVD2.API_BASE";
import { RoiProfiles } from "./PumpProbeVD2.API_BASE";
import { Vd2PhaseProtocol } from "./PumpProbeVD2.API_BASE";
import { Vd2PhaseDialog } from "./PumpProbeVD2.API_BASE";
import { Vd2RepeatDialog } from "./PumpProbeVD2.API_BASE";
import { Vd2ErrorTray } from "./PumpProbeVD2.Vd2ErrorTray";

export function renderVd2Acquisition({
  measurementRate, setMeasurementRate, pairedCorrection, setPairedCorrection,
  pairedStopMode, setPairedStopMode,
  confirmShutters, setConfirmShutters,
  lampSwitch, confirmLampSwitch, cancelLampSwitch,
  showMaximum, setShowMaximum,
  state, preview, previewAvailable, errors, activeErrorId, previewError,
  setAlignmentAverage, setLiveAverageReadError, setPreviewEnabled, busy, liveStarting, activeTab,
  setActiveTab, calibration, calibrationUpdating, calibrationError, previewStream,
  alignmentRegion, setAlignmentRegion, alignmentMemoryError, imageRight, setImageRight,
  imageWidth, setImageWidth, dragPanel, setDragPanel, lutPalette, setLutPalette,
  lutRange, roiTool, setRoiTool, rois, setRois, roiMemoryError, linkRois, setLinkRois,
  selectedRoiId, setSelectedRoiId, drawingRoi, setDrawingRoi, protocol,
  protocolHardwareActive, protocolSaving, projectError, protocolSettings, project,
  serverWorkspace, preparedPhase, protocolStarting, repeatConflict, setRepeatConflict,
  alignmentMeasurements, previewPaused, previewCanvas, previewOverlay, loadPreview,
  previewTiming, previewFresh, previewStride, previewHz, cameraHz, alignment, alignmentContext,
  resizeImage, writeParameter, runCommand, refreshAll, updateProtocolSetting,
  startProtocolPhase, cancelPreparedPhase,
  prepareProtocolPhase, startProtocolPhaseImmediately, preparationRemaining,
  updateLutRange, autoscaleLut, previewPoint, beginRoi, updateRoi, completeRoi,
  removeRoi, values, alignmentControlsBlocked, acquisitionIdle, acquisitionReadError,
  acquisitionReadDeferred, awaitingCameraState, readIssues, statusClass,
  showPreviousError, showNextError, dismissError, clearErrors, copyError, updatePairedCapture,
}) {
  const liveTab = activeTab === 'live';
  const directTango = state?.readout_backend === 'tango';
  const pairedActive = Boolean(protocol?.paired?.active);
  const measurement = protocol?.paired_measurement;
  const guidedPaired = guidedMeasurementActive(measurement?.status) || measurement?.close_faraday;
  const pairedMode = pairedActive || guidedPaired || (protocol?.paired_available && (measurementRate === '10'
    || (measurementRate == null && directTango && state.values?.trigger_rate_hz === 10 && !state.coordinator?.dark_checkout)));
  const live = state?.acquisition_status === 'busy' && String(state?.acquisition_mode).toLowerCase() === 'live';
  const manualOutput = state?.coordinator && {
    disabled: busy || protocolHardwareActive || protocolStarting || Boolean(preparedPhase)
      || (state.coordinator.state === 'RUNNING' && !live),
    enableBlocked: !state.coordinator.prepared || state.coordinator.dark_checkout
      || (state.coordinator.state !== 'ON' && !live),
  };
  const flashLamp = state?.coordinator && {
    continuous: usesContinuousLamp(values.time_range),
    disabled: busy || protocolHardwareActive || protocolStarting || Boolean(preparedPhase),
    enableBlocked: Boolean(state.coordinator.dark_checkout),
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
    <button type="button" className="vd2-maximum-toggle" aria-pressed={showMaximum}
      onClick={() => setShowMaximum(current => !current)}>Show maximum value</button>
  );
  const setCaptureRate = async rate => (
    state.values?.trigger_rate_hz === rate || Boolean(await writeParameter('measurement_rate', rate))
  );
  const changeMeasurementRate = async (event) => {
    const rate = event.target.value;
    const previous = pairedMode ? '10' : '5';
    setMeasurementRate(rate);
    if (directTango && !(await setCaptureRate(Number(rate)))) setMeasurementRate(previous);
  };
  const startLive = async () => {
    if (directTango && values.streak_mode === 'Operate') {
      if (!(await setCaptureRate(pairedMode ? 10 : 5))) return;
      setConfirmShutters(true);
    } else {
      runCommand('StartLive');
    }
  };
  const { fixed, confirmedReference } = pairedCorrection;
  const calibrationKey = preview?.calibration_key;
  const referenceKey = directTango ? calibration?.reference_calibration_key : calibrationKey;
  const referenceContext = directTango && state?.coordinator?.prepared
    ? JSON.stringify([values.wavelength_nm, values.grating_index, values.time_range, values.delay_a, values.delay_e])
    : null;
  const liveRange = pairedMode && calibration ? pairedSpectralRegion(calibration, pairedCorrection, directTango) : null;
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
  const correctionBounds = pairedActive && !directTango ? fixed?.bounds : pairedRange.bounds;
  const displayedRows = pairedActive ? protocol.paired.band?.monitor_rows : pairedRange.referenceRows;
  const showCorrection = pairedMode && activeTab === 'acquisition' && preview;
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
  const startAlignment = () => {
    if (!directTango) return startLive();
    if (values.streak_mode === 'Operate') setConfirmShutters('alignment');
    else runCommand('StartAlignment');
  };
  const alignmentLiveControls = <>
    <button type="button" onClick={startAlignment} disabled={alignmentControlsBlocked || !acquisitionIdle}>
      {liveStarting ? 'Starting Live…' : 'Live'}
    </button>
    <button type="button" className="vd2-stop" onClick={() => runCommand('StopAcquisition')} disabled={alignmentControlsBlocked || acquisitionIdle}>Stop</button>
    {flashLamp && <VD2FlashLamp compact keepBulb {...flashLamp}
      enableBlocked={flashLamp.enableBlocked || !state.coordinator.prepared} />}
    {manualOutput && <VD2Dg645Output compact {...manualOutput}
      burstMode={values.delay_burst_mode} burstEnableBlocked={!live || values.streak_mode !== 'Operate'}
      burstBlocked={!state.coordinator.prepared || state.coordinator.dark_checkout}
      onBurst={enabled => writeParameter('alignment_burst', enabled)} />}
  </>;
  const framesPerHisControl = (
    <label><span>Frames / HIS</span><input aria-label="Frames / HIS" type="number" min="1" max="100000" step="1"
      value={protocolSettings.framesPerHis}
      disabled={!serverWorkspace.ready || busy || protocolStarting || Boolean(repeatConflict) || protocolHardwareActive}
      onChange={event => updateProtocolSetting('framesPerHis', event.target.value)} /></label>
  );
  return (
    <main className="vd2-page">
      <header className="vd2-header" aria-label="VD2 header">
        <div>
          <h1>Pump probe VD2</h1>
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
          <button type="button" onClick={refreshAll} disabled={busy || protocolHardwareActive}>Refresh</button>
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

      {state?.status && <div className="vd2-startup-error" role="alert">{state.status}</div>}
      {acquisitionReadError && (acquisitionReadDeferred
        ? <div className="vd2-read-deferred" role="status">Acquisition status check deferred: another VD2 operation is in progress.</div>
        : <div className="vd2-startup-error" role="alert">Acquisition status unavailable: {acquisitionReadError}</div>)}
      {state && !awaitingCameraState && !state.connected && (!directTango || !state.status) &&
        <div className="vd2-startup-error" role="alert">{directTango
          ? 'VD2 Tango coordinator is unavailable. Refresh to check the camera state.'
          : 'RemoteEx control link is disconnected. HPD-TA may still be running; its acquisition state is unknown. Reconnect before sending camera commands.'}</div>}
      <VD2ReadDiagnostics issues={readIssues} />
      {(alignmentMemoryError||roiMemoryError)&&<small role="alert">{alignmentMemoryError||roiMemoryError}</small>}

      <div className="vd2-tabs" role="tablist" aria-label="VD2 control views">
        <button type="button" role="tab" aria-selected={activeTab === 'acquisition'} className={activeTab === 'acquisition' ? 'is-active' : ''} onClick={() => setActiveTab('acquisition')}>Acquisition</button>
        <button type="button" role="tab" aria-selected={liveTab} className={liveTab ? 'is-active' : ''}
          onClick={() => {
            previewPaused.current = false;
            setPreviewEnabled(true);
            setActiveTab('live');
          }}>Live</button>
        <button type="button" role="tab" aria-selected={activeTab === 'hardware'} className={activeTab === 'hardware' ? 'is-active' : ''} onClick={() => setActiveTab('hardware')}>Hardware setup</button>
        <button type="button" role="tab" aria-selected={activeTab === 'delay-lines'} className={activeTab === 'delay-lines' ? 'is-active' : ''} onClick={() => setActiveTab('delay-lines')}>Delay Lines</button>
        <button type="button" role="tab" aria-selected={activeTab === 'pdu'} className={activeTab === 'pdu' ? 'is-active' : ''} onClick={() => setActiveTab('pdu')}>PDU</button>
        <button type="button" role="tab" aria-selected={activeTab === 'alignment'} className={activeTab === 'alignment' ? 'is-active' : ''} onClick={() => setActiveTab('alignment')}>Alignment</button>
        <a href="/pump-probe-vd2?readout=dcam">DCAM dark readout</a>
      </div>

      {hasVd2Preview(activeTab) && (
        <div className={liveTab ? 'vd2-live-workspace'
            : `vd2-acquisition-workspace ${imageRight ? 'is-image-right' : ''} ${activeTab === 'alignment' ? 'is-alignment' : ''}`}
          style={{ '--vd2-image-width': `${imageWidth}px` }}
          onDragOver={event => { if (dragPanel) event.preventDefault(); }}
          onDrop={event => { if (dragPanel) { event.preventDefault(); const box = event.currentTarget.getBoundingClientRect(); setImageRight(event.clientX > box.left + box.width / 2); setDragPanel(false); } }}>
          {liveTab ? <VD2LiveSettings values={values} onApply={writeParameter} live={live}
            directTango={directTango}
            flashLamp={flashLamp}
            manualOutput={manualOutput}
            legacyAverage={Boolean(state && !directTango)}
            disabled={alignmentControlsBlocked || (!acquisitionIdle && !live)}
            onAverageReadError={setLiveAverageReadError} />
            : <div className="vd2-acquisition-sidebar">
            {activeTab === 'alignment' ? <>
              <AlignmentRegion region={alignmentRegion} onChange={(key, value) => setAlignmentRegion(current => ({ ...current, [key]: value }))}
                calibrationUpdating={calibrationUpdating} calibrated={Boolean(calibration) && previewAvailable}
                calibrationError={previewStream === 'no_valid_image' ? '' : calibrationError || preview?.calibration_error || ''} />
              {state && !directTango
                ? <VD2LiveAverage onReadError={setLiveAverageReadError} onReadback={setAlignmentAverage} disabled={alignmentControlsBlocked}>
                  {alignmentLiveControls}
                </VD2LiveAverage>
                : <div className="vd2-live-average">{alignmentLiveControls}</div>}
              <VD2AlignmentMagnets measurements={alignmentMeasurements} live={state?.acquisition_status === 'busy' && String(state?.acquisition_mode).toLowerCase() === 'live'} />
            </> : <>
            {protocol?.paired_available && <label className="vd2-control-strip">
              <span>Measurement rate</span>
              <select value={pairedMode ? '10' : '5'} disabled={busy || protocolHardwareActive || Boolean(preparedPhase)}
                onChange={changeMeasurementRate}>
                <option value="5">5 Hz · separate ABS and BASE</option>
                <option value="10">10 Hz · paired ABS/BASE</option>
              </select>
            </label>}
            {!pairedMode && <section className="vd2-control-strip" aria-label="Acquisition controls">
              <div className="vd2-acquisition-actions">
                <button
                  type="button"
                  onClick={startLive}
                  disabled={busy || protocolHardwareActive || !state?.application_running || state?.remoteex_status === 'starting'}
                >
                  {liveStarting ? 'Starting Live…' : 'Live'}
                </button>
                <button type="button" onClick={() => runCommand('AcquireSingle')} disabled={busy || protocolHardwareActive}>Single</button>
                <button type="button" onClick={() => runCommand('Acquire')} disabled={busy || protocolHardwareActive}>Acquire</button>
                <button type="button" onClick={() => runCommand('StartSequence')} disabled={busy || protocolHardwareActive}>Sequence</button>
                <button type="button" className="vd2-stop" onClick={() => runCommand('StopAcquisition')} disabled={busy}>Stop</button>
              </div>
              {state && !directTango
                ? <VD2LiveAverage onReadError={setLiveAverageReadError} disabled={busy || !state.connected || !state.application_running || protocolHardwareActive}>
                  {framesPerHisControl}
                </VD2LiveAverage>
                : <div className="vd2-live-average">{framesPerHisControl}</div>}
            </section>}
            <Vd2PhaseProtocol
              pairedMode={pairedMode}
              showNoiseSource={!pairedMode || !directTango}
              triggerRate={directTango ? state.values?.trigger_rate_hz : 5}
              protocol={protocol}
              project={project}
              settings={protocolSettings}
              disabled={!serverWorkspace.ready || busy || protocolStarting || Boolean(repeatConflict) || !state?.application_running || state?.remoteex_status === 'busy'}
              settingsDisabled={!serverWorkspace.ready || busy || protocolStarting || Boolean(repeatConflict || preparedPhase)}
              serverWorkspace={serverWorkspace}
              onChange={updateProtocolSetting}
              onPhaseClick={prepareProtocolPhase}
              onPhaseDoubleClick={startProtocolPhaseImmediately}
              flashLamp={flashLamp && <VD2FlashLamp compact {...flashLamp}
                enableBlocked={flashLamp.enableBlocked || !state.coordinator.prepared} />}
              sampleHolder={<VD2SampleHolder disabled={busy || protocolStarting || protocolHardwareActive} />}
            />
            {pairedMode && <VD2PairedCapture available={protocol?.paired_available} run={protocol?.paired} settings={protocolSettings}
              directTango={directTango} mode={pairedStopMode} onModeChange={setPairedStopMode}
              protocol={protocol} onBruit={() => prepareProtocolPhase('BRUIT')}
              onBruitFrames={value => updateProtocolSetting('framesPerHis', value)}
              disabled={!serverWorkspace.ready || busy || protocolStarting || protocolHardwareActive || Boolean(preparedPhase)}
              cameraIdle={acquisitionIdle} live={live} liveStarting={liveStarting} liveBlocked={alignmentControlsBlocked} flashLamp={flashLamp}
              onLive={() => live ? runCommand('StopAcquisition') : startLive()}
              correction={pairedCorrection} correctionRange={pairedRange} correctionFixed={correctionFixed}
              referenceConfirmed={referenceConfirmed}
              referenceCalibrationKey={referenceConfirmed ? confirmedReference.key : null}
              onResetReference={() => setPairedCorrection(DEFAULT_PAIRED_CORRECTION)}
              onInvalidateReference={() => setPairedCorrection(current => ({ ...current, confirmedReference: null }))}
              canFixCorrection={canFixCorrection} canConfirmReference={canConfirmReference}
              onChangeCorrection={(key, value) => setPairedCorrection(current => ({
                ...current, [key]: value, ...(directTango ? { confirmedReference: null }
                  : { [key === 'monitorRows' ? 'confirmedReference' : 'fixed']: null }),
              }))}
              onFixCorrection={fixCorrection} onConfirmReference={confirmReference}
              roi={rois.find(roi => roi.id === selectedRoiId)} preview={preview} onUpdate={updatePairedCapture}
              onStop={() => runCommand('StopAcquisition')} />}
            {projectError && <p role="alert" className="vd2-stage-error">{projectError}</p>}
            <section className="vd2-roi-analysis" aria-label="ROI analysis">
              <aside className="vd2-roi-list">
                <header><strong>Regions</strong><span>{rois.length}</span></header>
                <label className="vd2-roi-link"><input type="checkbox" checked={linkRois} onChange={event => setLinkRois(event.target.checked)} />Move together</label>
                {rois.length === 0 && <p>No regions</p>}
                {rois.map((roi, index) => {
                  const definition = ROI_TOOLS[roi.type];
                  return (
                    <div className={`vd2-roi-row ${roi.id === selectedRoiId ? 'is-selected' : ''}`} key={roi.id}>
                      <button type="button" className="vd2-roi-select" onClick={() => setSelectedRoiId(roi.id)}>
                        <i style={{ background: roiColor(index) }} />
                        <span>{index + 1}. {definition.label}</span>
                      </button>
                      <button type="button" className="vd2-roi-remove" title={`Remove ROI ${index + 1}`} aria-label={`Remove ROI ${index + 1}`} onClick={() => removeRoi(roi.id)}>×</button>
                    </div>
                  );
                })}
              </aside>
              <RoiProfiles preview={preview} rois={rois} selectedId={selectedRoiId} onSelect={setSelectedRoiId} />
            </section>
            </>}
          </div>}

        {!liveTab && <div className="vd2-panel-splitter" role="separator" aria-label="Resize live image" aria-orientation="vertical" tabIndex="0"
          aria-valuemin="320" aria-valuemax="760" aria-valuenow={imageWidth} onPointerDown={resizeImage}
          onKeyDown={event => { if (['ArrowLeft', 'ArrowRight'].includes(event.key)) { event.preventDefault(); setImageWidth(clamp(imageWidth + (event.key === 'ArrowRight' ? 20 : -20) * (imageRight ? -1 : 1), 320, 760)); } }} />}
        <div className="vd2-image-column">
        <section className="vd2-preview" aria-label="Live streak-camera preview">
          <LutControl
            palette={lutPalette}
            range={lutRange}
            preview={preview}
            onPaletteChange={setLutPalette}
            onRangeChange={updateLutRange}
            onAutoscale={autoscaleLut}
          />
          <header>
            <div>
              {liveTab ? <h2>Live image</h2>
                : <h2 draggable onDragStart={() => setDragPanel(true)} onDragEnd={() => setDragPanel(false)}
                  title="Drag image panel to either side">↔ Live image</h2>}
            </div>
            <div className="vd2-preview-meta">
              <span>{preview ? `${preview.width} x ${preview.height}` : 'Waiting for frame'}</span>
              <span role={liveStarting ? 'status' : undefined}>{liveStarting ? 'Starting camera…'
                : live && state.coordinator?.phase === 'waiting_for_trigger' && !previewFresh ? 'Waiting for a trigger'
                : previewStream === 'no_valid_image' ? (preview ? 'No current image · Previous frame' : 'Waiting for first frame')
                : protocolSaving ? protocol.status
                  : preview && previewStream === 'acquiring' && !previewFresh ? 'Waiting for a new frame'
                    : state?.acquisition_status === 'busy' || previewStream === 'acquiring' ? 'Acquiring' : 'Last frame'}</span>
              {directTango && live && previewFresh && cameraHz != null &&
                <span title="Measured from DCAM frame numbers and camera timestamps">Camera {cameraHz.toFixed(1)} Hz</span>}
              {preview && (directTango && Number.isInteger(preview.peak_counts)
                ? <span>Peak {preview.peak_counts} counts</span>
                : <span>{preview.minimum} - {preview.maximum}</span>)}
              <button type="button" onClick={() => { previewPaused.current = false; setPreviewEnabled(true); loadPreview(); }} disabled={busy}>Refresh frame</button>
              {liveTab ? <div className="vd2-live-actions" role="group" aria-label="Live controls">
                <button type="button" className={live ? 'is-live' : ''} aria-pressed={live}
                  disabled={alignmentControlsBlocked || !acquisitionIdle}
                  onClick={startLive}>{liveStarting ? 'Starting Live…' : 'Live On'}</button>
                <button type="button" className="vd2-stop" disabled={alignmentControlsBlocked || !live}
                  onClick={() => runCommand('StopAcquisition')}>Live Off</button>
                {maximumToggle}
              </div> : <button type="button" onClick={() => setImageRight(current => !current)}
                aria-label="Swap image and controls" title="Move image to the other side">↔</button>}
            </div>
          </header>
          {previewError && <div className="vd2-preview-error" role="alert">{previewError}</div>}
          {!previewError && previewStream === 'no_valid_image' && <div className="vd2-preview-status" role="status">
            {state?.acquisition_status === 'busy' ? 'Waiting for a camera image.' : 'No image available yet. Start Live or acquire a frame.'}
          </div>}
          {activeTab === 'acquisition' && <div className="vd2-roi-tools" aria-label="ROI tools">
            <span>ROI integration</span>
            {Object.entries(ROI_TOOLS).map(([tool, definition]) => (
              <button
                type="button"
                key={tool}
                className={roiTool === tool ? 'is-active' : ''}
                onClick={() => setRoiTool(tool)}
                title={`${definition.profile} ROI`}
              >
                {definition.label}
              </button>
            ))}
            <span className="vd2-roi-hint">Drag on image. Select an ROI to view its profile.</span>
            <button type="button" className="vd2-roi-clear" onClick={() => { setRois([]); setSelectedRoiId(null); }} disabled={!rois.length}>Clear</button>
            {maximumToggle}
          </div>}
          <div className="vd2-preview-canvas-wrap">
            <div className="vd2-image-stage">
              <canvas ref={previewCanvas} className="vd2-preview-canvas" />
              {showMaximum && live && <span className="vd2-live-maximum" role="img"
                aria-label={maximum === null ? 'Maximum detector counts unavailable' : `Maximum detector counts ${maximum}`}>
                {maximum ?? '—'}
              </span>}
              <FrameDisplayRate hz={previewStride > 1 && !previewFresh ? 0 : previewHz} />
              {preview && !liveTab && (
                <svg
                  ref={previewOverlay}
                  className="vd2-roi-overlay"
                  viewBox={`0 0 ${preview.width} ${preview.height}`}
                  onPointerDown={activeTab === 'acquisition' ? beginRoi : undefined}
                  onPointerMove={activeTab === 'acquisition' ? updateRoi : undefined}
                  onPointerUp={activeTab === 'acquisition' ? completeRoi : undefined}
                  onPointerCancel={() => setDrawingRoi(null)}
                >
                  {showCorrection && directTango && referenceBounds
                    && (canReview && !referenceGuide && !referenceConfirmed && !protocolHardwareActive && !busy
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
                  {(activeTab === 'acquisition' ? [...rois, ...(drawingRoi ? [{ ...drawingRoi, id: 'drawing' }] : [])] : []).map((roi, index) => {
                    const bounds = roiBounds(roi, preview.width, preview.height);
                    const definition = ROI_TOOLS[roi.type];
                    const selected = roi.id === selectedRoiId;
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
            </div>
          </div>
        </section>
        {activeTab === 'alignment' && <AlignmentKinetics geometry={alignment} region={alignmentRegion} context={alignmentContext}
          frameId={preview?.received_at} fresh={previewFresh}
          freshnessMessage={previewError || previewTiming.reason} measurements={alignmentMeasurements} />}
        </div>
        </div>
      )}

      {activeTab === 'hardware' && (
        <>
          <div className="vd2-hardware-actions">
            <button
              type="button"
              onClick={directTango ? refreshAll : () => runCommand('RefreshStatus')}
              disabled={busy || !state?.application_running || state?.remoteex_status === 'busy'}
            >
              Read hardware
            </button>
            <VD2ArduinoStatus />
          </div>
          <section className="vd2-grid" aria-label="Hardware setup">
            {CARDS.map((card) => (
              <ParameterCard card={directTango ? directVd2Card(card, values, live) : card}
                values={values}
                onApply={writeParameter} busy={busy || protocolHardwareActive} key={card.title}>
                {card.tone === 'timing' && <>
                  {manualOutput && <VD2Dg645Output {...manualOutput} />}
                  {flashLamp && <VD2FlashLamp {...flashLamp} />}
                  {directTango && <div className="vd2-control-strip">
                    <button type="button" disabled={alignmentControlsBlocked || !timingReady}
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
          </section>
        </>
      )}
      {activeTab === 'delay-lines' && (
        <section className="vd2-delay-lines" aria-label="VD2 delay lines">
          <h2>Delay Lines</h2>
          <VD2TranslationStages showHeading={false} />
        </section>
      )}
      {activeTab === 'pdu' && <VD2PDUControl />}
      <Vd2PhaseDialog
        prepared={preparedPhase}
        remaining={preparationRemaining}
        starting={protocolStarting}
        automaticBruit={directTango && !flashLamp?.continuous}
        onCancel={cancelPreparedPhase}
        onStart={startProtocolPhase}
      />
      {confirmShutters && <div className="vd2-modal-backdrop">
        <section role="dialog" aria-modal="true" aria-label="Open shutters for Live" className="vd2-phase-dialog"
          onKeyDown={event => { if (event.key === 'Escape') setConfirmShutters(false); }}>
          <h2>Open shutters for Live?</h2>
          <p>Confirm it is safe to expose the streak camera before opening both shutters.</p>
          <footer>
            <button type="button" autoFocus onClick={() => setConfirmShutters(false)}>Cancel</button>
            <button type="button" disabled={alignmentControlsBlocked || !acquisitionIdle || values.streak_mode !== 'Operate'}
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
            <button type="button" autoFocus disabled={busy} onClick={cancelLampSwitch}>
              {lampSwitch.step === 'deactivate' ? 'Cancel' : 'Later'}
            </button>
            <button type="button" disabled={busy || protocolHardwareActive} onClick={confirmLampSwitch}>
              {lampSwitch.step === 'deactivate' ? 'Deactivate and change range' : 'Move mirror'}
            </button>
          </footer>
        </section>
      </div>}
      <Vd2RepeatDialog conflict={repeatConflict} starting={protocolStarting} onCancel={()=>setRepeatConflict(null)}
        onChoose={choice=>startProtocolPhase(repeatConflict.body.phase,{body:repeatConflict.body,choice})} />
    </main>
  );
}
