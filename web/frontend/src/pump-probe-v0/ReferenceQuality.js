import React, { useEffect, useRef, useState } from 'react';
import { pumpProbeRequest } from './shared';
import './ReferenceQuality.css';

export function referencePair(wavelengths, spectra) {
  if (!spectra?.background_available || !wavelengths?.length) return null;
  const { background, signal, reference } = spectra;
  if ([background, signal, reference].some(track => track?.length !== wavelengths.length)) return null;
  const subtract = track => track.map((value, index) => (
    Number.isFinite(value) && Number.isFinite(background[index]) ? value - background[index] : null
  ));
  return { wavelengths, background, without_electrons: subtract(reference), with_electrons: subtract(signal),
    phase_classifier_version: spectra.phase_classifier_version };
}

export function cosineDistance(pair, low, high) {
  if (!pair || !Number.isFinite(low) || !Number.isFinite(high) || low >= high) return null;
  const { wavelengths, background, without_electrons: off, with_electrons: on } = pair;
  const indices = [];
  let dark = 0;
  let offTotal = 0;
  let onTotal = 0;
  let offSquares = 0;
  let onSquares = 0;
  wavelengths.forEach((nm, index) => {
    if (!Number.isFinite(nm) || nm < low || nm > high || !Number.isFinite(off[index]) || !Number.isFinite(on[index])) return;
    dark += Math.max(background[index], 0);
    offTotal += off[index];
    onTotal += on[index];
    if (off[index] <= 0 || on[index] <= 0) return;
    indices.push(index);
    offSquares += off[index] ** 2;
    onSquares += on[index] ** 2;
  });
  if (indices.length < 3 || Math.min(offTotal, onTotal) <= dark) return null;
  const offNorm = Math.sqrt(offSquares);
  const onNorm = Math.sqrt(onSquares);
  // Half the squared distance between unit vectors equals 1 minus their cosine.
  return indices.reduce((sum, index) => sum + (off[index] / offNorm - on[index] / onNorm) ** 2, 0) / 2;
}

function useModelPrediction(method, pair) {
  const latest = useRef(pair);
  const [prediction, setPrediction] = useState(null);
  useEffect(() => { latest.current = pair; }, [pair]);

  useEffect(() => {
    setPrediction(null);
    if (!method) return undefined;
    const lifetime = new AbortController();
    let timer;
    let lastBody;
    let request;
    let timeout;

    const predict = async () => {
      try {
        const { wavelengths, without_electrons, with_electrons, phase_classifier_version } = latest.current || {};
        if (!wavelengths) return;
        const body = JSON.stringify({ wavelengths, without_electrons, with_electrons, phase_classifier_version, method });
        if (body === lastBody) return;
        lastBody = body;
        request = new AbortController();
        timeout = window.setTimeout(() => request.abort(), 5000);
        const result = await pumpProbeRequest('/quality/predict', { method: 'POST', body, signal: request.signal });
        const value = method === 'logistic' ? result.probability : result.predicted_noise_mod;
        if (!Number.isFinite(value)) throw new Error('No valid quality prediction');
        if (!lifetime.signal.aborted) setPrediction({ method, value,
          target: result.target_mod, cutoff: result.accept_probability });
      } catch (error) {
        if (!lifetime.signal.aborted) setPrediction({ method,
          error: error.name === 'AbortError' ? 'Quality model request timed out' : error.message });
      } finally {
        window.clearTimeout(timeout);
        if (!lifetime.signal.aborted) timer = window.setTimeout(predict, 1000);
      }
    };
    predict();
    return () => {
      lifetime.abort();
      request?.abort();
      window.clearTimeout(timer);
      window.clearTimeout(timeout);
    };
  }, [method]);

  return prediction?.method === method ? prediction : null;
}

export default function ReferenceQuality({ open, wavelengths, spectra }) {
  const [mode, setMode] = useState('cosine');
  const [low, setLow] = useState('380');
  const [high, setHigh] = useState('700');
  const [cosineLimit, setCosineLimit] = useState('0.00000425');
  const [modelLimit, setModelLimit] = useState('5');
  const [probabilityLimit, setProbabilityLimit] = useState('');
  const pair = open ? referencePair(wavelengths, spectra) : null;
  const isModel = mode !== 'cosine';
  const isLogistic = mode === 'logistic';
  const enoughModelLight = isModel && cosineDistance(pair, 380, 700) !== null;
  const prediction = useModelPrediction(open && enoughModelLight ? mode : null, enoughModelLight ? pair : null);
  const score = isModel ? prediction?.value : cosineDistance(pair, Number(low), Number(high));
  const limit = isModel ? modelLimit : cosineLimit;
  const cutoff = isLogistic
    ? (probabilityLimit.trim() === '' ? prediction?.cutoff : Number(probabilityLimit) / 100)
    : (limit.trim() === '' ? NaN : Number(limit));
  const validLimit = isLogistic && probabilityLimit.trim() === ''
    ? true : Number.isFinite(cutoff) && cutoff >= 0 && (!isLogistic || cutoff <= 1);
  const validBand = low.trim() && high.trim() && Number(low) < Number(high);
  const stable = Number.isFinite(score) && Number.isFinite(cutoff) && validLimit
    ? (isLogistic ? score >= cutoff : score <= cutoff) : null;

  let status = 'Waiting for a complete measured reference pair';
  if (pair) {
    if (!isModel && !validBand) status = 'Enter a valid wavelength range';
    else if (!validLimit) status = 'Enter a valid quality threshold';
    else if (isModel && enoughModelLight) status = prediction?.error || 'Waiting for the quality model';
    else status = 'Insufficient light in the selected range';
    if (stable !== null && (!isModel || enoughModelLight)) {
      const measurement = isLogistic ? `${(100 * score).toFixed(0)}% for SD ≤ ${prediction.target} mOD`
        : (isModel ? `${score.toFixed(2)} mOD predicted SD` : score.toExponential(2));
      status = `${stable ? 'Pass' : 'Fail'} · ${measurement}`;
    }
  }

  return <div hidden={!open}>
    <div className="pp-reference-quality">
      <label>Method <select data-help="Choose the criterion for rejecting noisy pulses." value={mode} onChange={(event) => setMode(event.target.value)}>
        <option value="cosine">Cosine distance</option><option value="logistic">Logistic</option>
        <option value="xgboost">XGBoost</option>
      </select></label>
      {isLogistic ? <label>Min probability (%)
        <input data-help="Minimum accepted probability in percent for the logistic model."
          type="number" min="0" max="100" step="1" value={probabilityLimit}
          placeholder={Number.isFinite(prediction?.cutoff) ? (100 * prediction.cutoff).toFixed(0) : 'Auto'}
          onChange={(event) => setProbabilityLimit(event.target.value)} />
      </label> : isModel ? <label>Max predicted SD (mOD)
        <input data-help="Reject pulses with a predicted standard deviation above this value in mOD."
          type="number" min="0" step="0.1" value={modelLimit} onChange={(event) => setModelLimit(event.target.value)} />
      </label> : <>
        <label>From (nm)<input data-help="Lower wavelength of the band used to compare reference spectra."
          type="number" value={low} onChange={(event) => setLow(event.target.value)} /></label>
        <label>To (nm)<input data-help="Upper wavelength of the band used to compare reference spectra."
          type="number" value={high} onChange={(event) => setHigh(event.target.value)} /></label>
        <label>Max distance<input data-help="Maximum allowed cosine distance between reference spectra."
          type="number" min="0" step="0.000001" value={cosineLimit}
          onChange={(event) => setCosineLimit(event.target.value)} /></label>
      </>}
      <output role="status" className={pair && stable !== null && (isModel ? enoughModelLight : validBand)
        ? (stable ? 'is-pass' : 'is-fail') : ''}>{status}</output>
    </div>
  </div>;
}
