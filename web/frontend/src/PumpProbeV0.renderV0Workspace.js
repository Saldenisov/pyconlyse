import MovableMonitor from './pump-probe-v0/MovableMonitor';
import CurrentMonitor from './pump-probe-v0/CurrentMonitor';
import RecordingBrowser from './pump-probe-v0/RecordingBrowser';
import AlignmentPanel from './pump-probe-v0/AlignmentPanel';
import V0AlignmentTabs from './pump-probe-v0/V0AlignmentTabs';
import AlignmentOdPanel from './pump-probe-v0/AlignmentOdPanel';
import AlignmentSampleStage from './pump-probe-v0/AlignmentSampleStage';
import MeasurementChecklist, { destinationChecks } from './operator-help/MeasurementChecklist';
import HelpLink from './operator-help/HelpLink';
import QualityFilterControls, { qualityThreshold } from './pump-probe-v0/QualityFilterControls';
import { phaseSpectra } from './pump-probe-v0/phaseSpectra';
import { acquisitionWavelengthLayout } from './pump-probe-v0/acquisitionWavelength';
import V0HardwareControls from './pump-probe-v0/V0HardwareControls';
import VD2FolderPicker from './components/VD2FolderPicker';
import PumpProbeHelp from './components/PumpProbeHelp';
import TreatmentPanel from './pump-probe-v0/TreatmentPanel';
import DerivedSourcePanel from './pump-probe-v0/DerivedSourcePanel';
import { PlotPanel, SampleStageControl, DeviceConfigModal, PlotlyChart, HeatmapSelectorChart, StageControl, SettingsPanel } from './pump-probe-v0/components';

function readableAlignmentPlot(layout) {
  const axis = (value) => ({
    ...value, tickfont: { ...value?.tickfont, size: 13 }, automargin: true,
    title: { ...value?.title, font: { ...value?.title?.font, size: 14 } },
  });
  return {
    ...layout,
    font: { ...layout.font, size: 13 },
    margin: { ...layout.margin, l: 56, b: 45, t: 34 },
    legend: { ...layout.legend, font: { size: 12 }, y: 1.05 },
    xaxis: axis(layout.xaxis),
    yaxis: axis(layout.yaxis),
  };
}

export function renderV0Workspace({
  activeTab, setActiveTab, hardwareConfigReady, preparationJob,
  settings, deviceConfig, setDeviceConfig, deviceConfigKey,
  setDeviceConfigKey, samplePositionsMm, setSamplePositionsMm, backendState,
  setBackendState, backendError, configurationError, actionError, runBusy,
  tangoRunPreview, delayImportError, setLocalIndex, stepPs, setStepPs, zeroMm, setZeroMm,
  setLocalElectronState, setLocalFaradayClosed, setSelectedWavelengthRange,
  setSelectedDelayRange, setPlotRevision, hardwareInitStatus,
  hardwareInitLoading, sampleName, setSampleName, dataTopPath, dataFolderName,
  setDataFolderName, selectRunFolder, dataLoading, dataError,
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
}) {
  const tangoMode = activeControlMode === 'tango';
  const qualityAvailable = backendState?.reference_quality_filter_supported === true;
  const qualityControlProps = {
    settings: qualityFilter, onChange: setQualityFilter, available: qualityAvailable,
    disabled: running || runBusy || !tangoMode || !qualityAvailable,
  };
  const phaseStatus = backendState?.spectra?.phase_status;
  const selectOdSource = (owner) => {
    odDisplayEpochRef.current += 1;
    setTreatmentOpen(false);
    setOdDisplayOwner(owner);
    if (owner === 'live') setSpectraViewMode('current');
    setSelectedWavelengthRange(null);
    setSelectedDelayRange(null);
    setPlotRevision((value) => value + 1);
  };
  const liveTangoAlignment = tangoMode && realTime && !running;
  const useCurrentCycle = tangoMode && !(spectraViewMode === 'raw' && visibleRawDataset?.channels?.length);
  const cycleSpectra = useCurrentCycle && !backendState?.andor_error ? backendState?.spectra : null;
  const acquisitionSpectra = phaseSpectra(backendState?.wavelengths, cycleSpectra, false);
  const alignmentSpectra = activeTab === 'alignment'
    ? phaseSpectra(backendState?.wavelengths, cycleSpectra, true) : null;
  const showEmptyAcquisition = useCurrentCycle && (realTime || running) && !acquisitionSpectra;
  const currentMonitorProps = {
    qualityWavelengths: backendState?.wavelengths,
    qualitySpectra: spectraViewMode === 'current' && (running || realTime) ? cycleSpectra : null,
    spectraTitle,
    spectraData: acquisitionSpectra || (showEmptyAcquisition ? [] : spectraData),
    spectraLayout: acquisitionWavelengthLayout(acquisitionSpectra
      ? { ...spectraLayout, yaxis: { ...spectraLayout.yaxis, title: { text: 'Dark-corrected counts' } } }
      : spectraLayout),
    spectraStatus: showEmptyAcquisition
      ? (backendState?.andor_error ? 'Camera readout unavailable'
        : backendState?.spectra?.phase_status || 'Waiting for dark, base and signal frames')
      : undefined,
    odSpectrumData: acquisitionCurrentOd,
    odSpectrumLayout: acquisitionOdLayout,
    chartConfig, plotInteractionProps, spectraViewMode,
    onSpectraViewChange: setSpectraViewMode, hasRaw: Boolean(visibleRawDataset?.channels?.length),
    realTime, realTimeAvailable: Boolean(backendState), onToggleRealTime: () => postAndRefresh('/realtime', { enabled: !realTime }),
  };
  const motion = backendState?.tango_motion;
  const usingTangoStage = activeControlMode === 'tango';
  const axisState = String(motion?.sample_stage_state || '').split('.').pop();
  const sampleMoving = usingTangoStage
    ? axisState === 'MOVING' || (axisState === 'None' && Boolean(backendState?.sample_stage_moving))
    : Math.abs(sampleDisplayPositionMm - sampleDisplayTargetMm) > 0.0005;
  const sampleAvailable = !running && !runBusy && (!usingTangoStage || (
    backendState?.control_mode === 'tango' && !backendError && !backendState.hardware_error
      && motion?.sample_stage_axis > 0 && motion.sample_stage_axis !== motion.delay_line_axis
      && (motion.sample_stage_readback_valid ?? Number.isFinite(backendState.sample_position_mm))
      && ['ON', 'MOVING', 'None'].includes(axisState)
  ));
  const delayState = String(motion?.delay_line_state || '').split('.').pop();
  const delayMoving = usingTangoStage
    ? delayState === 'MOVING' || (delayState === 'None' && Boolean(backendState?.stage_moving))
    : Boolean(backendState?.stage_moving);
  const delayAvailable = !running && !runBusy && (!usingTangoStage || (
    backendState?.control_mode === 'tango' && !backendError && !backendState.hardware_error
      && motion?.delay_line_axis > 0 && motion.sample_stage_axis !== motion.delay_line_axis
      && Number.isFinite(backendState.position_mm) && ['ON', 'None'].includes(delayState)
  ));
  const sampleOriginKey = usingTangoStage
    ? `${backendState?.hardware_config?.owis_aggregator_device}/${motion?.sample_stage_axis}`
    : 'emulator';
  const ready = Boolean(hardwareInitStatus?.success && preparationJob?.status !== 'running' && !backendState?.hardware_error);
  const readinessLabel = preparationJob?.status === 'running' ? 'Preparing' : ready ? 'Ready' : 'Readiness not confirmed';
  const runControls = (
    <div className="pp-run-controls pp-scan-run-controls">
      <label className="pp-dark-checkout" data-help="Run a dark readout test to check the detector without measuring absorption.">
        <input type="checkbox" checked={diagnosticDark} disabled={running || runBusy}
          onChange={event => setDiagnosticDark(event.target.checked)} />Dark test
      </label>
      <button
        type="button"
        className={'pp-start-scan'+(running?' is-recording':'')}
        data-help={running ? 'Stop the scan and close the current recording.' : 'Run the configured delay scan and save it under the selected folder and sample name.'}
        disabled={!hardwareConfigReady || runBusy || backendState?.run?.status === 'stopping'}
        onClick={() => handleRun('new')}
      >
        {runBusy ? 'Preparing...' : running ? 'Stop' : backendState?.run?.status === 'stopping' ? 'Stopping...' : 'Start'}
      </button>
      {realZeroControl}
      {!running && backendState?.run?.resume_available && (
        <button type="button" data-help="Resume the interrupted scan. Verify the sample, scan plan and completed points first." disabled={!hardwareConfigReady || runBusy} onClick={() => handleRun('continue')}>Continue</button>
      )}
      {(running || backendState?.run?.resume_available) && (
        <button type="button" data-help="Cancel the current run. Use Continue to resume an interrupted scan instead." onClick={() => postAndRefresh('/run', { running: false, run_action: 'cancel' })}>Cancel run</button>
      )}
      <button
        type="button"
        className={faradayClosed ? 'pp-action-ok' : 'pp-action-warn'}
        data-help="This control requests a physical change of Faraday position. Verify the actual position independently."
        onClick={() => {
          const nextClosed = !faradayClosed;
          setLocalFaradayClosed(nextClosed);
          setLocalElectronState(nextClosed ? 'OFF' : 'ON');
          postAndRefresh('/faraday', { closed: nextClosed });
        }}
      >
        Faraday {faradayClosed ? 'closed' : 'open'}
      </button>
      <button type="button" data-help="Request a physical move of the crystal." onClick={() => postAndRefresh('/crystal/move')}>
        Move Crystal
      </button>
      <button
        type="button"
        data-help="Reset the scan position index and request a controller reset."
        onClick={() => {
          setLocalIndex(0);
          setLocalElectronState('OFF');
          postAndRefresh('/reset');
        }}
      >
        Reset
      </button>
    </div>
  );
  return (
    <PumpProbeHelp className="pp-page">
      <div className="pp-topbar"><header className="pp-header">
        <div>
          <h1><button type="button" className={`pp-readiness-title ${ready ? 'is-ready' : 'is-not-ready'}`}
            aria-label={`V0 Pump-Probe hardware status: ${readinessLabel}`} aria-controls="pp-view-hardware"
            data-help={`${readinessLabel}. Open Hardware to check the individual instruments.`}
            onClick={() => setActiveTab('hardware')}>V0 Pump-Probe</button></h1>
          <div className="pp-subtitle">DLIII-V0 / Andor CCD / pulse radiolysis</div>
        </div>
      </header>

      <nav className="pp-view-tabs" role="tablist" aria-label="V0 views">
        {[['acquisition', 'Acquisition', 'Set up the delay scan and view the recordings.'],
          ['alignment', 'Alignment', 'Inspect the current optical density and align the electron and laser beams.'],
          ['hardware', 'Hardware', 'Inspect and control instruments, timing, and power.'],
          ['combine', 'Combine files', 'This view is currently unavailable.']]
          .map(([id, label, help]) => <button type="button" role="tab" id={`pp-tab-${id}`} key={id} data-help={help}
            aria-selected={activeTab === id} aria-controls={`pp-view-${id}`} disabled={id === 'combine'}
            onClick={() => setActiveTab(id)}>{label}</button>)}
      </nav></div>

      {activeTab === 'acquisition' && <section className="pp-status-strip">
        <div><span>control</span>{activeControlMode}</div>
        <div><span>delay</span>{(delays[activeCurrentIndex] || 0).toFixed(2)} ps</div>
        <div><span>position</span>{positionMm.toFixed(3)} mm</div>
        <div><span>state</span>electrons {electronState}</div>
        <div><span>point</span>{activeCurrentIndex + 1} / {delays.length}</div>
        <div><span>pulses</span>{backendState?.total_pulses ?? 0} @ {backendState?.accelerator_hz ?? 5} Hz</div>
        <div>
          <span>spectrometer</span>
          {backendState?.spectrometer_frames ?? 0} @ {backendState?.spectrometer_hz ?? 15} Hz
          / burst {backendState?.spectrometer_burst ?? 3}
        </div>
        <div className="pp-counter-status" title={daqCounter.error || undefined}>
          <span>ELYSE counter</span>
          <i className={`pp-counter-led ${daqCounter.rateHz > 0 ? 'pp-counter-led-active' : ''}`} />
          {daqCounter.error ? 'Unavailable' : `${daqCounter.value ?? '—'} @ ${daqCounter.rateHz?.toFixed(2) ?? '—'} Hz`}
        </div>
        <div><span>run</span>{backendState?.run?.status || 'idle'}</div>
      </section>}
      {[...new Set([configurationError, actionError, backendError].filter(Boolean))].map((message) => (
        <div className="pp-api-error" role="alert" key={message}>{message}<HelpLink area="v0" message={message} /></div>
      ))}
      {delayImportError ? <div className="pp-api-error" role="alert">{delayImportError}<HelpLink topic="v0-scan-check" /></div> : null}
      {backendState?.hardware_error ? <div className="pp-api-error">{backendState.hardware_error}<HelpLink area="v0" message={backendState.hardware_error} fallback="v0-hardware" /></div> : null}
      {activeControlMode === 'tango' && tangoRunPreview ? (
        <div className="pp-run-profile" role="status">
          RAW: track 1 → I, track 2 → II; BG_level = {tangoRunPreview.plan?.profile?.background_level};
          {' '}{tangoRunPreview.diagnostic_dark ? 'Dark diagnostic · sequential test phases · OD not a physical absorption measurement' : tangoRunPreview.commissioned ? 'profile verified' : 'profile requires verification'}.
          {' '}Rejected cycles: {backendState?.run?.rejected_cycles || 0}.
          {tangoRunPreview.plan?.profile?.reference_quality && (
            <> Quality rejected: {backendState?.run?.quality_rejected_cycles || 0} ·
              limit {tangoRunPreview.plan.profile.reference_quality.max_mod} mOD.</>
          )}
        </div>
      ) : null}
      <div role="tabpanel" id="pp-view-hardware" aria-labelledby="pp-tab-hardware" hidden={activeTab !== 'hardware'}>
        {activeTab === 'hardware' && <V0HardwareControls config={backendState?.hardware_config} realTime={realTime}
          stopRealTime={async () => {
            if (!await postAndRefresh('/realtime', { enabled: false })) throw new Error('Could not pause V0 live preview');
          }}
          disabled={running || runBusy || backendState?.run?.status === 'stopping' || preparationJob?.status === 'running'} />}
      {preparationJob?.status === 'running' && <div className="pp-preparation-progress" role="status">{preparationJob.phase}</div>}
      {hardwareInitStatus && preparationJob?.status !== 'running' ? (
        <details className={`pp-hw-init ${hardwareInitStatus.success ? 'pp-hw-init-ok' : 'pp-hw-init-fail'}`}>
          <summary data-help="Review the individual equipment checks and reported faults.">{hardwareInitStatus.success ? 'V0 ready' : `V0 preparation incomplete · ${failedHardwareChecks.length} issues`}</summary>
          <div className="pp-hw-init-head">
            <strong>{hardwareInitStatus.message || (hardwareInitStatus.success ? 'Hardware initialized' : 'Hardware initialization failed')}</strong>
            <span>{failedHardwareChecks.length ? `${failedHardwareChecks.length} problem(s)` : 'all checks OK'}</span>
            {!hardwareInitStatus.success ? (
              <button data-help="Retry V0 hardware initialization. This can change equipment state."
                type="button" disabled={hardwareInitLoading} onClick={() => runHardwareInitialization(true)}>
                Resolve automatically
              </button>
            ) : null}
          </div>
          <div className="pp-hw-init-list">
            {hardwareChecks.map((check) => (
              <div key={`${check.label}-${check.device || check.axis || check.output_id || ''}`} className={check.ok ? 'pp-hw-check-ok' : 'pp-hw-check-fail'}>
                <b>{check.ok ? 'OK' : 'ERR'}</b>
                <span>{check.label}</span>
                <small>{check.detail}{!check.ok && <HelpLink area="v0" message={check.label + ' ' + check.detail} fallback="v0-hardware" />}</small>
              </div>
            ))}
          </div>
          {hardwareInitStatus.recommendation ? <p>{hardwareInitStatus.recommendation}</p> : null}
        </details>
      ) : null}
      </div>
      <div role="tabpanel" id="pp-view-acquisition" aria-labelledby="pp-tab-acquisition" hidden={activeTab !== 'acquisition'}>
      <section className="pp-layout pp-acquisition-workspace">
        <aside className="pp-run-desk" aria-label="Measurement and scan">
          <section className="pp-measurement" aria-label="Measurement">
            <h2>Measurement</h2>
            <div className="pp-destination">
              <div><span>Everest folder</span>
                <VD2FolderPicker experiment="v0" value={dataFolderName} onChange={setDataFolderName}
                  onChoose={selectRunFolder} disabled={running || runBusy} />
              </div>
              <label>Sample name
                <input type="text" value={sampleName} onChange={event => setSampleName(event.target.value)}
                  data-help="Name the sample for these saved measurements."
                  placeholder="Sample name" aria-label="Sample name" disabled={running || runBusy} />
              </label>
            </div>
            <SampleStageControl
              folder={dataFolderName || dataTopPath} available={sampleAvailable} moving={sampleMoving}
              sampleName={sampleName} onSelectName={setSampleName} locked={running || runBusy}
              positionMm={sampleDisplayPositionMm}
              targetMm={sampleDisplayTargetMm}
              positions={samplePositionsMm}
              onMove={moveSampleStage}
              onStop={stopSampleStage}
              onMarkerMove={setSampleMarker}
              onOpenConfig={setDeviceConfigKey}
            />
            {activeTab === 'acquisition' && !running && <MeasurementChecklist
              mode={diagnosticDark ? 'V0 · dark checkout' : 'V0 · new scan'} checks={[
                ...destinationChecks(dataFolderName, sampleName, 'v0-folder-check'),
                { label: 'Hardware', issue: (!ready || !hardwareConfigReady || runBusy || !tangoMode ||
                    backendState?.control_mode !== 'tango' || backendError) && 'Check preparation and Tango status.',
                  value: 'Preparation reported ready', topic: 'v0-hardware' },
                { label: 'Stages', issue: (sampleMoving || delayMoving || !sampleAvailable || !delayAvailable || !tangoMode)
                    && 'Check both positions and wait for motion to finish.',
                  value: 'Position readbacks available', topic: 'v0-owis' },
                { label: 'Delays', issue: (delayImportError || !delayStats.pointCount || delayStats.pointCount !== delays.length)
                    && 'Review the delay points and any import error.',
                  value: delayStats.pointCount + ' points', topic: 'v0-scan-check' },
                { label: 'Pulses per point', issue: (!Number.isInteger(settings.pulsesPerPoint) || settings.pulsesPerPoint < 1)
                    && 'Use a positive whole number.', value: settings.pulsesPerPoint, topic: 'v0-scan-check' },
                qualityFilter?.enabled && { label: 'Quality filter', issue: diagnosticDark ? 'Disable filtering for a dark checkout.'
                    : !qualityAvailable ? 'Check filter availability.'
                    : qualityThreshold(qualityFilter) === null && 'Choose a threshold above 0 and up to 1000 mOD.',
                  value: qualityFilter.maxMod + ' mOD', topic: 'v0-scan-check' },
              ]}>
              Check the sample position, Real Zero and the full travel range. Continue uses the settings saved with the interrupted scan.
            </MeasurementChecklist>}
          </section>
          {activeTab === 'acquisition' && <SettingsPanel
            runControls={runControls}
            qualityControls={<QualityFilterControls {...qualityControlProps} />}
            settings={settings}
            hardwareConnected={Boolean(backendState)}
            onSettingChange={handleSettingChange}
            delayStats={delayStats}
            delayPreviewData={delayPreviewData}
            delayPreviewLayout={delayPreviewLayout}
            delayPreviewConfig={delayPreviewConfig}
            onDelayPointsLoad={handleDelayPointsLoad}
            onConfigLoad={handleConfigLoad}
            onConfigSave={handleConfigSave}
          />}
        </aside>
        {activeTab === 'acquisition' && <MovableMonitor>
          <CurrentMonitor {...currentMonitorProps} />
        </MovableMonitor>}

        {activeTab === 'acquisition' && <RecordingBrowser
          project={dataTopPath} run={backendState?.run} liveSelected={!fileOdLoaded}
          selectedPath={fileOdLoaded ? loadedOdDataset?.path : ''} onLive={() => selectOdSource('live')}
          onOpen={path => loadDataFile(path, { fromRecordings: true })} opening={dataLoading} openError={dataError}
          sound={completionSound} onContinue={path => handleRun('continue', path)}
          summaryDisabled={running || runBusy}
          continueDisabled={!hardwareConfigReady || running || runBusy}
        />}

        <div className="pp-center-grid">
          <PlotPanel title={`OD heatmap · ${fileOdLoaded ? currentOdSource : 'Live'}`} className="pp-panel-fill pp-heatmap-panel" headerDetails={(
            <div className="pp-heatmap-ranges">
              <div><span>wavelength range</span>{selectedWavelengthLabel}</div>
              <div><span>delay range</span>{selectedDelayLabel}</div>
              <button data-help="Clear the selected wavelength and delay ranges on the OD heatmap."
                type="button"
                onClick={() => {
                  setSelectedWavelengthRange(null);
                  setSelectedDelayRange(null);
                  setPlotRevision((value) => value + 1);
                }}
              >
                Clear ranges
              </button>
            </div>
          )} actions={(
            <div className="pp-panel-toggle">
              {['live', 'file'].map((owner) => (
                <button key={owner} type="button"
                  data-help={owner === 'live' ? 'Follow incoming OD data in the heatmap and traces.'
                    : loadedOdDataset ? 'Inspect the selected recording while acquisition continues.' : 'Select a saved recording to inspect its OD map.'}
                  aria-pressed={odDisplayOwner === owner}
                  className={odDisplayOwner === owner ? 'pp-panel-toggle-active' : ''}
                  disabled={owner === 'file' && !loadedOdDataset}
                  onClick={() => selectOdSource(owner)}>
                  {owner === 'live' ? 'Live OD' : 'File OD'}
                </button>
              ))}
              <button type="button" className="pp-icon-button" disabled={!fileOdLoaded || !sourceOdDataset}
                data-help={fileOdLoaded && sourceOdDataset ? 'Review corrections for the selected file.' : 'Open a recording and select File OD to review corrections.'}
                onClick={() => setTreatmentOpen(true)}>Corrections</button>
            </div>
          )}>
            <HeatmapSelectorChart
              className="pp-plot pp-plot-heatmap"
              data={heatmapData}
              layout={heatmapLayout}
              config={heatmapConfig}
              wavelengthRange={activeWavelengthRange}
              delayRange={activeDelayRange}
              onRangesChange={(nextWavelengthRange, nextDelayRange) => {
                setSelectedWavelengthRange(nextWavelengthRange);
                setSelectedDelayRange(nextDelayRange);
              }}
              {...plotInteractionProps}
            />
          </PlotPanel>

          <PlotPanel title="Kinetics" className="pp-panel-fill">
            <PlotlyChart
              className="pp-plot pp-plot-kinetics"
              data={kineticsData}
              layout={kineticsLayout}
              config={chartConfig}
              {...plotInteractionProps}
            />
            <div className="pp-kinetics-floating-actions">
              <div className="pp-kinetics-actions">
                <button
                  type="button"
                  className="pp-icon-button"
                  title={`Add kinetics: ${selectedWavelengthLabel}`}
                  onClick={addKineticTrace}
                >
                  + Kinetic
                </button>
                {savedKinetics.length ? (
                  <button
                    type="button"
                    className="pp-icon-button"
                    title="Clear saved kinetics"
                    onClick={() => setSavedKinetics([])}
                  >
                    Clear
                  </button>
                ) : null}
                <div className="pp-kinetic-chip-row">
                  {savedKinetics.map((trace) => (
                    <button
                      key={trace.id}
                      type="button"
                      className="pp-kinetic-chip"
                      title={`${trace.label}: ${trace.wavelengthLabel} / ${trace.source}`}
                      onClick={() => removeKineticTrace(trace.id)}
                    >
                      <span style={{ background: trace.color }} />
                      {trace.label} x
                    </button>
                  ))}
                </div>
              </div>
            </div>
          </PlotPanel>

          <PlotPanel title="OD spectrum" className="pp-panel-fill">
            <PlotlyChart
              className="pp-plot pp-plot-od"
              data={acquisitionOdSpectra}
              layout={acquisitionOdLayout}
              config={chartConfig}
              {...plotInteractionProps}
            />
            <div className="pp-spectrum-floating-actions">
              <div className="pp-kinetics-actions">
                <button
                  type="button"
                  className="pp-icon-button"
                  title={`Add OD spectrum: ${selectedDelayLabel}`}
                  onClick={addOdSpectrumTrace}
                  disabled={!acquisitionOdAvailable}
                >
                  + Spectrum
                </button>
                {savedOdSpectra.length ? (
                  <button
                    type="button"
                    className="pp-icon-button"
                    title="Clear saved OD spectra"
                    onClick={() => setSavedOdSpectra([])}
                  >
                    Clear
                  </button>
                ) : null}
                <div className="pp-kinetic-chip-row">
                  {savedOdSpectra.map((trace) => (
                    <button
                      key={trace.id}
                      type="button"
                      className="pp-kinetic-chip"
                      title={`${trace.label}: ${trace.delayLabel} / ${trace.source}`}
                      onClick={() => removeOdSpectrumTrace(trace.id)}
                    >
                      <span style={{ background: trace.color }} />
                      {trace.label} x
                    </button>
                  ))}
                </div>
              </div>
            </div>
          </PlotPanel>
        </div>
      </section>
      </div>
      {activeTab === 'alignment' && <div role="tabpanel" id="pp-view-alignment" aria-labelledby="pp-tab-alignment">
        <V0AlignmentTabs>
          <AlignmentPanel scanning={running || runBusy} sampleStage={
            <AlignmentSampleStage key={sampleOriginKey} originKey={sampleOriginKey}
              folder={dataFolderName || dataTopPath} sampleName={sampleName} onSelectName={setSampleName}
              locked={running || runBusy}
              positionMm={sampleDisplayPositionMm} targetMm={sampleDisplayTargetMm}
              available={sampleAvailable} moving={sampleMoving}
              onMove={moveSampleStage} onStop={stopSampleStage} onOpenConfig={setDeviceConfigKey} />
          } delayLine={<StageControl
              moving={delayMoving} available={delayAvailable}
              positionMm={positionMm}
              setPositionMm={setPositionMm}
              stepPs={stepPs}
              zeroMm={zeroMm}
              onPositionChange={(value) => {
                setBackendState((current) => (current ? { ...current, set_position_mm: value, stage_moving: true } : current));
                return postAndRefresh('/stage/move', { position_mm: value });
              }}
              onStop={() => {
                setBackendState((current) => (current ? {
                  ...current,
                  set_position_mm: current.position_mm,
                  stage_moving: false,
                } : current));
                postAndRefresh('/stage/stop');
              }}
              onStepChange={setStepPs}
              onZeroChange={setZeroMm}
              onOpenConfig={setDeviceConfigKey}
            />}>
            <CurrentMonitor {...currentMonitorProps} variant="expanded" spectraStatus={undefined}
              spectraData={alignmentSpectra || spectraData}
              spectraLayout={readableAlignmentPlot(alignmentSpectra
                ? { ...spectraLayout, yaxis: { ...spectraLayout.yaxis, title: { text: 'CCD counts' } } }
                : spectraLayout)}
              odPanel={<AlignmentOdPanel average={alignmentAverage} layout={readableAlignmentPlot(odSpectrumLayout)}
                qualityControls={<QualityFilterControls {...qualityControlProps} compact
                  archiveAvailable={backendState?.live_quality_archive_supported === true} />}
                chartConfig={chartConfig} plotInteractionProps={plotInteractionProps}
                live={liveTangoAlignment} data={odSpectrumData}
                status={liveTangoAlignment && (backendState?.andor_error ? 'Camera readout unavailable' : [
                  phaseStatus === 'Dark corrected · measured cycle'
                    ? null : phaseStatus || 'Waiting for dark, base and signal frames',
                  alignmentAverage.qualityStatus,
                  alignmentAverage.count > 1 && alignmentAverage.row
                    ? `${alignmentAverage.samples}/${alignmentAverage.count} cycles` : null,
                ].filter(Boolean).join(' · '))}
              />} />
          </AlignmentPanel>
        </V0AlignmentTabs>
      </div>}
      <div role="tabpanel" id="pp-view-combine" aria-labelledby="pp-tab-combine" hidden={activeTab !== 'combine'}>
        <DerivedSourcePanel sources={derivedSources} busy={deriveBusy} error={deriveError}
          onDerive={deriveDatasets}
          onRemove={index => updateDerivedSources(current => current.filter((_source, i) => i !== index))}
          onClear={() => updateDerivedSources([])}
          onMove={(index, offset) => updateDerivedSources(current => {
            const next = [...current];
            const target = index + offset;
            if (target >= 0 && target < next.length) [next[index], next[target]] = [next[target], next[index]];
            return next;
          })} />
      </div>
      {treatmentOpen && sourceOdDataset && (
        <TreatmentPanel key={`${sourceOdDataset.path}:${sourceOdDataset.source_sha256}`}
          source={sourceOdDataset} applied={loadedOdDataset}
          selection={{ wavelength_pixels: [Math.min(...safeWavelengthIndexes), Math.max(...safeWavelengthIndexes)],
            delay_pixels: [Math.min(...safeDelayIndexes), Math.max(...safeDelayIndexes)] }}
          onPreview={(preview) => {
            if (treatmentRequestEpoch === odDisplayEpochRef.current) {
              setTreatmentPreview(preview);
              if (preview || treatmentPreview) {
                setSelectedWavelengthRange(null); setSelectedDelayRange(null); setLocalIndex(0);
                setPlotRevision((value) => value + 1);
              }
            }
          }}
          onApply={(applied) => {
            if (treatmentRequestEpoch === odDisplayEpochRef.current) {
              setLoadedOdDataset(applied); setSelectedWavelengthRange(null); setSelectedDelayRange(null); setLocalIndex(0);
              setPlotRevision((value) => value + 1);
            }
          }}
          onClose={() => { setTreatmentPreview(null); setTreatmentOpen(false); }} />
      )}
      <DeviceConfigModal
        deviceKey={deviceConfigKey}
        config={deviceConfig}
        onChange={setDeviceConfig}
        samplePositions={samplePositionsMm}
        onSamplePositionsChange={setSamplePositionsMm}
        onClose={() => setDeviceConfigKey(null)}
      />
    </PumpProbeHelp>
  );
}
