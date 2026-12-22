// Coordinates belong to physical holder slots. Assigning water never shifts a slot.
export const sampleType = kind => kind === 'water' || kind === 'sample';
export const slot = kind => ({kind, name:({water:'Water',gap:'Empty',lanex:'LANEX'})[kind] || '',
  description:'', voice:null, path:''});
export const newLayout = () => ({
  version:2, end:'left', sign:1, spacing:'18', path:'10', lanex:'',
  slots:Array.from({length:5},()=>slot('gap')),
});

// Distances belong to adjacent physical slots, independently of their contents.
export function intervalMm(value) {
  if(typeof value!=='string' || value.length>24 || !/^\+?(?:\d+(?:[.,]\d*)?|[.,]\d+)$/.test(value))return NaN;
  const distance=Number(value.replace(',','.'));
  return distance>=0.0001 ? distance : NaN;
}

export function coordinates(layout) {
  const {slots,spacing,sign,lanex}=layout;
  let position=Number(layout.origin ?? 0);
  const items=slots.map((item,index)=>{
    const step=layout.intervals?.[index-1];
    if(index) position+=sign*(step ? intervalMm(step) : Number(spacing)>0 ? Number(spacing) : NaN);
    return {...item,index,mm:Number(position.toFixed(4)),
      path:sampleType(item.kind) ? item.path || layout.path : ''};
  });
  if(lanex!=='') items.push({...slot('lanex'),index:slots.length,mm:Number(lanex)});
  return items;
}

export function travelError(stage,mm) {
  if (!Number.isFinite(mm)) return 'Check the holder spacing.';
  if (!Number.isFinite(stage?.minimum_mm) || !Number.isFinite(stage?.maximum_mm)) return 'OWIS limits unavailable';
  if (mm < stage.minimum_mm || mm > stage.maximum_mm) return 'Outside OWIS travel';
  return '';
}

const numeric = v => typeof v==='string' && v.length<=24 && v.trim() && Number.isFinite(Number(v));

// Version 1 placed water first and counted LANEX as part of the holder.
// Preserve all previously saved coordinates, even if the old origin was nonzero.
function upgrade(layout) {
  if (!Array.isArray(layout.slots) || !layout.slots.length || layout.slots.length>256 ||
      layout.slots[0]?.kind!=='water' || !numeric(layout.water) || !numeric(layout.spacing))
    throw new Error('Invalid original holder geometry.');
  const screens=layout.slots.map((s,i)=>s.kind==='lanex'?i:-1).filter(i=>i>=0);
  if(screens.length>1) throw new Error('This older layout has several screens. Only one LANEX position is supported.');
  const slots=layout.slots.map(item=>['gap','lanex'].includes(item.kind)?slot('gap'):item);
  if(screens[0]===slots.length-1) slots.pop();
  const lanex=screens.length
    ? String(Number((Number(layout.water)+layout.sign*screens[0]*Number(layout.spacing)).toFixed(4))) : '';
  return {version:2,origin:layout.water,end:layout.end,sign:layout.sign,spacing:layout.spacing,path:layout.path,lanex,slots};
}

export function validateLayout(input) {
  const layout=input?.version===1 ? upgrade(input) : input;
  if (![2,3].includes(layout?.version) || !Array.isArray(layout.slots) || !layout.slots.length ||
      layout.slots.length>256 || layout.slots.filter(item=>item?.kind==='water').length>1 ||
      !['left','right'].includes(layout.end) || ![-1,1].includes(layout.sign))
    throw new Error('Invalid VD2 sample layout.');
  if(layout.version===3 ? (!Array.isArray(layout.intervals) || layout.intervals.length!==layout.slots.length-1)
      : layout.intervals!==undefined) throw new Error('Invalid holder intervals.');
  for(const [i,distance] of (layout.intervals || []).entries()) {
    if(distance!=='' && !Number.isFinite(intervalMm(distance)))
      throw new Error('Check spacing from slot '+(i+1)+' to slot '+(i+2)+'.');
  }
  if(!numeric(layout.origin ?? '0') || !numeric(layout.spacing) || Number(layout.spacing)<0.0001 ||
     !numeric(layout.path) || Number(layout.path)<=0 || (layout.lanex!=='' && !numeric(layout.lanex)))
    throw new Error('Check spacing, optical path and LANEX position.');
  for(const [index,item] of layout.slots.entries()) {
    if(!item || !['sample','gap','water'].includes(item.kind)) throw new Error('Invalid position type.');
    // eslint-disable-next-line no-control-regex
    const invalid=/[<>:"/\\|?*\x00-\x1f]|[. ]$/;
    if(typeof item.name!=='string' || !item.name.trim() || item.name.length>120 || invalid.test(item.name) ||
      /^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(\..*)?$/i.test(item.name.trim()) ||
      (!sampleType(item.kind) && item.name!==slot(item.kind).name))
      throw new Error('Slot '+(index+1)+' needs a valid name. Choose Empty to leave it unused.');
    if(typeof item.description!=='string' || item.description.length>3800 || item.description.includes('\0') ||
       (item.path!=='' && (!numeric(item.path) || Number(item.path)<=0))) throw new Error('Check slot '+(index+1)+'.');
    const voice=item.voice;
    if(voice!=null && (!['audio/webm','audio/ogg','audio/mp4','audio/wav'].includes(voice.mime) ||
        typeof voice.transcript!=='string' || voice.transcript.length>4000 || typeof voice.data!=='string' ||
        voice.data.length>1398104 || !/^[A-Za-z0-9+/]+={0,2}$/.test(voice.data))) throw new Error('Invalid voice note.');
  }
  if(coordinates(layout).some(s=>!Number.isFinite(s.mm))) throw new Error('Invalid stage coordinates.');
  return layout;
}

export function layoutKey(username,folder) {
  if(!username || !folder?.trim()) throw new Error('Sign in and select a project folder first.');
  return JSON.stringify([username.toLowerCase(),folder.trim().replace(/\//g,'\\').replace(/\\+$/,'').toLowerCase()]);
}

// Store audio in IndexedDB, never in the periodically synchronised workspace form.
export function layoutStore(key,layout) {
  return new Promise((resolve,reject)=>{
    const open=window.indexedDB.open('pyconlyse-vd2-samples',1);
    open.onupgradeneeded=()=>open.result.createObjectStore('layouts');
    open.onerror=()=>reject(open.error);
    open.onsuccess=()=>{
      const db=open.result;
      try {
        const tx=db.transaction('layouts',layout?'readwrite':'readonly');
        const store=tx.objectStore('layouts');
        const request=layout ? store.put(layout,key) : store.get(key);
        tx.oncomplete=()=>resolve(request.result);
        tx.onabort=()=>reject(tx.error || new Error('Could not save this sample layout.'));
      } catch(error) {reject(error);}
      finally {db.close();}
    };
  });
}

export function sampleFields(item) {
  if (!item || !sampleType(item.kind)) return {runName:'', sampleDescription:'', sampleVoice:null};
  return {runName:item.name.trim(),sampleVoice:item.voice,
    sampleDescription:[item.description,'Sample stage '+item.mm+' mm · Optical path '+item.path+' mm'].filter(Boolean).join('\n')};
}
