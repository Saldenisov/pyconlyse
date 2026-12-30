import React, { useCallback, useEffect, useRef, useState } from 'react';
import { fetchWithHardwareApproval } from '../api/csrfRequest';
import VD2ServerActions from './VD2ServerActions';
import SampleLayoutDialog from './VD2SampleLayoutDialog';
import { sampleFields, travelError } from './vd2SamplePositions';
import useStageJog from './useStageJog';
import { deadlineAfter, planPause, withinPlanDeadline } from './vd2PlanIO';
import { browserPlanGuard, planGuard, recoveryWarning } from './vd2PlanRecovery';
import './VD2TranslationStages.css';

const API = '/api/pump-probe-vd2/stages/state';
const ZABER = 'manip/VD2/Zaber';
const OWIS = 'manip/general/DS_OWIS_PS90_IP';
const SAMPLE_AXIS = 2;
const ZABER_OUT_MM = 0;
const ZABER_IN_MM = 50;
const ZABER_BRUIT_MM = 25;
const ZABER_PRESET_TOLERANCE_MM = 0.05;

export function zaberLampSource(stage) {
  if (stage?.state !== 'ON' || stage.error || !Number.isFinite(stage.position_mm)) return null;
  if (Math.abs(stage.position_mm - ZABER_OUT_MM) <= ZABER_PRESET_TOLERANCE_MM) return 'Flash lamp';
  if (Math.abs(stage.position_mm - ZABER_IN_MM) <= ZABER_PRESET_TOLERANCE_MM) return 'Continuous lamp';
  if (Math.abs(stage.position_mm - ZABER_BRUIT_MM) <= ZABER_PRESET_TOLERANCE_MM) return 'Off';
  return null;
}

async function jsonResponse(response, fallback) {
  let payload;
  try {
    payload = await response.json();
  } catch (_error) {
    payload = null;
  }
  if (!response.ok || payload?.success === false) {
    throw new Error(payload?.error || payload?.message || `${fallback} (HTTP ${response.status})`);
  }
  return payload;
}

function useStageReadings() {
  const [stages, setStages] = useState(null);
  const [error, setError] = useState('');
  const active = useRef(false);
  const loading = useRef(false);

  const refresh = useCallback(async () => {
    if (loading.current) return;
    loading.current = true;
    try {
      const response = await fetch(API, { credentials: 'include' });
      const payload = await jsonResponse(response, 'Could not read translation stages');
      if (active.current) {
        setStages(payload);
        setError('');
      }
      return payload;
    } catch (cause) {
      if (active.current) setError(cause.message);
      return {error:cause.message};
    } finally {
      loading.current = false;
    }
  }, []);

  useEffect(() => {
    active.current = true;
    refresh();
    const timer = window.setInterval(refresh, 2500);
    return () => {
      active.current = false;
      window.clearInterval(timer);
    };
  }, [refresh]);

  return { stages, error, refresh };
}

let currentPlanMotion;

async function command(device, name, args, signal, owner) {
  if (device === OWIS) currentPlanMotion = owner;
  const response = await fetchWithHardwareApproval(
    `/api/device/${device}/command/${name}`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'include',
      body: JSON.stringify({ args }), ...(signal && {signal}),
    }
  );
  return jsonResponse(response, `Could not run ${name}`);
}

function validTarget(value, stage) {
  if (String(value).trim() === '') throw new Error('Enter a target in millimetres.');
  const millimetres = Number(value);
  if (!Number.isFinite(millimetres)) throw new Error('Target must be a finite number of millimetres.');
  if (Number.isFinite(stage.minimum_mm) && millimetres < stage.minimum_mm) {
    throw new Error(`Target is below ${stage.minimum_mm} mm.`);
  }
  if (Number.isFinite(stage.maximum_mm) && millimetres > stage.maximum_mm) {
    throw new Error(`Target is above ${stage.maximum_mm} mm.`);
  }
  return millimetres;
}

function Position({ value }) {
  return <strong>{Number.isFinite(value) ? `${value.toFixed(4)} mm` : 'Unavailable'}</strong>;
}

function ZaberControl({ stage, refresh, workspace, locked, compact, sweepLamp }) {
  const [target, setTarget] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const ready = stage?.state === 'ON' && !locked && !stage.error;
  const moving = stage?.state === 'MOVING';
  const source = zaberLampSource(stage);
  const atOut = source === 'Flash lamp';
  const atIn = source === 'Continuous lamp';
  const atBruit = source === 'Off';
  const presets = [
    ['Flash', ZABER_OUT_MM, atOut], ['Bruit', ZABER_BRUIT_MM, atBruit], ['Continuous', ZABER_IN_MM, atIn],
  ];

  const send = async (name, args) => {
    setBusy(true);
    setError('');
    try {
      await command(ZABER, name, args);
      await refresh();
    } catch (cause) {
      setError(cause.message);
    } finally {
      setBusy(false);
    }
  };

  const move = (event) => {
    event.preventDefault();
    try {
      send('MoveAbsoluteMm', validTarget(target, stage));
    } catch (cause) {
      setError(cause.message);
    }
  };

  const jog = useStageJog({axis:'vd2-zaber',label:'lamp mirror',position:stage?.position_mm,
    min:stage?.minimum_mm,max:stage?.maximum_mm,ready:ready && !busy,
    move:mm=>{setTarget(String(mm));send('MoveAbsoluteMm',validTarget(mm,stage));}});

  if (compact) {
    const choices = [['Flash lamp', ZABER_OUT_MM], ['Continuous lamp', ZABER_IN_MM], ['Off', ZABER_BRUIT_MM]];
    const allowed = mm => !(mm < (stage?.minimum_mm ?? -Infinity) || mm > (stage?.maximum_mm ?? Infinity));
    const status = busy || moving ? 'Moving…' : source || (ready ? 'Between presets' : 'Unavailable');
    return <div className="vd2-mirror-selector">
      <label>Mirror ({Number.isFinite(stage?.position_mm) && !stage.error ? stage.position_mm.toFixed(4) + ' mm' : '—'})<select aria-label="Lamp mirror" value={status} disabled={!ready || busy}
        title="Off moves the mirror to the 25 mm Bruit position. Lamp power is unchanged."
        onChange={event => {
          const choice = choices.find(([name]) => name === event.target.value);
          if (ready && !busy && choice && allowed(choice[1]) && choice[0] !== source) {
            send('MoveAbsoluteMm', validTarget(choice[1], stage));
          }
        }}>
        {!choices.some(([name]) => name === status) && <option disabled>{status}</option>}
        {choices.map(([name, mm]) => <option key={name} value={name} disabled={!allowed(mm)}>{name}</option>)}
      </select></label>
      {source && source !== 'Off' && sweepLamp && sweepLamp !== source && <small role="status">Timing: {sweepLamp}</small>}
      {error && <span role="alert" className="vd2-stage-error">{error}</span>}
    </div>;
  }

  return (
    <VD2ServerActions className="vd2-translation-stage motion-card" ariaLabel="Zaber mirror translation stage"
      label="Zaber mirror" servers={[{ name: 'DS_Zaber/1_Zaber' }]} onRestart={refresh}>
      {workspace ? <>
        <header>Lamp mirror · {stage?.state || 'Unknown'} <Position value={stage?.position_mm} /></header>
        <div className="vd2-zaber-presets" role="group" aria-label="Light source positions">
          {presets.map(([label, mm, atPosition]) => <button data-help="Move the stage directly to the displayed position."
            key={label} type="button" aria-pressed={atPosition}
            disabled={!ready || busy || (Number.isFinite(stage?.minimum_mm) && mm < stage.minimum_mm)
              || (Number.isFinite(stage?.maximum_mm) && mm > stage.maximum_mm)}
            onClick={() => send('MoveAbsoluteMm', validTarget(mm, stage))}>
            <strong>{label}</strong><span>{mm} mm</span>
          </button>)}
        </div>
      </> : <>
      <h3>Zaber mirror</h3>
      <p>Source-selection mirror. Out selects the flash lamp; In selects the continuous lamp.</p>
      <div className="vd2-stage-readings">
        <span>State: <strong>{stage?.state || 'UNKNOWN'}</strong></span>
        <span>Position: <Position value={stage?.position_mm} /></span>
        <span>Source: <strong>{atOut ? 'Flash lamp · Out' : atIn ? 'Continuous lamp · In' : 'Between presets / unknown'}</strong></span>
        <span>Travel: {Number.isFinite(stage?.minimum_mm) && Number.isFinite(stage?.maximum_mm)
          ? `${stage.minimum_mm.toFixed(3)}–${stage.maximum_mm.toFixed(3)} mm` : 'Unavailable'}</span>
      </div>
      </>}
      {stage?.status && (!workspace || !ready || moving) && <p className="vd2-stage-status">{stage.status}</p>}
      {stage?.error && <p className="vd2-stage-error" role="alert">{stage.error}</p>}
      {error && <p className="vd2-stage-error" role="alert">{error}</p>}
      {!workspace && <div className="vd2-zaber-presets" role="group" aria-label="Light source positions">
        <button data-help="Select the flash path by moving the mirror to 0 mm." type="button" className={atOut ? 'is-selected' : ''} aria-pressed={atOut}
          disabled={!ready || busy} onClick={() => send('MoveAbsoluteMm', ZABER_OUT_MM)}>
          <strong>Flash lamp</strong><span>Out · 0 mm</span>
        </button>
        <button data-help="Select the continuous lamp by moving the mirror to 50 mm."
          type="button" className={atIn ? 'is-selected' : ''} aria-pressed={atIn}
          disabled={!ready || busy} onClick={() => send('MoveAbsoluteMm', ZABER_IN_MM)}>
          <strong>Continuous lamp</strong><span>In · 50 mm</span>
        </button>
      </div>}
      <form onSubmit={move} className="motion-row" onContextMenu={jog.open}>
        <input data-help="Absolute mirror position in mm. Check the travel limits before submitting."
          aria-label="Absolute target (mm)" placeholder="Target" type="number" step="any"
          value={target} onChange={event=>setTarget(event.target.value)}
          min={stage?.minimum_mm ?? undefined} max={stage?.maximum_mm ?? undefined}/>
        {jog.controls}
        <button data-help="Move the mirror to the entered position." type="submit" disabled={!ready || busy}>Move</button>
        <button data-help="Request a stop on the mirror axis."
          type="button" className="motion-stop" disabled={!moving && !busy} onClick={() => send('Stop', null)}>Stop</button>
      </form>
      <details><summary data-help="Inspect the configured controller and its readback.">Controller</summary>
      <div className="vd2-zaber-utility-actions">
        <button data-help="Reopen the connection to the mirror controller."
          type="button" disabled={moving || busy || locked} onClick={() => send('Reconnect', null)}>Reconnect</button>
      </div>
      <small>After a controller power cycle, use Home before relying on absolute positions.</small></details>
    </VD2ServerActions>
  );
}

// Match the VD2 automatic-reference position tolerance. A command acknowledgement
// does not prove that the sample has arrived.
const positionError = 'Sample position unconfirmed. Verify the stage before recording.';

async function waitForSample(refresh, target, tolerance = 0.02, signal) {
  const end = deadlineAfter(30000);
  while (performance.now() < end) {
    const state = await withinPlanDeadline(refresh, signal, end, positionError);
    const axis=state?.owis_sample;
    if (state?.error || axis?.error || ['OFF','FAULT'].includes(axis?.axis_state))
      throw new Error(state?.error || axis?.error || 'Check OWIS sample stage.');
    if (axis?.state==='ON' && axis.axis_state==='ON' && Number.isFinite(axis.position_mm)
        && Math.abs(axis.position_mm-target)<=tolerance) return;
    await withinPlanDeadline(local => planPause(local, 750), signal, end, positionError);
  }
  throw new Error(positionError);
}

async function readPlanStage(signal) {
  const response = await fetch(API, { credentials: 'include', cache: 'no-store', signal });
  return jsonResponse(response, 'Could not verify OWIS position');
}

export async function verifyPlanStage(targets, atTarget = false, signal) {
  const state = await withinPlanDeadline(readPlanStage, signal, deadlineAfter(12000), positionError);
  const axis = state?.owis_sample;
  if (state?.error || axis?.error || axis?.state !== 'ON' || axis.axis_state !== 'ON'
      || (axis.device && axis.device !== OWIS) || (axis.axis != null && axis.axis !== SAMPLE_AXIS)
      || !Number.isFinite(axis.position_mm))
    throw new Error(state?.error || axis?.error || 'OWIS sample stage is not ready.');
  for (const mm of targets) {
    const error = travelError(axis, mm);
    if (error) throw new Error(error + ' (' + mm + ' mm)');
    if (atTarget && Math.abs(axis.position_mm - mm) > 0.02)
      throw new Error('Sample position changed. Verify the holder before recording.');
  }
  return axis.position_mm;
}

export async function reconcilePlanStage(guard, item, confirmIdle) {
  const position = await verifyPlanStage([]);
  // A stale idle reading at the old coordinate can precede physical motion.
  if (!item.stopAcknowledged && !(Math.abs(position - item.target) <= item.tolerance)) {
    if (!guard.owns(item) || !confirmIdle?.('Position differs from the target. Verify at the controller that OWIS '
        + 'has stopped and no move is pending. Clear the interrupted plan warning?')) throw new Error(positionError);
    const fresh = await verifyPlanStage([]);
    if (Math.abs(fresh - position) > 0.0001) throw new Error(positionError);
  }
  guard.clear(item);
}

export async function movePlanStage(target, check, setStop, signal, guard = planGuard()) {
  const position = await verifyPlanStage([target], false, signal);
  check();
  if (Math.abs(position - target) <= 0.0001) return;
  const item = guard.begin('stage', target);
  const tolerance = Math.min(0.02, Math.abs(position - target) / 2);
  guard.update(item, {tolerance});
  let lost = false;
  let stopping;
  const stop = async operator => {
    if (!guard.owns(item)) return;
    // stop_axis has no job ID. Never send it after a feedback gap, on an
    // automatic error path, or after a different owner claimed this axis.
    if (!operator || lost || !item.acknowledged || currentPlanMotion !== item)
      throw new Error(positionError);
    const state = await withinPlanDeadline(readPlanStage, null, deadlineAfter(6000), positionError);
    const axis = state?.owis_sample;
    if (axis?.axis_state === 'MOVING' && ['ON','MOVING'].includes(axis.state)
        && !state.error && !axis.error && axis.device === OWIS && axis.axis === SAMPLE_AXIS
        && Number.isFinite(axis.position_mm) && axis.position_mm >= Math.min(position, target) - tolerance
        && axis.position_mm <= Math.max(position, target) + tolerance
        && currentPlanMotion === item && guard.owns(item)) {
      try {
        const reply = await withinPlanDeadline(local => command(OWIS, 'stop_axis', SAMPLE_AXIS, local),
          null, deadlineAfter(6000), positionError);
        if (String(reply?.result) === '0') guard.update(item, {stopAcknowledged:true});
      } catch { /* Only a separate, idle readback can release the stage. */ }
    }
    await reconcilePlanStage(guard, item);
  };
  setStop((operator = true) => { stopping = stopping || stop(operator); return stopping; });
  try {
    const result = await withinPlanDeadline(local => command(OWIS, 'move_axis', [SAMPLE_AXIS, target], local, item),
      signal, deadlineAfter(30000), positionError);
    if (String(result?.result) !== '0') throw new Error(String(result?.result || 'OWIS move failed'));
    guard.update(item, {acknowledged:true});
    await waitForSample(local => {
      check();
      if (currentPlanMotion !== item || !guard.owns(item)) throw new Error(positionError);
      return readPlanStage(local).then(state => {
        const axis = state?.owis_sample;
        if (!axis || (axis.device && axis.device !== OWIS) || (axis.axis != null && axis.axis !== SAMPLE_AXIS)
            || !['ON','MOVING'].includes(axis.state) || !['ON','MOVING'].includes(axis.axis_state)
            || !Number.isFinite(axis.position_mm)) throw new Error(axis?.error || positionError);
        return state;
      });
    }, target, tolerance, signal);
    check();
    if (currentPlanMotion !== item || !guard.owns(item)) throw new Error(positionError);
    guard.clear(item);
    currentPlanMotion = null;
    setStop(null);
  } catch (error) {
    if (!signal?.aborted) lost = true;
    throw error;
  }
}

function OwisSampleControl({ stage, refresh, sampleMap, compact = false, measurement = false, disabled = false, readError = '', workspace = false }) {
  const [target, setTarget] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const ready = !disabled && !readError && !stage?.error && stage?.state === 'ON' && stage?.axis_state === 'ON';
  const moving = stage?.axis_state === 'MOVING';
  const [dialog,setDialog]=useState(null);
  const [notice,setNotice]=useState('');
  const inputRef=useRef(null);
  const pending=useRef(false);
  const mapLocked=disabled || busy || sampleMap?.locked;
  const openLayout=mode=>{
    if(!mapLocked && sampleMap) setDialog({mode,folder:sampleMap.folder});
  };
  const closeLayout=(message='')=>{setDialog(null);setNotice(message);};

  const move = async (event,item=null,jogTarget=null) => {
    event?.preventDefault();
    if (!ready || mapLocked || pending.current || item?.kind==='gap') return;
    const destination=item?String(item.mm):jogTarget===null?target:String(jogTarget);
    if(jogTarget!==null)setTarget(destination);
    const mapped=measurement && sampleMap;
    if(item) {closeLayout();setTarget(destination);}
    setNotice('');
    let sent=false;
    try {
      if (mapped && browserPlanGuard.read()) throw new Error(recoveryWarning);
      const millimetres = validTarget(destination, stage);
      if (item && travelError(stage,millimetres)) throw new Error(travelError(stage,millimetres));
      pending.current=true;
      setBusy(true);
      mapped?.setMoving?.(true);
      setError('');
      const result = await command(OWIS, 'move_axis', [SAMPLE_AXIS, millimetres]);
      if (String(result.result) !== '0') throw new Error(String(result.result || 'OWIS move failed'));
      sent=true;
      if(mapped){
        // A 0.01 mm jog must not accept the previous position as its own readback.
        const tolerance=jogTarget===null ? 0.02 : Math.min(0.02,Math.abs(millimetres-stage.position_mm)/2);
        await waitForSample(refresh,millimetres,tolerance);
        const fields=sampleFields(item);
        if(!mapped.voiceEnabled) fields.sampleVoice=null;
        mapped.onSelection(mapped.folder,fields);
        setNotice(fields.runName ? fields.runName+' · '+millimetres+' mm'
          : (item?'LANEX':'Manual position')+' · Enter sample name');
      }else await refresh();
    } catch (cause) {
      if(mapped && sent) mapped.onSelection(mapped.folder,sampleFields(null));
      setError(cause.message);
    } finally {
      pending.current=false;
      mapped?.setMoving?.(false);
      setBusy(false);
    }
  };

  const stop = async () => {
    setError('');
    try {
      const result = await command(OWIS, 'stop_axis', SAMPLE_AXIS);
      if (String(result.result) !== '0') throw new Error(String(result.result || 'OWIS stop failed'));
      await refresh();
    } catch (cause) {
      setError(cause.message);
    }
  };

  const jog=useStageJog({axis:'vd2-sample',label:'sample stage',position:stage?.position_mm,
    min:stage?.minimum_mm,max:stage?.maximum_mm,ready:ready && !mapLocked,
    move:mm=>move(null,null,mm),actions:sampleMap?[
      ['Move to sample',()=>openLayout('pick'),mapLocked||!ready],
      ['Define samples',()=>openLayout('edit'),mapLocked],
    ]:[]});
  if (compact) {
    const unavailable = Boolean(readError || stage?.error);
    return <><form className="vd2-sample-target motion-card" aria-label="OWIS target" onSubmit={move} onContextMenu={jog.open}>
      <header>
        <label htmlFor="vd2-inline-sample-target">{measurement
          ? 'Sample stage (' + (!unavailable && Number.isFinite(stage?.position_mm) ? stage.position_mm.toFixed(4) + ' mm' : '—') + ')' + (moving ? ' · Moving' : '')
          : 'Enter OWIS target (mm)'}</label>
      </header>
      <div className="motion-row">
      <input ref={inputRef} id="vd2-inline-sample-target" type="number" step="any" placeholder="Target"
        aria-label={measurement ? 'Sample stage target (mm)' : undefined}
        onContextMenu={jog.open} aria-haspopup="menu"
        disabled={measurement && (!ready || mapLocked)} onKeyDown={event => {
          jog.targetKeyDown(event);
          if (measurement && event.key === 'Enter') {
            event.preventDefault();
            if (!event.repeat && !event.nativeEvent.isComposing && event.currentTarget.reportValidity()) move(event);
          }
        }}
        data-help={(sampleMap ? 'Right-click for saved samples and the jog step. ' : '') +
          (measurement ? 'Enter a target in mm and press Enter to move the stage.' : 'Enter a target in mm and choose Move to move the stage.')}
        value={target} onChange={event => setTarget(event.target.value)}
        min={stage?.minimum_mm ?? undefined} max={stage?.maximum_mm ?? undefined} />
      {jog.controls}
      {!measurement && <button data-help="Move the sample stage to the entered target."
        type="submit" disabled={!ready || busy} aria-label="Move to Position">Move</button>}
      <button type="button" className="motion-stop" data-help="Request a stop for the sample stage. Verify the final position in the readback." disabled={!moving && !busy} onClick={stop}>Stop</button>
      </div>
      {!measurement && <output aria-label="OWIS current position" title={stage?.axis_state || 'UNKNOWN'}>
        {!unavailable && Number.isFinite(stage?.position_mm) ? stage.position_mm.toFixed(4)+' mm' : 'Unavailable'}
        {!unavailable && moving ? ' · Moving' : ''}
      </output>}
      {sampleMap && (busy || notice) && <small role="status">{busy?'Verifying position…':notice}</small>}
      {(readError || stage?.error || error) && <span role="alert" className="vd2-stage-error">{readError || stage?.error || error}</span>}
    </form>
    {dialog && sampleMap && dialog.folder===sampleMap.folder && <SampleLayoutDialog {...dialog}
      account={sampleMap.account} voiceEnabled={sampleMap.voiceEnabled} stage={stage} ready={ready && !mapLocked}
      close={closeLayout} onMove={item=>move(null,item)}
      manual={()=>{closeLayout();inputRef.current?.focus();inputRef.current?.select();}}/>}
    </>;
  }

  const content = <>
      <header>OWIS sample holder · {stage?.axis_state || 'UNKNOWN'} <Position value={stage?.position_mm}/></header>
      {stage?.error && <p className="vd2-stage-error" role="alert">{stage.error}</p>}
      {error && <p className="vd2-stage-error" role="alert">{error}</p>}
      <form onSubmit={move} className="motion-row" onContextMenu={jog.open}>
        <input data-help="Enter an absolute sample position in mm."
          aria-label="Absolute target (mm)" placeholder="Target" type="number" step="any" value={target}
          onChange={event=>setTarget(event.target.value)} min={stage?.minimum_mm ?? undefined} max={stage?.maximum_mm ?? undefined}/>
        {jog.controls}
        <button data-help="Send the requested sample position to the stage."
          type="submit" disabled={!ready || busy} aria-label="Move sample">Move</button>
        <button data-help="Request a stop and verify the actual sample position."
          type="button" className="motion-stop" disabled={!moving && !busy} onClick={stop} aria-label="Stop sample">Stop</button>
      </form>
      <details><summary data-help="Inspect the permitted travel and configured stage.">Travel and device</summary>
        <small>VD2 sample axis {SAMPLE_AXIS} of {OWIS}. Travel: {Number.isFinite(stage?.minimum_mm) && Number.isFinite(stage?.maximum_mm)
          ? stage.minimum_mm.toFixed(3)+'–'+stage.maximum_mm.toFixed(3)+' mm' : 'Unavailable'}</small>
      </details>
    </>;
  return <VD2ServerActions className="vd2-translation-stage motion-card" ariaLabel="OWIS sample translation stage"
      label="OWIS sample holder" onRestart={refresh} servers={[
        { name: 'DS_OWIS_PS90/2_IP', label: 'OWIS axis controller' },
      ]}>{content}</VD2ServerActions>;
}

export function VD2SampleHolder({ disabled = false, mirror = false, measurement = mirror, sweepLamp, sampleMap }) {
  const { stages, error, refresh } = useStageReadings();
  const sample = <OwisSampleControl sampleMap={sampleMap} stage={stages?.owis_sample} refresh={refresh} compact measurement={measurement} disabled={disabled} readError={error} />;
  if (!mirror) return sample;
  return <div className="vd2-measurement-stages">
    <ZaberControl compact stage={error ? null : stages?.zaber_mirror} refresh={refresh}
      locked={disabled || Boolean(error)} sweepLamp={sweepLamp} />
    {sample}
  </div>;
}

export default function VD2TranslationStages({ showOwis = true, showHeading = true, workspace = false, locked = false, children }) {
  const { stages, error, refresh } = useStageReadings();
  return (
    <section className="vd2-translation-stages" aria-label="VD2 translation stages">
      {showOwis && showHeading && <header><h2>Translation stages</h2><p>Mirror source selection and VD2 sample positioning.</p></header>}
      {error && <p className="vd2-stage-error" role="alert">{error}</p>}
      <div className="vd2-translation-grid">
        <ZaberControl stage={workspace && error ? null : stages?.zaber_mirror} refresh={refresh}
          workspace={workspace} locked={locked || Boolean(error)} />
        {showOwis && <OwisSampleControl stage={workspace && error ? null : stages?.owis_sample} refresh={refresh}
          workspace={workspace} disabled={locked || Boolean(error)} />}
        {children}
      </div>
    </section>
  );
}
