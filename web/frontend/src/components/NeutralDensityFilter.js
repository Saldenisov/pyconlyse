import React, { useEffect, useRef, useState } from 'react';
import { fetchWithHardwareApproval } from '../api/csrfRequest';
import useAlignmentLightTheme from './useAlignmentLightTheme';
import useStageJog from './useStageJog';
import './NeutralDensityFilter.css';

const endpoint = '/api/device/elyse/motorized_devices/ND_FILTER';
const fmt = value => Number.isFinite(value) ? value.toFixed(4) : '—';

function filterError(motor) {
  if (motor?.error !== 'Position outside configured travel.') return motor?.error;
  const {position_mm: position, min_mm: min, max_mm: max} = motor;
  if (![position,min,max].every(Number.isFinite)) return motor.error;
  const limits = min + '–' + max + ' mm';
  if (position < min || position > max) return 'Counter ' + position + ' mm outside ' + limits + '. Check actuator.';
  return 'Previous travel fault. Counter now within ' + limits + '. Check reference before Reconnect.';
}

async function result(response) {
  const data = await response.json();
  if (!response.ok || !data.success) throw new Error(data.error || 'Kinesis unavailable');
  return data;
}

export default function NeutralDensityFilter({ readOnly = false, compact = false, workspace = false }) {
  const [motor, setMotor] = useState(null);
  const [target, setTarget] = useState('');
  const [issue, setIssue] = useState('');
  const [pending, setPending] = useState('');
  const [refresh, setRefresh] = useState(0);
  const serial = useRef(0);

  useEffect(() => {
    let timer, closed = false, controller;
    async function read() {
      const current = serial.current;
      controller = new AbortController();
      const timeout = setTimeout(() => controller.abort(), 4500);
      let moving = false;
      try {
        const response = await fetch(endpoint + '/attribute/filter_status', {
          credentials: 'include', cache: 'no-store', signal: controller.signal,
        });
        const status = JSON.parse((await result(response)).value);
        if (!closed && current === serial.current) {
          setMotor(status);
          moving = status.moving;
        }
      } catch {
        if (!closed && current === serial.current) setMotor({ error: 'No Tango readback from Elysium2.' });
      } finally {
        clearTimeout(timeout);
        if (!closed) timer = setTimeout(read, moving ? 250 : 1500);
      }
    }
    read();
    return () => { closed = true; clearTimeout(timer); controller?.abort(); };
  }, [refresh]);

  const ready = motor?.ready === true && !motor.moving && !pending && !readOnly
    && [motor.position_mm, motor.counts, motor.min_mm, motor.max_mm].every(Number.isFinite);
  const position = motor?.position_mm;
  const within = v => ready && Number.isFinite(v) && v >= motor.min_mm && v <= motor.max_mm;
  const jog = useStageJog({axis:'nd', label:'ND', position, ready,
    min:motor?.min_mm, max:motor?.max_mm, precision:4, move:value=>send('MoveChecked',value)});
  async function send(command, value) {
    if (pending && command !== 'Stop') return;
    if (command === 'MoveChecked' && !within(value)) return;
    const current = ++serial.current;
    setIssue('');
    setPending(command);
    try {
      const response = await fetchWithHardwareApproval(endpoint + '/command/' + command, {
        credentials: 'include', method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(command === 'MoveChecked' ? { args: [motor.counts, value] } : {}),
      });
      await result(response);
      if (current === serial.current && command === 'MoveChecked') setTarget('');
    } catch (e) {
      if (current === serial.current) setIssue(e.message.slice(0, 200));
    } finally {
      if (current === serial.current) {
        setMotor(null);
        setPending('');
        setRefresh(n => n + 1);
      }
    }
  }

  return <section className="motion-card motion-filter" aria-label="Thorlabs neutral density filter"
    onContextMenu={jog.open}>
    <header>{compact || workspace ? <a href="/neutral-density-filter" target="_blank" rel="noopener noreferrer"
      title="Open Kinesis controls in a new tab">Neutral Density Filter</a> : 'Neutral Density Filter · KST101'}
      <output aria-label="ND actuator position">{fmt(position)} mm</output>
      {(pending || motor?.moving) && <span>{pending || 'Moving'}</span>}
    </header>
    <div className="motion-row">
      <input data-help="Absolute actuator position in mm. Enter starts the move."
        aria-label="Target (mm)" placeholder="Target" type="number" step="0.0001" min={motor?.min_mm} max={motor?.max_mm}
        value={target} onChange={event => setTarget(event.target.value)} disabled={!ready}
        onKeyDown={event => {
          if (event.key === 'Enter') {
            event.preventDefault();
            if (!event.repeat && target) send('MoveChecked', Number(target));
          }
        }} />
      {jog.controls}
      <button data-help="Move the filter actuator to the entered position." type="button" disabled={!target || !within(Number(target))}
        onClick={() => send('MoveChecked', Number(target))}>Move</button>
      <button data-help="Request a stop and verify the final position."
        type="button" className="motion-stop" aria-label="Stop neutral density filter" disabled={pending === 'Stop'} onClick={() => send('Stop')}>Stop</button>
      {motor && !motor.ready && !motor.moving && <button data-help="Reopen the Kinesis connection and check the position readback."
        type="button" disabled={!!pending || readOnly}
        onClick={() => send('Reconnect')}>Reconnect</button>}
    </div>
    {motor?.moving && <small>Target {fmt(motor.target_mm)} mm</small>}
    {(issue || motor?.error) && <div role="alert">{issue || filterError(motor)}</div>}
  </section>;
}

export function NeutralDensityPage() {
  const lightTheme = useAlignmentLightTheme();
  return <main className={`nd-page${lightTheme ? ' is-light' : ''}`}>
    <h1>Kinesis · Neutral density filter</h1>
    <p>Elysium2 · Thorlabs Kinesis · KST101 #26002115 · ZST6(B)</p>
    <NeutralDensityFilter />
    <p>VD2 and V0 share this actuator. The display shows the controller position in millimetres.
      Filter angle and optical density are uncalibrated. Close the Kinesis desktop application before reconnecting.</p>
  </main>;
}

