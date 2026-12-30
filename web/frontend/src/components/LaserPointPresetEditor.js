import React, { useEffect, useRef, useState } from 'react';

export const editablePointTarget = (role, value) => (
  /diaphragm|halfwave/i.test(role)
  && typeof value === 'number'
  && Number.isFinite(value)
);

export const opticLabel = (role) => String(role)
  .replace(/^MainLaserDiaphragm/i, 'Main Laser ')
  .replace(/^CrimpingDiaphragm/i, 'Clean Pinhole ');

export const orderedPointEntries = (settings) => Object.entries(settings).sort(([a], [b]) => {
  const priority = (role) => (/^MainLaserDiaphragm/i.test(role) ? 0
    : (/diaphragm/i.test(role) ? 1 : 2));
  return priority(a) - priority(b) || a.localeCompare(b, undefined, { numeric: true });
});

const LaserPointPresetEditor = ({ point, optics = [], disabled, applyDisabled, error, onSave, onClose }) => {
  const dialogRef = useRef(null);
  const entries = orderedPointEntries(point.settings).filter(([role]) => !point.role || role === point.role);
  const keepsMainAperture = /^point[1-6]$/i.test(point.name);
  const retainedInput = (role) => keepsMainAperture && /^MainLaserDiaphragm/i.test(role);
  const [draft, setDraft] = useState(() => Object.fromEntries(
    entries.filter(([role, value]) => editablePointTarget(role, value) && !retainedInput(role))
      .map(([role, value]) => [role, String(value)])
  ));
  const valid = Object.values(draft).length > 0 && Object.values(draft).every(
    (value) => value.trim() !== '' && Number.isFinite(Number(value))
      && Number(value) >= 0 && Number(value) <= 100
  );
  useEffect(() => {
    const previousFocus = document.activeElement;
    dialogRef.current?.querySelector('input, button')?.focus();
    return () => previousFocus?.focus();
  }, []);

  const handleKey = (event) => {
    if (event.key === 'Escape') onClose();
    if (event.key !== 'Tab') return;
    const fields = [...dialogRef.current.querySelectorAll('input:not(:disabled), button:not(:disabled)')];
    const next = event.shiftKey ? fields[fields.length - 1] : fields[0];
    const edge = event.shiftKey ? fields[0] : fields[fields.length - 1];
    if (document.activeElement === edge) {
      event.preventDefault();
      next?.focus();
    }
  };
  const save = (apply) => onSave(
    Object.fromEntries(Object.entries(draft).map(([role, value]) => [role, Number(value)])),
    apply
  );

  return (
    <div className="laser-point-editor-backdrop">
      <section
        ref={dialogRef}
        className="laser-point-editor"
        role="dialog"
        aria-modal="true"
        aria-label={point.role ? `Edit ${point.role} at P${point.number}` : `Edit P${point.number} preset`}
        onKeyDown={handleKey}
      >
        <h3>P{point.number} · {point.role ? opticLabel(point.role) : 'preset'}</h3>
        <table>
          <thead><tr><th>Optic</th><th>Target</th><th>Now</th></tr></thead>
          <tbody>
            {entries.map(([role, value]) => {
              const optic = optics.find((item) => item.role === role);
              return (
                <tr key={role}>
                  <th scope="row" title={role}>{opticLabel(role)}</th>
                  <td>{role in draft ? (
                    <label>
                      <input data-help="Target opening in percent for this diaphragm at the selected point."
                        type="number" min="0" max="100" step="0.1"
                        aria-label={`${role} target (%)`}
                        value={draft[role]}
                        disabled={disabled}
                        onChange={(event) => setDraft({ ...draft, [role]: event.target.value })}
                      /> %
                    </label>
                  ) : (retainedInput(role) ? 'Keep current' : (Array.isArray(value) ? value.join(' / ') : String(value)))}</td>
                  <td>{optic?.position === undefined || optic?.position === null
                    ? '—' : `${optic.position}${optic.unit === '%' ? '%' : ''}`}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
        <p>{point.role ? 'Save & move changes only this aperture.'
          : 'Save stores this preset. Save & apply also moves its optics.'}</p>
        {!valid && <p role="alert">Enter targets between 0 and 100%.</p>}
        {error && <div className="laser-inline-error" role="alert">{error}</div>}
        <div className="laser-point-editor-actions">
          <button data-help="Save these targets without moving the optics."
            type="button" disabled={disabled || !valid} onClick={() => save(false)}>Save preset</button>
          <button data-help="Save the preset and request a move to its targets."
            type="button" disabled={disabled || applyDisabled || !valid} onClick={() => save(true)}>
            {point.role ? 'Save & move' : 'Save & apply'}
          </button>
          <button data-help="Discard unsaved preset edits." type="button" onClick={onClose}>Cancel</button>
        </div>
      </section>
    </div>
  );
};

export default LaserPointPresetEditor;
