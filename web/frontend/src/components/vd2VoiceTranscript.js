import {fetchWithCsrfToken} from '../api/csrfRequest';

export const voiceLanguages = {'en-US':'English','ru-RU':'Русский','fr-FR':'Français','zh-CN':'中文 (普通话)'};

export async function voiceTranscript(note,language,signal) {
  if(window.location.protocol!=='https:')throw new Error('Open VD2 over HTTPS for transcription.');
  const rate=16000;
  const bytes=Uint8Array.from(atob(note.data),c=>c.charCodeAt(0));
  const decoder=new OfflineAudioContext(1,1,rate);
  let clip;
  try { clip=await decoder.decodeAudioData(bytes.buffer); }
  catch { throw new Error('Cannot decode this audio format for transcription.'); }
  if(clip.duration>61)throw new Error('Use a recording of up to 60 seconds for transcription.');
  const pcm=new DataView(new ArrayBuffer(clip.length*2));
  const channels=Array.from({length:clip.numberOfChannels},(_,i)=>clip.getChannelData(i));
  let peak=0;
  for(let i=0;i<clip.length;i++){
    let sample=0;
    for(const channel of channels)sample+=channel[i];
    sample=Math.max(-1,Math.min(1,sample/channels.length));
    peak=Math.max(peak,Math.abs(sample));
    pcm.setInt16(i*2,Math.round(sample*32767),true);
  }
  if(peak<0.0001)throw new Error('No audio detected. Check the microphone.');
  const response=await fetchWithCsrfToken('/api/pump-probe-vd2/voice/transcribe/'+encodeURIComponent(language),{
    method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/octet-stream'},
    signal,body:pcm.buffer,
  });
  if(!response.headers.get('content-type')?.startsWith('text/plain'))
    throw new Error('Transcription is unavailable. Check your session and Web version.');
  const text=(await response.text()).trim();
  if(!response.ok)throw new Error(text || 'Transcription failed.');
  if(!text)throw new Error('No speech detected.');
  return text;
}
