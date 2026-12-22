import React from 'react';
import workspace from '../elyseSupervisionWorkspace.json';
import { LineCommand, LineReading, lineSourceTitle, lineValue } from '../SupervisionWorkspace';
import { targetLimits } from '../elyseAlignmentTarget';
import ElyseTarget from './ElyseTarget';
import './AlignmentChannels.css';

const lines = Object.entries(workspace.lines).flatMap(([line, definition]) =>
  definition.rows.map(row => ({ ...row, commandLine: line, label: row.label
    .replace(/^Correcteur /, '').replace('Quadrupôle', 'Quadrupole').replace('Dipôle', 'Dipole') })));
const shared = ['Focale', 'Phase HF / Laser'];
const direct = ['H2', 'V2'];
export const vd2Magnets = lines.filter(row => row.commandLine === 'deviated'
  && ['Quadrupole 1', 'Quadrupole 2', 'Triplet 2-1', 'Triplet 2-2', 'V4'].includes(row.label));

export function ChannelScope({ expanded, onChange, disabled, children }) {
  return <div className="alignment-channel-scope">
    <strong>iTest + ELYSE</strong>
    {children}
    <button type="button" aria-expanded={expanded} disabled={disabled} onClick={() => onChange(!expanded)}
      title={expanded ? 'Return to the alignment channels' : 'Show all iTest slots and both ELYSE beamlines'}>
      {expanded ? 'Show fewer' : 'Show all'}
    </button>
  </div>;
}

function CurrentValue({row, telemetry}) {
  const phase = row.label === 'Phase HF / Laser';
  const field = phase ? 'consigne' : 'lecture';
  const sample = lineValue(row[field], telemetry);
  const digits = targetLimits(row).digits;
  const value = sample.quality === 'FRESH' && telemetry.payload?.server_state === 'ON'
    ? Number(sample.value.toFixed(digits)).toFixed(digits) : '—';
  return <output className="elyse-measured" aria-label={row.label + (phase ? ' setpoint' : ' measured')}
    title={lineSourceTitle(row, field, sample.quality)}>{phase && 'Set '}{value}{!phase && ' '}{row.unit}</output>;
}

export function AlignmentChannels({ vd2 = false, expanded, telemetry, readOnly, onTargetBusy, minimal = false }) {
  const jobs = React.useRef(new Set());
  const tail = React.useRef(Promise.resolve());
  const [active, setActive] = React.useState(false);
  const turn = work => {
    const current = tail.current.then(work);
    tail.current = current.catch(() => {});
    return current;
  };
  const [manual, setManual] = React.useState(null);
  const changeActive = (id, started) => {
    const wasBusy = jobs.current.size > 0;
    if (started) jobs.current.add(id);
    else jobs.current.delete(id);
    const busy = jobs.current.size > 0;
    if (busy !== wasBusy) { setActive(busy); onTargetBusy?.(busy); }
  };
  const prefix = vd2 ? 'vd2-elyse-magnet' : 'pp-alignment-vi';
  const heading = vd2 ? 'h3' : 'h4';
  const rows = expanded ? lines : lines.filter(row => shared.includes(row.label)
    || (vd2 ? vd2Magnets.includes(row) : direct.includes(row.label)));
  const directGroup = ['direct', 'V0 · Direct'];
  const vd2Group = ['deviated', 'VD2 · Deviated'];
  const groups = expanded ? (vd2 ? [vd2Group, directGroup] : [directGroup, vd2Group]) : [[null, 'Alignment']];
  return groups.map(([line, title]) => <React.Fragment key={title}>
    {line && <strong className="alignment-line-title">{title} · {workspace.lines[line].rows.length}</strong>}
    <div className={minimal ? 'elyse-compact' : prefix + '-grid'}>
      {minimal && <div className="elyse-columns magnet-columns"><span>Name</span><span>Current</span><span>Target</span></div>}
      {rows.filter(row => !line || row.commandLine === line).map(row =>
        <section className={minimal ? 'elyse-row' : vd2 ? prefix : prefix + '-control'} key={row.uid} aria-label={row.label}>
          {minimal ? <>
            <button type="button" className="elyse-name" title="Show manual controls"
              aria-expanded={manual === row.uid} onClick={() => setManual(manual === row.uid ? null : row.uid)}>
              {row.label}
            </button>
            <CurrentValue row={row} telemetry={telemetry}/>
          </> : <>{React.createElement(heading, null, row.label)}
          <div className={prefix + '-readings'}>
            <LineReading row={row} field="consigne" telemetry={telemetry} labelOverride="Setpoint" />
            <LineReading row={row} field="lecture" telemetry={telemetry} labelOverride="Readback" />
          </div></>}
          <ElyseTarget arrows={vd2 || minimal} minimal={minimal} row={row} telemetry={telemetry} readOnly={readOnly}
            turn={turn} queueActive={active} onActive={changeActive} />
          {minimal && manual === row.uid && row.label === 'Phase HF / Laser' &&
            <div className="elyse-hf1"><LineReading row={row} field="lecture" telemetry={telemetry}/></div>}
          {(!minimal || manual === row.uid) && <div className={prefix + '-buttons'}>
            {row.native_buttons.slice(vd2 || expanded ? 0 : 2).map(control =>
              <LineCommand key={control.native_uid} row={row} control={control} line={row.commandLine} readOnly={readOnly || active} />)}
          </div>}
        </section>)}
    </div>
  </React.Fragment>);
}

