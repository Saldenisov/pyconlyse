import {useCallback, useEffect, useRef, useState} from 'react';
import {createPortal} from 'react-dom';
import {coordinates, intervalMm, layoutKey, layoutStore, newLayout, sampleType, slot, travelError, validateLayout} from './vd2SamplePositions';
import VD2VoiceNote from './VD2VoiceNote';
import './VD2SampleLayout.css';

const cuvettePaths = ['10','5','2','1'];
const mmText = mm => Number.isFinite(mm) ? mm+' mm' : '—';
const named = item => item.name || 'Sample '+(item.index+1);
const validName = item => sampleType(item.kind) && item.name.trim();

function CuvettePath({value, inherited, onChange}) {
  const individual = inherited !== undefined;
  const label = individual ? 'Cuvette path (mm)' : 'Default cuvette path';
  const [custom,setCustom] = useState(() => !cuvettePaths.includes(value) && !(individual && value===''));
  const input = useRef(null);
  useEffect(()=>{
    if(custom && input.current) {
      input.current.focus();
      input.current.select();
    }
  },[custom]);
  const choose = event => {
    const next = event.target.value;
    setCustom(next==='custom');
    onChange(next==='custom' ? (value || inherited || '') : next);
  };
  return <div className="rack-path">
    <label><span>{label}</span>
      <select data-help="Choose a standard cuvette path length or enter a custom value."
        aria-label={label} value={custom?'custom':value} onChange={choose}>
        {individual && <option value="">Default ({inherited} mm)</option>}
        {cuvettePaths.map(path=><option key={path} value={path}>{path} mm</option>)}
        <option value="custom">Enter your choice</option>
      </select>
    </label>
    {custom && <input data-help="Enter the optical path through the cell in mm." type="number" step="any" min="0" ref={input} value={value ?? ''}
      aria-label={individual?'Custom cuvette path (mm)':'Custom default cuvette path (mm)'}
      placeholder="mm" onChange={e=>onChange(e.target.value || (individual?null:''))}
      onKeyDown={e=>{if(e.key==='Enter'){e.preventDefault();e.currentTarget.blur();}}}/>}
  </div>;
}

function LayoutEditor({layout,set,selected,select,stage,recording,setRecording}) {
  const {slots}=layout;
  const count=slots.length;
  const [quantity,setQuantity]=useState(String(count));
  const [actions,setActions]=useState(false);
  const [settings,setSettings]=useState(false);
  const openSettings=event=>{
    event.preventDefault();
    if(!recording)setSettings(true);
  };
  const rail=useRef(null);
  const nameInput=useRef(null);
  const sampleButton=useRef(null);
  useEffect(()=>{
    rail.current?.querySelector('[aria-pressed=true]')?.scrollIntoView?.({block:'nearest',inline:'nearest'});
  },[selected,layout.end]);
  useEffect(()=>setQuantity(String(count)),[count]);
  const items=coordinates(layout).slice(0,count);
  const current=items[selected];
  const water=items.find(item=>item.kind==='water');
  const patch=changes=>set(prev=>({...prev,...changes}));
  const change=values=>set(prev=>({...prev,slots:prev.slots.map((s,n)=>n===selected ? {...s,...values} : s)}));
  const choose=(index,show=false)=>{
    if(recording)return;
    select(index);
    setActions(show);
    if(show) sampleButton.current?.focus();
  };
  const interval=layout.intervals?.[selected-1] || '';
  const updateInterval=value=>patch({version:3,intervals:Array.from({length:count-1},
    (_,i)=>i===selected-1 ? value : layout.intervals?.[i] || '')});
  function resize(value,commit=false) {
    const n=Number(value);
    setQuantity(value);
    if(!Number.isInteger(n) || n<1 || n>256 || n===count) {
      if(commit)setQuantity(String(count));
      return;
    }
    const removed=slots.slice(n).filter(s=>s.kind!=='gap');
    // A partial number (e.g. the 1 in 12) must never erase a populated slot.
    const lostSpacing=layout.intervals?.slice(n-1).some(Boolean);
    if((removed.length || lostSpacing) && !commit)return;
    if(lostSpacing && !removed.length && !window.confirm('Remove custom spacing for the deleted slots?')) {
      setQuantity(String(count));return;
    }
    if(removed.length && !window.confirm('Remove '+removed.length+' occupied slots and their notes from this layout?')) {
      setQuantity(String(count));return;
    }
    patch({slots:Array.from({length:n},(_,i)=>slots[i] || slot('gap')),
      ...(layout.intervals && {intervals:Array.from({length:n-1},(_,i)=>layout.intervals[i] || '')})});
    choose(Math.min(selected,n-1));
  }
  function assign(kind) {
    if(recording)return;
    if(kind!==current.kind) {
      const updated=slots.slice();
      if(kind==='water' && water) {
        if(current.kind==='sample' && !window.confirm('Swap this sample and its notes with the water in slot '+(water.index+1)+'?'))return;
        updated[water.index]=slots[selected];
        updated[selected]=slots[water.index];
      } else if(kind==='sample' && current.kind==='water') {
        updated[selected]={...slots[selected],kind,name:current.name==='Water'?'Sample '+(selected+1):current.name};
      } else {
        if(current.kind!=='gap' && !window.confirm('Replace '+named(current)+' and its notes in this slot?'))return;
        updated[selected]=slot(kind);
        if(kind==='sample')updated[selected].name='Sample '+(selected+1);
      }
      patch({slots:updated});
    }
    setActions(false);
    setSettings(false);
    if(kind==='sample') requestAnimationFrame(()=>nameInput.current?.select());
  }
  const visible=layout.end==='left'?items:[...items].reverse();
  return <>
    <div className="rack-heading" onContextMenu={openSettings} title="Right-click for holder settings">
      <strong>Sample holder</strong>
      <span>{slots.filter(s=>sampleType(s.kind)).length} of {count} occupied</span>
      <span>{layout.spacing || '—'} mm {layout.intervals?.some(Boolean)?'default spacing':'spacing'}</span>
      <span>First slot {layout.end}</span>
      <span>Cuvette path {layout.path || '—'} mm</span>
      {layout.lanex!=='' && <span className="rack-screen">LANEX {mmText(Number(layout.lanex))}</span>}
      <button type="button" className="rack-settings" title="Holder settings" aria-label="Holder settings"
        aria-expanded={settings} disabled={recording} onClick={()=>setSettings(open=>!open)}>
        <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor"
          strokeWidth="1.8" strokeLinejoin="round" aria-hidden="true">
          <circle cx="12" cy="12" r="3"/>
          <path d="M10 2h4l.7 2.8 1.8 1 2.8-.8 2 3.5-2 2v3l2 2-2 3.5-2.8-.8-1.8 1L14 22h-4l-.7-2.8-1.8-1-2.8.8-2-3.5 2-2v-3l-2-2 2-3.5 2.8.8 1.8-1Z"/>
        </svg>
      </button>
    </div>
    {settings && <fieldset className="rack-geometry" disabled={recording} aria-label="Holder settings">
      <label>Holder slots<input data-help="Number of physical positions, including empty slots and water."
        type="number" min="1" max="256" step="1" value={quantity}
        onChange={e=>resize(e.target.value)} onBlur={e=>resize(e.target.value,true)}
        onKeyDown={e=>{if(e.key==='Enter'){e.preventDefault();e.currentTarget.blur();}}}/></label>
      <label>Spacing (mm)<input data-help="Default separation between neighboring slots in mm."
        type="number" min="0.0001" step="any" value={layout.spacing}
        onChange={e=>patch({spacing:e.target.value})}/></label>
      <CuvettePath value={layout.path} onChange={path=>patch({path})}/>
      <label>First slot<select data-help="Choose which end of the holder contains the first slot."
        value={layout.end} onChange={e=>patch({end:e.target.value})}>
        <option value="left">Left</option><option value="right">Right</option></select></label>
      <label>LANEX (mm)<input data-help="Optional absolute LANEX position in mm. It may be negative."
        type="number" step="any" aria-label="LANEX (mm)" placeholder="Optional"
        value={layout.lanex} onChange={e=>patch({lanex:e.target.value})}/></label>
    </fieldset>}
    {Number(layout.origin) !== 0 && layout.origin!==undefined && <div className="rack-toolbar">
      <small>Saved first slot at {layout.origin} mm. Check positions before moving.</small>
      <button data-help="Set the first slot coordinate in this layout to 0 mm."
        type="button" disabled={recording} onClick={()=>patch({origin:'0'})}>Set first slot to 0 mm</button>
    </div>}
    <div ref={rail} className="rack-track" role="group" aria-label="Sample stage layout" onContextMenu={openSettings}>
      {visible.map(item=><button type="button" key={item.index} className={'rack-cell rack-'+item.kind}
        aria-pressed={selected===item.index} disabled={recording} data-invalid={item.kind!=='gap' && Boolean(travelError(stage,item.mm))}
        data-help={`${named(item)} · ${mmText(item.mm)}. Right-click or double-click to edit this slot.`}
        onClick={()=>choose(item.index)}
        onDoubleClick={()=>choose(item.index,true)}
        onContextMenu={e=>{e.preventDefault();e.stopPropagation();choose(item.index,true);}}>
        <small>{item.index+1} · {sampleType(item.kind)?(item.path+' mm'):'—'}</small>
        <strong>{named(item)}</strong><span>{mmText(item.mm)}</span>
        {item.voice && <small className="rack-voice">{item.voice.transcript?'Voice + text':'Voice attached'}</small>}
        {layout.intervals?.[item.index-1] && <small>+{mmText(intervalMm(layout.intervals[item.index-1]))}</small>}</button>)}
    </div>
    <div className={'rack-toolbar rack-types'+(actions?' rack-actions':'')} role="group" aria-label="Slot type">
      <strong>Slot {selected+1} · {mmText(current.mm)}</strong>
      {selected>0 && <>
        <label className="rack-interval">From slot {selected} (mm)
          <input data-help="Override the distance from the preceding slot. Later positions are recalculated."
            type="text" inputMode="decimal" maxLength="24" disabled={recording}
            aria-label={'From slot '+selected+' (mm)'} value={interval} placeholder={'+'+layout.spacing}
            aria-invalid={Boolean(interval && !Number.isFinite(intervalMm(interval)))}
            onChange={event=>updateInterval(event.target.value)}
            onKeyDown={e=>{if(e.key==='Enter'){e.preventDefault();e.currentTarget.blur();}}}/>
        </label>
        {interval && <button data-help="Use the holder spacing again for this interval."
          type="button" disabled={recording} onClick={()=>updateInterval('')}>Use default</button>}
      </>}
      {['sample','water','gap'].map(kind=><button data-help="Assign the selected slot type at this position."
        key={kind} ref={kind==='sample'?sampleButton:null}
        type="button" disabled={recording} aria-pressed={current.kind===kind}
        onClick={()=>assign(kind)}>{kind==='sample'?'Sample':kind==='water'?'Water':'Empty'}</button>)}
    </div>
    {sampleType(current.kind) ? <div className="rack-editor">
      <label>Sample name<input data-help="Name used when this sample is selected for recording." ref={nameInput} maxLength="120" value={current.name}
        placeholder={named(current)} onChange={e=>change({name:e.target.value})}/></label>
      <CuvettePath key={selected+'-'+current.kind} value={slots[selected].path}
        inherited={layout.path} onChange={path=>change({path})}/>
      <label className="rack-wide">Description<textarea data-help="Add a description for this sample and its saved measurements."
        rows="2" maxLength="3800" value={current.description}
        onChange={e=>change({description:e.target.value})}/></label>
      <div className="rack-wide"><VD2VoiceNote key={selected} inLayout filename={'slot-'+(selected+1)} description={current.description} note={current.voice} busy={recording}
        onExpand={()=>{}} onChange={(key,value)=>key==='noteBusy'?setRecording(value):change(key==='sampleDescription'?{description:value}:{voice:value})}/></div>
    </div> : <p>Choose Sample to enter a name or Water to assign the reference.</p>}
    <small>Right-click or double-click a slot to set its type and spacing. Right-click the holder header for settings.</small>
  </>;
}

export default function SampleLayoutDialog(props) {
  const identity=JSON.stringify([props.experiment,props.account?.username,props.folder]);
  return <SampleLayout key={identity} {...props}/>;
}

function SampleLayout({mode,folder,account,stage,ready,close,onMove,manual,voiceEnabled,experiment="VD2"}) {
  const dialog=useRef(null);
  const [layout,set]=useState(null);
  const [editing,setEditing]=useState(mode==='edit');
  const [selected,select]=useState(0);
  const [error,setError]=useState('');
  const [recording,setRecording]=useState(false);
  const [closing,setClosing]=useState(false);
  const [pending,setPending]=useState(false);
  const writes=useRef(Promise.resolve());
  const saved=useRef(null);
  const latest=useRef(null);
  const timer=useRef(null);
  const [key,setKey]=useState('');
  useEffect(()=>{
    const el=dialog.current;
    el.showModal?.();
    let alive=true;
    async function read() {
      const user=account?.username || (await (await fetch('/api/status',{credentials:'include',cache:'no-store'})).json()).username;
      const id=(experiment==='V0'?'V0:':'')+layoutKey(user,folder);
      const stored=await layoutStore(id);
      if(!alive)return;
      setKey(id);
      if(!stored)setEditing(true);
      const initial=experiment==='V0'
        ? {...newLayout(),spacing:'13',slots:Array.from({length:7},()=>slot('gap'))}
        : newLayout();
      saved.current=stored?validateLayout(stored):initial;
      latest.current=saved.current;
      set(saved.current);
    }
    read().catch(e=>{if(alive)setError(e.message);});
    return ()=>{alive=false;el.close?.();};
  },[folder,account?.username,experiment]);
  // Serialize IndexedDB commits. A slow audio write must never overwrite a later edit.
  const persist=useCallback(snapshot=>{
    writes.current=writes.current.then(async()=>{
      if(snapshot!==latest.current)return false;
      try {
        validateLayout(snapshot);
        if(snapshot!==saved.current)await layoutStore(key,snapshot);
        saved.current=snapshot;
        if(snapshot===latest.current){setError('');setPending(false);}
        return snapshot===latest.current;
      }catch(e){
        if(snapshot===latest.current){setError('Not saved. '+e.message);setPending(false);}
        return false;
      }
    });
    return writes.current;
  },[key]);
  const flush=useCallback(()=>{
    clearTimeout(timer.current);
    timer.current=null;
    return persist(latest.current);
  },[persist]);
  function edit(update){
    const previous=latest.current;
    const next=update(previous);
    latest.current=next;
    set(next);
    setError('');
    setPending(true);
    clearTimeout(timer.current);
    if(next.slots[selected]?.voice!==previous.slots[selected]?.voice)flush();
    else timer.current=setTimeout(flush,180);
  }
  useEffect(()=>{
    const flushPending=()=>{if(timer.current!==null)flush();};
    window.addEventListener('pagehide',flushPending);
    return ()=>{
      window.removeEventListener('pagehide',flushPending);
      flushPending();
    };
  },[flush]);
  async function dismiss(){
    if(recording || closing)return;
    if(!editing || !layout || latest.current===saved.current){close();return;}
    setClosing(true);
    if(await flush())close();
    else if(error && window.confirm('Changes could not be saved. Close and discard unsaved changes?'))close();
    else setClosing(false);
  }
  const items=layout?coordinates(layout):[];
  const invalid=items.filter(s=>s.kind!=='gap' && travelError(stage,s.mm));
  const editable=!recording && !closing;
  return createPortal(<dialog ref={dialog} open={typeof HTMLDialogElement==='undefined' || !HTMLDialogElement.prototype.showModal || undefined}
    className={'vd2-rack '+(account?.theme==='light'?'rack-light':'')+(editing?'':' rack-picker')}
    aria-label={editing?'Define samples':'Move to sample'} onCancel={e=>{e.preventDefault();dismiss();}}
    onKeyDown={e=>e.stopPropagation()} onSubmit={e=>e.preventDefault()}>
    <header><div><h2>{editing?'Define samples':'Move to sample'}</h2><small title={folder}>{folder}</small></div>
      {pending && <small role="status">Saving…</small>}
      <button data-help="Close the holder editor."
        type="button" aria-label="Close sample layout" disabled={!editable} onClick={dismiss}>×</button></header>
    {layout && editing && <fieldset className="rack-fields" disabled={closing}>
      <LayoutEditor set={edit} {...{layout,selected,select,stage,recording,setRecording}}/>
    </fieldset>}
    {layout && !editing && <div className="rack-list">
      {items.map(item=><button type="button" key={item.index} disabled={!ready || item.kind==='gap' || Boolean(travelError(stage,item.mm))}
        onClick={()=>onMove(item)} title={travelError(stage,item.mm)||item.description}>
        <span>{item.kind==='lanex'?'◆':item.index+1}</span><strong>{named(item)}{item.voice && ' · Voice'}</strong><small>{validName(item)?item.path+' mm path':item.kind==='gap'?'Empty':'Screen'}</small>
        <b>{mmText(item.mm)}</b>
      </button>)}
    </div>}
    {invalid.length>0 && <p role="status">{travelError(stage,invalid[0].mm)} · {invalid.map(i=>i.kind==='lanex'?'LANEX':'Slot '+(i.index+1)).join(', ')} cannot be selected.</p>}
    {error && <p role="alert">{error}</p>}
    {!voiceEnabled && <small>{experiment==='V0'?'Voice notes and descriptions stay in the V0 layout.':'Voice notes stay in this layout until Web supports H5 audio.'}</small>}
    {!editing && <footer>
      <button data-help="Define names, cell paths and positions for this holder." type="button" onClick={()=>setEditing(true)}>Define samples</button>
      <button data-help="Return to entering a stage position in millimetres." type="button" className="rack-primary" onClick={manual}>Enter mm</button>
    </footer>}
  </dialog>,document.body);
}
