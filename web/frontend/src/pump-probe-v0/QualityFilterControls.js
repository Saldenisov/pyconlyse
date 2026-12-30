import React from 'react';
import './ReferenceQuality.css';

export function qualityThreshold(settings) {
  const limit = settings.maxMod.trim() === '' ? NaN : Number(settings.maxMod);
  return Number.isFinite(limit) && limit > 0 && limit <= 1000 ? limit : null;
}

export default function QualityFilterControls({ settings, onChange, disabled = false, available, compact = false, archiveAvailable = false }) {
  const unavailable = 'Quality filtering requires the updated Web backend';
  if (compact) {
    const locked = disabled || !available;
    const toggle = () => {
      if (!locked) onChange({ ...settings, enabled: !settings.enabled });
    };
    const hint = !available ? unavailable : locked ? 'XGBoost is locked during acquisition or while disconnected.'
      : `Right-click to ${settings.enabled ? 'disable' : 'enable'} XGBoost pulse filtering. Maximum predicted SD in mOD. Keyboard: Enter or Space.`;
    return <div className="pp-reference-quality pp-quality-filter pp-quality-filter-inline">
      <div className="pp-od-threshold" data-active={settings.enabled && !locked} title={hint}
        onContextMenu={event => { event.preventDefault(); toggle(); }}>
        <button type="button" aria-label="XGBoost pulse filtering" aria-pressed={settings.enabled} disabled={locked}
          title={hint} onClick={event => { if (event.detail === 0) toggle(); }}>
          <span>Predicted </span>SD
        </button>
        <input aria-label="Max predicted SD (mOD)" type="number" min="0.01" max="1000" step="0.1"
          value={settings.maxMod} disabled={locked || !settings.enabled}
          onChange={event => onChange({ ...settings, maxMod: event.target.value })} />
        mOD
      </div>
      <label className="pp-quality-toggle" title={archiveAvailable ? 'Save selected and rejected raw cycles'
        : 'Archiving requires the updated Web backend'}>
        <input type="checkbox" checked={settings.archive} disabled={locked || !settings.enabled || !archiveAvailable}
          onChange={event => onChange({ ...settings, archive: event.target.checked })} />Archive
      </label>
    </div>;
  }
  return <div className="pp-reference-quality pp-quality-filter">
    <label className="pp-quality-toggle" data-help={available
      ? 'Use XGBoost to reject pulses whose predicted standard deviation exceeds the selected limit.' : unavailable}>
      <input type="checkbox" checked={settings.enabled} disabled={disabled}
      onChange={event => onChange({ ...settings, enabled: event.target.checked })} />Filter pulses (XGBoost)</label>
    <label data-help={!available ? unavailable : settings.enabled
      ? 'Maximum predicted standard deviation in mOD. Lower limits reject more pulses.'
      : 'Enable Filter pulses to change the predicted standard deviation limit.'}>
      Max predicted SD (mOD)<input type="number" min="0.01" max="1000" step="0.1"
      value={settings.maxMod} disabled={disabled || !settings.enabled}
      onChange={event => onChange({ ...settings, maxMod: event.target.value })} /></label>
    {!available && <small>Waiting for Web update</small>}
  </div>;
}
