import { useEffect, useRef, useState } from 'react';

import {voiceLanguages,voiceTranscript} from './vd2VoiceTranscript';

const LIMIT = 1024 * 1024;
const formats = ['audio/webm', 'audio/ogg', 'audio/mp4', 'audio/wav'];

function encode(blob) {
  const mime = blob.type.split(';')[0].trim().toLowerCase().replace('audio/x-wav','audio/wav');
  if (!formats.includes(mime) || blob.size === 0 || blob.size > LIMIT)
    throw new Error('Choose a WebM, Ogg, MP4 or WAV recording up to 1 MiB.');
  return new Promise((resolve,reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve({ mime, data:reader.result.split(',')[1] });
    reader.onerror = () => reject(new Error('Cannot read voice note.'));
    reader.readAsDataURL(blob);
  });
}

function release(take) {
  clearTimeout(take.timer);
  take.stream?.getTracks().forEach(track=>track.stop());
  take.abort.abort();
}

export default function VD2VoiceNote({note, disabled, busy, onChange, onExpand, inLayout=false, description='', defaultLanguage='en-US', filename='sample'}) {
  const take = useRef(null);
  const latestDescription = useRef(description);
  useEffect(() => { latestDescription.current = description; }, [description]);
  const [message,setMessage] = useState('');
  const [language,setLanguage] = useState(defaultLanguage);
  const [transcribing,setTranscribing]=useState(false);
  const [recording,setRecording] = useState(false);
  const [attaching,setAttaching] = useState(false);
  const file=note && filename+'-voice.'+note.mime.split('/')[1];
  const source=note && 'data:'+note.mime+';base64,'+note.data;
  const insecure = window.isSecureContext === false;
  const {hostname,pathname} = window.location;
  const secureUrl = ['10.20.30.202','everest','localhost','127.0.0.1'].includes(hostname)
    ? 'https://'+hostname+':5443'+pathname : null;
  const canRecord = !insecure && Boolean(navigator.mediaDevices?.getUserMedia && window.MediaRecorder);
  const stop = () => {
    const current = take.current;
    if (!current) return;
    if (current.recorder?.state === 'recording') {
      current.mime=current.recorder.mimeType;
      setAttaching(true);
      current.recorder.stop();
      setRecording(false);
    }
  };
  useEffect(()=>()=> {
    const current=take.current;
    take.current=null;
    if (current) { release(current); current.done(); }
  },[]);
  const begin = async (retry=false) => {
    if (disabled || busy || take.current) return;
    if(retry && note.transcript.trim() && !window.confirm('Replace the current transcript if recognition succeeds?'))return;
    const current = {abort:new AbortController(),done:()=>onChange('noteBusy',false)};
    take.current=current;
    onChange('noteBusy',true);
    onExpand();
    setMessage('');
    try {
      let blob;
      if (!retry) {
        const stream = await navigator.mediaDevices.getUserMedia({audio:true});
        current.stream=stream;
        if(take.current!==current) return;
        const recorder = new MediaRecorder(stream,{audioBitsPerSecond:32000});
        current.recorder=recorder;
        const chunks=[];
        blob=await new Promise((resolve,reject)=>{
          recorder.ondataavailable=event=>{if(event.data.size)chunks.push(event.data);};
          recorder.onerror=()=>reject(new Error('Microphone recording failed.'));
          // A recorder can reset mimeType on stop. The encoded chunk still knows its container.
          recorder.onstop=()=>{
            const type=chunks.find(chunk=>chunk.type)?.type || current.mime || recorder.mimeType;
            if(!chunks.length)reject(new Error('Empty recording. Check your microphone and try again.'));
            else resolve(new Blob(chunks,{type}));
          };
          recorder.start();
          current.timer=setTimeout(stop,60000);
          setRecording(true);
        });
        clearTimeout(current.timer);
        stream.getTracks().forEach(track=>track.stop());
      }
      const audio=retry ? note : {...await encode(blob),transcript:''};
      if(take.current!==current)return;
      if(!retry)onChange('sampleVoice',audio);
      setAttaching(false);
      setTranscribing(true);
      current.timer=setTimeout(()=>current.abort.abort(),85000);
      try {
        const transcript=await voiceTranscript(audio,language,current.abort.signal);
        if(take.current!==current)return;
        onChange('sampleVoice',{...audio,transcript});
        const text = latestDescription.current || '';
        const previous = note?.transcript;
        const replace = previous && (text === previous || text.endsWith('\n' + previous));
        const prefix = replace ? text.slice(0, -previous.length) : text;
        const combined = prefix + (prefix && !prefix.endsWith('\n') ? '\n' : '') + transcript;
        if (combined.length <= (inLayout ? 3800 : 4000)) {
          onChange('sampleDescription', combined);
          onExpand();
          setMessage('');
        } else {
          setMessage('Description full. Transcript retained with the recording.');
        }
      } catch (error) {
        const reason=error.name==='AbortError'?'Transcription cancelled.':error.message || 'Transcription failed.';
        if(take.current===current)setMessage('Audio retained. '+reason);
      }
    } catch (error) {
      const reasons = {
        NotAllowedError:'Allow microphone access in browser and system settings, then try again.',
        NotFoundError:'No microphone found. Connect a microphone.',
        NotReadableError:'Cannot open the microphone. Check whether another application is using it.',
      };
      if(take.current===current) setMessage(reasons[error.name] || error.message || 'Microphone unavailable.');
    } finally {
      release(current);
      if(take.current===current) {take.current=null;setRecording(false);setAttaching(false);setTranscribing(false);current.done();}
    }
  };
  return <div className="vd2-voice-note">
    <div className="vd2-voice-tools">
      <button type="button" aria-pressed={recording} disabled={!recording && (disabled || busy || !canRecord)}
        title="Record up to 60 s. Whisper transcribes on Everest in the selected language."
        onClick={()=>recording ? stop() : begin()}>
        {recording?'Stop recording':transcribing?'Transcribing…':busy?'Please wait…':note?'Re-record':'Record voice'}
      </button>
      <select aria-label="Voice language" disabled={disabled || busy} value={language} title="Spoken language for Whisper on Everest" onChange={e=>{setLanguage(e.target.value);setMessage('');}}>
        {Object.entries(voiceLanguages).map(([code,label])=><option key={code} value={code}>{label}</option>)}
      </select>
      {transcribing && <button data-help="Cancel speech recognition for this note."
        type="button" onClick={()=>take.current?.abort.abort()}>Cancel transcription</button>}
      {note && !transcribing && <button data-help="Transcribe the recorded audio using the selected language." type="button" disabled={disabled || busy}
        onClick={()=>begin(true)}>Transcribe</button>}
      {note && <button data-help="Detach the audio from the current sample draft. The description stays in place."
        type="button" disabled={disabled || busy}
        onClick={()=>{onChange('sampleVoice',null);setMessage('');}}>Remove</button>}
    </div>
    {(insecure || window.location.protocol!=='https:') && <small>{insecure?'Microphone blocked on this connection.':'Transcription requires HTTPS.'} {secureUrl
      ? <><a data-help="Open the secure VD2 page in another tab to use the microphone."
        href={secureUrl} target="_blank" rel="noopener noreferrer">Open VD2 over HTTPS</a> in a new tab.
        {inLayout && ' Layouts are separate for each site.'}</>
      : 'Open the trusted HTTPS site. '}</small>}
    {!insecure && !canRecord && <small>This browser does not support microphone recording here.
      Open this page in Chrome or Firefox.</small>}
    {recording && <small role="status">Recording · 60 s maximum · Whisper on Everest</small>}
    {attaching && <small role="status">Attaching audio…</small>}
    {note && <small role="status">Attached · <a data-help="Download the original audio recording for this sample."
      href={source} download={file}>{file}</a>
      {' · '+Math.ceil(note.data.length*0.75/1024)+' KiB'}
      {transcribing?' · Transcribing on Everest · '+voiceLanguages[language]:note.transcript?' · Transcribed':' · No transcript'}
    </small>}
    {message && <small role="status">{message}</small>}
    {note && <>
      <audio aria-label="Voice note" controls preload="metadata" src={source} />
      {note.transcript && <details><summary data-help="Compare the initial transcript with the edited description.">Original transcript</summary><p>{note.transcript}</p></details>}
      {!inLayout && <small>Saved with the next H5. Unsaved audio stays in this tab until reload or sample change.</small>}
    </>}
  </div>;
}
