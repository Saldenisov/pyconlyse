import VD2ImageStage from './VD2ImageStage';
import { useCallback, useEffect, useRef, useState } from 'react';
import { fetchVd2 } from '../PumpProbeVD2.API_BASE';
import { drawPreview } from '../vd2PreviewPixels';
import { startPreviewPolling } from '../vd2PreviewPolling';

const API = '/api/pump-probe-vd2/dcam';

async function readDcam(action, options) {
  const response = await fetchVd2(API + action, options);
  const payload = await response.json();
  if (!response.ok || !payload.success) throw new Error(payload.error || 'DCAM request failed');
  return payload;
}

// Only passive reads have deadlines. A pending hardware command is never
// retried, replaced or interrupted by the refresh loop.
async function readPassive(action, controller) {
  let expired = false;
  const timer = window.setTimeout(() => {
    expired = true;
    controller.abort();
  }, 8000);
  const cancelDeadline = () => window.clearTimeout(timer);
  controller.signal.addEventListener('abort', cancelDeadline, { once: true });
  try {
    const payload = await readDcam(action, { signal: controller.signal, cache: 'no-store' });
    if (!controller.signal.aborted) return payload;
  } catch (failure) {
    if (!controller.signal.aborted) throw failure;
  } finally {
    controller.signal.removeEventListener('abort', cancelDeadline);
    cancelDeadline();
  }
  if (expired) throw new Error('DCAM read timed out.');
  return null;
}

export default function VD2DcamReadout() {
  const [state, setState] = useState(null);
  const [requestActive, setRequestActive] = useState(false);
  const [lastBlank, setLastBlank] = useState(null);
  const [error, setError] = useState('');
  const [frameError, setFrameError] = useState('');
  const [received, setReceived] = useState(null);
  const [now, setNow] = useState(Date.now);
  const canvas = useRef(null);
  const lastStamp = useRef(null);

  const stateRead = useRef(null);
  const mounted = useRef(false);
  const [stateError, setStateError] = useState('');
  const refresh = useCallback(async (afterCommand = false) => {
    if (!mounted.current || (stateRead.current && !afterCommand)) return;
    stateRead.current?.abort();
    const controller = new AbortController();
    stateRead.current = controller;
    try {
      const current = await readPassive('/state', controller);
      if (current && stateRead.current === controller) {
        setState(current);
        setStateError('');
      }
    } catch (failure) {
      if (stateRead.current === controller) setStateError(failure.message);
    } finally {
      if (stateRead.current === controller) stateRead.current = null;
    }
  }, []);

  useEffect(() => {
    mounted.current = true;
    refresh();
    const timer = window.setInterval(refresh, 1500);
    return () => {
      mounted.current = false;
      window.clearInterval(timer);
      stateRead.current?.abort();
      stateRead.current = null;
    };
  }, [refresh]);

  const live = Boolean(state?.live);
  useEffect(() => {
    if (!live) return undefined;
    let controller;
    const stop = startPreviewPolling(async () => {
      controller = new AbortController();
      try {
        const frame = (await readPassive('/preview', controller))?.frame;
        if (controller && !document.hidden && frame && frame.received_at !== lastStamp.current
            && drawPreview(canvas.current, frame, 'grayscale', 0, 255)) {
          lastStamp.current = frame.received_at;
          setReceived(Date.now());
          setNow(Date.now());
          setFrameError('');
        }
      } catch (failure) {
        if (controller) setFrameError(failure.message);
      }
    }, 120, false, { pauseHidden: true });
    const tick = () => { if (!document.hidden) setNow(Date.now()); };
    document.addEventListener('visibilitychange', tick);
    const timer = window.setInterval(tick, 500);
    return () => {
      document.removeEventListener('visibilitychange', tick);
      controller?.abort();
      controller = null;
      stop();
      window.clearInterval(timer);
      lastStamp.current = null;
    };
  }, [live]);

  async function run(action) {
    setRequestActive(true);
    setError('');
    try {
      const payload = await readDcam(action, { method: 'POST', credentials: 'include' });
      if (!mounted.current) return;
      if (action === '/blank') setLastBlank(payload);
      await refresh(true);
    } catch (failure) {
      setError(failure.message);
    } finally {
      setRequestActive(false);
    }
  }

  const busy = requestActive || state?.operation?.status === 'running';
  return (
    <main className="vd2-page">
      <a data-help="Return to the main VD2 workspace." href="/pump-probe-vd2">VD2</a>
      <h1>VD2 DCAM dark readout</h1>
      <p>Sensor Live and raw blanks. Calibrated streak measurements require C13410 control.</p>
      <div className="vd2-live-actions" role="group" aria-label="DCAM controls">
        <button data-help="Prepare the detector for a dark readout test."
          type="button" disabled={busy || !state || state.owned} onClick={() => run('/prepare')}>Prepare DCAM</button>
        <button data-help="Begin the DCAM dark preview." type="button" disabled={busy || !state?.ready || live} onClick={() => {
          setReceived(null);
          setFrameError('');
          run('/live');
        }}>Live On</button>
        <button data-help="Stop the DCAM preview." type="button" disabled={busy || !live} onClick={() => run('/stop')}>Live Off</button>
        <button data-help="Record a dark test frame sequence."
          type="button" disabled={busy || !state?.ready || live} onClick={() => run('/blank')}>Record dark blank</button>
        <button data-help="Release the DCAM test session."
          type="button" disabled={busy || !state?.owned} onClick={() => run('/unprepare')}>Unprepare DCAM</button>
      </div>
      <p role="status">{state?.operation?.status === 'running' ? state.operation.phase
        : live ? (received === null || now - received > 1500 ? 'Waiting for a new frame' : 'DCAM Live')
          : state?.ready ? state.model : state?.owned ? 'DCAM ownership retained. Unprepare to release.' : 'DCAM off'}</p>
      {(error || stateError || state?.operation?.error || (live && frameError)) &&
        <p role="alert">{error || stateError || state?.operation?.error || frameError}</p>}
      <div className="vd2-preview-canvas-wrap">
        <VD2ImageStage editable={false} enabled={received != null}>
          <canvas className="vd2-preview-canvas" ref={canvas} aria-label="DCAM sensor preview" />
        </VD2ImageStage>
      </div>
      {lastBlank && <p role="status">Saved {lastBlank.shape[0]} raw frames · {lastBlank.output}</p>}
    </main>
  );
}
