import React, { useEffect, useRef, useState } from 'react';
import { pumpProbeRequest } from './shared';

const formatRange = (range, unit) => range ? `${range[0].toFixed(2)} to ${range[1].toFixed(2)} ${unit}` : '—';

export default function RecordingSummary({ entry, onClose }) {
  const dialog = useRef(null);
  const [summary, setSummary] = useState(null);
  const [error, setError] = useState('');
  useEffect(() => {
    const node = dialog.current;
    node.showModal();
    return () => { if (node.open) node.close(); };
  }, []);

  useEffect(() => {
    const request = new AbortController();
    setSummary(null);
    setError('');
    pumpProbeRequest(`/data/recordings/summary?path=${encodeURIComponent(entry.path)}`, { signal: request.signal })
      .then(result => { if (!request.signal.aborted) setSummary(result); })
      .catch(reason => {
        if (!request.signal.aborted) setError(reason.status === 404
          ? 'Recording information is unavailable. Check that the file exists and Web is up to date.'
          : reason.message);
      });
    return () => request.abort();
  }, [entry.path]);

  return <dialog ref={dialog} className="pp-recording-summary" aria-labelledby="pp-recording-summary-title"
    onCancel={(event) => { event.preventDefault(); onClose(); }}>
    <header>
      <h2 id="pp-recording-summary-title">Recording information</h2>
      <button data-help="Return to the recordings list without changing the displayed scan."
        type="button" className="pp-icon-button" onClick={onClose}>Close</button>
    </header>
    <p>{entry.sample_name}</p>
    {error && <p role="alert">{error}</p>}
    {!summary && !error && <p role="status">Reading saved recording…</p>}
    {summary && <>
      <dl>
        <dt>Wavelength range</dt><dd>{formatRange(summary.wavelength_nm, 'nm')}</dd>
        <dt>Recorded delays</dt><dd>{formatRange(summary.delay_ps, 'ps')}</dd>
        <dt>Illuminated bands</dt><dd>{summary.illuminated_nm?.length
          ? summary.illuminated_nm.map(band => formatRange(band, 'nm')).join(' · ') : '—'}</dd>
        <dt>Acquired points / cycles</dt><dd>{summary.points} / {summary.cycles}</dd>
        <dt>Maximum ΔOD</dt><dd>{summary.peak
          ? `${(1000 * summary.peak.od).toFixed(2)} mOD at ${summary.peak.wavelength_nm.toFixed(2)} nm, ${summary.peak.delay_ps.toFixed(2)} ps`
          : '—'}</dd>
      </dl>
      <p className="pp-recording-summary-note">{summary.peak_reason ||
        'Three-pixel spectral median. Both detector tracks must have usable light after dark subtraction.'}</p>
    </>}
  </dialog>;
}
