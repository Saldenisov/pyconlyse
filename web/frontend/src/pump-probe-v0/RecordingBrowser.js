import { useCallback, useEffect, useRef, useState } from 'react';
import { API_BASE, displayPathTail, pumpProbeRequest } from './shared';
import RecordingSummary from './RecordingSummary';
import HelpLink from '../operator-help/HelpLink';

const activeStatuses = new Set(['preparing', 'running', 'stopping']);
const soundSource = `${API_BASE}/data/completion-sound`;
const deployedSound = '/static/media/v0-completion.wav';
const completionKey = 'pyconlyse.v0.sounded-completions';
const calibrationPass = /^water-real-zero-[0-9a-f]{12}-(?:coarse|refine|fine)(?:-[\w-]+)?$/;

async function loadRecordingList(scope, signal) {
  try {
    return await pumpProbeRequest(`/data/recordings?${scope}`, { signal });
  } catch (error) {
    if (error.status !== 404) throw error;
  }
  // The static bundle can be updated while the previous Web backend is running.
  const params = new URLSearchParams(scope);
  const path = params.get('path') || params.get('output_dir')?.replace(/[\\/][^\\/]+$/, '') || '';
  const list = path => pumpProbeRequest(`/data/list?path=${encodeURIComponent(path)}`, { signal });
  const root = await list(path);
  const folders = (root.entries || []).filter(entry => entry.is_dir);
  const recordings = (listing, folder = '') => (listing.entries || [])
    .filter(entry => entry.is_file && /^v0_.*\.h5$/i.test(entry.name))
    .map(entry => ({ path: entry.path, file_name: entry.name, sample_name: folder || entry.name, folder }));
  const entries = recordings(root);
  for (let index = 0; index < folders.length && !signal.aborted; index += 4) {
    const batch = await Promise.allSettled(folders.slice(index, index + 4)
      .map(async folder => recordings(await list(folder.path), folder.name)));
    batch.forEach(result => {
      if (result.status === 'fulfilled') entries.push(...result.value);
    });
  }
  entries.sort((a, b) => b.file_name.localeCompare(a.file_name));
  return { path: root.path, entries };
}

export function useV0CompletionSound(run) {
  const [enabled, setEnabled] = useState(true);
  const audio = useRef(null);
  const previousRun = useRef(null);
  const lastSound = useRef(null);
  const { status, sample_name: sampleName } = run || {};
  const id = run?.id || run?.artifacts?.h5;

  const announce = useCallback((key) => {
    if (!enabled || !key) return;
    const playOnce = () => {
      if (lastSound.current === key) return;
      try {
        const recent = JSON.parse(window.localStorage.getItem(completionKey) || '[]');
        if (recent.includes(key)) return;
        window.localStorage.setItem(completionKey, JSON.stringify([...recent.slice(-31), key]));
      } catch {
        // The current tab can still remember the most recent sound.
      }
      lastSound.current = key;
      const sound = audio.current || (audio.current = new Audio(soundSource));
      sound.currentTime = 0;
      sound.play().catch(error => {
        if (error.name !== 'NotSupportedError' || sound.src.endsWith(deployedSound)) throw error;
        audio.current = new Audio(deployedSound);
        return audio.current.play();
      }).catch(error => {
        if (error.name === 'NotSupportedError' && window.speechSynthesis && window.SpeechSynthesisUtterance) {
          const announcement = new window.SpeechSynthesisUtterance('Research complete');
          announcement.lang = 'en-US';
          window.speechSynthesis.speak(announcement);
        }
      });
    };
    if (navigator.locks?.request) navigator.locks.request(completionKey, playOnce).catch(playOnce);
    else playOnce();
  }, [enabled]);

  useEffect(() => {
    if (!status) return;
    const previous = previousRun.current;
    previousRun.current = { id, status };
    if (id && status === 'completed' && activeStatuses.has(previous?.status)
        && (!previous.id || previous.id === id) && !calibrationPass.test(sampleName || '')) {
      announce(`run:${id}`);
    }
  }, [announce, id, sampleName, status]);

  return { enabled, announce, toggle: () => setEnabled(value => !value) };
}

export default function RecordingBrowser({
  project, run, liveSelected, selectedPath, onLive, onOpen, opening, openError, sound,
  onContinue, continueDisabled, summaryDisabled,
}) {
  const [listing, setListing] = useState({ path: '', entries: [] });
  const [error, setError] = useState('');
  const [search, setSearch] = useState('');
  const [refresh, setRefresh] = useState(0);
  const [summaryEntry, setSummaryEntry] = useState(null);
  const { output_dir: outputDir, status, artifacts, sample_name: sampleName } = run || {};
  const scope = project ? `path=${encodeURIComponent(project)}`
    : outputDir ? `output_dir=${encodeURIComponent(outputDir)}` : '';
  const savedPath = artifacts?.h5;
  const active = activeStatuses.has(status);
  const canShowSummary = !active && !summaryDisabled;

  useEffect(() => {
    setSummaryEntry(null);
  }, [canShowSummary, scope]);

  const showSummary = (event, entry) => {
    if (!canShowSummary) return;
    event.preventDefault();
    setSummaryEntry(entry);
  };

  useEffect(() => {
    const request = new AbortController();
    setError('');
    loadRecordingList(scope, request.signal)
      .then(result => {
        if (!request.signal.aborted) setListing({ ...result, scope });
      })
      .catch(error => {
        if (!request.signal.aborted) setError(error.message);
      });
    return () => request.abort();
  }, [scope, refresh, savedPath]);

  const query = search.trim().toLowerCase();
  const entries = (listing.scope === scope ? listing.entries || [] : []).filter(entry =>
    [entry.sample_name, entry.folder, entry.file_name].some(value => value?.toLowerCase().includes(query)));
  const canContinue = selectedPath && entries.some(entry => entry.path === selectedPath
    && ['stopped', 'fault', 'interrupted'].includes(entry.status));

  return (
    <aside className="pp-recordings pp-panel" aria-label="Recordings">
      <header className="pp-recordings-header">
        <strong>Recordings</strong>
        <button type="button" className="pp-icon-button" aria-label="Completion sound" aria-pressed={sound.enabled}
          title={sound.enabled ? 'Mute completion sound' : 'Enable completion sound'} onClick={sound.toggle}>
          <span aria-hidden="true">{sound.enabled ? '🔊' : '🔇'}</span>
        </button>
        <button type="button" className="pp-icon-button" aria-label="Refresh recordings" title="Refresh recordings"
          onClick={() => setRefresh(value => value + 1)}>↻</button>
      </header>
      {listing.scope === scope && listing.path && <div className="pp-recordings-folder" title={listing.path}>
        {displayPathTail(listing.path)}
      </div>}
      <button data-help="Return the OD map to the active recording without stopping the scan."
        type="button" className="pp-recording pp-recording-live" aria-pressed={liveSelected} onClick={onLive}>
        <strong>{active ? sampleName || 'Current sample' : 'Current run'}</strong>
        {active && <small role="status">{status === 'running' ? 'Recording' : status === 'preparing' ? 'Preparing' : 'Stopping'}</small>}
      </button>
      <input data-help="Find a saved measurement in the current folder."
        type="search" aria-label="Filter recordings" placeholder="Find sample" value={search}
        onChange={event => setSearch(event.target.value)} />
      {error || openError ? <small role="alert">{error || openError}
        <HelpLink area="v0" message={error || openError} fallback="v0-resume" />
      </small> : null}
      {opening && <small role="status">Opening recording…</small>}
      <ul className="pp-recording-list">
        {entries.map(entry => <li key={entry.path}>
          <button type="button" className="pp-recording" aria-pressed={selectedPath === entry.path}
            data-help={canShowSummary
              ? `Right-click or press Shift+F10 for the scan range and peak OD. Click to open ${entry.path}`
              : `Open this recording without stopping the scan. Summary is available when idle. ${entry.path}`}
            onClick={() => onOpen(entry.path)}
            onContextMenu={(event) => showSummary(event, entry)}
            onKeyDown={(event) => {
              if (event.key === 'ContextMenu' || (event.shiftKey && event.key === 'F10')) showSummary(event, entry);
            }}>
            <strong>{entry.sample_name}</strong>
            <small>{entry.folder && entry.folder !== entry.sample_name ? `${entry.folder} · ` : ''}
              {entry.file_name.match(/^v0_(\d{8})_(\d{2})(\d{2})(\d{2})/i)?.slice(2).join(':') || entry.file_name}
              {entry.status && entry.status !== 'completed' ? ` · ${entry.status}` : ''}</small>
          </button>
        </li>)}
      </ul>
      {!entries.length && listing.scope === scope && !error && <small>{query ? 'No matching recordings' : 'No saved recordings'}</small>}
      {canContinue && <button data-help="Resume the selected H5 from its recorded progress. Check the sample and original scan settings first."
        type="button" className="pp-icon-button" disabled={continueDisabled || opening}
        onClick={() => onContinue(selectedPath)}>Continue selected run</button>}
      {canShowSummary && summaryEntry && <RecordingSummary entry={summaryEntry} onClose={() => setSummaryEntry(null)} />}
    </aside>
  );
}
