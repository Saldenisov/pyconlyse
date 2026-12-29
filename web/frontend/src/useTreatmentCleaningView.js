import { useEffect, useReducer, useRef, useState } from 'react';
import { fetchCleaningView } from './api/treatmentClient';

// Match TreatmentCleaning._resolve_active_path, including the first assigned file.
function sourceKey(sessionId, session) {
  const paths = session?.paths || {};
  const active = session?.active_data_type;
  const role = paths[active] ? active : Object.keys(paths).find(name => paths[name]);
  return role ? JSON.stringify([sessionId, role, paths[role], session.path_sources?.[role]]) : '';
}

export function useTreatmentCleaningView(sessionId, activeTab, session) {
  const key = activeTab === 'cleaning' ? sourceKey(sessionId, session) : '';
  const [revision, refresh] = useReducer(value => value + 1, 0);
  const [response, setResponse] = useState(null);
  const supplied = useRef(null);

  // Analyze, restore and reset can already include the computed preview.
  // Saving in place also changes the data even when the path stays the same.
  function applyCleaningResult(payload) {
    supplied.current = payload.cleaning_view ? {
      key: sourceKey(sessionId, payload.session || session),
      view: payload.cleaning_view,
    } : null;
    refresh();
  }

  useEffect(() => {
    const ready = supplied.current;
    supplied.current = null;
    if (!key) {
      setResponse(null);
      return;
    }
    if (ready?.key === key) {
      setResponse({ key, revision, view: ready.view });
      return;
    }
    let cancelled = false;
    async function read() {
      if (cancelled) return;
      let view = null;
      try {
        const payload = await fetchCleaningView(sessionId);
        view = payload.cleaning_view;
      } catch {
        // Leave the preview empty when the selected source is unavailable.
      }
      if (!cancelled) setResponse({ key, revision, view });
    }
    // A discarded render (including StrictMode's first mount) needs no request.
    Promise.resolve().then(read);
    return () => { cancelled = true; };
  }, [key, revision, sessionId]);

  const current = response?.key === key && response.revision === revision;
  return {
    cleaningView: current ? response.view : null,
    isCleaningViewLoading: Boolean(key) && !current,
    applyCleaningResult,
  };
}
