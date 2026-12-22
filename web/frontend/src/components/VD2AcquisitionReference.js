import { useContext, useState } from 'react';
import { VD2WorkspaceContext } from './VD2OperatorWorkspace';
import VD2AcquisitionSection from './VD2AcquisitionSection';

export default function VD2AcquisitionReference({active, band, locked, correction, correctionRange,
  referenceConfirmed, canConfirmReference, onChangeCorrection, onConfirmReference, onResetReference,
  live, preview, automaticReference, referenceRun}) {
  const desk = useContext(VD2WorkspaceContext);
  const [manualReferenceOpen, setManualReferenceOpen] = useState(false);
  const displayedCenter = active ? band?.center_nm : correctionRange.center ?? correction.center;
  const displayedBandwidth = active && band ? 2 * band.half_width_nm : correctionRange.bandwidth ?? correction.bandwidth;
  const manualReference = <div className="vd2-protocol-settings vd2-paired-reference">
      <div className="vd2-paired-reference-fields">
        <label><span>Center (nm)</span><input type="number" min="1" step="any" value={displayedCenter ?? ''}
          disabled={locked || referenceConfirmed} onChange={event => onChangeCorrection('center', event.target.value)} /></label>
        <label><span>Bandwidth (nm)</span><input type="number" min="0.1" step="any" value={displayedBandwidth ?? ''}
          disabled={locked || referenceConfirmed} onChange={event => onChangeCorrection('bandwidth', event.target.value)} /></label>
        <label><span>Start row</span><input type="number" min="0" step="1"
          value={active ? band?.monitor_start ?? correction.monitorStart ?? '0' : correction.monitorStart ?? '0'}
          disabled={locked || referenceConfirmed} onChange={event => onChangeCorrection('monitorStart', event.target.value)} /></label>
        <label><span title="Exclusive">End row</span><input aria-label="End row (exclusive)" type="number" min="2" step="1"
          value={active ? band?.monitor_rows ?? correction.monitorRows : correction.monitorRows}
          disabled={locked || referenceConfirmed} onChange={event => onChangeCorrection('monitorRows', event.target.value)} /></label>
      </div>
      <div className="vd2-paired-reference-actions">
        <button type="button" disabled={locked || (!referenceConfirmed && !canConfirmReference)}
          onClick={onConfirmReference}>{referenceConfirmed ? 'Edit reference' : 'Fix reference'}</button>
        <button type="button" disabled={locked} onClick={onResetReference}>Reset</button>
      </div>
    </div>;
  const manualReferenceHint = !referenceConfirmed && !active && (live && preview?.calibration_error
      ? <small role="alert">The dashed box is a pixel guide. {preview.calibration_error}.</small>
      : <small role="status">{!live
        ? 'Start Live to inspect the pre-pulse reference.'
        : canConfirmReference
          ? 'Drag the reference box on the live image, then click Fix reference.'
          : 'A fresh calibrated frame and a valid pre-pulse window are required.'}</small>);
  const showManualReference = !automaticReference || (!referenceRun && manualReferenceOpen);
  return (
    <VD2AcquisitionSection title="Spectral reference" className="vd2-reference-panel" reveal={Boolean(referenceRun)}
      badge={desk ? referenceConfirmed ? 'Fixed' : 'Set in Live' : undefined}>
      <div className="vd2-spectral-range vd2-reference-controls">
        {automaticReference && <div className="vd2-reference-row">
          {automaticReference}
          {!referenceRun && <button type="button" className="vd2-manual-reference-toggle" aria-expanded={manualReferenceOpen}
            onClick={() => setManualReferenceOpen(current => !current)}>Manual reference</button>}
        </div>}
        {showManualReference && manualReference}
        {showManualReference && manualReferenceHint}
      </div>
    </VD2AcquisitionSection>
  );
}
