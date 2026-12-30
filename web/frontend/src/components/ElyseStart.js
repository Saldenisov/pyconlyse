import HelpLink from '../operator-help/HelpLink';
import React, { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import AcquisitionCommands, {useAcquisitionConnection, useSupervisionVICommand, useSupervisionVISequence} from '../AcquisitionCommands';
import {elyseSupervisionClient as client} from '../api/elyseSupervisionClient';
import useAcquisitionTelemetry from '../useAcquisitionTelemetry';
import {startupSnapshot, startupStages, checkStartupStep} from '../elyseStartup';
import './ElyseStart.css';

async function shutdownStatus() {
  const controller = new AbortController();
  const timeout = setTimeout(()=>controller.abort(), 5000);
  try {
    const response = await fetch('/api/elyse/stop', {credentials:'include', cache:'no-store', signal:controller.signal});
    if (response.status === 404) throw new Error('STOP ELYSE status unavailable. Restart Web with the updated backend.');
    if (!response.ok) throw new Error('Cannot check STOP ELYSE. Check operator access.');
    const snapshot = await response.json();
    if (snapshot.status === 'running') throw new Error('STOP ELYSE is active.');
    return snapshot;
  } finally { clearTimeout(timeout); }
}

function Indicator({red, greenText = 'Green', redText = 'Red'}) {
  if (red == null) return <span>Unknown</span>;
  return <span className={red ? 'is-red' : 'is-green'}>{red ? redText : greenText}</span>;
}

function Steps({telemetry, onClose, sending, setSending}) {
  const {view} = useAcquisitionConnection();
  const state = startupSnapshot(telemetry);
  const [review, setReview] = useState(null);
  const [sent, setSent] = useState(null);
  const [error, setError] = useState('');
  const [checked, setChecked] = useState(false);
  const pending = useRef(false);
  const mounted = useRef(true);
  const stage = startupStages[state.next];
  const allowed = useSupervisionVICommand(stage?.[1], stage?.[0]);
  const sequence = useSupervisionVISequence();
  const current = useRef();
  current.current = {...state, control:view?.session_id, allowed:Boolean(allowed)};
  const session = view?.session_id;
  const reviewing = review && review.next === state.next && review.session === state.session &&
    review.control === session;
  const confirmed = sent && state.session === sent.session && state.sequence > sent.sequence &&
    state.on?.[sent.next];
  useEffect(() => {
    mounted.current = true;
    let active = true;
    shutdownStatus().then(()=>{if (active) setChecked(true);})
      .catch(e=>{if (active) setError(e.message);});
    return () => { active = false; mounted.current = false; };
  }, []);
  useEffect(() => {
    if (review && !reviewing) setReview(null);
    if (confirmed) setSent(null);
  }, [review, reviewing, confirmed]);

  async function send() {
    if (!checked || !reviewing || !allowed || sent || pending.current || error) return;
    pending.current = true;
    setSending(true);
    setReview(null);
    try {
      const shutdown = await shutdownStatus();
      const started = performance.now();
      const fresh = startupSnapshot({payload:await client.telemetry()});
      checkStartupStep(review, fresh, shutdown);
      await sequence([stage[1]], session, () => {
        if (!mounted.current || document.hidden || !current.current.allowed || current.current.control !== session ||
            performance.now() - started >= 1500) {
          throw new Error('Startup review expired. Check the console.');
        }
        checkStartupStep(review, current.current, shutdown);
      });
      setSent(fresh);
      telemetry.refresh();
    } catch (e) {
      setError(e.message || 'Check SuperVision before continuing. No command was repeated.');
    } finally {
      pending.current = false;
      setSending(false);
    }
  }

  return <>
    <header><h2 id="elyse-start-title">START ELYSE</h2>
      <button data-help="Close the status window." type="button" disabled={sending} onClick={onClose}>Close</button></header>
    <p>Operator-guided startup. Each confirmation sends one command. Check the equipment at the console.</p>
    <ol>{startupStages.map(([name], index) => <li key={name}>
      {index === 5 && <div className="elyse-start-check"><span>Temporisation · Fin Tempo</span>
        <Indicator red={state.timer} redText="Waiting" greenText="Green" /></div>}
      <div className={state.next === index ? 'is-current' : ''}>
        <strong>{index + 1} · {name}</strong>
        <span>{state.on ? state.on[index] ? 'ON reported' : 'Not confirmed' : 'Unknown'}</span>
      </div>
      {index === 1 && ['CANON', 'SECTION'].map((circuit,i) =>
        <div className="elyse-start-check" key={circuit}><span>{circuit} · Secteur 220 V</span>
          <Indicator red={state.returns?.[i]} /></div>)}
    </li>)}</ol>
    <p className="elyse-start-boundary">This procedure ends at RELAIS HT. Door checks, HT supply, voltage and pulses remain separate.</p>
    {error ? <p role="alert">{error} Check the console before reopening.<HelpLink area="elyse" message={error} /></p> :
      <div role="status">{!checked ? 'Checking STOP ELYSE…' : sending ? 'Checking and sending…' :
        sent && !confirmed ? state.session !== sent.session ? 'Telemetry lost or restarted. Check the console.' :
        'Waiting for SuperVision confirmation · ' + startupStages[sent.next][0] :
        state.reason || (!allowed ? 'Waiting for SuperVision operator access and control availability.' :
        reviewing ? 'Confirm this step on the accelerator.' : 'Next step · ' + stage[0])}</div>}
    {stage && checked && !error && !sent && !sending && <footer>
      {reviewing && <button data-help="Return to the stage list without sending this request."
        type="button" onClick={()=>setReview(null)}>Cancel</button>}
      {reviewing ? <button data-help="Send the reviewed startup stage to ELYSE."
        type="button" key="confirm" disabled={!allowed || state.sequence <= review.sequence}
        onClick={send}>Confirm {stage[0]}</button> :
        <button data-help="Review this stage and its current status before confirming." type="button" key="review" disabled={!allowed}
          onClick={()=>setReview({...state, control:session})}>Review {stage[0]}</button>}
    </footer>}
  </>;
}

export default function ElyseStart({onClose}) {
  const dialog = useRef(null);
  const [sending,setSending] = useState(false);
  const telemetry = useAcquisitionTelemetry(client);
  useEffect(()=>{
    const node = dialog.current;
    node.showModal?.();
    return () => node.close?.();
  },[]);
  return createPortal(<dialog className="elyse-start-dialog" ref={dialog} aria-labelledby="elyse-start-title"
    onCancel={event=>{event.preventDefault(); if (!sending) onClose();}}>
    <AcquisitionCommands client={client} onVICommand={telemetry.refresh}>
      <Steps {...{telemetry,onClose,sending,setSending}} />
    </AcquisitionCommands>
  </dialog>,document.body);
}
