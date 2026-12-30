import React, { useEffect, useRef, useState } from 'react';
import useAlignmentLightTheme from './useAlignmentLightTheme';
import AcquisitionCommands, { useSupervisionVICommand, useSupervisionVISequence } from '../AcquisitionCommands';
import { elyseSupervisionClient } from '../api/elyseSupervisionClient';
import { lineValue } from '../SupervisionWorkspace';
import { AlignmentChannels, ChannelScope, vd2Magnets as magnetRows } from './AlignmentChannels';
import useAcquisitionTelemetry from '../useAcquisitionTelemetry';
import { VD2AlignmentMagnets } from './VD2Alignment';
import NeutralDensityFilter from './NeutralDensityFilter';
import { DeskIcon } from './VD2DeskGraphics';
import { zeroElyseMagnets } from '../vd2ElyseZero';
import { VD2WorkspaceContext } from './VD2OperatorWorkspace';
import './VD2AlignmentControls.css';

export default function VD2AlignmentControls({ measurements, live, readOnly, onRunning }) {
  const lightTheme = useAlignmentLightTheme();
  const telemetry = useAcquisitionTelemetry(elyseSupervisionClient);

  return <div className={`vd2-alignment-controls${lightTheme ? ' is-light' : ''}`}>
    <AcquisitionCommands client={elyseSupervisionClient} onVICommand={telemetry.refresh}>
      <VD2MagnetPanels measurements={measurements} onRunning={onRunning} live={live} readOnly={readOnly} telemetry={telemetry} />
    </AcquisitionCommands>
  </div>;
}

function VD2MagnetPanels({ measurements, live, readOnly, telemetry, onRunning }) {
  const minimal = Boolean(React.useContext(VD2WorkspaceContext));
  const [alignmentRunning, setAlignmentRunning] = useState(false);
  useEffect(() => {
    if (!alignmentRunning) return undefined;
    onRunning?.(true);
    return () => onRunning?.(false);
  }, [alignmentRunning, onRunning]);
  const [targetBusy, setTargetBusy] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const [zeroRunning, setZeroRunning] = useState(false);
  const [message, setMessage] = useState(null);
  const manualZero = useRef(null);
  const locked = useRef(readOnly);
  locked.current = readOnly;
  useEffect(() => () => manualZero.current?.abort(), []);
  const command = useSupervisionVICommand('magnets.zero', 'Elyse magnet supplies at 0 V');
  const supervisionSequence = useSupervisionVISequence();
  const canZero = Boolean(command && supervisionSequence && !readOnly && !targetBusy);

  const readElyse = async () => {
    const payload = await elyseSupervisionClient.telemetry();
    if (payload.server_state !== 'ON') throw new Error('Elyse telemetry is unavailable.');
    return magnetRows.map(row => {
      const sample = lineValue(row.consigne, { payload });
      if (sample.quality !== 'FRESH') throw new Error(`${row.label} Elyse setpoint is unavailable or stale.`);
      return { id: row.index, name: row.label, value: sample.value };
    });
  };
  const zeroElyse = (signal, report) => zeroElyseMagnets({
    telemetry: () => elyseSupervisionClient.telemetry(signal),
    sequence: supervisionSequence,
    checkpoint: () => {
      if (signal.aborted || locked.current) throw new Error('Elyse zeroing stopped. Check both lines.');
    },
    report,
  });

  const zeroElyseOnly = async () => {
    if (!canZero || alignmentRunning || manualZero.current
      || !window.confirm('Zero VD2 and direct line magnets in 1 A steps, Focale in 10 A steps, then apply 0 V? X10 may be selected. H5 and phase stay unchanged.')) return;
    const controller = new AbortController();
    manualZero.current = controller;
    setZeroRunning(true);
    setMessage(null);
    try {
      await zeroElyse(controller.signal, text => setMessage({text}));
      setMessage({ text: 'Verified 18 Elyse setpoints at zero including Focale. H5 and phase unchanged.' });
    } catch (error) {
      setMessage({ text: controller.signal.aborted ? 'Zeroing stopped. Check both lines.' : error.message, error: true });
    } finally {
      manualZero.current = null;
      setZeroRunning(false);
    }
  };

  return <>
    <NeutralDensityFilter compact readOnly={readOnly || alignmentRunning || zeroRunning} />
    <VD2AlignmentMagnets measurements={measurements} live={live} readOnly={readOnly || zeroRunning} targetBusy={targetBusy} showAllSlots={expanded}
      renderToolbar={actions => <ChannelScope expanded={expanded} onChange={setExpanded} disabled={targetBusy}>
        {actions}
      </ChannelScope>}
      onRunning={setAlignmentRunning} zeroElyse={canZero ? zeroElyse : null}
      elyse={{ read: readElyse, sequence: supervisionSequence, telemetry: elyseSupervisionClient.telemetry }} />
    <section className="vd2-elyse-magnets" aria-label="Elyse magnet controls">
      <header className="vd2-magnet-header"><h2><DeskIcon name="magnet" />ELYSE magnets</h2>
        {zeroRunning
          ? <button data-help="Request cancellation of the zeroing sequence. Check which channels have already changed."
            type="button" className="vd2-stop" onClick={() => manualZero.current?.abort()}>Stop</button>
          : <button type="button" className="vd2-elyse-zero" title="Zero ELYSE magnets on both lines" onClick={zeroElyseOnly}
              disabled={alignmentRunning || !canZero}>0 V</button>}
      </header>
      <AlignmentChannels vd2 minimal={minimal} expanded={expanded} telemetry={telemetry} readOnly={readOnly || alignmentRunning || zeroRunning}
        onTargetBusy={setTargetBusy} />
      {message && <p role={message.error ? 'alert' : 'status'}>{message.text}</p>}
    </section>
  </>;
}
