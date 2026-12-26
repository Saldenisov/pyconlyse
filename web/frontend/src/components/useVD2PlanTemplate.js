import { useState } from 'react';
import { layoutKey, sampleType } from './vd2SamplePositions';
import { validBruitFrames, validGain } from './vd2PlanRunner';
import { flashSweeps } from './vd2PlanReference';

// Persist only the operator's recipe. Voices, metadata and positions are read
// from the current holder before execution. Jobs and authorizations never resume.
function template(value) {
  const {key, source, sharedFrames, cherenkov, signature} = value;
  const rows = value.rows.map(({index, name, kind, mm, path, count, gain, automatic, bruitFrames, sweep}) =>
    ({index, name, kind, mm, path, count, gain, automatic, bruitFrames, sweep}));
  return {key, source, sharedFrames, cherenkov, signature, rows};
}

function validTemplate(plan, key, mode) {
  const validCount = n => typeof n === 'string' && /^[1-9]\d*$/.test(n)
    && Number(n) <= (mode === 'fluorescence' ? 65535 : 10000);
  return plan?.key === key && typeof plan.signature === 'string' && typeof plan.cherenkov === 'boolean'
    && ['shared','individual','reuse'].includes(plan.source)
    && (plan.source !== 'shared' || validBruitFrames(plan.sharedFrames, mode))
    && Array.isArray(plan.rows) && plan.rows.length > 0 && plan.rows.every(r =>
      Number.isInteger(r?.index) && r.index >= 0 && typeof r.name === 'string' && sampleType(r.kind)
      && Number.isFinite(r.mm) && typeof r.path === 'string' && validCount(r.count)
      && typeof r.automatic === 'boolean' && (r.sweep == null || flashSweeps.includes(r.sweep))
      && (plan.cherenkov && r.automatic ? mode !== 'fluorescence' : validGain(r.gain, 63))
      && (plan.source !== 'individual' || validBruitFrames(r.bruitFrames ?? plan.sharedFrames, mode)));
}

function read(scope, key, mode) {
  if (!scope) return {scope};
  try {
    const raw = localStorage.getItem(scope);
    if (raw === null) return {scope};
    const value = JSON.parse(raw);
    if (validTemplate(value, key, mode)) return {scope, plan:template(value)};
    return {scope, error:'Saved plan is invalid. Review Plan Measurement.'};
  } catch {
    return {scope, error:'Cannot load the saved plan. Check browser storage.'};
  }
}

export default function useVD2PlanTemplate(map, mode) {
  const key = map?.account?.username && map.folder?.trim() ? layoutKey(map.account.username, map.folder) : '';
  const scope = key && 'pyconlyse.vd2.plan.v1.' + mode + '.' + key;
  const [stored, setStored] = useState(() => read(scope, key, mode));
  // Do not display or offer a previous operator's template during a scope change.
  if (stored.scope !== scope) setStored(read(scope, key, mode));
  function save(value) {
    if (!scope || (value && !validTemplate(value, key, mode))) {
      throw new Error('Review the project, samples and plan settings before saving.');
    }
    const plan = value && template(value);
    try {
      if (plan) localStorage.setItem(scope, JSON.stringify(plan));
      else localStorage.removeItem(scope);
    } catch {
      throw new Error('Could not update the plan. Check browser storage and try again.');
    }
    setStored({scope, plan});
  }
  return {...stored, save};
}
