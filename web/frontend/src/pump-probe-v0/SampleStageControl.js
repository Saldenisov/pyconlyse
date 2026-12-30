import useStageJog from '../components/useStageJog';
import {useEffect, useRef, useState} from 'react';
import SampleLayoutDialog from '../components/VD2SampleLayoutDialog';
import {useOperatorAppearance} from '../components/operatorAppearance';
import {SAMPLE_STAGE_MIN_MM, SAMPLE_STAGE_MAX_MM, formatStageMm} from './shared';

const stage={minimum_mm:SAMPLE_STAGE_MIN_MM,maximum_mm:SAMPLE_STAGE_MAX_MM};
const inRange=mm=>Number.isFinite(mm) && mm>=stage.minimum_mm && mm<=stage.maximum_mm;

export default function SampleStageControl({positionMm,targetMm,positions,onMove,onStop,onMarkerMove,
  onOpenConfig,folder,available,moving,locked,sampleName,onSelectName,alignment=false,offset=0,children}) {
  const account=useOperatorAppearance();
  const [dialog,setDialog]=useState(null);
  const [draft,setDraft]=useState(null);
  const [selection,setSelection]=useState(null);
  const [notice,setNotice]=useState('');
  const target=useRef(null);
  const requestId=useRef(0);
  const [pending,setPending]=useState(false);
  const canMove=available && !moving && !locked && !selection && !pending;
  const targetValue=draft===null?targetMm:draft.trim()?Number((Number(draft.replace(',','.'))-offset).toFixed(5)):NaN;
  function close(message='') {
    setDialog(null);
    setNotice(message);
  }
  function show(mode) {
    if(!locked && !selection)setDialog({folder,mode});
  }
  function cancel(){
    requestId.current++;
    setSelection(null);
    setDraft(null);
    setNotice('');
    onStop();
  }
  async function move(mm,item) {
    if(!canMove || !inRange(mm))return;
    close();
    setDraft(null);
    const id=++requestId.current;
    if(item)setSelection({mm,folder,sampleName,waiting:true});
    setPending(true);
    let result;
    try { result=await onMove(mm); } finally { setPending(false); }
    if(!item || id!==requestId.current)return;
    if(!result){setSelection(null);setNotice('Move not confirmed. Sample name unchanged.');return;}
    setSelection({mm,folder,sampleName,name:item.kind==='lanex'?'':item.name.trim()});
  }
  useEffect(()=>{
    if(!selection || selection.waiting)return;
    const stale=selection.folder!==folder || selection.sampleName!==sampleName || locked;
    if(!stale && moving)return;
    setSelection(null);
    if(!stale && available && inRange(positionMm) && Math.abs(positionMm-selection.mm)<=0.02) {
      onSelectName(selection.name);
      setNotice(selection.name?'':'LANEX · enter a sample name before recording.');
    } else setNotice('Position not confirmed or sample changed. Name unchanged.');
  },[selection,folder,sampleName,positionMm,moving,available,locked,onSelectName]);
  const jog=useStageJog({axis:'v0-sample',label:'sample stage',position:positionMm,
    min:stage.minimum_mm,max:stage.maximum_mm,ready:canMove,move,actions:[
      ['Move to sample',()=>show('pick'),!canMove],['Define samples',()=>show('edit'),locked||!!selection],
      ['Device settings',()=>onOpenConfig('sampleStage'),!onOpenConfig],
    ]});
  return <section className="motion-card" aria-label="Sample translation stage"
    onContextMenu={e=>{if(e.currentTarget.contains(e.target))jog.open(e);}}>
    <header>Sample stage
      <strong>{(available||moving) && Number.isFinite(positionMm)?formatStageMm(positionMm+offset)+' mm':'—'}</strong>
    </header>
    <form className="motion-row" onSubmit={e=>{e.preventDefault();move(targetValue);}}>
      <input ref={target} type={alignment?'number':'text'} step="any" inputMode="decimal"
        aria-label={alignment?'Target (mm)':'Sample stage target (mm)'}
        disabled={!canMove} value={draft??(alignment?(targetMm+offset).toFixed(5):formatStageMm(targetMm))}
        aria-invalid={!inRange(targetValue)} onChange={e=>setDraft(e.target.value)}
        title="Enter a position in mm and press Enter. Right-click for samples and step."
        aria-haspopup="menu" onContextMenu={jog.open} onKeyDown={jog.targetKeyDown}/>
      {jog.controls}
      {alignment && <button data-help="Send the absolute target to the sample stage."
        type="submit" disabled={!canMove||!inRange(targetValue)}>Move</button>}
      <button data-help="Request a stop and verify the final position."
        type="button" className="motion-stop" disabled={!available && !moving && !selection} onClick={cancel}>Stop</button>
    </form>
    {children}
    {positions?.length>0 && <details className="pp-position-shortcuts">
      <summary data-help="Review the named stage positions available for quick selection.">Position shortcuts</summary>
      <div className="pp-holder-markers">
      {positions.map((mm,i)=><button key={i} type="button" disabled={!canMove || !inRange(mm)}
        aria-pressed={available && !moving && Math.abs(positionMm-mm)<=0.02}
        title={'Move to '+mm+' mm · Right-click to assign current position'}
        onClick={()=>move(mm)} onContextMenu={e=>{e.preventDefault();e.stopPropagation();
          if(canMove && inRange(positionMm))onMarkerMove(i,positionMm);}}>
        P{i+1} <span>{formatStageMm(mm)}</span></button>)}
      </div>
    </details>}
    {(notice || moving || selection || !inRange(targetValue)) && <small role="status">
      {selection || moving?'Moving · waiting for position':!inRange(targetValue)?'Target outside stage travel.':notice}
    </small>}
    {dialog && dialog.folder===folder && <SampleLayoutDialog {...dialog} experiment="V0" stage={stage}
      ready={canMove} account={account} close={close} onMove={item=>move(item.mm,item)}
      manual={()=>{close();target.current?.focus();target.current?.select();}}/>}
  </section>;
}