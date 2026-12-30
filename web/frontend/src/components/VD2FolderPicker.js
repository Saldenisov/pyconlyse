import HelpLink from '../operator-help/HelpLink';
import React, { useCallback, useEffect, useRef, useState } from 'react';
import { createExperimentFolder, listExperimentFolders } from '../experimentFolders';
import { cleanServerPath, serverPathParent } from '../serverPaths';
import './ServerSessionPicker.css';

export default function VD2FolderPicker({value,onChange,disabled=false,kind='folder',onChoose=onChange,
  experiment='vd2', resolvePath=cleanServerPath}) {
  const manifest=kind==='manifest';
  const inputLabel=manifest?'Manifest JSON path':experiment==='v0'?'Folder':'Everest folder';
  const chooserLabel=manifest?'Choose manifest JSON':experiment==='v0'?'Choose data folder':'Choose Everest folder';
  const [open,setOpen]=useState(false),[draft,setDraft]=useState(value),[listing,setListing]=useState(null),[busy,setBusy]=useState(false),[error,setError]=useState('');
  const alive=useRef(true),sequence=useRef(0),dialog=useRef(null),button=useRef(null);
  const invalidate=useCallback(()=>{sequence.current++;},[]);
  useEffect(()=>{alive.current=true;return()=>{alive.current=false;invalidate();};},[invalidate]);
  useEffect(()=>{if(open)dialog.current?.focus();},[open]);
  const load=async path=>{
    const epoch=++sequence.current;setBusy(true);setError('');setListing(null);
    try{const result=await listExperimentFolders(experiment,path,kind);
      if(alive.current&&epoch===sequence.current){setListing(result);setDraft(result.folder);
        if(result.missing&&manifest)setError('Folder does not exist');}}
    catch(cause){if(alive.current&&epoch===sequence.current)setError(cause.message);}
    finally{if(alive.current&&epoch===sequence.current)setBusy(false);}
  };
  const close=()=>{sequence.current++;setOpen(false);setBusy(false);button.current?.focus();};
  const show=()=>{
    const initial=manifest?serverPathParent(value):resolvePath(value);
    setOpen(true);setDraft(initial);load(initial);
  };
  const create=async()=>{
    const epoch=++sequence.current;setBusy(true);setError('');
    try {
      const folder=await createExperimentFolder(experiment,listing.folder);
      if(alive.current&&epoch===sequence.current){onChoose(folder);close();}
    } catch (cause) {
      if(alive.current&&epoch===sequence.current)setError(cause.message);
    } finally {
      if(alive.current&&epoch===sequence.current)setBusy(false);
    }
  };
  const keys=event=>{
    if(event.key==='Escape'){event.preventDefault();close();}
    if(event.key==='Tab'){
      const controls=[...dialog.current.querySelectorAll('button:not(:disabled),input:not(:disabled)')],first=controls[0],last=controls[controls.length-1];
      if(event.shiftKey&&(document.activeElement===first||document.activeElement===dialog.current)){event.preventDefault();last?.focus();}
      else if(!event.shiftKey&&(document.activeElement===last||document.activeElement===dialog.current)){event.preventDefault();first?.focus();}
    }
  };
  return <>
    <span className="vd2-folder-input"><input aria-label={inputLabel} placeholder={inputLabel} value={value} disabled={disabled}
      data-help={manifest ? 'Path to the saved measurement manifest on the server.' : 'Enter a data folder on the server or use the folder browser.'}
      onChange={event=>onChange(event.target.value)} onKeyDown={event=>{if(event.key==='Enter'){event.preventDefault();show();}}} />
      <button type="button" ref={button} aria-label={manifest?'Browse manifest JSON':`Browse ${inputLabel}`}
        title={manifest?'Choose manifest on server':'Choose folder on server'} disabled={disabled} onClick={show}>…</button></span>
    {open&&<div className="server-session-backdrop" onClick={close}>
      <section role="dialog" aria-modal="true" aria-label={chooserLabel} tabIndex="-1" ref={dialog} onKeyDown={keys} onClick={event=>event.stopPropagation()}>
        <header><strong>{manifest?'Manifest JSON':inputLabel}</strong><button data-help="Return without changing the selected destination."
          type="button" onClick={close}>Cancel</button></header>
        <form onSubmit={event=>{event.preventDefault();load(draft);}} className="vd2-folder-path">
          <input data-help="Enter a path on the server and press Enter to inspect it."
            aria-label={experiment==='v0'?'Folder path':'Folder path on Everest'} value={draft} onChange={event=>setDraft(event.target.value)} />
          <button data-help="Inspect this server path before choosing it." type="submit" disabled={busy}>Open</button>
          <button data-help="Browse the parent directory." type="button" disabled={busy||!listing?.parent} onClick={()=>load(listing.parent)}>Up</button>
          <button data-help="Return to the configured data directory." type="button" disabled={busy} onClick={()=>load('')}>Data root</button>
        </form>
        {busy&&<p role="status">Loading folders…</p>}{error&&<p role="alert">{error}<HelpLink topic={manifest ? 'treatment-path' : experiment === 'v0' ? 'v0-folder-check' : 'vd2-folder-check'} /></p>}
        {listing?.missing&&!manifest&&<div role="status">
          <p>Folder does not exist. Create {listing.folder} or choose an existing folder.</p>
          <button data-help="Create the missing directory at the displayed server path."
            type="button" disabled={disabled||busy} onClick={create}>Create folder</button>
          <button data-help="Return to the server tree to choose a different location."
            type="button" disabled={busy} onClick={()=>load(listing.root || '')}>Choose existing folder</button>
        </div>}
        {listing&&!listing.missing&&<><p>{listing.folder}</p><div className="server-session-list">{listing.folders.map(folder=><button data-help="Browse this subfolder before making a selection."
          type="button" key={folder.path} onClick={()=>load(folder.path)}>▸ {folder.name}</button>)}
          {manifest&&(listing.files||[]).map(file=><button data-help="Choose this manifest JSON file and close the browser."
            type="button" key={file.path} disabled={disabled} onClick={()=>{onChoose(cleanServerPath(file.path));close();}}>▤ {file.name}</button>)}</div>
          {!listing.folders.length&&(!manifest||!listing.files?.length)&&<p>{manifest?'No JSON files or subfolders.':'No subfolders.'}</p>}{listing.truncated&&<p>First 1000 entries shown. Enter a path to open another folder.</p>}
          {!manifest&&<footer><button data-help="Use the displayed server folder as the destination."
            type="button" disabled={disabled||busy} onClick={()=>{onChoose(listing.folder);close();}}>Use this folder</button></footer>}</>}
      </section>
    </div>}
  </>;
}
