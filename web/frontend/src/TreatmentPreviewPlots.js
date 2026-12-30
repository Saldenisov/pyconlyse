import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import TreatmentCurveExport from './TreatmentCurveExport';
import { convertPreviewTime } from './treatmentPreviewCurves';
import { safePlot, safePurge, safeResize } from './treatmentPlotly';
import useKineticsScale, { plotSignal } from './useKineticsScale';
import './css/TreatmentPreviewPlots.css';

const PLOTS = [['kinetics', 'Kinetics'], ['spectrum', 'Spectrum']];
const COLORS = ['#60a5fa', '#fbbf24', '#34d399', '#c084fc', '#f472b6', '#22d3ee'];

function axisTitle(kind, curve) {
  if (kind === 'spectrum') return 'Wavelength, nm';
  return 'Time Delay, ' + (curve.kinetics.time_scale?.replace(/^\?+$/, '') || 'file units');
}

function annotationText(label) {
  return label.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
}

function annotationsFor(traces, positions) {
  const columns = Math.ceil(traces.length / 11);
  const rows = Math.ceil(traces.length / columns);
  return traces.map((trace, index) => {
    const position = positions.get(trace.uid) || {
      x: (Math.floor(index / rows) + 0.06) / columns,
      y: 0.96 - (index % rows) * 0.071,
    };
    return {
      ...position, xref: 'paper', yref: 'paper', xanchor: 'left', showarrow: false,
      text: annotationText(trace.name.length > 38 ? trace.name.slice(0, 37) + '…' : trace.name),
      hovertext: annotationText(trace.name), font: { color: trace.line.color, size: 11 },
      bgcolor: 'rgba(17, 24, 39, 0.88)', bordercolor: trace.line.color, borderpad: 3,
    };
  });
}

function buildLineTraces(active, comparisons, kind) {
  const activeSeries = active[kind];
  const current = {
    uid: active.seriesIds[kind], x: activeSeries.x, y: activeSeries.y,
    name: active.label + ' (current)', yaxis: 'y', line: { color: '#dc2626', width: 2 },
  };
  const traces = [current];
  const savedTraces = [];
  let otherUnit;
  let skipped = 0;
  for (const [index, curve] of comparisons.entries()) {
    const series = curve[kind];
    const x = kind === 'kinetics' ? convertPreviewTime(series.x, series.time_scale, activeSeries.time_scale) : series.x;
    if (!x) {
      skipped += 1;
      continue;
    }
    const separateAxis = curve.unit !== active.unit;
    if (separateAxis) otherUnit = curve.unit;
    const saved = {
      uid: curve.seriesIds[kind], x, y: series.y, name: curve.label + ' · ' + curve.ranges[kind],
      yaxis: separateAxis ? 'y2' : 'y',
      line: { color: COLORS[index % COLORS.length], width: 2 },
    };
    savedTraces.push(saved);
    if (saved.uid !== current.uid) traces.push(saved);
  }
  return { traces, otherUnit, skipped, savedTraces };
}

function LinePlot({ active, comparisons, kind, title, expanded = false, onOpen, log = false }) {
  const ref = useRef(null);
  const labelPositions = useRef(new Map());
  const [exportPosition, setExportPosition] = useState(null);
  const xTitle = axisTitle(kind, active);
  const { traces, otherUnit, skipped, savedTraces } = useMemo(
    () => buildLineTraces(active, comparisons, kind),
    [active, comparisons, kind],
  );
  const dismissExport = useCallback((restoreFocus = false) => {
    setExportPosition(null);
    if (restoreFocus === true) ref.current?.focus();
  }, []);

  useEffect(() => {
    const plotNode = ref.current;
    const resizeObserver = new ResizeObserver(() => safeResize(plotNode));
    resizeObserver.observe(plotNode);
    return () => {
      resizeObserver.disconnect();
      safePurge(plotNode);
    };
  }, []);

  useEffect(() => {
    const plotNode = ref.current;
    const grid = { showgrid: true, gridcolor: 'rgba(148, 163, 184, 0.39)', zerolinecolor: 'rgba(148, 163, 184, 0.6)',
      tickmode: 'auto', ticks: 'outside', automargin: true, fixedrange: false };
    const plottedLabels = expanded ? annotationsFor(traces, labelPositions.current) : [];
    const rememberLabels = (changes) => {
      traces.forEach((trace, index) => {
        const key = 'annotations[' + index + ']';
        const x = changes[key + '.x'];
        const y = changes[key + '.y'];
        if (!Number.isFinite(x) && !Number.isFinite(y)) return;
        const previous = labelPositions.current.get(trace.uid) || plottedLabels[index];
        labelPositions.current.set(trace.uid, {
          x: Number.isFinite(x) ? x : previous.x,
          y: Number.isFinite(y) ? y : previous.y,
        });
      });
    };
    let disposed = false;
    const displayed = traces.map(({ uid, ...trace }) => ({
      ...trace, ...plotSignal(trace.y, log), meta: uid, type: 'scatter',
    }));
    const yType = log ? 'log' : 'linear';
    safePlot(plotNode, displayed, {
      margin: { t: 28, r: otherUnit ? 52 : 16, b: 40, l: 48 },
      paper_bgcolor: 'rgba(0,0,0,0)',
      plot_bgcolor: 'rgba(0,0,0,0)',
      font: { color: '#e5e7eb' },
      title: skipped ? title + ' (' + skipped + ' skipped: time unit)' : title,
      dragmode: 'pan',
      uirevision: xTitle + ':' + active.unit,
      showlegend: false,
      hoverlabel: { namelength: -1 },
      annotations: plottedLabels,
      xaxis: { title: xTitle, type: 'linear', uirevision: xTitle, nticks: expanded ? 11 : 7, ...grid },
      yaxis: { title: active.unit, type: yType, uirevision: active.unit + ':' + yType, nticks: expanded ? 9 : 6, ...grid },
      ...(otherUnit ? { yaxis2: { title: otherUnit, type: yType, uirevision: otherUnit + ':' + yType,
        overlaying: 'y', side: 'right', showgrid: false } } : {}),
    }, {
      responsive: true, displayModeBar: false, scrollZoom: true,
      doubleClick: expanded ? 'reset+autosize' : false,
      edits: { annotationPosition: expanded },
    }).then(() => {
      if (expanded && !disposed) plotNode?.on?.('plotly_relayout', rememberLabels);
    });
    return () => {
      disposed = true;
      if (expanded) plotNode?.removeListener?.('plotly_relayout', rememberLabels);
    };
  }, [active.unit, expanded, log, otherUnit, skipped, title, traces, xTitle]);

  function openExport(event) {
    event.preventDefault();
    event.stopPropagation();
    if (event.type === 'keydown') {
      const { left, top } = event.currentTarget.getBoundingClientRect();
      setExportPosition({ x: left, y: top });
    } else {
      setExportPosition({ x: event.clientX, y: event.clientY });
    }
  }

  return <>
    <div className={`xy-plot ${kind}-plot`} ref={ref} role="region" aria-label={`${title} plot`}
      tabIndex={0}
      title="Drag to pan · Wheel to zoom · Right-click to export curve data" onDoubleClickCapture={onOpen} onContextMenuCapture={openExport}
      onKeyDown={event => {
        if (event.key === 'ContextMenu' || (event.shiftKey && event.key === 'F10')) openExport(event);
      }} />
    {exportPosition && <TreatmentCurveExport kind={kind} title={title} position={exportPosition}
      traces={traces} xTitle={xTitle} units={{ y: active.unit, y2: otherUnit }}
      currentRange={active.ranges?.[kind]} savedTraces={savedTraces} onDismiss={dismissExport} />}
  </>;
}

function clampPosition(left, top, rect) {
  return {
    left: Math.max(0, Math.min(window.innerWidth - rect.width, left)),
    top: Math.max(0, Math.min(window.innerHeight - rect.height, top)),
  };
}

function FloatingPlot({ active, comparisons, kind, title, open, minimized, onMinimize, onClose, front, onRaise, scale }) {
  const windowRef = useRef(null);
  const drag = useRef(null);
  const [position, setPosition] = useState(null);

  useEffect(() => {
    if (!open) return undefined;
    function fit() {
      const rect = windowRef.current.getBoundingClientRect();
      setPosition(clampPosition(rect.left, rect.top, rect));
    }
    fit();
    window.addEventListener('resize', fit);
    return () => window.removeEventListener('resize', fit);
  }, [open, minimized]);

  function startDrag(event) {
    if (event.button !== 0 || event.target.closest('button')) return;
    const { left, top } = windowRef.current.getBoundingClientRect();
    drag.current = { id: event.pointerId, x: event.clientX - left, y: event.clientY - top };
    event.currentTarget.setPointerCapture?.(event.pointerId);
  }
  function moveDrag(event) {
    if (!drag.current || drag.current.id !== event.pointerId) return;
    setPosition(clampPosition(event.clientX - drag.current.x, event.clientY - drag.current.y,
      windowRef.current.getBoundingClientRect()));
  }

  return createPortal(
    <section ref={windowRef} role="dialog" aria-label={title} hidden={!open}
      className={'treatment-floating-plot treatment-floating-plot--' + kind + (front ? ' is-front' : '')}
      onPointerDown={onRaise} style={position || undefined}>
      <header className="treatment-floating-plot__title" onPointerDown={startDrag} onPointerMove={moveDrag}
        onLostPointerCapture={() => { drag.current = null; }} onPointerUp={() => { drag.current = null; }}>
        <strong>{title}</strong>
        {scale?.button}
        <button data-help="Minimize or restore this plot without clearing its curves."
          type="button" onClick={onMinimize}>{minimized ? 'Restore' : 'Minimize'}</button>
        <button data-help="Close this plot panel." type="button" aria-label={'Close ' + title} onClick={onClose}>×</button>
      </header>
      <div className="treatment-floating-plot__body" hidden={minimized}>
        <LinePlot active={active} comparisons={comparisons} kind={kind} title={title} expanded log={scale?.log} />
      </div>
    </section>,
    document.body,
  );
}

export default function TreatmentPreviewPlots({ active, comparisons, setComparisons, addDisabled }) {
  const [windows, setWindows] = useState({});
  const [front, setFront] = useState(null);
  const kineticsScale = useKineticsScale([active.kinetics.y, ...comparisons.kinetics.map(curve => curve.kinetics.y)]);
  function openPlot(kind) {
    setWindows((previous) => ({ ...previous, [kind]: { open: true, minimized: false } }));
    setFront(kind);
  }
  function addCurve(kind) {
    setComparisons((previous) => previous[kind].some((curve) => curve.seriesIds[kind] === active.seriesIds[kind])
      ? previous : { ...previous, [kind]: [...previous[kind], active] });
  }
  function removeCurve(kind, id) {
    setComparisons((previous) => ({ ...previous,
      [kind]: previous[kind].filter((curve) => curve.seriesIds[kind] !== id),
    }));
  }

  return <div className="right-column treatment-preview-plots">
    {PLOTS.map(([kind, title]) => {
      const saved = comparisons[kind];
      const scale = kind === 'kinetics' ? kineticsScale : null;
      const added = saved.some((curve) => curve.seriesIds[kind] === active.seriesIds[kind]);
      return <section key={kind} className="treatment-preview-plot">
      <div className="treatment-preview-plot__controls">
        {scale?.button}
        {setComparisons && <button data-help="Add another curve to compare with the current selection."
          type="button" disabled={addDisabled || added} onClick={() => addCurve(kind)}>
          Add {kind}
        </button>}
        <button type="button" className="treatment-preview-plot__open" title={'Open ' + title + ' in a window'}
          aria-label={'Open ' + title} onClick={() => openPlot(kind)}>↗</button>
      </div>
      {setComparisons && saved.length > 0 && <div className="treatment-preview-plot__saved" role="group"
        aria-label={'Saved ' + kind}>
        {saved.map((curve) => <button type="button" key={curve.seriesIds[kind]}
          aria-label={`Remove ${kind} · ${curve.label} · ${curve.ranges[kind]}`}
          title={`Remove ${kind}\n${curve.path}\n${curve.ranges[kind]}`}
          onClick={() => removeCurve(kind, curve.seriesIds[kind])}>
          <span>{curve.label} · {curve.ranges[kind]}</span> ×
        </button>)}
      </div>}
      <LinePlot active={active} comparisons={saved} kind={kind} title={title} log={scale?.log} onOpen={() => openPlot(kind)} />
      {kind in windows && <FloatingPlot active={active} comparisons={saved} scale={scale}
        kind={kind} title={title} {...windows[kind]} front={front === kind}
        onClose={() => setWindows((previous) => ({ ...previous, [kind]: { open: false, minimized: false } }))}
        onMinimize={() => setWindows((previous) => ({
          ...previous, [kind]: { ...previous[kind], minimized: !previous[kind].minimized },
        }))}
        onRaise={() => setFront(kind)} />}
    </section>;
    })}
  </div>;
}
