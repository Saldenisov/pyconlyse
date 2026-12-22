import {useState} from 'react';

const labels={spectrograph:'Kymera',camera:'Streak camera',timing:'DG645',arduino:'Arduino'};
const busyText={
  spectrograph:'Checking Kymera. Reopening the SDK can take up to 4 minutes.',
  camera:'Connecting to the streak head and checking the detector…',
  timing:'Checking DG645 communications…',
  arduino:'Reconnecting the read-only Ethernet monitor…',
};

export default function VD2Reconnect({instrument,onReconnect,disabled,reason}) {
  const [pending,setPending]=useState(false);
  const [result,setResult]=useState(null);
  const label=labels[instrument];
  if(!label || !onReconnect)return null;
  async function connect(){
    setResult(null);
    setPending(true);
    try {
      const response=await onReconnect(instrument);
      setResult(response?.reconnection || {error:response?.error || 'Connection not confirmed.'});
    } catch (error) {
      setResult({error:error.message});
    } finally {setPending(false);}
  }
  return <div className="vd2-reconnect">
    <button type="button" aria-label={'Reconnect '+label} disabled={disabled || pending}
      title={disabled ? reason : 'Check '+label+' and restore communication without cycling power'}
      onClick={connect}>{pending?'Connecting…':'↻ Reconnect'}</button>
    {pending && <small role="status">{busyText[instrument]}</small>}
    {result && <small role={result.error || result.warning?'alert':'status'}>
      {result.error || [result.message,result.warning].filter(Boolean).join(' · ')}
    </small>}
  </div>;
}
