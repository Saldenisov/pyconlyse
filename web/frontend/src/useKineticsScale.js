import { useState } from 'react';

const positive = value => Number.isFinite(value) && value > 0;

// Keep index alignment and the original data for exports and the linear view.
export function plotSignal(values = [], log) {
  if (!log) return { y: values, mode: 'lines' };
  const y = Array.from(values, value => positive(value) ? value : null);
  const isolated = y.some((v, i) => v != null && y[i - 1] == null && y[i + 1] == null);
  return { y, mode: isolated ? 'lines+markers' : 'lines' };
}

export default function useKineticsScale(signals, defaultLog = false) {
  const [requested, setRequested] = useState(null);
  const available = signals.some(values => values?.some(positive));
  const log = available && (requested ?? defaultLog);
  const hint = available
    ? 'Logarithmic Y axis. Only positive signal values are shown. Exports keep all points.'
    : 'Log scale requires positive signal values.';
  const button = <button type="button" className="treatment-log-signal" title={hint}
    aria-pressed={log} disabled={!available} onClick={() => setRequested(!log)}>
    Log<span aria-hidden="true">{log ? ' · Y > 0' : ' Y'}</span>
  </button>;
  return { log, button };
}
