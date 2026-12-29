import { useCallback, useEffect, useSyncExternalStore } from 'react';
import { startPreviewPolling } from './vd2PreviewPolling';

function subscribeVisibility(notify) {
  document.addEventListener('visibilitychange', notify);
  return () => document.removeEventListener('visibilitychange', notify);
}

const visible = () => !document.hidden;

// Only schedule display reads here. Protocol progress, device state and
// recording have separate lifetimes. Alignment search consumes live frames.
export default function useVd2PreviewSchedule({
  tab, allowed, polling, period, direct, odView, alignmentRunning, loadPreview, controller, setClock,
}) {
  const pageVisible = useSyncExternalStore(subscribeVisibility, visible);
  const active = pageVisible || (tab === 'alignment' && alignmentRunning);
  // Requests rotate while polling. Cleanup must cancel the current request,
  // even when it started after this effect was mounted.
  const abortRead = useCallback(() => controller.current?.abort(), [controller]);
  useEffect(() => {
    if (!active || !allowed) return undefined;
    if (!polling) {
      loadPreview();
      return undefined;
    }
    const stop = startPreviewPolling(loadPreview, period, direct, { paceCamera: direct && !odView });
    return () => {
      stop();
      abortRead();
    };
  }, [tab, active, allowed, polling, period, direct, odView, loadPreview, abortRead]);

  useEffect(() => {
    if (!active) return undefined;
    // A cached image must immediately reflect its actual age after a pause.
    setClock(performance.now());
    const timer = window.setInterval(() => setClock(performance.now()), 500);
    return () => window.clearInterval(timer);
  }, [active, setClock]);

  useEffect(() => abortRead, [abortRead]);
  return active;
}
