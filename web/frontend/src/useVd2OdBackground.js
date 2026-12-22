import { useCallback, useEffect, useRef, useState } from 'react';
import { API_BASE, fetchVd2 } from './PumpProbeVD2.API_BASE';

export default function useVd2OdBackground(enabled, info) {
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');
  const [replace, setReplace] = useState(false);
  const [pauseKey, setPauseKey] = useState(null);
  const active = useRef(false);
  const attempted = useRef(null);
  const key = info?.key;
  const confirmSupported = info?.supports_flash_pause_confirmation;
  const capture = useCallback(async (action, lightBlocked = false, force = false, allowPause = false) => {
    if (!key || active.current) return;
    active.current = true;
    setPending(true);
    setError('');
    try {
      const response = await fetchVd2(API_BASE + '/live/od-background', {
        method: 'POST', credentials: 'include', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action, key, light_blocked: lightBlocked, replace: force,
          ...(allowPause && confirmSupported ? { allow_flash_pause: true } : {}) }),
      });
      const result = await response.json();
      if (result.code === 'FLASH_PAUSE_REQUIRED') { setPauseKey(key); return; }
      if (!response.ok || !result.success) throw new Error(result.error || 'Unable to measure background');
      setReplace(false);
      setPauseKey(null);
    } catch (failure) {
      setError(failure.message);
    } finally {
      active.current = false;
      setPending(false);
    }
  }, [key, confirmSupported]);

  useEffect(() => {
    if (!enabled || info?.status !== 'measure_flash' || !key || attempted.current === key) return;
    // One cached Web status per new background. Never interrupt an active
    // manual lamp just because an OD view was opened or its settings changed.
    const request = new AbortController();
    const check = async () => {
      let blocked = false;
      try {
        const response = await fetch(API_BASE + '/flash-lamp', { signal: request.signal, cache: 'no-store' });
        const state = await response.json();
        blocked = response.ok && state.success && state.relay_requested === false && !state.error && !state.managed;
      } catch { /* Unknown status also needs explicit confirmation. */ }
      if (request.signal.aborted) return;
      attempted.current = key;
      if (blocked) capture('measure');
      else setPauseKey(key);
    };
    check();
    return () => request.abort();
  }, [enabled, info?.status, key, capture]);

  return {
    pending, error, canMeasure: Boolean(info?.can_measure),
    stage: replace && info?.can_measure ? 'block_light'
      : info?.status === 'measure_flash' && key && key === pauseKey ? 'pause_flash' : info?.status,
    confirmDark: () => capture('measure', true, replace),
    confirmLight: () => capture('resume'),
    retry: () => capture('measure', false, false, true),
    remeasure: () => info.flash ? capture('measure', false, true, true) : setReplace(true),
  };
}
