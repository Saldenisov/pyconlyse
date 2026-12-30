import React, { useEffect, useState } from 'react';
import { postTreatment } from '../api/treatmentClient';
import { formatFileSize, formatFrameCount, formatTimeRange, formatWavelengthRange } from '../TabsControl.PROFILE_PRESETS';
import TreatmentError from './TreatmentError';
import './TreatmentFileDetails.css';

export default function TreatmentFileDetails({ file, summary, sessionId, onClose, busy }) {
  const [notes, setNotes] = useState(null);
  const [draft, setDraft] = useState('');
  const [error, setError] = useState('');
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [reload, setReload] = useState(0);
  const isH5 = /\.h(?:5|df5)$/i.test(file.path);
  const dirty = notes && draft !== notes.description;

  useEffect(() => {
    if (!isH5) return undefined;
    let active = true;
    setError('');
    postTreatment(sessionId, '/api/treatment/sample-notes', { file_path: file.path })
      .then(result => {
        if (!active) return;
        setNotes(result.notes);
        setDraft(result.notes.description);
      })
      .catch(cause => { if (active) setError(cause.message); });
    return () => { active = false; };
  }, [file.path, isH5, sessionId, reload]);

  function close() {
    if (!saving && (!dirty || window.confirm('Discard changes to the sample description?'))) onClose();
  }

  async function save() {
    setSaving(true);
    setError('');
    try {
      const result = await postTreatment(sessionId, '/api/treatment/sample-description', {
        file_path: file.path, revision: notes.revision, description: draft,
      });
      setNotes({ ...notes, ...result.notes });
      setSaved(true);
    } catch (cause) {
      setError(cause.message);
    } finally {
      setSaving(false);
    }
  }

  const voice = notes?.voice;
  return <div className="treatment-dialog-backdrop">
    <section role="dialog" aria-modal="true" aria-label="File details" className="treatment-manifest-dialog"
      onKeyDown={event => { if (event.key === 'Escape') close(); }}>
      <header><h2>{file.name}</h2><button data-help="Close the file notes and metadata panel." type="button" autoFocus aria-label="Close file details"
        disabled={saving} onClick={close}>×</button></header>
      <dl className="treatment-file-details">
        <dt>Path</dt><dd>{file.path}</dd>
        <dt>Size</dt><dd>{formatFileSize(notes?.size_bytes ?? file.size_bytes)}</dd>
        {summary && !summary.loading && !summary.error && <>
          <dt>Frames</dt><dd>{formatFrameCount(summary)}</dd>
          <dt>Time</dt><dd>{formatTimeRange(summary)}</dd>
          <dt>Wavelength</dt><dd>{formatWavelengthRange(summary)}</dd>
        </>}
      </dl>
      {isH5 && <div className="treatment-sample-notes">
        {!notes && !error && <span role="status">Reading sample notes…</span>}
        {notes && <>
          <strong>Voice note</strong>
          {voice ? <audio controls preload="metadata" aria-label="Voice note"
            src={'data:' + voice.mime + ';base64,' + voice.data} /> :
            <span>{notes.voice_error || 'No recording in this file.'}</span>}
          {voice && <><strong>Original transcript</strong>
            <div className="sample-transcript">{voice.transcript || 'No transcript saved.'}</div></>}
          <label htmlFor="treatment-sample-description">Sample description</label>
          <textarea data-help="Edit the sample description. The original recording is retained."
            id="treatment-sample-description" rows={4} maxLength={4000} value={draft}
            readOnly={Boolean(notes.read_only) || saving}
            onChange={event => { setDraft(event.target.value); setSaved(false); }} />
          {notes.read_only ? <span>{notes.read_only}</span> : <div className="sample-edit-actions">
            <button data-help="Write the edited sample description to the selected recording."
              type="button" disabled={saving || busy || !dirty} onClick={save}>
              {saving ? 'Saving…' : 'Save description'}</button>
            <button data-help="Discard unsaved edits and return to the last loaded description."
              type="button" disabled={!dirty || saving} onClick={() => {
              setDraft(notes.description); setError(''); setSaved(false);
            }}>Undo changes</button>
            {saved && <span role="status">{notes.manifest ? 'Saved to H5 and project manifest.' : 'Saved to H5.'}</span>}
          </div>}
        </>}
        {error && <><TreatmentError message={error} />
          <button data-help="Read the saved notes again. Unsaved edits may be discarded." type="button" onClick={() => {
            if (dirty && !window.confirm('Discard changes and reload the saved description?')) return;
            setNotes(null); setSaved(false); setReload(value => value + 1);
          }}>Reload notes</button></>}
      </div>}
      {summary?.loading && <p role="status">Reading file details…</p>}
      {summary?.error && <TreatmentError message={summary.error} />}
    </section>
  </div>;
}
