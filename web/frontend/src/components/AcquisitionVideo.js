import React, { useEffect, useRef, useState } from 'react';
import { acqVideoClient } from '../api/acqVideoClient';
import { decodeSupervisionVideo, grayscaleRgba, VIDEO_STALE_SECONDS } from './acquisitionVideoU8';
import useFrameDisplayRate from '../useFrameDisplayRate';
import FrameDisplayRate from './FrameDisplayRate';
import './AcquisitionVideo.css';

const initial = () => ({ state: 'WAITING', frame: null, age: null, at: null, error: '' });
const LABELS = { WAITING: 'En attente d’image', CURRENT: 'Image récente',
  STALE: 'Image périmée', UNAVAILABLE: 'Vidéo indisponible' };
const videoCounters = () => ({ received: 0, decoded: 0, accepted: 0, drawn: 0,
  duplicates: 0, rejected: 0, sequenceGaps: 0, decodeSeconds: 0, drawSeconds: 0 });

const finitePoint = (point) => Number.isFinite(point?.x) && Number.isFinite(point?.y);
const sameCameraFrame = (row, frame) => row && frame && row.channel === frame.channel
  && row.capture_session_id === frame.captureSessionId
  && row.source_session_id === (frame.sourceSessionId || frame.ownerSessionId)
  && row.source_kind === frame.source && row.processing === frame.processing
  && row.sequence === frame.sequence;

export default function AcquisitionVideo({ client = acqVideoClient, enabled = true, channel,
  targetFps = 25, title = 'Caméra SuperVision', diagnostics, onObservation, onMetrics,
  onSaveReference, savingReference = false, radiusPx = 10, onRadiusChange }) {
  const [view, setView] = useState(initial);
  const [now, setNow] = useState(() => performance.now());
  const canvas = useRef(null);
  const notify = useRef(onObservation);
  const trace = useRef(onMetrics);
  const metrics = useRef(videoCounters());
  notify.current = onObservation;
  trace.current = onMetrics;
  useEffect(() => {
    setView(initial());
    metrics.current = videoCounters();
    if (!enabled) return undefined;
    if (typeof client?.video !== 'function' && typeof client?.subscribe !== 'function') {
      setView({ ...initial(), state: 'UNAVAILABLE', error: 'Client vidéo indisponible.' });
      return undefined;
    }
    const abort = new AbortController();
    let timer;
    let startupTimer;
    let attached = false;
    let polling = false;
    let previous = null;
    const retired = new Set();
    const fps = targetFps === 12.5 ? 12.5 : 25;
    const accept = (payload, started = performance.now()) => {
      if (abort.signal.aborted) return;
      const received = payload?.available === true;
      if (received) metrics.current.received += 1;
      const decoding = performance.now();
      let decoded;
      try {
        decoded = decodeSupervisionVideo(payload, { preview: true });
      } catch (error) {
        if (received) metrics.current.rejected += 1;
        throw error;
      }
      const completed = performance.now();
      let age = decoded.age === null ? null : decoded.age + Math.max(0, completed - started) / 1000;
      if (decoded.frame) {
        metrics.current.decoded += 1;
        metrics.current.decodeSeconds += (completed - decoding) / 1000;
        if (Number.isInteger(channel) && decoded.frame.channel !== channel) {
          metrics.current.rejected += 1;
          throw new Error('La source reçue ne correspond pas au canal caméra demandé.');
        }
        if (previous?.stream === decoded.stream && decoded.frame.sequence < previous.sequence) {
          metrics.current.rejected += 1;
          throw new Error('Séquence vidéo antérieure dans la même session.');
        }
        const duplicate = previous?.identity === decoded.identity;
        if (duplicate) {
          metrics.current.duplicates += 1;
          age = Math.max(age, previous.age + Math.max(0, completed - previous.at) / 1000);
        } else {
          if (previous && previous.stream !== decoded.stream) {
            if (retired.has(decoded.stream) || retired.size >= 64) {
              metrics.current.rejected += 1;
              throw new Error('Session caméra retirée ou limite des sessions atteinte.');
            }
            retired.add(previous.stream);
          } else if (previous) {
            metrics.current.sequenceGaps += decoded.frame.sequence - previous.sequence - 1;
          }
          metrics.current.accepted += 1;
        }
        const frame = duplicate ? previous.frame : { ...decoded.frame, ownerSessionId: payload.session_id,
          processing: payload.frame.processing, decodedAt: completed, ageAtDecode: age };
        previous = { stream: decoded.stream, identity: decoded.identity,
          sequence: decoded.frame.sequence, frame, age, at: completed };
      }
      setNow(completed);
      // Source status and displayed pixels have separate lifetimes.
      setView({ ...decoded, frame: previous?.frame || null,
        age: previous?.age ?? age, at: previous?.at ?? completed, error: '',
        diagnostics: payload.diagnostics || null });
      notify.current?.({ payload, frame: previous?.frame || null,
        identity: decoded.identity, state: decoded.state, at: completed });
      trace.current?.({ ...metrics.current });
    };
    const reject = (error) => {
      if (!abort.signal.aborted) {
        setNow(performance.now());
        setView((retained) => ({ ...retained, state: 'UNAVAILABLE',
          error: error.message || 'Lecture vidéo indisponible.' }));
      }
    };
    const poll = async () => {
      if (abort.signal.aborted || attached) return;
      const started = performance.now();
      let failed = false;
      try {
        const payload = await client.video(abort.signal, { channel, preview: true });
        if (!attached) accept(payload, started);
      } catch (error) {
        failed = true;
        if (!attached) reject(error);
      } finally {
        // No overlap; a successful read does not add a one-second delay.
        if (!abort.signal.aborted && !attached) timer = setTimeout(poll,
          failed ? 250 : Math.max(0, 1000 / fps - (performance.now() - started)));
      }
    };
    const startPolling = () => {
      if (!polling && typeof client.video === 'function') {
        polling = true;
        poll();
      }
    };
    const streamFailure = (error) => {
      if (!attached && typeof client.video === 'function') {
        startPolling();
        return;
      }
      reject(error);
    };
    let unsubscribe;
    if (typeof client.subscribe === 'function') {
      startupTimer = setTimeout(startPolling, VIDEO_STALE_SECONDS * 1000);
      try {
        unsubscribe = client.subscribe({ signal: abort.signal, channel, targetFps: fps, preview: true,
          onFrame: (payload) => {
            try {
              accept(payload);
              attached = true;
              clearTimeout(startupTimer);
              clearTimeout(timer);
            } catch (error) { streamFailure(error); }
          },
          onError: streamFailure });
      } catch (error) { streamFailure(error); }
    } else startPolling();
    const clock = setInterval(() => setNow(performance.now()), 250);
    return () => {
      abort.abort();
      if (typeof unsubscribe === 'function') unsubscribe();
      clearTimeout(startupTimer);
      clearTimeout(timer);
      clearInterval(clock);
    };
  }, [client, enabled, channel, targetFps]);

  const age = view.age === null ? null : view.age + Math.max(0, now - view.at) / 1000;
  const state = !enabled ? 'UNAVAILABLE' : view.state === 'CURRENT'
    && age >= VIDEO_STALE_SECONDS ? 'STALE' : view.state;
  const retainedFrame = enabled ? view.frame : null;
  const streamKey = JSON.stringify([channel, retainedFrame?.ownerSessionId, retainedFrame?.captureSessionId,
    retainedFrame?.sourceSessionId, retainedFrame?.source]);
  const { hz, frameDisplayed } = useFrameDisplayRate(streamKey, enabled);
  const frameDiagnostics = sameCameraFrame(view.diagnostics, retainedFrame) ? view.diagnostics
    : sameCameraFrame(diagnostics, retainedFrame) ? diagnostics : null;
  const currentPoint = state === 'CURRENT' && frameDiagnostics?.current?.valid === true
    && frameDiagnostics.current.quality === 'CURRENT' && finitePoint(frameDiagnostics.current)
    && frameDiagnostics.current.age_seconds < VIDEO_STALE_SECONDS
    && frameDiagnostics.current.x >= 0 && frameDiagnostics.current.x < retainedFrame.width
    && frameDiagnostics.current.y >= 0 && frameDiagnostics.current.y < retainedFrame.height
    ? frameDiagnostics.current : null;
  const referenceCandidates = [view.diagnostics, diagnostics]
    .filter((row) => row && retainedFrame && row.channel === retainedFrame.channel)
    .map((row) => row.reference)
    .filter((item) => retainedFrame && finitePoint(item) && item.width === retainedFrame.width
      && item.height === retainedFrame.height && Number.isFinite(item.radius_px) && item.radius_px > 0);
  const boundReferences = referenceCandidates.filter((item) => item.source_kind === retainedFrame.source
    && item.processing === retainedFrame.processing);
  const reference = boundReferences.sort((a, b) => b.revision - a.revision)[0] || null;
  const storedReference = [view.diagnostics?.reference, diagnostics?.reference]
    .filter((item) => finitePoint(item)).sort((a, b) => b.revision - a.revision)[0] || null;
  const distance = currentPoint && reference
    ? Math.hypot(currentPoint.x - reference.x, currentPoint.y - reference.y) : null;
  const inside = distance !== null && distance <= reference.radius_px;
  useEffect(() => {
    if (!retainedFrame || !canvas.current) return;
    const started = performance.now();
    try {
      const context = canvas.current.getContext('2d');
      if (!context) throw new Error('Affichage Canvas indisponible.');
      const image = context.createImageData(retainedFrame.displayWidth, retainedFrame.displayHeight);
      image.data.set(grayscaleRgba(retainedFrame.pixels));
      context.putImageData(image, 0, 0);
      frameDisplayed(retainedFrame);
    } catch (error) {
      setView({ ...initial(), state: 'UNAVAILABLE', error: error.message || 'Affichage de l’image impossible.' });
      return;
    }
    const completed = performance.now();
    metrics.current.drawn += 1;
    metrics.current.drawSeconds += (completed - started) / 1000;
    trace.current?.({ ...metrics.current, lastSequence: retainedFrame.sequence,
      ageAtDrawSeconds: retainedFrame.ageAtDecode + (completed - retainedFrame.decodedAt) / 1000 });
  }, [retainedFrame, frameDisplayed]);

  return <section className="acquisition-video" aria-label={title}>
    <header><h2>{title}</h2><span>NI1409 · {retainedFrame?.isPreview ? 'champ complet' : 'pixels bruts'}</span></header>
    <p className={`acquisition-video__status acquisition-video__status--${state.toLowerCase()}`}
      role="status" aria-label="État vidéo SuperVision">{LABELS[state]}
      {retainedFrame && state !== 'CURRENT' && ' · dernière image conservée'}</p>
    {view.error && <p role="alert" className="acquisition-video__error">{view.error}</p>}
    {retainedFrame ? <figure>
      <div className="acquisition-video__image">
        <canvas ref={canvas} width={retainedFrame.displayWidth} height={retainedFrame.displayHeight}
          role="img" aria-label={`Dernière image ${title === 'Caméra SuperVision' ? 'caméra SuperVision' : title}`} />
        <FrameDisplayRate hz={hz} />
        {(reference || currentPoint) && <svg className="acquisition-video__overlay"
          viewBox={`0 0 ${retainedFrame.width} ${retainedFrame.height}`} aria-hidden="true">
          {reference && <g className={`acquisition-video__reference${inside ? ' acquisition-video__reference--inside' : ''}`}>
            <circle data-testid="reference-tolerance" cx={reference.x} cy={reference.y}
              r={reference.radius_px} data-inside={inside ? 'true' : 'false'} />
            <path data-testid="reference-cross" d={`M ${reference.x - 7} ${reference.y} H ${reference.x + 7} M ${reference.x} ${reference.y - 7} V ${reference.y + 7}`} />
          </g>}
          {currentPoint && <circle className="acquisition-video__centroid" data-testid="current-centroid"
            cx={currentPoint.x} cy={currentPoint.y} r="3" />}
        </svg>}
      </div>
      <figcaption>{retainedFrame.isPreview
        ? `${retainedFrame.displayWidth} × ${retainedFrame.displayHeight} aperçu · source ${retainedFrame.width} × ${retainedFrame.height}`
        : `${retainedFrame.width} × ${retainedFrame.height} · U8 brut`} · canal {retainedFrame.channel}
        {' · '}observation {view.frame.sequence} · âge {age.toFixed(2)} s
        {' · '}{view.frame.source === 'labview_supervision_ni1409' ? 'LabVIEW' : 'Python'}
      </figcaption>
    </figure> : <div className="acquisition-video__empty acquisition-video__image">
      <FrameDisplayRate hz={0} />
      {state === 'STALE' ? 'Aucune image actuelle : la dernière observation a expiré.'
        : 'Aucune image actuelle disponible.'}
    </div>}
    {typeof onSaveReference === 'function' && <div className="acquisition-video__reference-controls">
      <p>Repère de l’image affichée · pixels. Point cyan : centroïde courant.
        Croix jaune : centre enregistré. Cercle : tolérance.</p>
      <label>Rayon de tolérance (pixels)<input type="number" min="1" max="512" step="1"
        value={radiusPx} onChange={(event) => onRadiusChange?.(event.target.value)} /></label>
      <button type="button" disabled={!currentPoint || savingReference || !Number.isFinite(Number(radiusPx))
        || Number(radiusPx) < 1 || Number(radiusPx) > 512}
        onClick={() => onSaveReference(frameDiagnostics)}>Enregistrer le centre</button>
      <output aria-label="Position du centroïde">{currentPoint
        ? `x ${currentPoint.x.toFixed(2)} · y ${currentPoint.y.toFixed(2)} px${distance === null ? '' : ` · écart ${distance.toFixed(2)} px · ${inside ? 'dans la cible' : 'hors cible'}`}`
        : 'Centroïde actuel indisponible pour cette image.'}</output>
      {storedReference && <small>Centre enregistré : x {storedReference.x.toFixed(2)}, y {storedReference.y.toFixed(2)} px · révision {storedReference.revision}</small>}
      {storedReference && retainedFrame && !reference && <small>
        Centre enregistré incompatible avec la géométrie ou le traitement de cette image.</small>}
    </div>}
  </section>;
}
