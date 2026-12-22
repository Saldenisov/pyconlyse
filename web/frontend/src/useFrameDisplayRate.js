import { useCallback, useEffect, useRef, useState } from 'react';
import { frameRateFromSamples } from './frameDisplayRateMath';

export function createFrameDisplayMeter(stride = 1) {
  let times = [];
  let lastIdentity;
  return {
    reset() { times = []; lastIdentity = undefined; },
    record(identity, now) {
      if (identity === undefined || identity === null || identity === lastIdentity) return;
      lastIdentity = identity;
      times = [...times.filter(at => now - at <= 3000 * stride), now];
    },
    rate(now) {
      return frameRateFromSamples(times, now, stride);
    },
  };
}

// Call only after successful Canvas output, with a stable identity for the
// displayed frame. LUT/overlay redraws and cached responses are not new frames.
export default function useFrameDisplayRate(streamKey, enabled = true, stride = 1, publishOnDraw = true) {
  const meter = useRef(null);
  if (!meter.current) meter.current = createFrameDisplayMeter(stride);
  const currentStream = useRef(streamKey);
  currentStream.current = streamKey;
  const active = useRef(enabled);
  active.current = enabled;
  const [sample, setSample] = useState({ stream: streamKey, hz: 0 });
  useEffect(() => {
    meter.current = createFrameDisplayMeter(stride);
    setSample({ stream: streamKey, hz: 0 });
  }, [streamKey, enabled, stride]);
  useEffect(() => {
    if (!enabled) return undefined;
    const timer = setInterval(() => {
      const hz = meter.current.rate(performance.now());
      setSample(prev => prev.stream === streamKey && prev.hz === hz ? prev : { stream: streamKey, hz });
    }, 250);
    return () => clearInterval(timer);
  }, [streamKey, enabled]);
  const frameDisplayed = useCallback((identity, source) => {
    if (!active.current || (source !== undefined && currentStream.current !== source)) return;
    const now = performance.now();
    meter.current.record(identity, now);
    // VD2 already renders for each image. Publish its meter on the timer so
    // painting a frame doesn't schedule a second render of all the controls.
    if (publishOnDraw) setSample({ stream: currentStream.current, hz: meter.current.rate(now) });
  }, [publishOnDraw]);
  return { hz: enabled && sample.stream === streamKey ? sample.hz : 0, frameDisplayed };
}
