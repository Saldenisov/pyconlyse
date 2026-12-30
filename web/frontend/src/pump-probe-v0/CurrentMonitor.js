import React, { useState } from 'react';
import { PlotPanel, PlotlyChart } from './components';
import ReferenceQuality from './ReferenceQuality';
import './CurrentMonitor.css';

export default function CurrentMonitor({
  variant = 'compact', className = '', spectraTitle, spectraData, spectraLayout,
  odSpectrumData, odSpectrumLayout, chartConfig, plotInteractionProps,
  spectraViewMode, onSpectraViewChange, hasRaw, realTime, realTimeAvailable, onToggleRealTime, spectraStatus,
  odPanel, qualityWavelengths, qualitySpectra,
}) {
  const [qualityOpen, setQualityOpen] = useState(false);
  const alignment = variant === 'expanded';
  const realTimeButton = <button data-help="Start or stop the live detector display. A scan is started separately."
    type="button" aria-pressed={realTime} disabled={!realTimeAvailable}
    className={`pp-current-realtime ${realTime ? 'pp-action-warn' : ''}`}
    onClick={onToggleRealTime}>Real time {realTime ? 'on' : 'off'}</button>;
  return <section className={`pp-current-monitor pp-current-monitor-${variant} ${className}`.trim()}
    aria-label="Current spectra and OD">
    <PlotPanel title={spectraTitle} className="pp-panel-fill" leading={alignment && realTimeButton}
      headerDetails={spectraStatus && <span className="pp-alignment-od-status" role="status">{spectraStatus}</span>} actions={
      <div className="pp-panel-toggle">
        <button data-help="Display spectra from the current detector cycle."
          type="button" className={spectraViewMode === 'current' ? 'pp-panel-toggle-active' : ''}
          onClick={() => onSpectraViewChange('current')}>Current</button>
        <button data-help="Inspect the uncorrected detector channels and dark readings."
          type="button" className={spectraViewMode === 'raw' ? 'pp-panel-toggle-active' : ''}
          onClick={() => onSpectraViewChange('raw')} disabled={!hasRaw}>Raw</button>
        <button data-help="Review the signal quality of the current detector cycle." type="button" className={qualityOpen ? 'pp-panel-toggle-active' : ''}
          aria-expanded={qualityOpen} onClick={() => setQualityOpen(!qualityOpen)}>Quality</button>
      </div>
    }>
      <ReferenceQuality open={qualityOpen} wavelengths={qualityWavelengths} spectra={qualitySpectra} />
      <div className="pp-current-plot">
        <PlotlyChart className="pp-plot pp-plot-spectra" data={spectraData}
          layout={spectraLayout} config={chartConfig} {...plotInteractionProps} />
        {!alignment && realTimeButton}
      </div>
    </PlotPanel>
    {odPanel || <PlotPanel title="Current OD" className="pp-panel-fill">
      <div className="pp-current-od-plot">
        <PlotlyChart className="pp-plot pp-plot-od" data={odSpectrumData}
          layout={odSpectrumLayout} config={chartConfig} {...plotInteractionProps} />
      </div>
    </PlotPanel>}
  </section>;
}
