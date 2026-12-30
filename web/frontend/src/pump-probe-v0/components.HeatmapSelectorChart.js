import useStageJog from '../components/useStageJog';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import Plotly from 'plotly.js-dist';
import { HeatmapPan, selectionClip, useHeatmapNavigation } from '../HeatmapNavigation';
import { STAGE_MIN_MM, STAGE_MAX_MM, MM_PER_PS, clamp, formatStageMm, normalizeRange } from './shared';
import { PlotlyChart } from "./components.PlotPanel";

function HeatmapSelectorChart({
  data,
  layout,
  config,
  className,
  wavelengthRange,
  delayRange,
  onRangesChange,
  onInteraction,
  onPointerEnter,
  onPointerLeave,
}) {
  const nodeRef = useRef(null);
  const shellRef = useRef(null);
  const dragRef = useRef(null);
  const [metrics, setMetrics] = useState(null);

  const updateMetrics = useCallback(() => {
    const shell = shellRef.current;
    const node = nodeRef.current;
    if (!shell || !node?._fullLayout) {
      return;
    }
    const rect = shell.getBoundingClientRect();
    const xAxis = node._fullLayout.xaxis;
    const yAxis = node._fullLayout.yaxis;
    setMetrics({
      xOffset: Number.isFinite(xAxis?._offset) ? xAxis._offset : 64,
      yOffset: Number.isFinite(yAxis?._offset) ? yAxis._offset : 20,
      innerWidth: Number.isFinite(xAxis?._length) ? xAxis._length : Math.max(1, rect.width - 142),
      innerHeight: Number.isFinite(yAxis?._length) ? yAxis._length : Math.max(1, rect.height - 68),
    });
  }, []);

  useEffect(() => {
    const node = nodeRef.current;
    if (!node) {
      return undefined;
    }
    Plotly.react(node, data, layout, config)
      .then(() => window.requestAnimationFrame(updateMetrics))
      .catch(() => undefined);
    return undefined;
  }, [data, layout, config, updateMetrics]);

  useEffect(() => {
    const shell = shellRef.current;
    const node = nodeRef.current;
    if (!shell || !node) {
      return undefined;
    }
    const resize = () => {
      Plotly.Plots.resize(node);
      window.requestAnimationFrame(updateMetrics);
    };
    const resizeObserver = new ResizeObserver(resize);
    resizeObserver.observe(shell);
    return () => {
      resizeObserver.disconnect();
      try {
        Plotly.purge(node);
      } catch (_error) {
        // Ignore Plotly teardown races.
      }
    };
  }, [updateMetrics]);

  const navigation = useHeatmapNavigation(nodeRef, shellRef, updateMetrics);

  const xToPixel = useCallback((value) => {
    const xAxis = nodeRef.current?._fullLayout?.xaxis;
    if (!metrics || !xAxis?.l2p) {
      return 0;
    }
    return metrics.xOffset + xAxis.l2p(value);
  }, [metrics]);

  const yToPixel = useCallback((value) => {
    const yAxis = nodeRef.current?._fullLayout?.yaxis;
    if (!metrics || !yAxis?.l2p) {
      return 0;
    }
    return metrics.yOffset + yAxis.l2p(value);
  }, [metrics]);

  const pointerToValues = useCallback((event) => {
    const shell = shellRef.current;
    const node = nodeRef.current;
    const xAxis = node?._fullLayout?.xaxis;
    const yAxis = node?._fullLayout?.yaxis;
    if (!shell || !metrics || !xAxis?.p2l || !yAxis?.p2l) {
      return null;
    }
    const rect = shell.getBoundingClientRect();
    const localX = clamp(event.clientX - rect.left, metrics.xOffset, metrics.xOffset + metrics.innerWidth);
    const localY = clamp(event.clientY - rect.top, metrics.yOffset, metrics.yOffset + metrics.innerHeight);
    return {
      x: xAxis.p2l(localX - metrics.xOffset),
      y: yAxis.p2l(localY - metrics.yOffset),
    };
  }, [metrics]);

  const normalizeAxisRange = useCallback((range, axis) => {
    const fullRange = layout[axis]?.range;
    const normalized = normalizeRange(range);
    if (!normalized || !Array.isArray(fullRange)) {
      return normalized;
    }
    const limits = normalizeRange(fullRange);
    const minWidth = Math.abs(limits[1] - limits[0]) / 200;
    let [start, end] = normalized;
    if (end - start < minWidth) {
      end = start + minWidth;
    }
    const width = end - start;
    if (start < limits[0]) {
      start = limits[0];
      end = start + width;
    }
    if (end > limits[1]) {
      end = limits[1];
      start = end - width;
    }
    return [clamp(start, limits[0], limits[1]), clamp(end, limits[0], limits[1])];
  }, [layout]);

  const beginDrag = (event, axis, mode) => {
    if (event.button !== 0) {
      return;
    }
    event.preventDefault();
    event.stopPropagation();
    const point = pointerToValues(event);
    if (!point) {
      return;
    }
    dragRef.current = {
      axis,
      mode,
      point,
      wavelengthRange,
      delayRange,
      pointerId: event.pointerId,
    };
    event.currentTarget.setPointerCapture?.(event.pointerId);
    onInteraction?.();
  };

  const updateDrag = useCallback((event) => {
    const drag = dragRef.current;
    if (!drag) {
      return;
    }
    const point = pointerToValues(event);
    if (!point) {
      return;
    }
    let nextWavelengthRange = wavelengthRange;
    let nextDelayRange = delayRange;
    if (drag.axis === 'x') {
      const delta = point.x - drag.point.x;
      if (drag.mode === 'start') {
        nextWavelengthRange = [point.x, drag.wavelengthRange[1]];
      } else if (drag.mode === 'end') {
        nextWavelengthRange = [drag.wavelengthRange[0], point.x];
      } else {
        nextWavelengthRange = [drag.wavelengthRange[0] + delta, drag.wavelengthRange[1] + delta];
      }
      nextWavelengthRange = normalizeAxisRange(nextWavelengthRange, 'xaxis');
    } else {
      const delta = point.y - drag.point.y;
      if (drag.mode === 'start') {
        nextDelayRange = [point.y, drag.delayRange[1]];
      } else if (drag.mode === 'end') {
        nextDelayRange = [drag.delayRange[0], point.y];
      } else {
        nextDelayRange = [drag.delayRange[0] + delta, drag.delayRange[1] + delta];
      }
      nextDelayRange = normalizeAxisRange(nextDelayRange, 'yaxis');
    }
    onRangesChange(nextWavelengthRange, nextDelayRange);
    onInteraction?.();
  }, [delayRange, normalizeAxisRange, onInteraction, onRangesChange, pointerToValues, wavelengthRange]);

  const finishDrag = useCallback(() => {
    dragRef.current = null;
  }, []);

  useEffect(() => {
    window.addEventListener('pointermove', updateDrag);
    window.addEventListener('pointerup', finishDrag);
    window.addEventListener('pointercancel', finishDrag);
    return () => {
      window.removeEventListener('pointermove', updateDrag);
      window.removeEventListener('pointerup', finishDrag);
      window.removeEventListener('pointercancel', finishDrag);
    };
  }, [finishDrag, updateDrag]);

  const regionStyle = useMemo(() => {
    if (!metrics || !wavelengthRange || !delayRange) {
      return null;
    }
    const x0 = xToPixel(wavelengthRange[0]);
    const x1 = xToPixel(wavelengthRange[1]);
    const y0 = yToPixel(delayRange[0]);
    const y1 = yToPixel(delayRange[1]);
    return {
      x: {
        left: Math.min(x0, x1),
        top: metrics.yOffset,
        width: Math.max(4, Math.abs(x1 - x0)),
        height: metrics.innerHeight,
      },
      y: {
        left: metrics.xOffset,
        top: Math.min(y0, y1),
        width: metrics.innerWidth,
        height: Math.max(4, Math.abs(y1 - y0)),
      },
    };
  }, [delayRange, metrics, wavelengthRange, xToPixel, yToPixel]);

  return (
    <div
      className={`pp-selector-shell ${className || ''}`.trim()}
      ref={shellRef}
      onMouseEnter={onPointerEnter}
      onMouseLeave={onPointerLeave}
    >
      <div ref={nodeRef} className="pp-selector-plot" />
      <HeatmapPan {...navigation} />
      <div className={`pp-selector-overlay${navigation.pan ? ' plot-pan-active' : ''}`} style={selectionClip(metrics)}>
        {regionStyle && (
          <>
            <div
              className="pp-selector-region pp-selector-region-x"
              style={{
                left: `${regionStyle.x.left}px`,
                top: `${regionStyle.x.top}px`,
                width: `${regionStyle.x.width}px`,
                height: `${regionStyle.x.height}px`,
              }}
              onPointerDown={(event) => beginDrag(event, 'x', 'move')}
            >
              <span
                className="pp-selector-handle pp-selector-handle-start"
                onPointerDown={(event) => beginDrag(event, 'x', 'start')}
              />
              <span
                className="pp-selector-handle pp-selector-handle-end"
                onPointerDown={(event) => beginDrag(event, 'x', 'end')}
              />
            </div>
            <div
              className="pp-selector-region pp-selector-region-y"
              style={{
                left: `${regionStyle.y.left}px`,
                top: `${regionStyle.y.top}px`,
                width: `${regionStyle.y.width}px`,
                height: `${regionStyle.y.height}px`,
              }}
              onPointerDown={(event) => beginDrag(event, 'y', 'move')}
            >
              <span
                className="pp-selector-handle pp-selector-handle-start"
                onPointerDown={(event) => beginDrag(event, 'y', 'start')}
              />
              <span
                className="pp-selector-handle pp-selector-handle-end"
                onPointerDown={(event) => beginDrag(event, 'y', 'end')}
              />
            </div>
          </>
        )}
      </div>
    </div>
  );
}

function StageControl({positionMm, setPositionMm, stepPs, zeroMm, available, moving,
  onPositionChange, onStop, onStepChange, onZeroChange, onOpenConfig}) {
  const [draft,setDraft] = useState(null);
  const [pending,setPending] = useState(false);
  const ready = available && !moving && !pending && Number.isFinite(positionMm);
  const valid = mm => ready && Number.isFinite(mm) && mm >= STAGE_MIN_MM && mm <= STAGE_MAX_MM;
  const target = draft === null ? setPositionMm : draft.trim() ? Number(draft) : NaN;
  async function move(mm) {
    if (!valid(mm)) return;
    setDraft(null);
    setPending(true);
    try { await onPositionChange(mm); } finally { setPending(false); }
  }
  const jog = useStageJog({axis:'v0-delay', label:'delay line', position:positionMm, ready, move,
    min:STAGE_MIN_MM, max:STAGE_MAX_MM, actions:[['Device settings',()=>onOpenConfig('delayLine')]]});
  return <section className="motion-card" aria-label="Delay line" onContextMenu={jog.open}>
    <header>Supercontinuum delay line
      <strong>{available || moving ? formatStageMm(positionMm)+' mm' : '—'}</strong>
    </header>
    <form className="motion-row" onSubmit={event=>{event.preventDefault();move(target);}}>
      <input data-help="Absolute stage target in mm. Press Enter or Move to request motion."
        type="number" step="any" min={STAGE_MIN_MM} max={STAGE_MAX_MM} disabled={!ready}
        aria-label="Delay line target (mm)" value={draft ?? setPositionMm} onChange={event=>setDraft(event.target.value)} />
      {jog.controls}
      <button data-help="Move the delay line to the indicated physical position." type="submit" disabled={!valid(target)}>Move</button>
      <button data-help="Request a stop and discard the pending position edit." type="button" className="motion-stop" disabled={!moving && !available}
        onClick={()=>{setDraft(null);onStop();}}>Stop</button>
    </form>
    {moving && <small role="status">Moving</small>}
    <details>
      <summary data-help="Show the delay increment and the zero used for relative moves.">Delay (ps) · zero</summary>
      <div className="motion-row">
        <label>Step (ps)<input data-help="Optical delay change in ps for each relative move." type="number" value={stepPs} min="0" step="0.1"
          onChange={event=>onStepChange(Number(event.target.value))}/></label>
        {[-1,1].map(sign=>{
          const mm=Number((positionMm-sign*stepPs*MM_PER_PS).toFixed(5));
          return <button data-help="Move the delay line by one optical delay step in the indicated direction."
            type="button" key={sign} disabled={!(stepPs>0) || !valid(mm)}
            onClick={()=>move(mm)}>{sign>0?'+':'−'} ps</button>;
        })}
        <label>Zero (mm)<input data-help="Physical position used as the local delay reference, in mm." type="number" value={zeroMm} step="0.1"
          onChange={event=>onZeroChange(Number(event.target.value))}/></label>
      </div>
    </details>
  </section>;
}

function SettingsPanel({
  runControls = null,
  qualityControls = null,
  settings,
  hardwareConnected,
  onSettingChange,
  delayStats,
  delayPreviewData,
  delayPreviewLayout,
  delayPreviewConfig,
  onDelayPointsLoad,
  onConfigLoad,
  onConfigSave,
}) {
  const [previewOpen, setPreviewOpen] = useState(false);
  const delayFileInputRef = useRef(null);
  const configFileInputRef = useRef(null);

  const readTextFile = async (event, handler) => {
    const file = event.target.files?.[0];
    event.target.value = '';
    if (!file) {
      return;
    }
    const text = await file.text();
    handler(text);
  };

  return (
    <section className="pp-settings-panel" aria-label="Scan settings">
      <div className="pp-panel-title">Scan settings</div>
      {runControls}
      {qualityControls}
      <div className="pp-settings-grid">
        <label>
          OZ, ps
          <input data-help="Starting optical delay of the generated scan in ps."
            type="number"
            value={settings.scanStartPs}
            onChange={(event) => onSettingChange('scanStartPs', Number(event.target.value) || 0)}
          />
        </label>
        <label>
          step, ps
          <input data-help="Delay between successive generated points in ps."
            type="number"
            step="0.001"
            value={settings.delayStepPs}
            disabled={settings.delayMode === 'custom'}
            onChange={(event) => onSettingChange('delayStepPs', Number(event.target.value) || 0)}
          />
        </label>
        <label>
          # points
          <input data-help="Number of delay positions in the generated scan."
            type="number"
            min="2"
            max="400"
            value={settings.pointCount}
            disabled={settings.delayMode === 'custom'}
            onChange={(event) => onSettingChange('pointCount', clamp(Number(event.target.value) || 2, 2, 400))}
          />
        </label>
        <label>
          Kinetic, ps
          <output>{delayStats.kineticPs.toFixed(3)}</output>
        </label>
        <label>
          Total, ps
          <output>{delayStats.totalPs.toFixed(3)}</output>
        </label>
        <label>
          Real zero, ps
          <input data-help="Time offset in ps used to convert optical delays to stage positions."
            type="number"
            value={settings.realZeroPs}
            onChange={(event) => onSettingChange('realZeroPs', Number(event.target.value) || 0)}
          />
        </label>
        <label>
          Pulses / point
          <input data-help="Number of pulse measurements requested at each delay."
            type="number"
            min="1"
            value={settings.pulsesPerPoint}
            onChange={(event) => onSettingChange('pulsesPerPoint', Number(event.target.value) || 1)}
          />
        </label>
        <label>
          mode
          <output>{settings.delayMode}</output>
        </label>
        <label>
          Source
          <output>{hardwareConnected ? 'Tango' : 'Tango unavailable'}</output>
        </label>
      </div>
      <div className="pp-settings-actions">
        <button data-help="Import an explicit list of delays instead of calculating evenly spaced points."
          type="button" onClick={() => delayFileInputRef.current?.click()}>
          Load delays TXT
        </button>
        <button data-help="Discard the custom delay list and use start, step and point count."
          type="button"
          onClick={() => onSettingChange('delayPointsPs', null)}
          disabled={settings.delayMode !== 'custom'}
        >
          Generated
        </button>
        <button data-help="Read saved scan settings into the form. Review them before starting."
          type="button" onClick={() => configFileInputRef.current?.click()}>
          Load config
        </button>
        <button data-help="Download the scan settings for reuse." type="button" onClick={onConfigSave}>
          Save config
        </button>
        <input data-help="Choose the delay list to import."
          ref={delayFileInputRef}
          type="file"
          accept=".txt,.dat,.csv"
          className="pp-hidden-file"
          onChange={(event) => readTextFile(event, onDelayPointsLoad)}
        />
        <input data-help="Choose the saved scan configuration to load."
          ref={configFileInputRef}
          type="file"
          accept=".json,.txt"
          className="pp-hidden-file"
          onChange={(event) => readTextFile(event, onConfigLoad)}
        />
      </div>
      <details className="pp-delay-preview-details" onToggle={(event) => setPreviewOpen(event.currentTarget.open)}>
        <summary data-help="Inspect the complete delay sequence before moving the stage.">Delay preview</summary>
        <div className="pp-delay-preview">
          {previewOpen && <PlotlyChart
          className="pp-plot pp-plot-delay-preview"
          data={delayPreviewData}
          layout={delayPreviewLayout}
          config={delayPreviewConfig}
          />}
        </div>
      </details>
    </section>
  );
}

export {
  HeatmapSelectorChart, StageControl, SettingsPanel,
};
