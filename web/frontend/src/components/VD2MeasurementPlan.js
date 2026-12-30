import HelpLink from '../operator-help/HelpLink';
import MeasurementChecklist from '../operator-help/MeasurementChecklist';
import { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { confirmExperimentFolder } from '../experimentFolders';
import { coordinates, layoutKey, layoutStore, sampleType, validateLayout } from './vd2SamplePositions';
import { bruitMinimum, executePlan, gainLimit, validGain, validBruitFrames } from './vd2PlanRunner';
import { canFindPulse, flashSweeps } from './vd2PlanReference';
import useVD2PlanTemplate from './useVD2PlanTemplate';
import { withinPlanDeadline } from './vd2PlanIO';
import { browserPlanGuard as guard, reconcileRecording, recoveryKey, recoveryWarning } from './vd2PlanRecovery';
import { reconcilePlanStage } from './VD2TranslationStages';
import './VD2MeasurementPlan.css';

async function readSamples(map) {
  const key = layoutKey(map.account?.username, map.folder);
  const stored = await layoutStore(key);
  const items = stored && coordinates(validateLayout(stored)).filter(item => sampleType(item.kind));
  if (!items?.length) throw new Error('Use Define samples for this project first. Include water or a named sample.');
  return {key, items};
}

function Modal({title, cancel, children}) {
  const ref = useRef(null);
  useEffect(() => {
    const node = ref.current;
    node.showModal?.();
    return () => node.close?.();
  }, []);
  return createPortal(<dialog className="vd2-plan" ref={ref} aria-label={title}
    onCancel={e => { e.preventDefault(); cancel?.(); }}>
    <header><strong>{title}</strong>{cancel && <button data-help="Close this plan window without applying further changes."
      type="button" aria-label="Close plan" onClick={cancel}>×</button>}</header>
    {children}
  </dialog>, document.body);
}

function Editor({config, plan, save, cancel, title, storedError}) {
  const {sampleMap, measureBruit, defaultCount, mode, reference} = config;
  const [rows, setRows] = useState([]);
  const {folder,account} = sampleMap;
  const username = account?.username;
  const [source, setSource] = useState(plan?.source ?? (measureBruit ? 'shared' : 'reuse'));
  const [sharedFrames, setSharedFrames] = useState(plan?.sharedFrames ?? String(config.noiseFrames ?? 100));
  const perSample = source === 'individual';
  const minimum = bruitMinimum(mode);
  const [initialGain] = useState(() => String(config.values?.operating_mcp_gain ?? config.values?.mcp_gain ?? ''));
  const currentSweep = config.values?.time_range;
  const sweep = row => row.sweep ?? currentSweep;
  const apply = value => {
    try { save(value); cancel(); }
    catch (e) { setError(e.message); }
  };
  const available = canFindPulse(config.values);
  const [cherenkov,setCherenkov] = useState(plan?.cherenkov ?? available);
  const nextId = useRef(0);
  const maxGain = gainLimit(config.values);
  const [error, setError] = useState('');
  const [key, setKey] = useState('');
  const max = mode === 'fluorescence' ? 65535 : 10000;
  const unit = mode === 'fluorescence' ? 'Integrations' : mode === 'precision' ? 'Pair limit' : 'Pairs';
  useEffect(() => {
    let alive = true;
    readSamples({folder,account:{username}}).then(data => {
      if (!alive) return;
      const saved = data.key === plan?.key ? plan.rows : [];
      const list = data.items.flatMap(item => {
        const existing = saved.filter(r => r.index === item.index && r.name === item.name && r.mm === item.mm);
        return (existing.length ? existing : [null]).map(row => ({
          ...item, id:nextId.current++, selected:Boolean(row), count:row?.count ?? String(defaultCount || 200),
          gain:row?.gain ?? initialGain, bruitFrames:row?.bruitFrames ?? null,
          sweep:row?.sweep ?? null, automatic:row?.automatic ?? false,
          order:row ? saved.indexOf(row) : saved.length + item.index,
        }));
      });
      setKey(data.key);
      setRows(list.sort((a,b) => a.order - b.order));
    }).catch(e => { if (alive) setError(e.message); });
    return () => { alive = false; };
  }, [folder, username, plan, defaultCount, initialGain]);
  const duplicate = i => {
    const next = [...rows];
    next[i] = {...next[i], selected:true};
    next.splice(i+1, 0, {...next[i], id:nextId.current++});
    setRows(next);
  };
  const change = (index, fields) => setRows(rows.map((r,i) => i === index ? {...r,...fields} : r));
  const shift = (index, direction) => {
    const next = [...rows];
    next.splice(index + direction, 0, ...next.splice(index, 1));
    setRows(next);
  };
  const selected = rows.filter(r => r.selected);
  const valid = r => /^[1-9]\d*$/.test(r.count) && Number(r.count) <= max;
  const total = selected.reduce((n,r) => n + Number(r.count), 0);
  const validNoise = count => validBruitFrames(count, mode);
  const gains = new Set(selected.map(r => cherenkov ? sweep(r) + ' · ' + (r.automatic ? 'Auto' : 'Gain ' + Number(r.gain)) : Number(r.gain)));
  const gainsOk = selected.every(r => (cherenkov && r.automatic) || validGain(r.gain, maxGain));
  const timingOk = !cherenkov || (available && maxGain >= 20 && selected.every(r => flashSweeps.includes(sweep(r))));
  const noiseOk = source === 'reuse' ? mode !== 'fluorescence' ||
    selected.every(r => config.referenceForGain ? config.referenceForGain(Number(r.gain), cherenkov ? sweep(r) : undefined) : reference)
    : perSample ? selected.every(r => validNoise(r.bruitFrames ?? sharedFrames)) : validNoise(sharedFrames);
  const enabled = selected.length > 0 && selected.every(valid) && timingOk && gainsOk && Boolean(noiseOk);
  const totalNoise = perSample ? selected.reduce((n,r) => n + Number(r.bruitFrames ?? sharedFrames), 0)
    : source === 'shared' ? gains.size * Number(sharedFrames) : 0;
  return <Modal title="Plan Measurement" cancel={cancel}>
    <p>{title}</p>
    <small>{sampleMap.folder}</small>
    {error && <p role="alert">{error}<HelpLink area="vd2" message={error} fallback="vd2-plan-check" /></p>}
    {!key && !error && <p>Loading samples…</p>}
    {key && <>
      {(available || cherenkov) && <div className="vd2-plan-bruit">
        <label><input data-help="Include a Cherenkov step for each measurement. Review the required sync, sweep and gain limits."
          type="checkbox" checked={cherenkov} onChange={e => setCherenkov(e.target.checked)} />
          Cherenkov for each measurement</label>
        {cherenkov && <small>Flash blocked · Gain 20–30 · ≥40 rows before pulse
          {mode !== 'fluorescence' && ' · 30 correction rows · Auto targets P99 >10,000 counts'}</small>}
      </div>}
      {!timingOk && <small role="alert">Check 5 Hz external sync, flash sweep ≤5 µs and II-Gain limit ≥20.<HelpLink topic="vd2-plan-check" /></small>}
      <div className="vd2-plan-bruit">
        <label>Bruit <select data-help="Choose a shared background, an individual one for each row or a compatible saved background."
          value={source} onChange={e => setSource(e.target.value)}>
          <option value="shared">{cherenkov ? 'Shared per sweep and gain' : 'Shared per gain'}</option>
          <option value="individual">One per measurement</option>
          <option value="reuse">Reuse project Bruit</option>
        </select></label>
        {source === 'shared' && <label>Shared Bruit frames
          <input data-help="Dark frames to average for each shared background." type="number" min={minimum} max="65535" step="1" value={sharedFrames}
            aria-invalid={!validNoise(sharedFrames)} onChange={e => setSharedFrames(e.target.value)} />
        </label>}
      </div>
      {!gainsOk && <small role="alert">Enter a whole II-Gain from 0 to {maxGain}.<HelpLink topic="vd2-plan-check" /></small>}
      {!noiseOk && <small role="alert">{source === 'reuse' ? 'Missing project Bruit for a selected gain. Choose Shared per gain.'
        : 'Enter a whole number of Bruit frames from ' + minimum + ' to 65535.'}<HelpLink topic={mode === 'fluorescence' ? 'vd2-fluo-bruit' : 'vd2-background'} /></small>}
      <div className="vd2-plan-table"><table>
        <thead><tr><th><input data-help="Include or exclude all sample rows in this plan."
          type="checkbox" aria-label="Select all samples" checked={selected.length === rows.length}
          onChange={e => setRows(rows.map(r => ({...r, selected:e.target.checked})))} /></th>
          <th>Sample</th><th>mm</th>{cherenkov && <th>Sweep</th>}<th>II-Gain</th><th>{unit}</th>{perSample && <th>Bruit frames</th>}<th>Measurements</th></tr></thead>
        <tbody>{rows.map((r,i) => <tr key={r.id} data-selected={r.selected}>
          <td><input data-help="Include this measurement when the saved plan runs." aria-label={'Include ' + r.name} type="checkbox" checked={r.selected}
            onChange={e => change(i,{selected:e.target.checked})} /></td>
          <td>{r.name}</td><td>{r.mm}</td>
          {cherenkov && <td><select data-help="Set the streak sweep for this row of the plan." value={sweep(r)} aria-label={'Sweep for ' + r.name}
            onChange={e=>change(i,{sweep:e.target.value === currentSweep ? null : e.target.value,selected:true})}>
            {flashSweeps.map(t=><option key={t} value={t}>{t.replace('us','µs')}{t === currentSweep ? ' · current' : ''}</option>)}
          </select></td>}
          <td>{cherenkov && mode !== 'fluorescence' && <label title="Start at 0, up to 30 or the camera limit. Target >10,000 counts.">
            <input type="checkbox" aria-label={'Auto gain for ' + r.name} checked={r.automatic}
              onChange={e=>change(i,{automatic:e.target.checked,selected:true})}/>Auto</label>}
          {!(cherenkov && r.automatic) && <input data-help="Set the intensifier gain for this measurement only."
            type="number" min="0" max={maxGain} step="1" value={r.gain}
            aria-label={'II-Gain for ' + r.name} aria-invalid={r.selected && !validGain(r.gain, maxGain)}
            onChange={e => change(i,{gain:e.target.value,selected:true})} />}</td>
          <td><input data-help="Enter the number of pairs or signal integrations for this row."
            type="number" min="1" max={max} step="1" value={r.count} aria-label={unit + ' for ' + r.name}
            aria-invalid={r.selected && !valid(r)} onChange={e => change(i,{count:e.target.value,selected:true})} /></td>
          {perSample && <td><input data-help="Number of dark frames to collect for this measurement." type="number" min={minimum} max="65535" step="1"
            value={r.bruitFrames ?? sharedFrames} aria-label={'Bruit frames for ' + r.name}
            aria-invalid={r.selected && !validNoise(r.bruitFrames ?? sharedFrames)}
            onChange={e => change(i,{bruitFrames:e.target.value,selected:true})} /></td>}
          <td><button data-help="Move this measurement earlier in the sequence. The stage stays in place."
            type="button" disabled={!i} aria-label={'Move ' + r.name + ' up'} onClick={() => shift(i,-1)}>↑</button>
            <button data-help="Move this measurement later in the sequence. The stage stays in place."
              type="button" disabled={i === rows.length-1} aria-label={'Move ' + r.name + ' down'} onClick={() => shift(i,1)}>↓</button>
            <button type="button" aria-label={'Duplicate ' + r.name} title="Repeat this sample with independent settings"
              onClick={() => duplicate(i)}>+ Repeat</button>
            {rows.some(other => other.index === r.index && other.id !== r.id) &&
              <button data-help="Remove this measurement from the plan without deleting recorded files."
                type="button" aria-label={'Remove ' + r.name} onClick={() => setRows(rows.filter(row => row.id !== r.id))}>×</button>}</td>
        </tr>)}</tbody>
      </table></div>
      {noiseOk && gainsOk && <small>{source === 'reuse' ? 'Reuse a matching project Bruit for each gain.'
        : cherenkov && !perSample ? sharedFrames + ' frames for each verified sweep, gain and timing combination.'
        : totalNoise + ' Bruit frames · ' + (perSample ? 'one per measurement'
          : [...gains].map(g => 'Gain ' + g + ' × ' + sharedFrames).join(' · '))}</small>}
      <p>{selected.length} selected · {selected.every(valid) ? total + ' ' + unit.toLowerCase() +
        (mode === 'fluorescence' ? '' : ' · ' + total * 2 + ' frames') : 'Enter a whole number from 1 to ' + max + '.'}</p>
      <MeasurementChecklist mode="VD2 · measurement plan" checks={[
        { label: 'Selection', issue: !selected.length && 'Select one or more sample rows.',
          value: selected.length + ' rows', topic: 'vd2-plan-check' },
        selected.length > 0 && { label: unit, issue: !selected.every(valid) && 'Review the count on each selected row.',
          value: total + ' across selected rows', topic: 'vd2-plan-check' },
        { label: 'Timing', issue: !timingOk && 'Check sync and permitted sweeps.',
          value: cherenkov ? 'Per row' : 'Current sweep', topic: 'vd2-plan-check' },
        { label: 'II-Gain', issue: !gainsOk && 'Review the gain in each row.',
          value: 'Within the configured limits', topic: 'vd2-plan-check' },
        { label: 'Bruit', issue: !noiseOk && 'Check background availability or frame counts.',
          value: source === 'reuse' ? 'Reuse requested' : perSample ? 'Per measurement' : 'Shared per gain',
          topic: mode === 'fluorescence' ? 'vd2-fluo-bruit' : 'vd2-background' },
      ]}>
        Verify the row order, stage positions, grating and wavelength before starting the plan.
      </MeasurementChecklist>
    </>}
    <small>Saved in this browser for this project. Right-click Do Measurement to start the plan.</small>
    <footer>{(plan || storedError) && <button type="button" data-help="Delete this saved plan from this browser. Recorded files stay in the project." onClick={() => apply(null)}>Clear plan</button>}
      <button data-help="Discard the pending edits and retain the saved plan." type="button" onClick={cancel}>Cancel</button>
      <button type="button" className="primary" disabled={!enabled}
        data-help="Save the selected rows without starting a recording. Right-click Do Measurement to start the plan."
        onClick={() => apply({rows:selected, source, sharedFrames, key, cherenkov,
          signature:setup(config,cherenkov).signature})}>Apply plan</button></footer>
  </Modal>;
}

function setup(config, automatic = false) {
  const {mode, values:v = {}, sampleMap:map} = config;
  // Optics are bound at launch. Once started, only a Cherenkov step may change the sweep.
  const signature = JSON.stringify([mode, ...(automatic ? ['sample'] : [
    v.gate_mode, v.streak_mode, v.acquire_exposure_time])]);
  const runKey = JSON.stringify([map?.account?.username, map?.folder, signature,
    v.grating_index, v.wavelength_nm, automatic ? null : v.time_range]);
  const title = [mode === 'fluorescence' ? 'Fluorescence · 5 Hz' : 'ABS/BASE · 10 Hz',
    v.time_range?.replace('us','µs'), v.grating_index != null && 'Grating ' + v.grating_index,
    v.wavelength_nm != null && Number(v.wavelength_nm).toFixed(2) + ' nm'].filter(Boolean).join(' · ');
  return {signature, title, runKey};
}

function readInterruption() {
  try { return guard.read() ? recoveryWarning : ''; }
  catch (error) { return error.message; }
}

export default function useMeasurementPlan(config) {
  const {plan, save, scope, error:storedError} = useVD2PlanTemplate(config.sampleMap, config.mode);
  const [editing, setEditing] = useState(false);
  const [status, setStatus] = useState(null);
  const [interruption, setInterruption] = useState(readInterruption);
  const [checking, setChecking] = useState(false);
  const session = useRef(null);
  const {signature,title,runKey} = setup(config,plan?.cherenkov);
  const current = useRef(runKey);
  current.current = runKey;
  const stale = Boolean(plan && (signature !== plan.signature ||
    (plan.cherenkov && !canFindPulse(config.values))));
  const warning = interruption || storedError || (stale ? 'Settings changed. Review Plan Measurement.' : '');
  const running = Boolean(status && !status.done);
  const blocked = config.disabled || config.sampleMap?.locked || running || checking;
  useEffect(() => {
    const refresh = event => {
      if (event.key === recoveryKey || event.key === null) setInterruption(readInterruption());
    };
    window.addEventListener('storage', refresh);
    return () => window.removeEventListener('storage', refresh);
  }, []);
  useEffect(() => () => {
    const task = session.current;
    session.current = null;
    task?.reject?.(new Error('Plan closed.'));
    task?.controller.abort();
    task?.stop?.(false).catch(() => {});
  }, []);
  useEffect(() => {
    if (!running) return;
    const warn = event => { event.preventDefault(); event.returnValue = ''; };
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, [running]);

  const start = async paired => {
    if (!plan || stale || blocked || session.current) return;
    const pending = readInterruption();
    if (pending) { setInterruption(pending); return; }
    const task = {controller:new AbortController()};
    session.current = task;
    const patch = fields => {
      if (session.current === task) setStatus(old => ({...old,...fields}));
    };
    const check = () => {
      if (session.current !== task || task.cancelled) throw new Error('Plan stopped.');
      if (current.current !== runKey) throw new Error('Settings changed. Review the plan.');
    };
    const ask = (message, button) => new Promise((resolve,reject) => {
      check();
      task.resolve = resolve;
      task.reject = reject;
      patch({message,button});
    });
    setStatus({index:0,message:'Checking project…', initialSweep:config.values?.time_range});
    try {
      const folder = await withinPlanDeadline(
        signal => confirmExperimentFolder('vd2', config.sampleMap.folder, signal), task.controller.signal);
      check();
      if (!folder) { setStatus(null); return; }
      const {key,items} = await withinPlanDeadline(() => readSamples(config.sampleMap), task.controller.signal);
      check();
      if (plan.key !== key || plan.rows.some(r => !items.some(i =>
        i.index === r.index && i.name === r.name && i.mm === r.mm && i.path === r.path && i.kind === r.kind)))
        throw new Error('Holder layout changed. Review the plan.');
      const rows = plan.rows.map(r => ({...items.find(i => i.index === r.index), count:r.count,
        gain:plan.cherenkov && r.automatic ? '0' : r.gain,
        sweep:plan.cherenkov ? r.sweep ?? config.values.time_range : config.values?.time_range,
        automatic:plan.cherenkov && r.automatic,
        bruitFrames:r.bruitFrames ?? plan.sharedFrames}));
      await executePlan({...plan,rows,share:plan.source !== 'individual'}, {...config, measureBruit:plan.source !== 'reuse', paired, folder, check, ask,
        guard, controller:task.controller, setStop:fn => { task.stop = fn; },
        row:index => patch({index}), progress:message => patch({message})});
      patch({done:true, message:'All ' + rows.length + ' measurements saved.', button:null});
    } catch (error) {
      patch({done:true,error:true,message:error.message + ' Close Faraday and check VD2 before continuing.', button:null});
    } finally {
      if (session.current === task) {
        session.current = null;
        setInterruption(readInterruption());
      }
    }
  };
  const confirm = () => {
    const task = session.current;
    if (!task?.resolve) return;
    task.resolve();
    task.resolve = task.reject = null;
    setStatus(s => ({...s,button:null,message:'Checking VD2…'}));
  };
  const stop = () => {
    const task = session.current;
    if (!task || task.cancelled) return;
    task.cancelled = true;
    task.reject?.(new Error('Plan stopped.'));
    setStatus(s => ({...s,stopping:true,button:null,message:'Stopping plan… Close Faraday.'}));
    task.controller.abort();
    task.stop?.().catch(() => {}); // executePlan awaits the same cleanup and reports its outcome.
  };
  const recheck = async () => {
    if (session.current || checking) return;
    setChecking(true);
    try {
      const item = guard.read();
      const confirmIdle = message => window.confirm(message);
      if (item?.kind === 'stage') await reconcilePlanStage(guard, item, confirmIdle);
      else if (item) await reconcileRecording(guard, item, undefined, {confirmIdle});
      setInterruption(readInterruption());
      setStatus(null);
    } catch (error) {
      setInterruption(error.message);
      setStatus(old => old && {...old, message:error.message});
    } finally { setChecking(false); }
  };
  const recheckButton = interruption && !running && <button data-help="Check the unresolved operation against the current VD2 status before retrying."
    type="button" disabled={checking}
    onClick={recheck}>{checking ? 'Checking VD2…' : 'Check interrupted plan'}</button>;
  const row = status && plan?.rows[status.index];
  const button = config.sampleMap && <>
    <button className="vd2-plan-trigger" type="button" aria-pressed={Boolean(plan)}
      disabled={blocked}
      title="Edit the saved plan. Right-click Do Measurement to run it."
      onClick={() => setEditing(true)}>Plan Measurement{plan ? ' (' + plan.rows.length + ')' : ''}</button>
    {!status && recheckButton}
    {editing && <Editor key={scope} {...{plan,config,title,save,storedError}} cancel={() => setEditing(false)} />}
    {status && <Modal title={status.done ? status.error ? 'Plan interrupted' : 'Plan complete' : 'Measurement plan'}
      cancel={status.done ? () => setStatus(null) : undefined}>
      <small>{title}</small>
      {row && <h3>{status.index + 1} / {plan.rows.length} · {row.name} · {row.mm} mm · {plan.cherenkov && (row.sweep ?? status.initialSweep) + ' · '}
        II-Gain {plan.cherenkov && row.automatic ? 'Auto' : row.gain}</h3>}
      <p role={status.error ? 'alert' : 'status'}>{status.message}{status.error && <HelpLink area="vd2" message={status.message} fallback="vd2-plan-check" />}</p>
      <footer>{status.done ? <>{recheckButton}<button data-help="Close this report. The saved plan remains available for another run."
        type="button" onClick={() => setStatus(null)}>Done</button></> : <>
        <button data-help="Request a stop to the current plan. Check the last completed row before starting again."
          type="button" className="stop" disabled={status.stopping} onClick={stop}>Stop plan</button>
        {status.button && <button data-help="Confirm the displayed step only after verifying the requested physical condition."
          type="button" className="primary" onClick={confirm}>{status.button}</button>}
      </>}</footer>
    </Modal>}
  </>;
  const menu = config.sampleMap && {
    count:plan?.rows.length || 0, title, warning, blocked, start, edit:() => setEditing(true),
  };
  return {button, running, unresolved:Boolean(interruption), cherenkov:plan?.cherenkov, menu, warning};
}
