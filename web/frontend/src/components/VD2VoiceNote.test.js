import {fireEvent, render, screen, waitFor} from '@testing-library/react';
import {useState} from 'react';
import VD2VoiceNote from './VD2VoiceNote';

import {voiceTranscript} from './vd2VoiceTranscript';

jest.mock('./vd2VoiceTranscript',()=>({...jest.requireActual('./vd2VoiceTranscript'),voiceTranscript:jest.fn()}));
beforeEach(()=>voiceTranscript.mockReset().mockResolvedValue(''));

function View({initial=''}) {
  const [values,set]=useState({sampleDescription:initial});
  return <><VD2VoiceNote description={values.sampleDescription} note={values.sampleVoice} busy={values.noteBusy}
    onChange={(key,value)=>set(current=>({...current,[key]:value}))} onExpand={()=>{}}/>
    <textarea aria-label="Sample details" value={values.sampleDescription} readOnly/></>;
}

describe('recorded sample description',()=>{
  const oldMedia=navigator.mediaDevices, oldRecorder=window.MediaRecorder;
  const stop=jest.fn();
  beforeEach(()=>{
    Object.defineProperty(navigator,'mediaDevices',{configurable:true,value:{
      getUserMedia:jest.fn().mockResolvedValue({getTracks:()=>[{stop}]})
    }});
    window.MediaRecorder=class {
      start(){this.state='recording';this.mimeType='audio/ogg';}
      stop(){this.state='inactive';this.mimeType='';this.ondataavailable({data:new Blob(['OggS'],{type:'audio/ogg;codecs=opus'})});this.onstop();}
    };
  });
  afterEach(()=>{
    Object.defineProperty(navigator,'mediaDevices',{configurable:true,value:oldMedia});
    window.MediaRecorder=oldRecorder;
  });
  const record=async()=>{
    fireEvent.click(screen.getByText('Record voice'));
    fireEvent.click(await screen.findByText('Stop recording'));
  };
  test('English by default, preserves typed details and the audio',async()=>{
    voiceTranscript.mockResolvedValue('PS');
    render(<View initial="Water"/>);
    const language=screen.getByLabelText('Voice language');
    expect(language).toHaveValue('en-US');
    expect(Array.from(language.options,o=>o.value)).toEqual(['en-US','ru-RU','fr-FR','zh-CN']);
    expect(screen.queryByText('Attach audio')).toBeNull();
    await record();
    await waitFor(()=>expect(screen.getByLabelText('Sample details')).toHaveValue('Water\nPS'));
    expect(voiceTranscript).toHaveBeenCalledWith({mime:'audio/ogg',data:'T2dnUw==',transcript:''},'en-US',expect.anything());
    expect(stop).toHaveBeenCalled();
    expect(screen.getByLabelText('Voice note')).toHaveAttribute('src','data:audio/ogg;base64,T2dnUw==');
    fireEvent.click(screen.getByText('Remove'));
    expect(screen.queryByLabelText('Voice note')).toBeNull();
    expect(screen.getByLabelText('Sample details')).toHaveValue('Water\nPS');
  });
  test('failed transcription keeps the recording and allows retry in another language',async()=>{
    voiceTranscript.mockRejectedValueOnce(new Error('Whisper is busy.')).mockResolvedValueOnce('Water');
    render(<View/>);
    await record();
    expect(await screen.findByText(/Audio retained. Whisper is busy/)).toBeVisible();
    expect(screen.getByLabelText('Voice note')).toHaveAttribute('src','data:audio/ogg;base64,T2dnUw==');
    fireEvent.change(screen.getByLabelText('Voice language'),{target:{value:'fr-FR'}});
    fireEvent.click(screen.getByText('Transcribe'));
    await waitFor(()=>expect(screen.getByLabelText('Sample details')).toHaveValue('Water'));
    expect(voiceTranscript).toHaveBeenLastCalledWith(expect.objectContaining({data:'T2dnUw=='}),'fr-FR',expect.anything());
  });
  test('shows a playable attachment before transcription finishes and preserves edits',async()=>{
    let finish;
    voiceTranscript.mockImplementationOnce(()=>new Promise(resolve=>{finish=resolve;}));
    render(<View initial="Initial notes"/>);
    await record();
    expect(await screen.findByRole('link',{name:'sample-voice.ogg'})).toHaveAttribute('download','sample-voice.ogg');
    expect(screen.getByRole('status')).toHaveTextContent('Transcribing on Everest');
    expect(screen.getByLabelText('Voice note')).toHaveAttribute('src','data:audio/ogg;base64,T2dnUw==');
    finish('First sample');
    await waitFor(()=>expect(screen.getByRole('status')).toHaveTextContent('Transcribed'));
    expect(screen.getByLabelText('Sample details')).toHaveValue('Initial notes\nFirst sample');
  });
});

test('distinguishes blocked HTTP from missing browser support without offering file upload',()=>{
  const descriptor=Object.getOwnPropertyDescriptor(window,'isSecureContext');
  try {
    Object.defineProperty(window,'isSecureContext',{configurable:true,value:false});
    const {rerender}=render(<View/>);
    expect(screen.getByText('Record voice')).toBeDisabled();
    expect(screen.getByText('Open VD2 over HTTPS').href).toMatch(/^https:\/\/localhost:5443\//);
    expect(screen.queryByText('Attach audio')).toBeNull();
    Object.defineProperty(window,'isSecureContext',{configurable:true,value:true});
    rerender(<View/>);
    expect(screen.getByText(/does not support microphone/)).toBeVisible();
    expect(screen.queryByText(/Microphone blocked/)).toBeNull();
  } finally {
    if(descriptor)Object.defineProperty(window,'isSecureContext',descriptor);
    else delete window.isSecureContext;
  }
});
