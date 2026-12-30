import React, { useMemo, useState } from 'react';
import { PlotPanel, PlotlyChart } from './components';
import { MAX_ALIGNMENT_OD_CYCLES } from './useAlignmentOdAverage';

const Y_PRESETS = [0.005, 0.05, 0.10];
const DEFAULT_Y_RANGE = [-0.05, 0.05];

function axisLayout(axis, settings) {
  return {
    ...axis, fixedrange: false,
    range: settings.auto ? undefined : settings.range,
    autorange: settings.auto,
    uirevision: settings.revision,
  };
}

function AxisControls({ name, units, settings, onToggle, onRange, onPreset }) {
  function apply(form, reportInvalid = false) {
    const min = form.elements.namedItem('min').valueAsNumber;
    const maxInput = form.elements.namedItem('max');
    const max = maxInput.valueAsNumber;
    if (Number.isFinite(min) && Number.isFinite(max) && min < max) {
      onRange([min, max]);
    } else if (reportInvalid) {
      maxInput.setCustomValidity('Enter both limits. Maximum must be greater than minimum.');
      maxInput.reportValidity();
    }
  }

  return <div className="pp-alignment-od-axis">
    <label className="pp-alignment-od-axis-auto">
      <input data-help="Fit this axis to incoming data. Clear to keep fixed limits."
        type="checkbox" checked={settings.auto} onChange={event => onToggle(event.currentTarget.checked)} />
      Auto {name}
    </label>
    <form key={settings.fieldRevision} className="pp-alignment-od-axis-limits"
      onSubmit={event => { event.preventDefault(); apply(event.currentTarget, true); }}
      onChange={event => event.currentTarget.elements.namedItem('max').setCustomValidity('')}
      onBlur={event => {
        const form = event.currentTarget;
        if (!settings.auto && !form.contains(event.relatedTarget)) apply(form);
      }}>
      <label>{name} min ({units})
        <input data-help="Lower visible bound for this axis."
          type="number" step="any" name="min" defaultValue={settings.range?.[0]} disabled={settings.auto} />
      </label>
      <label>{name} max ({units})
        <input data-help="Upper visible bound for this axis."
          type="number" step="any" name="max" defaultValue={settings.range?.[1]} disabled={settings.auto} />
      </label>
      <button data-help="Apply the entered limits to this axis only." type="submit" disabled={settings.auto}>Set {name}</button>
    </form>
    {onPreset && Y_PRESETS.map(value => <button data-help="Center the OD range on zero with this limit on either side."
      key={value} type="button" onClick={() => onPreset(value)}
      aria-pressed={!settings.auto && settings.range?.[0] === -value && settings.range?.[1] === value}>
      ±{value === 0.10 ? '0.10' : value}
    </button>)}
  </div>;
}

export default function AlignmentOdPanel({ data, live, status, layout, chartConfig, plotInteractionProps, average, qualityControls }) {
  const [editAxes, setEditAxes] = useState(false);
  const [axes, setAxes] = useState({
    x: { auto: true, range: null, revision: 0, fieldRevision: 0 },
    y: { auto: false, range: DEFAULT_Y_RANGE, revision: 0, fieldRevision: 0 },
  });
  const { row, raw, wavelengths } = average;
  const liveData = useMemo(() => {
    if (!wavelengths) return [];
    const litBand = wavelengths.map((nm, index) => nm >= 350 && nm <= 750 ? index : -1).filter(index => index >= 0);
    const x = litBand.map(index => wavelengths[index]);
    const trace = (values, name, color, width, extra = {}) => ({
      x, y: litBand.map(index => values[index]), type: 'scatter', mode: 'lines', name,
      line: { color, width }, connectgaps: false, ...extra,
    });
    const traces = [];
    if (raw) {
      traces.push(
        trace(raw.low, 'Unfiltered range', '#9ca7b1', 0, { showlegend: false, hoverinfo: 'skip' }),
        trace(raw.high, 'Unfiltered range', '#9ca7b1', 0, {
          fill: 'tonexty', fillcolor: 'rgba(156, 167, 177, 0.19)', showlegend: false, hoverinfo: 'skip',
        }),
        trace(raw.mean, 'Unfiltered OD', '#9ca7b1', 1.4),
      );
    }
    if (row) traces.push(trace(row, average.filtering ? 'XGBoost-selected OD' : 'Live OD', '#7ee787', 2));
    return traces;
  }, [row, raw, wavelengths, average.filtering]);
  const countLabel = average.filtering && live
    ? average.accepted > 0 ? `1 / ${(average.evaluated / average.accepted).toFixed(1)} cycles`
      : average.evaluated ? `0 / ${average.evaluated} accepted` : null
    : null;
  const activeData = live ? liveData : data;
  const readout = [status, countLabel].filter(Boolean).join(' · ');
  const plotLayout = useMemo(() => ({
    ...layout, uirevision: 'v0-alignment-od',
    showlegend: live && average.filtering,
    xaxis: axisLayout(layout.xaxis, axes.x),
    yaxis: axisLayout({ ...layout.yaxis, title: { ...layout.yaxis?.title, text: 'ΔOD' } }, axes.y),
  }), [axes, layout, live, average.filtering]);

  function setAxis(name, update, replaceFields = false) {
    setAxes(current => {
      const axis = current[name];
      return {
        ...current,
        [name]: {
          ...axis, ...update, revision: axis.revision + 1,
          fieldRevision: axis.fieldRevision + Number(replaceFields),
        },
      };
    });
  }

  function toggleX(auto) {
    if (auto || axes.x.range) {
      setAxis('x', { auto });
      return;
    }
    const values = (activeData[0]?.x ?? data[0]?.x ?? []).filter(Number.isFinite);
    const min = Math.min(...values);
    const max = Math.max(...values);
    setAxis('x', { auto, range: min < max ? [min, max] : null }, true);
  }

  return (
    <PlotPanel title="Current OD" className="pp-panel-fill" actions={
      <div className="pp-alignment-od-actions">
        <label className="pp-alignment-od-average" title="1 = no averaging. Higher values apply automatically.">
          <input type="number" min={1} max={MAX_ALIGNMENT_OD_CYCLES} step={1}
            aria-label="Rolling average (cycles)" defaultValue={average.count}
            onChange={event => average.updateCount(event.currentTarget.valueAsNumber)}
            onBlur={event => { event.currentTarget.value = average.count; }} />
          cycles
        </label>
        {qualityControls}
        <button type="button" data-help="Set the wavelength and OD ranges separately. Enable Auto on either axis to follow incoming data." aria-expanded={editAxes} onClick={() => setEditAxes(!editAxes)}>Axes</button>
      </div>
    }>
      {editAxes && <div className="pp-alignment-od-axes">
        <AxisControls name="X" units="nm" settings={axes.x} onToggle={toggleX}
          onRange={range => setAxis('x', { range })} />
        <AxisControls name="Y" units="OD" settings={axes.y} onToggle={auto => setAxis('y', { auto })}
          onRange={range => setAxis('y', { range })}
          onPreset={value => setAxis('y', { auto: false, range: [-value, value] }, true)} />
      </div>}
      <div className="pp-current-od-plot">
        <PlotlyChart className="pp-plot pp-plot-od" data={activeData}
          layout={plotLayout} config={chartConfig} {...plotInteractionProps} />
      </div>
      {readout && <span className="pp-alignment-od-status" role="status" title={readout}>{readout}</span>}
    </PlotPanel>
  );
}
