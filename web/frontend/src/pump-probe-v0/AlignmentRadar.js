import React, { useMemo, useState } from 'react';
import { PlotlyChart } from './components.PlotPanel';
import { alignmentControlLabel } from './AlignmentControlLabels';

const axes = [
  { names: ['T1-1'], label: 'T1-1', unit: 'A', span: 0.1 },
  { names: ['T1-2'], label: 'T1-2', unit: 'A', span: 0.1 },
  { names: ['H1'], label: 'H1', unit: 'A', span: 0.1 },
  { names: ['V1'], label: 'V1', unit: 'A', span: 0.1 },
  { names: ['Dipole 1', 'Dip1'], label: 'Dipole 1', unit: 'A', span: 0.1 },
  { names: ['Bcd1'], label: 'Bcd1', unit: 'A', span: 0.1 },
  { names: ['Phase HF / Laser'], label: 'Phase', unit: '°', span: 5 },
  { names: ['Focus'], label: 'Focus', unit: 'A', span: 1 },
  { names: ['HD (H2)'], label: 'H2', unit: 'A', span: 0.1 },
  { names: ['VD (V2)'], label: 'V2', unit: 'A', span: 0.1 },
];
const labels = axes.map(axis => axis.label);
const close = values => [...values, values[0]];
const layout = {
  paper_bgcolor: 'rgba(0,0,0,0)',
  plot_bgcolor: 'rgba(0,0,0,0)',
  font: { color: '#dce7f1', size: 12 },
  margin: { t: 35, b: 45, l: 38, r: 38 },
  polar: {
    bgcolor: 'rgba(0,0,0,0)',
    angularaxis: {
      categoryorder: 'array', categoryarray: labels, rotation: 90, direction: 'clockwise',
      linecolor: '#526170', gridcolor: '#3e4c59',
    },
    radialaxis: {
      range: [0, 2], tickvals: [0.5, 1, 1.5, 2], ticktext: ['−50%', '0%', '+50%', '+100%'],
      tickfont: { size: 9, color: '#a4b7c8' }, angle: 90, linecolor: '#526170', gridcolor: '#3e4c59',
    },
  },
  legend: { orientation: 'h', x: 0.5, xanchor: 'center', y: -0.07 },
};
const config = { responsive: true, displayModeBar: false };

function axisValue(values, axis) {
  return axis.names.map(name => values?.[name]).find(Number.isFinite) ?? null;
}

function savedPoint(preset) {
  return {
    ...Object.fromEntries((preset?.currents || []).map(({ name, value }) => [name, value])),
    ...Object.fromEntries(Object.entries(preset?.supervision || {}).map(([name, item]) => [name, item.value])),
  };
}

function normalizedTrace(rows, field, label, color, dash = 'solid') {
  if (!rows.some(row => row[field] !== null && row.saved !== null)) return null;
  const radius = rows.map(row => {
    if (row[field] === null || row.saved === null) return null;
    return Math.max(0, Math.min(2, 1 + (row[field] - row.saved) / row.span));
  });
  const values = rows.map(row => [formatNative(row[field], row.unit),
    row[field] === null || row.saved === null ? '—' : formatNative(row[field] - row.saved, row.unit, true)]);
  return {
    type: 'scatterpolar', mode: 'lines+markers', name: label, connectgaps: false,
    theta: close(labels), r: close(radius), customdata: close(values),
    line: { color, width: 2, dash }, marker: { size: 5, color },
    hovertemplate: '%{theta}<br>Setpoint: %{customdata[0]}<br>Offset: %{customdata[1]}<extra>%{fullData.name}</extra>',
  };
}

function formatNative(value, unit, signed = false) {
  if (!Number.isFinite(value)) return '—';
  const closeToZero = Math.abs(value) < (unit === '°' ? 0.05 : 0.0005);
  const shown = closeToZero ? 0 : value;
  return `${signed && shown > 0 ? '+' : ''}${shown.toFixed(unit === '°' ? 1 : 3)} ${unit}`;
}

export default function AlignmentRadar({ itest, supervision, settings }) {
  const [selected, setSelected] = useState('latest');
  const trials = settings?.job?.comparisons;
  const trialKey = trials?.[Number(selected)] ? selected : 'latest';
  const trial = trialKey === 'latest' ? trials?.at(-1) : trials[Number(trialKey)];
  const { rows, data } = useMemo(() => {
    const reference = settings?.job?.origin || savedPoint(settings?.latest);
    const live = { ...itest, ...supervision };
    // Older runs report a single tested channel; the remaining trial axes are unknown.
    const measured = trial?.point || (trial ? { [trial.channel]: trial.value ?? trial.current_a } : null);
    const rows = axes.map(axis => ({
      ...axis, saved: axisValue(reference, axis), live: axisValue(live, axis), trial: axisValue(measured, axis),
    }));
    return {
      rows,
      data: [
        normalizedTrace(rows, 'saved', 'Reference', '#a2adba', 'dot'),
        normalizedTrace(rows, 'live', 'Current', '#57cfeb'),
        normalizedTrace(rows, 'trial', 'Selected trial', '#f4c968', 'dash'),
      ].filter(Boolean),
    };
  }, [itest, settings?.job?.origin, settings?.latest, supervision, trial]);

  return <section className="pp-alignment-radar" aria-label="Alignment parameter radar">
    <header>
      <h3>Alignment parameter radar</h3>
      {!!trials?.length && <label>Trial <select data-help="Choose a trial to compare against the starting and best settings."
        value={trialKey} onChange={(event) => setSelected(event.target.value)}>
        <option value="latest">Last measured</option>
        {trials.map((point, index) => <option value={index} key={index}>
          {`${index + 1} · ${alignmentControlLabel(point.channel)} · ${point.score_mod.toFixed(1)} mOD`}
        </option>)}
      </select></label>}
    </header>
    <div className="pp-alignment-radar-body">
      {data.length ? <PlotlyChart data={data} layout={layout} config={config} className="pp-alignment-radar-plot" /> :
        <p>Save a point to compare the live setpoints.</p>}
      <div className="pp-alignment-radar-values">
        <p>0% is the reference. The table shows exact setpoints, including values outside the chart scale.</p>
        <table>
          <thead><tr><th>Control</th><th>Reference</th><th>Current</th>{trial && <th>Trial</th>}</tr></thead>
          <tbody>{rows.map(row => <tr key={row.label}>
            <th scope="row">{row.label}</th>
            <td>{formatNative(row.saved, row.unit)}</td>
            <td>{formatNative(row.live, row.unit)}</td>
            {trial && <td>{formatNative(row.trial, row.unit)}</td>}
          </tr>)}</tbody>
        </table>
      </div>
    </div>
  </section>;
}
