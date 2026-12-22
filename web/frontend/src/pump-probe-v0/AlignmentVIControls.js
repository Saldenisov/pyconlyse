import React, { useEffect } from 'react';
import AcquisitionCommands from '../AcquisitionCommands';
import { elyseSupervisionClient } from '../api/elyseSupervisionClient';
import workspace from '../elyseSupervisionWorkspace.json';
import { lineValue } from '../SupervisionWorkspace';
import { DeskIcon } from '../components/VD2DeskGraphics';
import { AlignmentChannels } from '../components/AlignmentChannels';
import useAcquisitionTelemetry from '../useAcquisitionTelemetry';

const labels = {
  'Phase HF / Laser': 'Phase HF / Laser',
  Focale: 'Focus',
  'Correcteur H2': 'HD (H2)',
  'Correcteur V2': 'VD (V2)',
};
const controls = workspace.lines.direct.rows.filter(({ label }) => Object.hasOwn(labels, label))
  .map((row) => ({ ...row, channel: labels[row.label] }));

export default function AlignmentVIControls({ readOnly, onSetpointsChange, expanded, onTargetBusy, minimal }) {
  const telemetry = useAcquisitionTelemetry(elyseSupervisionClient);
  useEffect(() => {
    if (!onSetpointsChange) return;
    const values = controls.flatMap((row) => {
      const { quality, value } = lineValue(row.consigne, telemetry);
      return quality === 'FRESH' ? [[row.channel, value]] : [];
    });
    onSetpointsChange(Object.fromEntries(values));
  }, [onSetpointsChange, telemetry]);
  return <section className="pp-alignment-vi" aria-label="ELYSE magnets">
    <header className="vd2-magnet-header"><h2><DeskIcon name="magnet" />ELYSE magnets</h2></header>
    <AcquisitionCommands client={elyseSupervisionClient} onVICommand={telemetry.refresh}>
      <AlignmentChannels minimal={minimal} expanded={expanded} telemetry={telemetry} readOnly={readOnly} onTargetBusy={onTargetBusy} />
    </AcquisitionCommands>
  </section>;
}
