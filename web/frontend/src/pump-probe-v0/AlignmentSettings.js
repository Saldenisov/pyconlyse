import React, { useEffect, useRef, useState } from 'react';
import { fetchWithCsrfToken, fetchWithHardwareApproval } from '../api/csrfRequest';
import { alignmentControlLabel } from './AlignmentControlLabels';

const PATH = '/api/pump-probe-v0/alignment/settings';
const savedTime = new Intl.DateTimeFormat('en-GB', {
  timeZone: 'Europe/Paris', hour: '2-digit', minute: '2-digit', second: '2-digit',
});

async function exchange(options, hardware = false, path = PATH) {
  const response = await (hardware ? fetchWithHardwareApproval : fetchWithCsrfToken)(path, {
    credentials: 'include', ...options,
  });
  const data = await response.json().catch(() => null);
  if (response.status === 404) throw new Error('Alignment API is unavailable (HTTP 404). Restart Pyconlyse Web to load the updated API.');
  if (!response.ok || data?.success !== true) throw new Error(data?.error || `Alignment unavailable (HTTP ${response.status})`);
  return data;
}

export default function AlignmentSettings({ enabled, scanning, onBusyChange, onSettingsChange, renderToolbar }) {
  const [settings, setSettings] = useState(null);
  const [action, setAction] = useState('');
  const [confirm, setConfirm] = useState('');
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');
  const [serviceError, setServiceError] = useState('');
  const [reload, setReload] = useState(0);
  const [includeVI, setIncludeVI] = useState(true);
  const [history, setHistory] = useState(null);
  const [historyError, setHistoryError] = useState('');
  const [restoreId, setRestoreId] = useState('');
  const pending = useRef(false);
  const job = settings?.job;
  const searchPosition = settings?.reference_mm == null ? '—' :
    `${String(settings.reference_mm).replace('-', '−')} mm`;
  const busy = Boolean(job?.status === 'running' || action);
  const unavailable = !settings || Boolean(serviceError);
  const selectedPreset = history?.find((preset) => preset.id === restoreId);
  useEffect(() => { onBusyChange(busy); }, [busy, onBusyChange]);
  useEffect(() => { onSettingsChange?.(settings); }, [onSettingsChange, settings]);
  useEffect(() => {
    if (!enabled) return undefined;
    const request = new AbortController();
    let timer;
    async function read() {
      let delay = 4000;
      try {
        const next = await exchange({ signal: request.signal });
        if (request.signal.aborted) return;
        setSettings(next);
        setServiceError('');
        if (next.job?.status === 'running' || pending.current) delay = 500;
      } catch (reason) {
        if (!request.signal.aborted) setServiceError(reason.message);
      } finally {
        if (!request.signal.aborted) timer = setTimeout(read, delay);
      }
    }
    read();
    return () => { request.abort(); clearTimeout(timer); };
  }, [enabled, reload]);
  useEffect(() => {
    if (confirm !== 'restore') return undefined;
    const request = new AbortController();
    exchange({ signal: request.signal }, false, `${PATH}/history`).then(({ presets }) => {
      if (request.signal.aborted) return;
      setHistory(presets);
      setRestoreId(presets[0]?.id || '');
    }).catch((reason) => {
      if (!request.signal.aborted) setHistoryError(reason.message);
    });
    return () => request.abort();
  }, [confirm]);

  async function submit(next) {
    if (pending.current) return;
    const preset = next === 'restore' ? selectedPreset : next === 'search' ? settings.latest : null;
    if ((next === 'restore' || next === 'search') && !preset) return;
    pending.current = true;
    setConfirm('');
    setAction(next);
    setMessage('');
    setError('');
    try {
      const data = await exchange({
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action: next, ...(preset && { preset_id: preset.id, include_vi: includeVI }) }),
      }, next === 'restore' || next === 'search');
      if (next === 'save') setMessage(`Saved iTest and SuperVision settings for ${data.saved.day}`);
      if (preset) setSettings((current) => ({ ...current, job: { status: 'running', phase: 'Checking equipment' } }));
    } catch (reason) {
      setError(reason.message);
    } finally {
      pending.current = false;
      setAction('');
      setReload((count) => count + 1);
    }
  }

  if (!enabled) return renderToolbar?.(null) ?? null;
  const actions = <div className="pp-alignment-settings-actions">
      <button data-help="Open the review of the proposed alignment search before starting."
        type="button" disabled={busy || scanning || unavailable || !settings?.latest}
        onClick={() => setConfirm('search')}>Automatic Search</button>
      <button data-help="Save the current channel settings as a dated snapshot."
        type="button" disabled={busy || scanning || unavailable} onClick={() => submit('save')}>Save today's settings</button>
      <button data-help="Review previously saved settings before restoring them."
        type="button" disabled={busy || scanning || unavailable || !settings?.latest}
        onClick={() => { setHistory(null); setHistoryError(''); setRestoreId(''); setConfirm('restore'); }}>
        Restore previous
      </button>
      {job?.status === 'running' && <button data-help="Request a stop to the alignment search. Check final readbacks."
        type="button" disabled={action === 'stop'}
        onClick={() => submit('stop')}>Stop search</button>}
    </div>;
  return <>
    {renderToolbar ? renderToolbar(actions) : actions}
    <section className="pp-alignment-settings" aria-label="V0 alignment presets and search">
    {settings?.latest && <p>Last preset · {settings.latest.day}</p>}
    <p>V0 magnets · 650–690 nm · Delay line {searchPosition}</p>
    {settings && !settings.latest && <p>Save an iTest preset to use Automatic Search.</p>}
    {confirm && <div className="pp-alignment-confirm" role="group" aria-label="Confirm Alignment action">
      {confirm === 'search'
        ? <p>Restore the iTest preset from {settings.latest.day}, move the delay line to {searchPosition},
          start Real time and open Faraday. Confirm the sample and electron delivery.</p>
        : <label className="pp-alignment-include-vi">
          Saved point
          <select data-help="Choose which dated settings to review."
            value={restoreId} onChange={(event) => setRestoreId(event.target.value)} disabled={!history?.length}>
            {!history?.length && <option value="">{historyError ? 'Archive unavailable' : history ? 'No saved points' : 'Loading…'}</option>}
            {history?.map((preset, index) => <option value={preset.id} key={preset.id}>
              {preset.day}{preset.saved_at ? ` · ${savedTime.format(new Date(preset.saved_at))}` : ''}
              {index === 0 ? ' · Last saved' : ''}
            </option>)}
          </select>
        </label>}
      {confirm === 'restore' && historyError && <p role="alert">{historyError}</p>}
      <label className="pp-alignment-include-vi">
        <input data-help="Include the listed SuperVision channels in this operation."
          type="checkbox" checked={includeVI} onChange={(event) => setIncludeVI(event.target.checked)} />
        Include SuperVision phase, focus, H2 and V2
      </label>
      <button
        data-help={confirm === "restore" ? "Apply the reviewed setpoints to the selected channels." : "Start automatic alignment. The controller will adjust the selected channels."} type="button" disabled={busy || scanning || unavailable || (confirm === 'restore' && !selectedPreset)}
        onClick={() => submit(confirm)}>Confirm {confirm}</button>
      <button data-help="Return without applying the pending operation." type="button" onClick={() => setConfirm('')}>Cancel</button>
    </div>}
    {(message || job?.phase) && <p role="status">{message || job.phase}</p>}
    {(error || serviceError || job?.error) && <p role="alert">{error || serviceError || job.error}</p>}
    {job?.result && <p>{job.result.baseline_mod.toFixed(2)} → {job.result.final_mod.toFixed(2)} mOD</p>}
    {!!job?.comparisons?.length && <details>
      <summary data-help="Compare the starting settings, individual trials and the best result.">Search comparisons ({job.comparisons.length})</summary>
      <table>
        <thead><tr><th>Control</th><th>Setpoint</th><th>OD (mOD)</th><th>Best (mOD)</th></tr></thead>
        <tbody>{job.comparisons.map((trial, index) => <tr key={index}>
          <td>{alignmentControlLabel(trial.channel)}</td><td>{(trial.value ?? trial.current_a).toFixed(3)} {trial.unit || 'A'}</td>
          <td>{trial.score_mod.toFixed(2)}</td><td>{trial.best_mod.toFixed(2)}</td>
        </tr>)}</tbody>
      </table>
    </details>}
    </section>
  </>;
}
