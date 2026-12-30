import React, {useEffect, useRef, useState} from 'react';
import {createPortal} from 'react-dom';
import VD2CameraServer from './VD2CameraServer';

const choices = [
  ['previous', 'Previous camera configuration'],
  ['alignment', 'Return to Alignment'],
  ['point', 'Previous measurement point'],
  ['default', 'Standard preparation · 1 us on cold startup'],
  ['dark', 'Dark checkout · flashlamp off'],
];

export default function VD2PrepareChoice({onCancel, onConfirm}) {
  const [options, setOptions] = useState(null);
  const [selected, setSelected] = useState('alignment');
  const [scope, setScope] = useState(true);
  const [backend, setBackend] = useState('dcam');
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const cancel = useRef(null);
  useEffect(() => {
    const previous = document.activeElement;
    cancel.current?.focus();
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 8000);
    let active = true;
    (async () => {
      try {
        const response = await fetch('/api/pump-probe-vd2/recovery/options', {credentials: 'include', signal: controller.signal});
        if(response.status===404)throw new Error('Saved camera configurations require a Web update.');
        const payload = await response.json();
        if (!response.ok || !payload.success || !payload.options) throw new Error(payload.error || 'Saved camera configurations require a Web update.');
        if (active) {
          setOptions(payload.options);
          const current = payload.options.camera_backend || 'dcam';
          setBackend(current);
          setSelected(current === 'lima' ? 'dark' : payload.options.previous ? 'previous' : 'alignment');
        }
      } catch (cause) {
        if (active) {setError(cause.name === 'AbortError' ? 'Saved camera configurations timed out.' : cause.message); setSelected('default');}
      } finally {clearTimeout(timer); if (active) setLoading(false);}
    })();
    return () => {active = false; controller.abort(); clearTimeout(timer); previous?.focus();};
  }, []);
  const confirm = () => {
    if (loading || (selected !== 'default' && !options)) return;
    const choice = selected === 'default' ? undefined : {restore_mode: selected, restore_id: options[selected]?.id || null};
    const setup = options?.camera_backend ? {...choice, camera_backend: backend} : choice;
    onConfirm(options?.prepare_scope_available && selected !== 'dark' && scope
      ? {...setup, prepare_scope: true} : setup);
  };
  const keyDown = event => {
    if (event.key === 'Escape') {event.preventDefault(); onCancel();}
    if (event.key === 'Tab') {
      const elements = Array.from(event.currentTarget.querySelectorAll('button:not(:disabled),input:not(:disabled),select:not(:disabled)'));
      const first = elements[0], last = elements[elements.length - 1];
      if (event.shiftKey && document.activeElement === first) {event.preventDefault(); last?.focus();}
      else if (!event.shiftKey && document.activeElement === last) {event.preventDefault(); first?.focus();}
    }
  };
  return createPortal(<div className="experiment-confirmation-backdrop">
    <section className="experiment-shutdown-confirmation experiment-restore-choice" role="dialog" aria-modal="true"
      aria-labelledby="vd2-prepare-choice-title" onKeyDown={keyDown}>
      <h2 id="vd2-prepare-choice-title">Prepare VD2 · return to</h2>
      {options?.camera_backend && <VD2CameraServer backend={backend} switchable={options.camera_switchable}
        onChange={value => {
          setBackend(value);
          if (value === 'lima') setSelected('dark');
        }} />}
      {backend === 'lima' && <p>Dark checkout only. Both shutters stay closed. Gain stays at zero. DG645 uses its internal 5 Hz clock in Operate.</p>}
      {loading && <p role="status">Reading saved camera configurations…</p>}
      {error && <p role="alert">{error} Standard preparation is available; no saved settings will be applied.</p>}
      {choices.filter(([key]) => key !== 'dark' || options?.dark_checkout_available).map(([key, label]) => {
        const saved = options?.[key];
        const disabled = loading || (backend === 'lima' && key !== 'dark')
          || (['previous', 'point'].includes(key) && !saved) || (key === 'alignment' && !options);
        return <label key={key} className={`experiment-restore-option${disabled ? ' is-disabled' : ''}`}>
          <input data-help="Choose the setup VD2 will use during preparation. Unavailable entries cannot be restored."
            type="radio" name="vd2-return-to" value={key} checked={selected === key} disabled={disabled}
            onChange={() => setSelected(key)} />
          <span>{label}<small>{saved
            ? `${saved.settings.time_range} · ${saved.settings.streak_mode} · ${new Date(saved.created_at).toLocaleString()}`
            : key === 'alignment' ? '1 us · saved regions in this browser' : key === 'default' ? 'Keep current time range · finish in Focus'
              : key === 'dark' ? 'Focus · shutters closed · dark test recording' : 'No saved return point yet'}</small></span>
        </label>;
      })}
      {options?.prepare_scope_available && selected !== 'dark' &&
        <label className="experiment-restore-option">
          <input data-help="Include WaveSurfer checks at the end of preparation. Allow up to three minutes for startup."
            type="checkbox" checked={scope} onChange={event => setScope(event.target.checked)} />
          <span>Prepare WaveSurfer 10 · photodiode
            <small>Switch on the oscilloscope now. Allow up to 3 minutes while VD2 starts. Check C1 (DG645 E, 50 Ω) and C2 (photodiode, 1 MΩ). Settings are verified last. Clear to skip.</small>
          </span>
        </label>}
      <p>Live stops before preparation. Preparation finishes in Focus with both shutters closed. Magnets and stages are not moved.</p>
      <p role="note">Xe lamp cooling uses VD2 PDU output 2. Switch off the Xe lamp manually. Keep output 2 powered for cooling during and after Unprepare.</p>
      <div className="experiment-confirmation-actions">
        <button data-help="Return without preparing VD2."
          ref={cancel} type="button" className="experiment-confirmation-cancel" onClick={onCancel}>Cancel</button>
        <button data-help="Stop Live and begin equipment preparation with the selected options."
          type="button" className="experiment-prepare-button" disabled={loading} onClick={confirm}>Prepare VD2</button>
      </div>
    </section>
  </div>, document.body);
}
