import SampleStageControl from './SampleStageControl';
import { useState } from 'react';
import { SAMPLE_STAGE_MIN_MM, SAMPLE_STAGE_MAX_MM, formatStageMm } from './shared';

function readOffset(key) {
  try {
    const offset = Number(window.localStorage.getItem(key));
    return Number.isFinite(offset) ? offset : 0;
  } catch {
    return 0;
  }
}

export default function AlignmentSampleStage({
  originKey, positionMm, available, moving, ...props
}) {
  const storageKey = `pyconlyse-v0-sample-origin:${originKey}`;
  const [offset, setOffset] = useState(() => readOffset(storageKey));
  const [coordinateDraft, setCoordinateDraft] = useState('0');
  const [originStatus, setOriginStatus] = useState('');
  const chosenCoordinate = coordinateDraft.trim() === '' ? NaN : Number(coordinateDraft);
  const newOffset = chosenCoordinate - positionMm;

  function assignCoordinate() {
    if (!available || moving || !Number.isFinite(newOffset)) return;
    setOffset(newOffset);
    try {
      window.localStorage.setItem(storageKey, String(newOffset));
      setOriginStatus('');
    } catch {
      setOriginStatus('Origin saved for this view only.');
    }
  }

  return <SampleStageControl {...props} key={offset} alignment offset={offset} positionMm={positionMm}
    available={available} moving={moving}>
    <details>
      <summary data-help="Review how the local coordinate is defined for the sample stage.">Local origin</summary>
      <form className="motion-row" onSubmit={event => { event.preventDefault(); assignCoordinate(); }}>
        <label>Current point (mm)
          <input data-help="Enter the coordinate to assign to the current physical position."
            type="number" step="any" value={coordinateDraft} onChange={event => setCoordinateDraft(event.target.value)} />
        </label>
        <button type="submit" disabled={!available || moving || !Number.isFinite(newOffset)}
          title="Assign a coordinate without moving the stage. Stored in this browser for Alignment.">Assign</button>
      </form>
      <small aria-live="polite">
        {originStatus || `Alignment travel: ${formatStageMm(SAMPLE_STAGE_MIN_MM + offset)} to ${formatStageMm(SAMPLE_STAGE_MAX_MM + offset)} mm`}
      </small>
    </details>
  </SampleStageControl>;
}
