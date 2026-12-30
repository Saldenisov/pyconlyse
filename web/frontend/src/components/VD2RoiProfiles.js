import { useContext, useEffect, useId, useMemo, useRef, useState } from 'react';
import { PanelTools, VD2WorkspaceContext } from './VD2OperatorWorkspace';
import { profileTicks, profileLabel } from '../vd2ProfileAxes';
import usePlotWheel from '../usePlotWheel';
import { clamp } from '../vd2PreviewPixels';
import { activeOdRoi, roiColor, roiProfiles } from '../vd2Roi';

export function ProfilePlot({ title, series, axis, yAxis, selectedId, onSelect, scale, hideLegend = false, summary, unit, zero, peak, zoomable, pane }) {
  const desk = useContext(VD2WorkspaceContext);
  const docked = desk && pane && !desk.alignment;
  const allowZoom = zoomable || Boolean(pane);
  const [pan, setPan] = useState(false);
  const [logRequested, setLogRequested] = useState(false);
  const drag = useRef(null);
  const container = useRef(null);
  const clip = useId();
  const [zoom, setZoom] = useState(null);
  const [selection, setSelection] = useState(null);
  const [size, setSize] = useState({ width: 600, height: 400 });
  useEffect(() => {
    container.current.style.removeProperty('height');
    if (typeof ResizeObserver === 'undefined') return undefined;
    const observer = new ResizeObserver(entries => {
      const { width, height } = entries[0].contentRect;
      if (width > 0 && height > 0) setSize({ width, height });
    });
    observer.observe(container.current);
    return () => observer.disconnect();
  }, [scale]);
  const { width, height } = size;
  const padding = { left: yAxis ? 56 : 42, right: 15, top: 14, bottom: 34 };
  const points = series.flatMap(trace => trace.points).filter(p => Number.isFinite(p.y));
  const errorAt = point => Number.isFinite(point.error) ? point.error : 0;
  const hasPositive = points.some(p => p.y > 0);
  const log = pane === 'kinetics' && logRequested && hasPositive;
  const visible = y => Number.isFinite(y) && (!log || y > 0);
  const transform = y => log ? Math.log10(y) : y;
  const invert = y => log ? 10 ** y : y;
  const valid = points.filter(p => visible(p.y));
  const view = zoom?.log === log ? zoom : null;
  const lower = Math.min(zero && !log ? 0 : Infinity, ...valid.map(p => transform(
    visible(p.y - errorAt(p)) ? p.y - errorAt(p) : p.y)));
  const upper = Math.max(zero && !log ? 0 : -Infinity, ...valid.map(p => transform(p.y + errorAt(p))));
  const minimum = view?.y[0] ?? (log ? Math.floor(lower) : lower);
  const maximum = view?.y[1] ?? (log ? Math.max(minimum + 1, Math.ceil(upper)) : upper);
  const coordinates = series.flatMap(trace => trace.points.map(p => p.x));
  const xmin = view?.x[0] ?? Math.min(...coordinates);
  const xmax = view?.x[1] ?? Math.max(...coordinates);
  const span = maximum - minimum || 1;
  const graphWidth = Math.max(1, width - padding.left - padding.right);
  const graphHeight = Math.max(1, height - padding.top - padding.bottom);
  const plotArea = useRef(null);
  usePlotWheel(container, (event, factor) => {
    const box = plotArea.current?.getBoundingClientRect();
    if (!allowZoom || !box?.width || !box.height || !valid.length) return false;
    const x = (event.clientX - box.left) / box.width;
    const y = 1 - (event.clientY - box.top) / box.height;
    if (x < 0 || x > 1 || y < 0 || y > 1) return false;
    if (drag.current || selection) return true;
    function scaleRange([low, high], fraction) {
      const range = high - low || 1;
      const anchor = low + range * fraction;
      const next = range * factor;
      if (!Number.isFinite(next) || next < Math.max(1, Math.abs(anchor)) * 1e-12) return [low, high];
      return [anchor - fraction * next, anchor + (1 - fraction) * next];
    }
    setZoom(previous => {
      const current = previous?.log === log ? previous : null;
      return { log, x: scaleRange(current?.x ?? [xmin, xmax], x),
        y: scaleRange(current?.y ?? [minimum, maximum], y) };
    });
    return true;
  });
  const px = x => padding.left + (x - xmin) / (xmax - xmin || 1) * graphWidth;
  const py = y => padding.top + (1 - (transform(y) - minimum) / span) * graphHeight;
  const divisions = log && span >= 1 && span <= 9 && Number.isInteger(span) ? span : 6;
  const innerPoint = event => {
    const box = event.currentTarget.getBoundingClientRect();
    return [clamp((event.clientX - box.left) / box.width, 0, 1), clamp((event.clientY - box.top) / box.height, 0, 1)];
  };
  const zoomTo = (left, right, top, bottom) => setZoom({
    log,
    x: [xmin + left * (xmax - xmin), xmin + right * (xmax - xmin)],
    y: [minimum + (1 - bottom) * span, minimum + (1 - top) * span],
  });
  const completeZoom = event => {
    if (drag.current) { drag.current = null; return; }
    if (!selection) return;
    const [x, y] = innerPoint(event);
    const [x0, y0] = selection.start;
    setSelection(null);
    if (Math.abs(x - x0) * graphWidth < 5) return;
    const vertical = Math.abs(y - y0) * graphHeight >= 5;
    zoomTo(Math.min(x0, x), Math.max(x0, x), vertical ? Math.min(y0, y) : 0, vertical ? Math.max(y0, y) : 1);
  };

  return (
    <section className="vd2-profile" aria-label={title} {...(docked ? desk.pane(pane) : {})}>
      <header>{docked && <PanelTools name={pane} />}<strong>{title}</strong>
        {allowZoom && <div className="vd2-plot-zoom">
          {pane === 'kinetics' && <button type="button" aria-pressed={log} disabled={!hasPositive}
            title="Logarithmic signal axis · positive values only" onClick={() => { setLogRequested(!log); setZoom(null); }}>
            Log Y</button>}
          <button type="button" aria-pressed={pan} title="Drag the graph to move both axes"
            onClick={() => setPan(!pan)}>Pan</button>
          <button data-help="Magnify the central part of this plot."
            type="button" aria-label={`Zoom in ${title}`} onClick={() => zoomTo(.2, .8, .2, .8)}>+</button>
          <button data-help="Restore the complete plot range."
            type="button" aria-label={`Reset zoom ${title}`} disabled={!zoom} onClick={() => setZoom(null)}>Reset</button>
        </div>}
        {(!zoomable || summary) && <span>{summary ?? `${invert(minimum).toFixed(1)} – ${invert(maximum).toFixed(1)}${unit ? ` ${unit}` : ''}`}</span>}
      </header>
      {!hideLegend && <div className="vd2-roi-legend" aria-label={`${title} regions`}>
        {series.map(trace => <button data-help="Select this region and its matching trace on the plot."
          type="button" key={trace.id} aria-pressed={trace.id === selectedId}
          style={{ color: trace.color }} onClick={() => onSelect?.(trace.id)}>ROI {trace.index + 1}</button>)}
      </div>}
      <div ref={container} className="vd2-profile-plot" style={{ aspectRatio: `3 / ${2 * scale}` }}>
      <svg viewBox={`0 0 ${width} ${height}`} role="img" aria-label={`${title} dynamic profile`}
        onDoubleClick={() => setZoom(null)}>
        <rect ref={plotArea} fill="none" pointerEvents="none" x={padding.left} y={padding.top}
          width={graphWidth} height={graphHeight} />
        {allowZoom && <defs><clipPath id={clip}>
          <rect x={padding.left} y={padding.top} width={graphWidth} height={graphHeight} />
        </clipPath></defs>}
        <line x1={padding.left} y1={padding.top} x2={padding.left} y2={height - padding.bottom} />
        <line x1={padding.left} y1={height - padding.bottom} x2={width - padding.right} y2={height - padding.bottom} />
        <g aria-label="X axis divisions">
          {profileTicks(xmin, xmax, graphWidth).map(value => <g key={value}>
            <line x1={px(value)} x2={px(value)} y1={padding.top} y2={height - padding.bottom + 4} className="vd2-roi-grid" />
            <text x={px(value)} y={height - 17} textAnchor="middle">{profileLabel(value)}</text>
          </g>)}
        </g>
        {Array.from({ length: divisions + 1 }, (_, i) => {
          const value = invert(minimum + span * i / divisions);
          return <g key={i}><line x1={padding.left - 4} y1={py(value)} x2={width - padding.right} y2={py(value)} className="vd2-roi-grid" />
            <text x={padding.left - 7} y={py(value) + 3} textAnchor="end">{log || span < 1 ? Number(value.toPrecision(3)) : value.toFixed(1)}</text></g>;
        })}
        <g clipPath={allowZoom ? `url(#${clip})` : undefined}>
        {zero && !log && <line aria-label="0 mOD baseline" x1={padding.left} y1={py(0)}
          x2={width - padding.right} y2={py(0)} strokeDasharray="4 3" />}
        {zero && xmin <= 0 && xmax >= 0 && <line aria-label="Calibrated time zero" x1={px(0)} y1={padding.top}
          x2={px(0)} y2={height - padding.bottom} strokeDasharray="4 3" />}
        {series.filter(trace => trace.points.every(point => Number.isFinite(point.error) && visible(point.y) && visible(point.y - point.error))).map(trace =>
          <polygon key={trace.id} aria-label="Pointwise standard error" fill={trace.color} fillOpacity={0.22}
            points={[...trace.points.map(p => `${px(p.x)},${py(p.y + p.error)}`),
              ...trace.points.slice().reverse().map(p => `${px(p.x)},${py(p.y - p.error)}`)].join(' ')} />)}
        {series.map(trace => <path key={trace.id} role={onSelect ? 'button' : undefined} tabIndex={onSelect ? 0 : undefined} fill="none"
          data-help={onSelect ? 'Select the region for this trace. Double-click the plot to reset its zoom.' : undefined}
          aria-label={trace.label || `ROI ${trace.index + 1} ${title.toLowerCase()}`} aria-pressed={onSelect ? trace.id === selectedId : undefined}
          d={trace.points.map((p, index) => {
            if (!visible(p.y)) return '';
            const coordinate = `${px(p.x).toFixed(1)},${py(p.y).toFixed(1)}`;
            if (trace.markers) return `M${coordinate}h0.01`;
            return `${visible(trace.points[index - 1]?.y) ? 'L' : 'M'}${coordinate}`;
          }).join(' ')}
          stroke={trace.color} strokeLinecap={trace.markers ? 'round' : undefined}
          style={{ strokeWidth: trace.strokeWidth ?? (trace.id === selectedId ? 2.5 : 1.5) }}
          onClick={() => onSelect?.(trace.id)} onKeyDown={event => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); onSelect?.(trace.id); } }} />)}
        {series.filter(trace => !trace.markers).map(trace => trace.points.map((p, i, all) =>
          visible(p.y) && !visible(all[i - 1]?.y) && !visible(all[i + 1]?.y)
            ? <circle key={i} cx={px(p.x)} cy={py(p.y)} r={3} fill={trace.color} /> : null))}
        {peak && visible(peak.y) && <g aria-label={peak.fitted ? 'Fitted peak marker' : 'Measured peak marker'}>
          <title>{Number(peak.x.toPrecision(4))} {peak.timeUnit}</title>
          <circle cx={px(peak.x)} cy={py(peak.y)} r={4} fill="#ffe176" />
        </g>}
        </g>
        {(zoomable || pan) && <>
          {selection && <rect className="vd2-plot-selection"
            x={padding.left + Math.min(selection.start[0], selection.end[0]) * graphWidth}
            y={padding.top + Math.min(selection.start[1], selection.end[1]) * graphHeight}
            width={Math.abs(selection.start[0] - selection.end[0]) * graphWidth}
            height={Math.abs(selection.start[1] - selection.end[1]) * graphHeight} />}
          <rect className="vd2-plot-interaction" x={padding.left} y={padding.top} width={graphWidth} height={graphHeight}
            style={{ cursor: pan ? 'grab' : 'crosshair' }}
            onPointerDown={event => {
              if (event.button !== 0) return;
              event.currentTarget.setPointerCapture?.(event.pointerId);
              const start = innerPoint(event);
              if (pan) { drag.current = { start, xmin, xmax, minimum, span }; return; }
              setSelection({ start, end: start });
            }} onPointerMove={event => {
              const origin = drag.current;
              if (origin) {
                const [x, y] = innerPoint(event);
                const dx = (origin.start[0] - x) * (origin.xmax - origin.xmin);
                const dy = (y - origin.start[1]) * origin.span;
                setZoom({ log, x: [origin.xmin + dx, origin.xmax + dx],
                  y: [origin.minimum + dy, origin.minimum + origin.span + dy] });
                return;
              }
              if (selection) setSelection({ ...selection, end: innerPoint(event) });
            }} onPointerUp={completeZoom} onPointerCancel={() => { drag.current = null; setSelection(null); }} />
        </>}
        {yAxis && <text x={11} y={height / 2} textAnchor="middle" transform={`rotate(-90 11 ${height / 2})`}>{yAxis}</text>}
        <text x={yAxis ? padding.left + graphWidth / 2 : padding.left} y={height - 6}
          textAnchor={yAxis ? 'middle' : undefined}>{axis}</text>
        <text x={padding.left} y={height - 17}>{Number(xmin.toPrecision(6))}</text><text x={width - padding.right} y={height - 17} textAnchor="end">{Number(xmax.toPrecision(6))}</text>
      </svg>
      </div>
    </section>
  );
}

export function RoiProfiles({ preview, rois, selectedId, onSelect, calibratedAxes = false, odView = false, acquisition = false }) {
  const [scale, setScale] = useState(1);
  const profiles = useMemo(() => {
    if (!odView) return rois.map((roi, index) => ({ roi, index, profile: roiProfiles(preview, roi) }))
      .filter(item => item.profile);
    const data = preview?.od_profiles;
    if ((!acquisition && preview?.display_mode !== 'od') || !data) return [];
    const active = activeOdRoi(rois, selectedId, preview.width, preview.height);
    if (!active || data.bounds?.join(',') !== active.key) return [];
    const index = rois.findIndex(roi => roi.id === active.id);
    const [x0, , y0] = data.bounds;
    return [{ roi: rois[index], index, profile: { ...data, bounds: { x0, y0 } } }];
  }, [preview, rois, selectedId, odView, acquisition]);
  if (!profiles.length) {
    return <div className="vd2-profile-empty">{acquisition && preview?.od_profile_message ? preview.od_profile_message
      : odView && rois.length ? 'Waiting for an OD profile for the selected region.'
      : 'Draw an ROI, then select it to inspect its live profile.'}</div>;
  }
  const calibration = calibratedAxes ? preview.calibration : null;
  const wavelengthAxis = calibration?.wavelengths;
  const timeAxis = calibration?.timedelays;
  const wavelengths = wavelengthAxis?.length === preview.width && wavelengthAxis.every(Number.isFinite) ? wavelengthAxis : null;
  const times = timeAxis?.length === preview.height && timeAxis.every(Number.isFinite) && calibration.time_unit ? timeAxis : null;
  const traces = (kind, excluded, offset, coordinates) => profiles.filter(item => item.roi.type !== excluded).map(({ roi, index, profile }) => ({
    id: roi.id, index, color: roiColor(index), points: profile[kind].map((y, i) => {
      const pixel = profile.bounds[offset] + i;
      return { x: coordinates ? coordinates[pixel] : pixel, y };
    }),
  })).filter(trace => trace.points.some(point => Number.isFinite(point.y)));
  const spectra = traces('spectrum', 'vertical', 'x0', wavelengths);
  const kinetics = traces('kinetics', 'horizontal', 'y0', times);
  if (acquisition) {
    const region = activeOdRoi(rois, selectedId, preview.width, preview.height)?.key;
    const common = { hideLegend: true, zoomable: true, scale: 1, yAxis: 'ΔOD (mOD)' };
    return <div className="vd2-paired-profiles" key={region}>
      {kinetics.length > 0 && <ProfilePlot {...common} pane="kinetics" title="OD kinetics" series={kinetics}
        axis={times ? `Time (${calibration.time_unit === 'us' ? 'µs' : calibration.time_unit})` : 'Camera Y (px)'} />}
      {spectra.length > 0 && <ProfilePlot {...common} pane="spectrum" title="OD spectrum" series={spectra}
        axis={wavelengths ? 'Wavelength (nm)' : 'Camera X (px)'} />}
    </div>;
  }
  return (
    <div className="vd2-profiles">
      <label className="vd2-profile-height">Plot height<input data-help="Adjust the height of the profile plots without changing the data."
        aria-label="ROI plot height" type="range" min="0.75" max="2" step="0.05" value={scale} onChange={event => setScale(Number(event.target.value))} /></label>
      {spectra.length > 0 && <ProfilePlot pane="spectrum" title="Spectrum" series={spectra} axis={wavelengths ? 'Wavelength, nm' : 'camera X, px'} selectedId={selectedId} onSelect={onSelect} scale={scale} unit={odView ? 'mOD' : undefined} />}
      {kinetics.length > 0 && <ProfilePlot pane="kinetics" title="Kinetics" series={kinetics} axis={times ? 'Time, ' + calibration.time_unit : 'camera Y, px'} selectedId={selectedId} onSelect={onSelect} scale={scale} unit={odView ? 'mOD' : undefined} />}
      {odView && !spectra.length && !kinetics.length && <p className="vd2-profile-empty">No valid OD values in the selected region.</p>}
    </div>
  );
}
