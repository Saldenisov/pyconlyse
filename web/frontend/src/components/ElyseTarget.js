import React, {useEffect, useRef, useState} from 'react';
import {useAcquisitionConnection, useSupervisionVICommand, useSupervisionVISequence} from '../AcquisitionCommands';
import {elyseSupervisionClient} from '../api/elyseSupervisionClient';
import {lineSourceTitle, lineValue} from '../SupervisionWorkspace';
import {followElyseTarget, targetLimits, validateTarget, wheelChoices} from '../elyseAlignmentTarget';

export default function ElyseTarget({row, telemetry, readOnly, onActive, minimal, arrows, turn, queueActive}) {
  const input = useRef(null);
  const editor = useRef(null);
  const job = useRef(null);
  const locked = useRef(readOnly);
  locked.current = readOnly;
  const [draft,setDraft] = useState(null);
  const [target,setTarget] = useState(null);
  const [message,setMessage] = useState('');
  const [confirmed,setConfirmed] = useState(null);
  const {min,max,wheel:defaultStep,digits,small} = targetLimits(row);
  const [step,setStep] = useState(defaultStep);
  const [menu,setMenu] = useState(false);
  const [range,setRange] = useState(null);
  const {view} = useAcquisitionConnection();
  const session = view?.session_id;
  const sequence = useSupervisionVISequence();
  const prefix = 'magnets.' + row.commandLine + '.' + row.index;
  const up = useSupervisionVICommand(prefix + '.increase', row.label);
  const down = useSupervisionVICommand(prefix + '.decrease', row.label);
  const sample = lineValue(row.consigne, telemetry);
  const fresh = telemetry?.payload?.server_state === 'ON' && sample.quality === 'FRESH';
  // During another row's VI event the command ledger is briefly busy. Queue
  // only the target. The actual command rechecks access, revision and session.
  const canQueue = queueActive && session && view.source_mode === 'LABVIEW_VI'
    && view.supervision_access?.unlocked && view.source_selected
    && ['increase','decrease'].every(action => view.capabilities?.[prefix + '.' + action]?.enabled);
  const available = !readOnly && fresh && Boolean(sequence && ((up && down) || canQueue));
  const running = target !== null;
  const format = value => value.toFixed(digits);
  const stop = () => job.current?.controller.abort();
  const openMenu = event => {
    if (running) return;
    event.preventDefault();
    event.stopPropagation();
    input.current?.focus();
    setMenu(true);
  };
  useEffect(() => {
    if (!menu) return undefined;
    const close = event => { if (!editor.current?.contains(event.target)) setMenu(false); };
    document.addEventListener('pointerdown', close);
    return () => document.removeEventListener('pointerdown', close);
  }, [menu]);
  useEffect(() => {
    const pause = () => { if (document.hidden) {stop();setRange(null);setMenu(false);} };
    document.addEventListener('visibilitychange', pause);
    return () => { document.removeEventListener('visibilitychange', pause); stop(); };
  }, []);
  useEffect(() => { if (readOnly || !fresh) {stop();setDraft(null);setRange(null);setMenu(false);} }, [readOnly, fresh]);
  useEffect(() => {setRange(null);}, [session]);
  useEffect(() => {
    if (!range) return undefined;
    const expire = setTimeout(()=>setRange(null), 10000);
    return () => clearTimeout(expire);
  }, [range]);
  const currentRange = range && range.session === session && Math.abs(range.at - sample.value) < 1e-6 ? range : null;

  const submit = value => {
    if (readOnly || !fresh || (!available && !job.current)) return;
    try { validateTarget(row, value); }
    catch (error) { setMessage(error.message); return; }
    setMessage('');
    setDraft(null);
    if (job.current) {
      if (!job.current.controller.signal.aborted) {
        job.current.goal = value;
        setTarget(value);
      }
      return;
    }
    if (Math.abs(value - sample.value) < 1e-6) return;
    const current = {controller:new AbortController(), goal:value};
    job.current = current;
    const {signal} = current.controller;
    setTarget(value);
    setConfirmed(sample.value);
    onActive(row.uid, true);
    followElyseTarget({
      row, start:sample.value, target:() => current.goal, sequence, turn, expectedSession:session, range:currentRange,
      onRange: next => { if (document.activeElement === input.current && !signal.aborted) setRange(next); },
      telemetry:() => elyseSupervisionClient.telemetry(signal),
      checkpoint:() => {
        if (signal.aborted || locked.current) throw new Error('Stopped');
      },
      progress:setConfirmed,
    }).catch(error => {
      setRange(null);
      if (error.needsRange && !signal.aborted) {
        setMenu(true);
        setDraft(format(current.goal));
      }
      setMessage(signal.aborted ? 'Stopped. Check the setpoint.' : error.message);
    }).finally(() => {
      job.current = null;
      setTarget(null);
      setConfirmed(null);
      onActive(row.uid, false);
      telemetry.refresh?.();
    });
  };
  const nudge = sign => {
    if (menu) return;
    const base = job.current?.goal ?? sample.value;
    if (Number.isFinite(base)) submit(Number(format(base + sign * step)));
  };
  const adjust = useRef(null);
  adjust.current = nudge;
  useEffect(() => {
    const field = input.current;
    const wheel = event => {
      if (field.ownerDocument.activeElement !== field || event.ctrlKey || !event.deltaY) return;
      event.preventDefault();
      if (!field.disabled) adjust.current(-Math.sign(event.deltaY));
    };
    field.addEventListener('wheel',wheel,{passive:false});
    return () => field.removeEventListener('wheel',wheel);
  }, []);
  return <div className="elyse-target" ref={editor}
    onBlur={e=>{if (!e.currentTarget.contains(e.relatedTarget)) {setDraft(null);setMenu(false);setRange(null);}}}
    onKeyDown={e=>{if (menu && e.key === 'Escape') { e.stopPropagation();setMenu(false);input.current?.focus(); }}}>
    <div className={arrows ? 'elyse-current-editor' : undefined}>
    <label>{!minimal && 'Target'}
      <input ref={input} type="number" step={small} min={min} max={max}
        aria-label={row.label + ' target (' + row.unit + ')'}
        title={`${lineSourceTitle(row, 'consigne', sample.quality)}\nWheel ±${step} ${row.unit}. Right-click to change step. Enter applies a target. Escape stops.`}
        onContextMenu={openMenu}
        value={running ? format(target) : fresh ? (draft ?? format(sample.value)) : ''}
        disabled={!running && !available} readOnly={running}
        onChange={event => setDraft(event.target.value)}
        onKeyDown={event => {
          if (event.key === 'ContextMenu' || (event.shiftKey && event.key === 'F10')) {openMenu(event); return;}
          if (menu) { if (event.key !== 'Tab') event.preventDefault(); return; }
          if (event.key === 'Escape') {event.stopPropagation(); stop(); setDraft(null); setMessage('');}
          if (event.key === 'Enter' || event.key === 'ArrowUp' || event.key === 'ArrowDown') {
            event.preventDefault();
            event.stopPropagation();
            if (event.repeat) return;
            if (event.key === 'Enter') {
              if (!running) submit(event.currentTarget.valueAsNumber);
            } else nudge(event.key === 'ArrowUp' ? 1 : -1);
          }
        }} />
      {!minimal && <span>{row.unit}</span>}
    </label>
    {arrows && <div className="elyse-current-arrows" onContextMenu={openMenu}>
      {[1, -1].map(sign => {
        const next = Number(format((target ?? sample.value) + sign * step));
        const direction = sign === 1 ? 'Increase' : 'Decrease';
        return <button type="button" key={sign} aria-label={direction + ' ' + row.label + ' target'}
          title={direction + ' by ' + step + ' ' + row.unit + ' · right-click to change step'}
          disabled={readOnly || !fresh || (!running && !available) || !Number.isFinite(next) || next < min || next > max}
          onClick={() => nudge(sign)}>{sign === 1 ? '▴' : '▾'}</button>;
      })}
    </div>}
    </div>
    {menu && <div className="elyse-step-menu" role="group" aria-label={row.label + ' wheel step'}>
      <strong>Wheel step · {row.unit}</strong>
      <div>{wheelChoices(row).map(value => <button data-help="Set the increment used by the wheel and arrow buttons."
        key={value} type="button" aria-pressed={value === step}
        onClick={()=>{setStep(value);setMessage('');setMenu(false);input.current?.focus();}}>{value} {row.unit}</button>)}</div>
      <span>Current mode in SuperVision</span>
      <div>{[1,10].map(mode => <button data-help="Match the current multiplier shown in SuperVision. This choice does not switch the instrument."
        key={mode} type="button" disabled={!session || !available}
        aria-pressed={currentRange?.mode === mode}
        onClick={()=>{
          setRange({session,mode,at:sample.value});
          setMessage('');setMenu(false);input.current?.focus();
        }}>X{mode}</button>)}</div>
    </div>}
    {running && <div className="elyse-follow"><output>{format(confirmed)} → {format(target)}</output>
      <button data-help="Stop sending further changes to this target. Check the last confirmed value."
        type="button" onClick={stop} aria-label={'Stop ' + row.label}>Stop</button></div>}
    {message && <small role="alert">{message}</small>}
  </div>;
}
