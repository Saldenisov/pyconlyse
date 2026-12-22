import { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { confirmExperimentFolder } from '../experimentFolders';
import { coordinates, layoutKey, layoutStore, sampleType, validateLayout } from './vd2SamplePositions';
import { bruitMinimum, executePlan, gainLimit, validGain, validBruitFrames } from './vd2PlanRunner';
import { canFindPulse, flashSweeps } from './vd2PlanReference';
import './VD2MeasurementPlan.css';

async function readSamples(map) {
  const user = map.account?.username || (await (await fetch('/api/status', {credentials:'include', cache:'no-store'})).json()).username;
  const key = layoutKey(user, map.folder);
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
    <header><strong>{title}</strong>{cancel && <button type="button" aria-label="Close plan" onClick={cancel}>×</button>}</header>
    {children}
  </dialog>, document.body);
}

function Editor({config, plan, apply, cancel, signature, title}) {
  const {sampleMap, measureBruit, defaultCount, mode, reference} = config;
  const [rows, setRows] = useState([]);
  const {folder,account} = sampleMap;
  const username = account?.username;
  const [source, setSource] = useState(plan?.source ?? (measureBruit ? 'shared' : 'reuse'));
  const [sharedFrames, setSharedFrames] = useState(plan?.sharedFrames ?? String(config.noiseFrames ?? 100));
  const perSample = source === 'individual';
  const minimum = bruitMinimum(mode);
  const [initialGain] = useState(() => String(config.values?.operating_mcp_gain ?? config.values?.mcp_gain ?? ''));
  const [initialSweep] = useState(config.values?.time_range);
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
          sweep:row?.sweep ?? initialSweep, automatic:row?.automatic ?? false,
          order:row ? saved.indexOf(row) : saved.length + item.index,
        }));
      });
      setKey(data.key);
      setRows(list.sort((a,b) => a.order - b.order));
    }).catch(e => { if (alive) setError(e.message); });
    return () => { alive = false; };
  }, [folder, username, plan, defaultCount, initialGain, initialSweep]);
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
  const gains = new Set(selected.map(r => cherenkov ? r.sweep + ' · ' + (r.automatic ? 'Auto' : 'Gain ' + Number(r.gain)) : Number(r.gain)));
  const gainsOk = selected.every(r => (cherenkov && r.automatic) || validGain(r.gain, maxGain));
  const timingOk = !cherenkov || (available && maxGain >= 20 && selected.every(r => flashSweeps.includes(r.sweep)));
  const noiseOk = source === 'reuse' ? mode !== 'fluorescence' ||
    selected.every(r => config.referenceForGain ? config.referenceForGain(Number(r.gain), cherenkov ? r.sweep : undefined) : reference)
    : perSample ? selected.every(r => validNoise(r.bruitFrames ?? sharedFrames)) : validNoise(sharedFrames);
  const enabled = selected.length > 0 && selected.every(valid) && timingOk && gainsOk && Boolean(noiseOk);
  const totalNoise = perSample ? selected.reduce((n,r) => n + Number(r.bruitFrames ?? sharedFrames), 0)
    : source === 'shared' ? gains.size * Number(sharedFrames) : 0;
  return <Modal title="Plan Measurement" cancel={cancel}>
    <p>{title}</p>
    <small>{sampleMap.folder}</small>
    {error && <p role="alert">{error}</p>}
    {!key && !error && <p>Loading samples…</p>}
    {key && <>
      {(available || cherenkov) && <div className="vd2-plan-bruit">
        <label><input type="checkbox" checked={cherenkov} onChange={e => setCherenkov(e.target.checked)} />
          Cherenkov for each measurement</label>
        {cherenkov && <small>Flash blocked · Gain 20–30 · ≥40 rows before pulse
          {mode !== 'fluorescence' && ' · 30 correction rows · Auto targets P99 >10,000 counts'}</small>}
      </div>}
      {!timingOk && <small role="alert">Check 5 Hz external sync, flash sweep ≤5 µs and II-Gain limit ≥20.</small>}
      <div className="vd2-plan-bruit">
        <label>Bruit <select value={source} onChange={e => setSource(e.target.value)}>
          <option value="shared">{cherenkov ? 'Shared per sweep and gain' : 'Shared per gain'}</option>
          <option value="individual">One per measurement</option>
          <option value="reuse">Reuse project Bruit</option>
        </select></label>
        {source === 'shared' && <label>Shared Bruit frames
          <input type="number" min={minimum} max="65535" step="1" value={sharedFrames}
            aria-invalid={!validNoise(sharedFrames)} onChange={e => setSharedFrames(e.target.value)} />
        </label>}
      </div>
      {!gainsOk && <small role="alert">Enter a whole II-Gain from 0 to {maxGain}.</small>}
      {!noiseOk && <small role="alert">{source === 'reuse' ? 'Missing project Bruit for a selected gain. Choose Shared per gain.'
        : 'Enter a whole number of Bruit frames from ' + minimum + ' to 65535.'}</small>}
      <div className="vd2-plan-table"><table>
        <thead><tr><th><input type="checkbox" aria-label="Select all samples" checked={selected.length === rows.length}
          onChange={e => setRows(rows.map(r => ({...r, selected:e.target.checked})))} /></th>
          <th>Sample</th><th>mm</th>{cherenkov && <th>Sweep</th>}<th>II-Gain</th><th>{unit}</th>{perSample && <th>Bruit frames</th>}<th>Measurements</th></tr></thead>
        <tbody>{rows.map((r,i) => <tr key={r.id} data-selected={r.selected}>
          <td><input aria-label={'Include ' + r.name} type="checkbox" checked={r.selected}
            onChange={e => change(i,{selected:e.target.checked})} /></td>
          <td>{r.name}</td><td>{r.mm}</td>
          {cherenkov && <td><select value={r.sweep} aria-label={'Sweep for ' + r.name}
            onChange={e=>change(i,{sweep:e.target.value,selected:true})}>
            {flashSweeps.map(t=><option key={t} value={t}>{t.replace('us','µs')}</option>)}
          </select></td>}
          <td>{cherenkov && mode !== 'fluorescence' && <label title="Start at 0, up to 30 or the camera limit. Target >10,000 counts.">
            <input type="checkbox" aria-label={'Auto gain for ' + r.name} checked={r.automatic}
              onChange={e=>change(i,{automatic:e.target.checked,selected:true})}/>Auto</label>}
          {!(cherenkov && r.automatic) && <input type="number" min="0" max={maxGain} step="1" value={r.gain}
            aria-label={'II-Gain for ' + r.name} aria-invalid={r.selected && !validGain(r.gain, maxGain)}
            onChange={e => change(i,{gain:e.target.value,selected:true})} />}</td>
          <td><input type="number" min="1" max={max} step="1" value={r.count} aria-label={unit + ' for ' + r.name}
            aria-invalid={r.selected && !valid(r)} onChange={e => change(i,{count:e.target.value,selected:true})} /></td>
          {perSample && <td><input type="number" min={minimum} max="65535" step="1"
            value={r.bruitFrames ?? sharedFrames} aria-label={'Bruit frames for ' + r.name}
            aria-invalid={r.selected && !validNoise(r.bruitFrames ?? sharedFrames)}
            onChange={e => change(i,{bruitFrames:e.target.value,selected:true})} /></td>}
          <td><button type="button" disabled={!i} aria-label={'Move ' + r.name + ' up'} onClick={() => shift(i,-1)}>↑</button>
            <button type="button" disabled={i === rows.length-1} aria-label={'Move ' + r.name + ' down'} onClick={() => shift(i,1)}>↓</button>
            <button type="button" aria-label={'Duplicate ' + r.name} title="Repeat this sample with independent settings"
              onClick={() => duplicate(i)}>+ Repeat</button>
            {rows.some(other => other.index === r.index && other.id !== r.id) &&
              <button type="button" aria-label={'Remove ' + r.name} onClick={() => setRows(rows.filter(row => row.id !== r.id))}>×</button>}</td>
        </tr>)}</tbody>
      </table></div>
      {noiseOk && gainsOk && <small>{source === 'reuse' ? 'Reuse a matching project Bruit for each gain.'
        : cherenkov && !perSample ? sharedFrames + ' frames for each verified sweep, gain and timing combination.'
        : totalNoise + ' Bruit frames · ' + (perSample ? 'one per measurement'
          : [...gains].map(g => 'Gain ' + g + ' × ' + sharedFrames).join(' · '))}</small>}
      <p>{selected.length} selected · {selected.every(valid) ? total + ' ' + unit.toLowerCase() +
        (mode === 'fluorescence' ? '' : ' · ' + total * 2 + ' frames') : 'Enter a whole number from 1 to ' + max + '.'}</p>
    </>}
    <footer>{plan && <button type="button" onClick={() => apply(null)}>Clear plan</button>}
      <button type="button" onClick={cancel}>Cancel</button>
      <button type="button" className="primary" disabled={!enabled}
        onClick={() => apply({rows:selected, source, sharedFrames, share:!perSample, key, cherenkov,
          signature:cherenkov ? setup(config,true).signature : signature})}>Apply plan</button></footer>
  </Modal>;
}

function setup(config, automatic = false) {
  const {mode, values:v = {}, sampleMap:map} = config;
  const signature = JSON.stringify([map?.account?.username, map?.folder, mode,
    v.grating_index, v.wavelength_nm, ...(automatic ? ['sample'] : [v.time_range, v.gate_mode,
      v.streak_mode, v.acquire_exposure_time])]);
  const title = [mode === 'fluorescence' ? 'Fluorescence · 5 Hz' : 'ABS/BASE · 10 Hz',
    v.time_range?.replace('us','µs'), v.grating_index != null && 'Grating ' + v.grating_index,
    v.wavelength_nm != null && Number(v.wavelength_nm).toFixed(2) + ' nm'].filter(Boolean).join(' · ');
  return {signature, title};
}

export default function useMeasurementPlan(config) {
  const [plan, setPlan] = useState(null);
  const [editing, setEditing] = useState(false);
  const [status, setStatus] = useState(null);
  const session = useRef(null);
  const {signature,title} = setup(config,plan?.cherenkov);
  const current = useRef(signature);
  current.current = signature;
  const stale = Boolean(plan && signature !== plan.signature);
  const running = Boolean(status && !status.done);
  useEffect(() => () => {
    const task = session.current;
    session.current = null;
    task?.reject?.(new Error('Plan closed.'));
    task?.stop?.().catch(() => {});
  }, []);
  useEffect(() => {
    if (!running) return;
    const warn = event => { event.preventDefault(); event.returnValue = ''; };
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, [running]);

  const start = async paired => {
    if (!plan || stale || session.current) return;
    const task = {};
    session.current = task;
    const patch = fields => {
      if (session.current === task) setStatus(old => ({...old,...fields}));
    };
    const check = () => {
      if (session.current !== task || task.cancelled) throw new Error('Plan stopped.');
      if (current.current !== signature) throw new Error('Settings changed. Review the plan.');
    };
    const ask = (message, button) => new Promise((resolve,reject) => {
      check();
      task.resolve = resolve;
      task.reject = reject;
      patch({message,button});
    });
    setStatus({index:0,message:'Checking project…'});
    try {
      const folder = await confirmExperimentFolder('vd2', config.sampleMap.folder);
      check();
      if (!folder) { setStatus(null); return; }
      const {key,items} = await readSamples(config.sampleMap);
      check();
      if (plan.key !== key || plan.rows.some(r => !items.some(i =>
        i.index === r.index && i.name === r.name && i.mm === r.mm && i.path === r.path && i.kind === r.kind)))
        throw new Error('Holder layout changed. Review the plan.');
      const rows = plan.rows.map(r => ({...items.find(i => i.index === r.index), count:r.count,
        gain:plan.cherenkov && r.automatic ? '0' : r.gain, sweep:r.sweep, automatic:r.automatic,
        bruitFrames:r.bruitFrames ?? plan.sharedFrames}));
      await executePlan({...plan,rows}, {...config, measureBruit:plan.source !== 'reuse', paired, folder, check, ask,
        setStop:fn => { task.stop = fn; },
        row:index => patch({index}), progress:message => patch({message})});
      patch({done:true, message:'All ' + rows.length + ' measurements saved.', button:null});
      setPlan(null);
    } catch (error) {
      let message = error.message;
      if (task.stop) {
        try { await task.stop(); } catch (stopError) { message += ' · ' + stopError.message; }
      }
      patch({done:true,error:true,message:message + ' Close Faraday and check VD2 before continuing.', button:null});
    } finally { if (session.current === task) session.current = null; }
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
    if (task.stop) {
      const result = task.stop().catch(e => e);
      task.stop = async () => { const error = await result; if (error) throw error; };
    }
  };
  const row = status && plan?.rows[status.index];
  const button = config.sampleMap && <>
    <button className="vd2-plan-trigger" type="button" aria-pressed={Boolean(plan)}
      disabled={config.disabled || config.sampleMap.locked || running}
      onClick={() => setEditing(true)}>Plan Measurement{plan ? ' (' + plan.rows.length + ')' : ''}</button>
    {editing && <Editor {...{plan,config,title}} signature={setup(config).signature} cancel={() => setEditing(false)}
      apply={value => { setPlan(value); setEditing(false); }} />}
    {status && <Modal title={status.done ? status.error ? 'Plan interrupted' : 'Plan complete' : 'Measurement plan'}
      cancel={status.done ? () => setStatus(null) : undefined}>
      <small>{title}</small>
      {row && <h3>{status.index + 1} / {plan.rows.length} · {row.name} · {row.mm} mm · {plan.cherenkov && row.sweep + ' · '}
        II-Gain {plan.cherenkov && row.automatic ? 'Auto' : row.gain}</h3>}
      <p role={status.error ? 'alert' : 'status'}>{status.message}</p>
      <footer>{status.done ? <button type="button" onClick={() => setStatus(null)}>Done</button> : <>
        <button type="button" className="stop" disabled={status.stopping} onClick={stop}>Stop plan</button>
        {status.button && <button type="button" className="primary" onClick={confirm}>{status.button}</button>}
      </>}</footer>
    </Modal>}
  </>;
  const noiseLabel = plan?.source === 'shared' ? plan.sharedFrames + (plan.cherenkov ? ' per sweep / gain' : ' frames per gain')
    : plan?.source === 'individual' ? 'Each measurement' : 'Reuse project';
  return {button, running, selected:Boolean(plan), cherenkov:plan?.cherenkov, start, stale, source:plan?.source, noiseLabel,
    warning:stale ? 'Settings changed. Review Plan Measurement.' : ''};
}
