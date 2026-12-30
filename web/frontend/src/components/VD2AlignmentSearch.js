import React,{useEffect,useRef,useState} from 'react';
import {fetchWithHardwareApproval} from '../api/csrfRequest';
import {captureAlignmentSnapshot,getAlignmentSnapshots,getSavedAlignmentPresets} from '../api/vd2AlignmentPresets';
import {makeRestorePlan,makeSearchPlan,restoreAlignmentSettings,runAlignmentSearch,searchChannels,zeroAlignmentCurrents} from '../vd2AlignmentSearch';
import {planShared,savedShared,checkShared,sharedChanged,needsMode,sharedOperations,restoreShared} from '../vd2SharedAlignment';
import {elyseOperations,makeElyseRestorePlan,restoreElyseSetpoints} from '../vd2ElyseRestore';

async function responseJson(response) {
  const data=await response.json();
  if(!response.ok||data.success!==true)throw new Error(data.error||`Search request failed (HTTP ${response.status})`);
  return data;
}
const changed=(a,b)=>a.length!==b.length||a.some((value,index)=>Math.abs(value-b[index])>0.0005);
const sourceName=snapshot=>({manual_best:'Operator-saved best',search_best:'Completed search best',before_search:'Before previous search (not a verified best)',
  before_restore:'Before previous restore',before_zero:'Before last zero'}[snapshot?.kind]||'No saved settings');
const stamp=snapshot=>snapshot?new Date(snapshot.created_at).toLocaleString():'';
const parisDate = new Intl.DateTimeFormat('sv-SE', {
  timeZone: 'Europe/Paris', year: 'numeric', month: '2-digit', day: '2-digit',
});
const parisTime = new Intl.DateTimeFormat('en-GB', {
  timeZone: 'Europe/Paris', hour: '2-digit', minute: '2-digit', second: '2-digit',
});

const searchHints = {
  probe: 'Current change used to test the response of one channel.',
  radius: 'Maximum excursion from each starting current in amperes.',
  seconds: 'Time to collect the signal at each test point.',
  iterations: 'Maximum number of optimization passes.',
};

function RestorePicker({ device, disabled, onReview, onCancel }) {
  const [page, setPage] = useState(null);
  const [selection, setSelection] = useState('');
  const [loadingOlder, setLoadingOlder] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => {
    let active = true;
    getSavedAlignmentPresets(device).then(result => {
      if (active) setPage(result);
    }).catch(cause => {
      if (active) setError(cause.message);
    });
    return () => { active = false; };
  }, [device]);

  const loadOlder = async () => {
    setLoadingOlder(true);
    setError('');
    try {
      const older = await getSavedAlignmentPresets(device, page.nextBefore);
      setPage(current => ({ ...older, presets: [...current.presets, ...older.presets] }));
    } catch (cause) {
      setError(cause.message);
    } finally {
      setLoadingOlder(false);
    }
  };
  const presets = page?.presets ?? [];
  const days = new Map();
  for (const preset of presets) {
    const date = parisDate.format(new Date(preset.created_at));
    if (!days.has(date)) days.set(date, []);
    days.get(date).push(preset);
  }
  const selected = presets.find(preset => preset.id === selection) ?? presets[0];
  return <div className="vd2-restore-review" role="group" aria-label="Restore by date">
    <label>Saved point
      <select data-help="Choose a dated snapshot to review before restoring it."
        value={selected?.id ?? ''} disabled={disabled || !selected} onChange={event => setSelection(event.target.value)}>
        {!selected && <option value="">{error ? 'Archive unavailable' : page ? 'No saved points' : 'Loading…'}</option>}
        {[...days].map(([day, items]) => <optgroup key={day} label={day}>
          {items.map(preset => <option key={preset.id} value={preset.id}>
            {parisTime.format(new Date(preset.created_at))} · {sourceName(preset)}
          </option>)}
        </optgroup>)}
      </select>
    </label>
    <div className="vd2-search-actions">
      {page?.nextBefore && <button data-help="Fetch earlier snapshots without applying them."
        type="button" onClick={loadOlder} disabled={disabled || loadingOlder}>Load older dates</button>}
      <button data-help="Compare saved setpoints with current readings before restoring."
        type="button" disabled={disabled || !selected} onClick={() => onReview(selected)}>Review saved currents</button>
      <button data-help="Close the list without applying a snapshot." type="button" onClick={onCancel} disabled={disabled}>Cancel</button>
    </div>
    {page && !page.completeArchive && <small>Recent settings only. Restart Web to load the full archive.</small>}
    {error && <p role="alert">{error}</p>}
  </div>;
}

function RestoreTable({plan,onMode,disabled}) {
  return <><table><thead><tr><th>Channel</th><th>Now, A</th><th>Saved, A</th></tr></thead><tbody>
    {plan.channels.map((channel,index)=><tr key={channel.id}><td>{channel.name}</td><td>{channel.value.toFixed(3)}</td><td>{plan.targets[index].toFixed(3)}</td></tr>)}
  </tbody></table>
    {plan.elyse ? <table aria-label="Elyse setpoints"><thead><tr><th>Elyse</th><th>Now, A</th><th>Saved, A</th></tr></thead><tbody>
      {plan.elyse.map(({id,name,start,target}) => <tr key={id}><td>{name}</td><td>{start.toFixed(2)}</td><td>{target.toFixed(2)}</td></tr>)}
    </tbody></table> : <p>This snapshot contains iTest currents only.</p>}
    {plan.shared?.length ? <table aria-label="Shared ELYSE setpoints">
      <thead><tr><th>Shared</th><th>Now</th><th>Saved</th><th>VI range</th></tr></thead>
      <tbody>{plan.shared.map(({row,start,target,digits,needsRange,mode})=><tr key={row.uid}>
        <td>{row.label}</td><td>{start.toFixed(digits)} {row.unit}</td><td>{target.toFixed(digits)} {row.unit}</td>
        <td>{needsRange ? <select data-help="Match the current multiplier displayed in SuperVision for this channel."
          aria-label={row.label+' current VI range'} disabled={disabled}
          value={mode || ''} onChange={event=>onMode(row.uid,Number(event.target.value))}>
          <option value="">Check VI…</option><option value="1">X1</option><option value="10">X10</option>
        </select> : '—'}</td>
      </tr>)}</tbody>
    </table> : <small>Focale and Phase HF / Laser are outside this saved restore. Both will stay unchanged.</small>}
    {needsMode(plan.shared) && <p>For a fine adjustment, confirm the current X1/X10 setting shown in SuperVision.</p>}
    {plan.snapshot.elyse_channels && <details><summary data-help="Inspect the ELYSE readings stored with this snapshot.">Recorded ELYSE readings · both lines</summary>
      <table><thead><tr><th>Line</th><th>Channel</th><th>Setpoint</th><th>Measured</th></tr></thead>
        <tbody>{plan.snapshot.elyse_channels.map(item=><tr key={item.uid}>
          <td>{item.line}</td><td>{item.name}</td>
          {[item.consigne,item.lecture].map((sample,i)=><td key={i}>{sample?.quality==='FRESH' && Number.isFinite(sample.value)
            ? (i===1 && item.name==='Phase HF / Laser' ? 'HF1 ' : '') + Number(sample.value.toFixed(4))+' '+item.unit : sample?.quality || 'Missing'}</td>)}
        </tr>)}</tbody>
      </table>
    </details>}
  </>;
}

export default function VD2AlignmentSearch({device,measurements,live,readOnly=false,targetBusy=false,onRunning,zeroElyse,elyse,renderToolbar,renderManualControls}) {
  const [open,setOpen]=useState(false),[plan,setPlan]=useState(null),[error,setError]=useState(''),[notice,setNotice]=useState('');
  const [running,setRunning]=useState(false),[action,setAction]=useState(''),[stopping,setStopping]=useState(false),[progress,setProgress]=useState(null),[result,setResult]=useState(null);
  const [saved,setSaved]=useState(null),[restoreReview,setRestoreReview]=useState(null),[searchChoice,setSearchChoice]=useState(null);
  const [options,setOptions]=useState({probe:0.05,radius:0.05,seconds:3,iterations:3});
  const [restorePicker,setRestorePicker]=useState(false);
  const controller=useRef(null),active=useRef(false),uncertain=useRef(false),liveRef=useRef(live),alive=useRef(true);
  const readOnlyRef=useRef(readOnly);
  liveRef.current=live;
  readOnlyRef.current=readOnly;
  useEffect(()=>{alive.current=true;return()=>{alive.current=false;controller.current?.abort();};},[]);
  useEffect(()=>{
    let cancelled=false;setSaved(null);
    getAlignmentSnapshots(device).then(data=>{if(!cancelled)setSaved(data);}).catch(cause=>{if(!cancelled)setError(cause.message);});
    return()=>{cancelled=true;};
  },[device]);
  const refreshSaved=async()=>{const data=await getAlignmentSnapshots(device);if(alive.current)setSaved(data);return data;};
  const read=async()=>{
    const abort=new AbortController(),timer=window.setTimeout(()=>abort.abort(),7000);
    try{return searchChannels(await responseJson(await fetch(`/api/device/itest/${device}/all_slots`,{credentials:'include',signal:abort.signal})));}
    finally{window.clearTimeout(timer);}
  };
  const write=async(id,current)=>{
    if(readOnlyRef.current)throw new Error('VD2 controls are busy. Alignment stopped before the next write.');
    const data=await responseJson(await fetchWithHardwareApproval(`/api/device/ds_itest_psu/${device}/slot/${id}/current`,{
      method:'POST',credentials:'include',headers:{'Content-Type':'application/json'},body:JSON.stringify({current})}));
    if(data.slot_id!==id||!Number.isFinite(data.current_setpoint)||Math.abs(data.current_setpoint-current)>0.0005)throw new Error('iTest did not confirm the requested current.');
  };
  const checkpoint=abort=>{if(abort.signal.aborted)throw new Error('Stopped before the next action.');};
  const perform=async(label,task)=>{
    if(active.current||targetBusy)return;
    const writesCurrents=['Searching','Restoring','Zeroing'].includes(label);
    if(readOnlyRef.current&&writesCurrents)return;
    if(uncertain.current&&writesCurrents){setError('Prior current write outcome is unknown. Resolve it before further writes.');return;}
    const abort=new AbortController();controller.current=abort;active.current=true;setRunning(true);setAction(label);onRunning?.(true);
    setError('');setNotice('');setStopping(false);
    try{await task(abort);}
    catch(cause){if(cause.uncertain||cause.result?.uncertain)uncertain.current=true;if(alive.current){setError(cause.message);if(cause.result)setResult({...cause.result,plan});}}
    finally{active.current=false;controller.current=null;if(alive.current){setRunning(false);setStopping(false);onRunning?.(false);}}
  };
  const capture=async(kind,channels,extra={})=>{
    if (elyse?.telemetry && ['manual_best','before_search','search_best'].includes(kind) && saved?.elyse_snapshot_version!==2) {
      throw new Error('Restart Web and refresh this tab to save Focale and Phase HF / Laser with the magnets.');
    }
    const snapshot=await captureAlignmentSnapshot({device,kind,channels,context:{signal_key:measurements?.key,search_options:options},
      includeElyse:Boolean(elyse),...extra});
    if (elyse?.telemetry && ['manual_best','before_search','search_best'].includes(kind)
        && (savedShared(snapshot).length!==2 || snapshot.elyse_channels.length!==20)) {
      throw new Error('Incomplete ELYSE capture. Check the archive before continuing.');
    }
    if(alive.current)setSaved(current=>{
      const next={...current};
      if(['manual_best','search_best'].includes(kind))next.best=snapshot;
      if(kind==='before_search')next.previous=snapshot;
      if(kind==='before_restore')next.before_restore=snapshot;
      if(kind==='before_zero')next.before_zero=snapshot;
      next.recommended=next.best||next.previous||null;
      return next;
    });
    return snapshot;
  };
  const review=()=>perform('Reviewing',async()=>{
    setOpen(true);setPlan(null);setSearchChoice(null);setRestoreReview(null);setRestorePicker(false);
    const [next]=await Promise.all([read(),refreshSaved()]);
    if(alive.current)setPlan(makeSearchPlan(next,options));
  });
  const saveBest=()=>perform('Saving',async abort=>{
    const channels=await read();checkpoint(abort);
    const snapshot=await capture('manual_best',channels);
    if(alive.current)setNotice(`Saved best · ${stamp(snapshot)}${snapshot.elyse ? ' · iTest and Elyse' : ''}`);
    await refreshSaved();
  });
  const planRestore=async (snapshot,channels)=>{
    const next=makeRestorePlan(snapshot,channels);
    next.shared=await planShared(snapshot,elyse?.telemetry);
    if (snapshot.elyse) {
      if (!elyse?.sequence) throw new Error('SuperVision control is unavailable.');
      next.elyse=makeElyseRestorePlan(snapshot.elyse,await elyse.read());
    }
    return next;
  };
  const reviewRestore=snapshot=>perform('Reviewing',async()=>{
    const channels=await read();
    const next=await planRestore(snapshot,channels);
    if(alive.current){setRestoreReview(next);setRestorePicker(false);setSearchChoice(null);}
  });
  const restore=async(reviewed,abort)=>{
    const channels=await read();checkpoint(abort);
    const next=await planRestore(reviewed.snapshot,channels);
    if(changed(next.start,reviewed.start))throw new Error('Currents changed after review. Review saved settings again.');
    checkShared(reviewed.shared,next.shared.map(item=>item.start));
    if (needsMode(reviewed.shared)) throw new Error('Confirm the current VI range.');
    let session;
    if (next.elyse) {
      if (next.elyse.some((row,index)=>Math.abs(row.start-reviewed.elyse[index].start)>0.000001)) {
        throw new Error('Elyse setpoints changed after review. Review saved settings again.');
      }
      session=await elyse.sequence([...elyseOperations,...sharedOperations(next.shared)]);
    }
    checkpoint(abort);
    const baseline=await capture('before_restore',channels,{parent_id:reviewed.snapshot.id,includeElyse:Boolean(next.elyse)});
    checkpoint(abort);
    const guard=()=>{
      checkpoint(abort);
      if(readOnlyRef.current)throw new Error('VD2 controls are busy. Restore stopped before the next write.');
    };
    if (next.elyse) {
      checkShared(next.shared,savedShared(baseline));
      const savedStart=makeElyseRestorePlan(reviewed.snapshot.elyse,baseline.elyse);
      if (savedStart.some((row,index)=>Math.abs(row.start-next.elyse[index].start)>0.000001)) {
        throw new Error('Elyse setpoints changed before the return point was saved.');
      }
    }
    const outcome=await restoreAlignmentSettings({plan:next,read,write,signal:abort.signal,now:()=>Date.now(),
      stopBoth:()=>abort.abort(),
      duringRamp:next.elyse ? async()=>{
        const report=phase=>{if(alive.current)setProgress({phase});};
        await restoreElyseSetpoints({plan:next.elyse, read:elyse.read, checkpoint:guard,
          command:operation=>elyse.sequence([operation],session,guard),report});
        await restoreShared({plan:reviewed.shared,telemetry:elyse.telemetry,sequence:elyse.sequence,
          session,checkpoint:guard,report});
      } : undefined,
      sleep:ms=>new Promise(resolve=>window.setTimeout(resolve,ms)),onProgress:value=>{if(alive.current)setProgress(value);}});
    if(next.elyse){
      guard();
      const final=await planRestore(reviewed.snapshot,await read());
      guard();
      const missed=final.elyse.filter(row=>Math.abs(row.start-row.target)>1e-6).map(row=>row.name);
      if (sharedChanged(final.shared)) missed.push('Focale / Phase HF');
      final.channels.forEach((c,i)=>{
        if(Math.abs(c.value-final.targets[i])>0.0005 || Math.abs(c.measured-final.targets[i])>0.01)missed.push(c.name);
      });
      if(missed.length)throw new Error('Restore incomplete. Check '+missed.join(', '));
    }
    if(alive.current){setRestoreReview(null);setNotice(`Restored · ${sourceName(reviewed.snapshot)} · ${stamp(reviewed.snapshot)}`);}
    return outcome;
  };
  const confirmRestore=()=>perform('Restoring',async abort=>{
    setResult(null);setProgress(null);
    const outcome=await restore(restoreReview,abort);
    if(alive.current){setResult(outcome);setPlan(null);}
    await refreshSaved();
  });
  const canZero = Boolean(!targetBusy && zeroElyse && saved && saved.available !== false && !running && !readOnly && !uncertain.current);
  const zeroAll = () => {
    if (!canZero || !window.confirm('Zero all eight iTest channels and both Elyse lines in 1 A steps, Focale in 10 A steps, then apply 0 V? X10 may be selected. H5 and phase stay unchanged.')) return;
    return perform('Zeroing', async abort => {
      setResult(null); setProgress(null); setRestoreReview(null); setSearchChoice(null); setOpen(false); setRestorePicker(false);
      const channels = await read(); checkpoint(abort);
      const baseline = await capture('before_zero', channels); checkpoint(abort);
      const snapshot = { ...baseline, channels: baseline.channels.map(channel => ({ ...channel, value: 0 })) };
      const zeroPlan = makeRestorePlan(snapshot, channels);
      await zeroAlignmentCurrents({ plan: zeroPlan, read, write, signal: abort.signal, now: Date.now,
        sleep: ms => new Promise(resolve => window.setTimeout(resolve, ms)),
        onProgress: value => { if (alive.current) setProgress(value); },
        stopBoth: () => abort.abort(),
        duringRamp: () => {
          checkpoint(abort);
          if (readOnlyRef.current) throw new Error('VD2 became busy before Elyse 0 V.');
          return zeroElyse(abort.signal, phase => { if (alive.current) setProgress({phase}); });
        },
      });
      if (alive.current) setNotice('Zero verified for iTest and 18 Elyse setpoints including Focale. H5 and phase unchanged.');
    });
  };
  const start=(mode='prompt')=>perform('Searching',async abort=>{
    setResult(null);setProgress(null);setRestoreReview(null);
    let freshPlan=makeSearchPlan(await read(),options);checkpoint(abort);
    const reviewed=searchChoice?.plan||plan;
    if(!reviewed||changed(freshPlan.start,reviewed.start)||freshPlan.channels.some((channel,index)=>channel.id!==reviewed.channels[index].id))throw new Error('Currents changed after review. Review the new starting currents.');
    const history=await refreshSaved();checkpoint(abort);
    const context=measurements.key;
    measurements.assertFresh(context,Date.now());
    if(!liveRef.current)throw new Error('Start Live before Search.');
    if(mode==='prompt'&&history.recommended) {
      let previous;
      try {previous=await planRestore(history.recommended,freshPlan.channels);}
      catch(cause) {setSearchChoice({plan:freshPlan,snapshot:history.recommended,restore:null,error:cause.message});return;}
      if(changed(previous.start,previous.targets)||sharedChanged(previous.shared)||previous.elyse?.some(row=>Math.abs(row.start-row.target)>0.000001)) {
        setSearchChoice({plan:freshPlan,restore:previous});return;
      }
    }
    if(mode==='restore') {
      if(!searchChoice)throw new Error('Review the saved settings before restoring');
      await restore(searchChoice.restore,abort);checkpoint(abort);
      freshPlan=makeSearchPlan(await read(),options);
      if(changed(freshPlan.start,searchChoice.restore.targets))throw new Error('Restored settings changed before search');
    }
    setSearchChoice(null);setPlan(freshPlan);
    // A durable return point is mandatory before the engine gets any write callback.
    const searchContext={signal_key:context,search_options:options};
    const baseline=await capture('before_search',freshPlan.channels,{context:searchContext});checkpoint(abort);
    measurements.assertFresh(context,Date.now());
    const outcome=await runAlignmentSearch({plan:freshPlan,read,write,
      checkSignal:()=>{if(!liveRef.current)throw new Error('Live stopped. Search stopped.');measurements.assertFresh(context,Date.now());},
      measure:(from,to)=>measurements.summarize(from,to,context),now:()=>Date.now(),
      sleep:ms=>new Promise(resolve=>window.setTimeout(resolve,ms)),signal:abort.signal,
      onProgress:value=>{if(alive.current)setProgress(value);},
    });
    if(alive.current)setResult({...outcome,plan:freshPlan,return_point:baseline.id});
    if(outcome.status==='completed') {
      checkpoint(abort);
      try {
        const channels=await read();checkpoint(abort);
        if(!outcome.best||changed(channels.map(channel=>channel.value),outcome.best.position)
          ||channels.some((channel,index)=>channel.id!==freshPlan.channels[index].id))throw new Error('Final currents changed after verification');
        const best=await capture('search_best',channels,{context:searchContext,parent_id:baseline.id,quality:{mean:outcome.best.mean,sd:outcome.best.sd,n:outcome.best.n}});
        if(alive.current)setNotice(`Completed best saved · ${stamp(best)}`);
      } catch(cause) {throw new Error(`Search completed, but best was not saved: ${cause.message}. Previous saved best is preserved.`);}
    }
    await refreshSaved();
  });
  const save=()=>{
    const url=URL.createObjectURL(new Blob([JSON.stringify(result,null,2)],{type:'application/json'}));
    const link=document.createElement('a');link.href=url;link.download=`VD2-alignment-search-${Date.now()}.json`;link.click();URL.revokeObjectURL(url);
  };
  const selectMode=(review,uid,mode)=>({...review,shared:review.shared.map(item=>item.row.uid===uid?{...item,mode}:item)});
  const best=result?.best||progress?.best;
  const recommended=saved?.recommended;
  const actions = <div className="vd2-search-actions">
      <button data-help="Review starting currents and search limits before moving any magnet."
        type="button" onClick={review} disabled={targetBusy||running||!measurements}>Automatic Search</button>
      <button data-help="Save current alignment settings as a dated restore point."
        type="button" onClick={saveBest} disabled={targetBusy||running||!saved||saved.available===false}>Save today's settings</button>
      <button data-help="Choose a saved date and review its currents before applying them." type="button" onClick={()=>{
        setRestoreReview(null);setSearchChoice(null);setOpen(false);setRestorePicker(true);
      }} disabled={targetBusy||running||!saved||saved.available===false}>Restore previous</button>
    </div>;
  return <>{renderToolbar ? renderToolbar(actions) : actions}
  <section className="vd2-alignment-search" aria-label="Alignment search">
    {(running||result)&&<div className="vd2-search-actions">
      {running&&<button data-help="Request an end to the search and check the final reported currents."
        type="button" className="vd2-stop" onClick={()=>{setStopping(true);controller.current?.abort();}} disabled={stopping}>{stopping?'Stopping…':'Stop'}</button>}
      {(running||result)&&<output>{running?progress?.phase||action:result?.status||'Ready'}{(result?.measurements??progress?.measurements)!==undefined?` · ${result?.measurements??progress?.measurements} points`:''}</output>}
    </div>}
    <small>{saved?(saved.available===false?'Saved-current presets need Web reload.':recommended?`${sourceName(recommended)} · ${stamp(recommended)}`:'No saved settings yet. The first search records its starting state.'):'Loading saved settings…'}</small>
    {restorePicker&&<RestorePicker device={device} disabled={running} onReview={reviewRestore}
      onCancel={()=>setRestorePicker(false)} />}
    {(saved?.previous||saved?.before_restore||saved?.before_zero)&&<details className="vd2-saved-return-points"><summary data-help="Inspect snapshots captured before recent operations.">Return points</summary>
      {saved.previous&&<button data-help="Review the currents from before the last search."
        type="button" disabled={running} onClick={()=>reviewRestore(saved.previous)}>Before last search</button>}
      {saved.before_restore&&<button data-help="Review the currents from before the last restore."
        type="button" disabled={running} onClick={()=>reviewRestore(saved.before_restore)}>Before last restore</button>}
      {saved.before_zero&&<button data-help="Review the currents from before the last zero operation."
        type="button" disabled={running} onClick={()=>reviewRestore(saved.before_zero)}>Before last zero</button>}
    </details>}
    {restoreReview&&<div className="vd2-restore-review" aria-label="Review saved settings">
      <strong>{sourceName(restoreReview.snapshot)}</strong><small>{stamp(restoreReview.snapshot)}</small><RestoreTable plan={restoreReview} disabled={running} onMode={(uid,mode)=>setRestoreReview(selectMode(restoreReview,uid,mode))}/>
      <div className="vd2-search-actions"><button data-help="Send the reviewed setpoints to the listed channels. Check their readbacks."
        type="button" disabled={targetBusy||running||readOnly||needsMode(restoreReview.shared)||Boolean(result?.uncertain)} onClick={confirmRestore}>
        {restoreReview.elyse ? 'Restore iTest and Elyse setpoints' : 'Restore these 8 currents'}</button>
        <button data-help="Close this review without restoring currents."
          type="button" disabled={running} onClick={()=>setRestoreReview(null)}>Cancel</button></div>
    </div>}
    {open&&<form onSubmit={event=>{event.preventDefault();if(plan&&!searchChoice)start();}} aria-label="Alignment search settings">
      <strong>Damped Newton · BFGS · 8 currents</strong>
      <div className="vd2-search-settings">{[['probe','Probe, A','0.005','0.05','0.005'],['radius','Max offset ± A','0.005','0.5','0.005'],
        ['seconds','Seconds / point','2','10','1'],['iterations','Iterations','1','5','1']].map(([key,label,min,max,step])=>
        <label key={key}>{label}<input
          data-help={searchHints[key]} type="number" min={min} max={max} step={step} value={options[key]} disabled={running}
          onChange={event=>{setOptions(current=>({...current,[key]:Number(event.target.value)}));setPlan(null);setSearchChoice(null);}} /></label>)}</div>
      <p>Mean ± SD; wait for current readback, then measure. Improvements are remeasured before acceptance.</p>
      {plan&&<details><summary data-help="Check the starting value and allowed excursion for each channel.">Current values are zero offsets · bounds</summary><table><thead><tr><th>Channel</th><th>Start, A</th><th>Bounds, A</th></tr></thead><tbody>
        {plan.channels.map((channel,index)=><tr key={channel.id}><td>{channel.name}</td><td>{channel.value.toFixed(3)}</td><td>{plan.bounds[index].map(value=>value.toFixed(3)).join(' … ')}</td></tr>)}
      </tbody></table></details>}
      {searchChoice?<div className="vd2-restore-review" role="group" aria-label="Restore before search">
        <strong>Restore to the previous state?</strong><small>{sourceName(searchChoice.restore?.snapshot||searchChoice.snapshot)} · {stamp(searchChoice.restore?.snapshot||searchChoice.snapshot)}</small>
        {searchChoice.restore?<RestoreTable plan={searchChoice.restore} disabled={running}
          onMode={(uid,mode)=>setSearchChoice({...searchChoice,restore:selectMode(searchChoice.restore,uid,mode)})} />:<p role="alert">Saved settings cannot be restored: {searchChoice.error}</p>}
        <div className="vd2-search-actions"><button data-help="Apply the saved starting currents, then begin the search."
          type="button" disabled={running||readOnly||!searchChoice.restore||needsMode(searchChoice.restore?.shared)} onClick={()=>start('restore')}>Restore then search</button>
          <button data-help="Begin the search around the present currents."
            type="button" disabled={running||readOnly} onClick={()=>start('current')}>Search from current settings</button>
          <button data-help="Close this choice without starting a search."
            type="button" disabled={running} onClick={()=>setSearchChoice(null)}>Cancel</button></div>
      </div>:<div className="vd2-search-actions"><button data-help="Recheck currents and regenerate the search limits."
        type="button" disabled={running} onClick={review}>Review currents</button>
        <button data-help="Begin the reviewed search. Magnet setpoints will change."
          type="submit" disabled={targetBusy||running||readOnly||!plan||!live||saved?.available===false||Boolean(result?.uncertain)}>Start search &amp; apply best</button></div>}
      <small>Starting currents are saved in the database before every search. Stop keeps the current tested settings.</small>
    </form>}
    {best&&<p>Best ΔI/I₀: {best.mean.toFixed(2)}% ± {best.sd.toFixed(2)}% · n={best.n}</p>}
    {result?.reason&&<p>{result.reason}</p>}
    {notice&&<p role="status">{notice}</p>}
    {error&&<p role="alert">{error}</p>}
    {result&&<button data-help="Download the search results and tested settings." type="button" onClick={save}>Save search JSON</button>}
  </section>{renderManualControls?.({ zeroAll, canZero, readOnly: readOnly || running })}</>;
}
