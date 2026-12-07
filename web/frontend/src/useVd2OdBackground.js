import { useCallback, useEffect, useRef, useState } from 'react';
import { API_BASE, fetchVd2 } from './PumpProbeVD2.API_BASE';

export default function useVd2OdBackground(enabled, info) {
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');
  const [replace, setReplace] = useState(false);
  const active = useRef(false);
  const attempted = useRef(null);
  const key = info?.key;
  const capture = useCallback(async (action, lightBlocked = false, force = false) => {
    if (!key || active.current) return;
    active.current = true;
    setPending(true);
    setError('');
    try {
      const response = await fetchVd2(API_BASE + '/live/od-background', {
        method: 'POST', credentials: 'include', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action, key, light_blocked: lightBlocked, replace: force }),
      });
      const result = await response.json();
      if (!response.ok || !result.success) throw new Error(result.error || 'Unable to measure background');
      setReplace(false);
    } catch (failure) {
      setError(failure.message);
    } finally {
      active.current = false;
      setPending(false);
    }
  }, [key]);

  useEffect(() => {
    if (enabled && info?.status === 'measure_flash' && key && attempted.current !== key) {
      attempted.current = key;
      capture('measure');
    }
  }, [enabled, info?.status, key, capture]);

  return {
    pending, error, canMeasure: Boolean(info?.can_measure),
    stage: replace && info?.can_measure ? 'block_light' : info?.status,
    confirmDark: () => capture('measure', true, replace),
    confirmLight: () => capture('resume'),
    retry: () => capture('measure'),
    remeasure: () => info.flash ? capture('measure', false, true) : setReplace(true),
  };
}
