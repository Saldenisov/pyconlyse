import { useEffect, useMemo, useRef, useState } from 'react';
import { pumpProbeRequest } from './shared';
import { referencePair } from './ReferenceQuality';
import { qualityThreshold } from './QualityFilterControls';
import { displayOd, summarizeOd } from './alignmentOdData';

const STORAGE_KEY = 'pyconlyse:v0:alignment:od-average';
export const MAX_ALIGNMENT_OD_CYCLES = 100;
const MAX_PENDING_CYCLES = 24;
const MAX_SAMPLE_AGE_MS = 3000;

function validAverage(count) {
  return Number.isInteger(count) && count >= 1 && count <= MAX_ALIGNMENT_OD_CYCLES;
}

function readAverage() {
  try {
    const count = Number(window.localStorage.getItem(STORAGE_KEY));
    if (validAverage(count)) return count;
  } catch {
    // The control also works when browser storage is unavailable.
  }
  return 1;
}

function sameSeries(previous, frame, scope, wavelengths) {
  return previous && frame >= previous.frame && scope === previous.scope && Array.isArray(wavelengths)
    && wavelengths.length === previous.wavelengths.length
    && wavelengths.every((value, index) => value === previous.wavelengths[index]);
}

export default function useAlignmentOdAverage(state, quality, alignmentActive) {
  const [count, setCount] = useState(readAverage);
  const [history, setHistory] = useState(null);
  const [qualityStatus, setQualityStatus] = useState(null);
  const enqueue = useRef(null);
  const live = state?.control_mode === 'tango' && state.real_time && !state.running;
  const filtering = alignmentActive && quality.enabled;
  const limit = filtering ? qualityThreshold(quality) : null;
  const archive = quality.archive && state?.live_quality_archive_supported === true;
  const frame = state?.spectrometer_frames;
  const epoch = state?.live_quality_cycle?.split(':')[0] || '';
  // An invalid camera read leaves the current acquisition epoch unchanged.
  const epochRef = useRef(epoch);
  if (epoch) epochRef.current = epoch;
  const scope = JSON.stringify([epochRef.current, state?.hardware_config?.andor_device, state?.faraday_closed]);
  const rule = JSON.stringify([scope, limit, Boolean(archive)]);

  useEffect(() => {
    setQualityStatus(null);
    if (!live || !filtering || limit === null) return undefined;
    const queue = [];
    let lastQueued = -1;
    let busy = false;
    let stopped = false;
    let request;

    const next = async () => {
      if (stopped || busy || queue.length === 0) return;
      busy = true;
      const snapshot = queue.shift();
      request = new AbortController();
      const timeout = window.setTimeout(() => request.abort(), 5000);
      try {
        const body = snapshot.id ? { cycle: snapshot.id, max_mod: limit, archive }
          : { wavelengths: snapshot.wavelengths, without_electrons: snapshot.pair.without_electrons,
            with_electrons: snapshot.pair.with_electrons, method: 'xgboost',
            phase_classifier_version: snapshot.pair.phase_classifier_version };
        const path = snapshot.id ? '/quality/live-cycle' : '/quality/predict';
        const result = await pumpProbeRequest(path, { method: 'POST', signal: request.signal, body: JSON.stringify(body) });
        if (stopped) return;
        const score = result.predicted_noise_mod;
        if (!Number.isFinite(score) || score < 0) {
          setQualityStatus(result.archive_error || result.reason || 'No valid XGBoost prediction');
          return;
        }
        const accepted = score <= limit;
        setHistory(previous => {
          if (!sameSeries(previous, previous?.frame, snapshot.scope, snapshot.wavelengths)) return previous;
          return { ...previous, entries: previous.entries.map(entry => entry.frame === snapshot.frame
            ? { ...entry, verdict: { limit, accepted } } : entry) };
        });
        setQualityStatus(result.archive_error ? `Archive: ${result.archive_error}`
          : `Quality ${accepted ? 'accepted' : 'rejected'} · ${score.toFixed(2)} / ${limit} mOD${result.archived ? ' · Archived' : ''}`);
      } catch (error) {
        if (!stopped) setQualityStatus(error.name === 'AbortError' ? 'Quality check timed out' : error.message);
      } finally {
        window.clearTimeout(timeout);
        busy = false;
        next();
      }
    };
    enqueue.current = snapshot => {
      if (snapshot.frame <= lastQueued) return;
      const pair = snapshot.id ? null : referencePair(snapshot.wavelengths, snapshot.spectra);
      if (!snapshot.id && !pair) return;
      lastQueued = snapshot.frame;
      if (queue.length === MAX_PENDING_CYCLES) {
        queue.shift();
        setQualityStatus('Quality backlog · skipped a cycle');
      }
      queue.push({ ...snapshot, pair });
      next();
    };
    return () => {
      stopped = true;
      queue.length = 0;
      request?.abort();
      enqueue.current = null;
    };
  }, [live, filtering, limit, rule, archive]);

  useEffect(() => {
    if (!live || !Number.isSafeInteger(frame) || frame < 1) {
      setHistory(null);
      return;
    }
    const { wavelengths, spectra } = state;
    const row = !state.andor_error && spectra?.background_available
      ? displayOd(wavelengths, state.live_od, spectra) : null;
    const receivedAt = Date.now();
    setHistory(previous => {
      const continuous = sameSeries(previous, frame, scope, wavelengths);
      if (continuous && (frame === previous.frame || !row)) return previous;
      if (!row) return null;
      const entries = continuous ? previous.entries : [];
      return { frame, scope, wavelengths, receivedAt,
        entries: [...entries.slice(1 - MAX_ALIGNMENT_OD_CYCLES), { frame, row }] };
    });
    if (!state.andor_error && spectra?.background_available && Array.isArray(wavelengths)) {
      enqueue.current?.({ id: state.live_quality_cycle, frame, wavelengths, spectra, scope });
    }
  }, [state, live, frame, scope, rule]);

  const updateCount = (value) => {
    if (!validAverage(value)) return;
    setCount(value);
    try {
      window.localStorage.setItem(STORAGE_KEY, String(value));
    } catch {
      // The selected count still applies to this page.
    }
  };

  const fresh = live && sameSeries(history, frame, scope, state.wavelengths)
    && Date.now() - history.receivedAt <= MAX_SAMPLE_AGE_MS;
  const summary = useMemo(() => {
    if (!fresh) return {};
    const entries = history.entries;
    const raw = entries.slice(-count);
    const scored = filtering ? entries.filter(entry => entry.verdict?.limit === limit) : [];
    const accepted = scored.filter(entry => entry.verdict.accepted);
    const shown = filtering ? accepted.slice(-count) : raw;
    return {
      row: summarizeOd(shown, history.wavelengths.length)?.mean,
      raw: filtering ? summarizeOd(raw, history.wavelengths.length) : null,
      wavelengths: history.wavelengths,
      samples: shown.length,
      accepted: accepted.length,
      evaluated: scored.length,
    };
  }, [fresh, history, count, filtering, limit]);

  return {
    ...summary, count, updateCount, filtering,
    qualityStatus: !filtering ? null : limit === null ? 'Enter a valid quality threshold'
      : qualityStatus || 'Waiting for pulse quality',
  };
}
