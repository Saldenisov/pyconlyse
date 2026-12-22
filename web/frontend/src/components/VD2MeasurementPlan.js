import { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { confirmExperimentFolder } from '../experimentFolders';
import { coordinates, layoutKey, layoutStore, sampleType, validateLayout } from './vd2SamplePositions';
import { executePlan } from './vd2PlanRunner';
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
  const [share, setShare] = useState(!measureBruit || (plan?.share ?? true));
  const [error, setError] = useState('');
  const [key, setKey] = useState('');
  const max = mode === 'fluorescence' ? 65535 : 10000;
  const unit = mode === 'fluorescence' ? 'Integrations' : mode === 'precision' ? 'Pair limit' : 'Pairs';
  useEffect(() => {
    let alive = true;
    readSamples({folder,account:{username}}).then(data => {
      if (!alive) return;
      const saved = data.key === plan?.key ? plan.rows : [];
      const list = data.items.map(item => {
        const order = saved.findIndex(r => r.index === item.index && r.name === item.name && r.mm === item.mm);
        return {...item, selected:order >= 0, count:saved[order]?.count ?? String(defaultCount || 200),
          order:order < 0 ? 1000 + item.index : order};
      });
      setKey(data.key);
      setRows(list.sort((a,b) => a.order - b.order));
    }).catch(e => { if (alive) setError(e.message); });
    return () => { alive = false; };
  }, [folder, username, plan, defaultCount]);
  const change = (index, fields) => setRows(rows.map((r,i) => i === index ? {...r,...fields} : r));
  const shift = (index, direction) => {
    const next = [...rows];
    next.splice(index + direction, 0, ...next.splice(index, 1));
    setRows(next);
  };
  const selected = rows.filter(r => r.selected);
  const valid = r => /^[1-9]\d*$/.test(r.count) && Number(r.count) <= max;
  const total = selected.reduce((n,r) => n + Number(r.count), 0);
  const enabled = selected.length > 0 && selected.every(valid) && (mode !== 'fluorescence' || measureBruit || reference);
  return <Modal title="Plan Measurement" cancel={cancel}>
    <p>{title}</p>
    <small>{sampleMap.folder}</small>
    {error && <p role="alert">{error}</p>}
    {!key && !error && <p>Loading samples…</p>}
    {key && <>
      <div className="vd2-plan-table"><table>
        <thead><tr><th><input type="checkbox" aria-label="Select all samples" checked={selected.length === rows.length}
          onChange={e => setRows(rows.map(r => ({...r, selected:e.target.checked})))} /></th>
          <th>Sample</th><th>mm</th><th>{unit}</th><th>Order</th></tr></thead>
        <tbody>{rows.map((r,i) => <tr key={r.index} data-selected={r.selected}>
          <td><input aria-label={'Include ' + r.name} type="checkbox" checked={r.selected}
            onChange={e => change(i,{selected:e.target.checked})} /></td>
          <td>{r.name}</td><td>{r.mm}</td>
          <td><input type="number" min="1" max={max} step="1" value={r.count} aria-label={unit + ' for ' + r.name}
            aria-invalid={r.selected && !valid(r)} onChange={e => change(i,{count:e.target.value,selected:true})} /></td>
          <td><button type="button" disabled={!i} aria-label={'Move ' + r.name + ' up'} onClick={() => shift(i,-1)}>↑</button>
            <button type="button" disabled={i === rows.length-1} aria-label={'Move ' + r.name + ' down'} onClick={() => shift(i,1)}>↓</button></td>
        </tr>)}</tbody>
      </table></div>
      <label><input type="checkbox" checked={share} disabled={!measureBruit} onChange={e => setShare(e.target.checked)} />
        Apply Bruit to all</label>
      <small>{measureBruit ? share ? 'Record Bruit once before the first sample.' : 'Record Bruit for each sample.'
        : mode === 'fluorescence' && !reference ? 'No matching Bruit. Enable Measure Bruit first.' : 'Reuse a compatible project Bruit.'}</small>
      <p>{selected.length} selected · {selected.every(valid) ? total + ' ' + unit.toLowerCase() +
        (mode === 'fluorescence' ? '' : ' · ' + total * 2 + ' frames') : 'Enter a whole number from 1 to ' + max + '.'}</p>
    </>}
    <footer>{plan && <button type="button" onClick={() => apply(null)}>Clear plan</button>}
      <button type="button" onClick={cancel}>Cancel</button>
      <button type="button" className="primary" disabled={!enabled}
        onClick={() => apply({rows:selected, share, key, signature})}>Apply plan</button></footer>
  </Modal>;
}

function setup(config) {
  const {mode, values:v = {}, sampleMap:map, measureBruit, noiseFrames} = config;
  const signature = JSON.stringify([map?.account?.username, map?.folder, mode, measureBruit,
    measureBruit && Number(noiseFrames), v.time_range, v.grating_index, v.wavelength_nm, v.gate_mode, v.mcp_gain,
    v.streak_mode, v.acquire_exposure_time]);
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
  const {signature,title} = setup(config);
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
      const rows = plan.rows.map(r => ({...items.find(i => i.index === r.index), count:r.count}));
      await executePlan({...plan,rows}, {...config, paired, folder, check, ask,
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
    {editing && <Editor {...{plan,config,signature,title}} cancel={() => setEditing(false)}
      apply={value => { setPlan(value); setEditing(false); }} />}
    {status && <Modal title={status.done ? status.error ? 'Plan interrupted' : 'Plan complete' : 'Measurement plan'}
      cancel={status.done ? () => setStatus(null) : undefined}>
      <small>{title}</small>
      {row && <h3>{status.index + 1} / {plan.rows.length} · {row.name} · {row.mm} mm</h3>}
      <p role={status.error ? 'alert' : 'status'}>{status.message}</p>
      <footer>{status.done ? <button type="button" onClick={() => setStatus(null)}>Done</button> : <>
        <button type="button" className="stop" disabled={status.stopping} onClick={stop}>Stop plan</button>
        {status.button && <button type="button" className="primary" onClick={confirm}>{status.button}</button>}
      </>}</footer>
    </Modal>}
  </>;
  return {button, running, selected:Boolean(plan), start, stale,
    warning:stale ? 'Settings changed. Review Plan Measurement.' : ''};
}
