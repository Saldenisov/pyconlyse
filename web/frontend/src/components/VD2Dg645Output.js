import { useEffect, useState } from 'react';
import { createPortal } from 'react-dom';
import { fetchWithHardwareApproval } from '../api/csrfRequest';
import { DeskIcon } from './VD2DeskGraphics';

const API = '/api/pump-probe-vd2/dg645/output';
const SOURCES = [['Internal', 'Internal'], ['Ext. rising', 'External rising'], ['Ext. falling', 'External falling']];

async function readOutput(response) {
  const result = await response.json();
  if (!response.ok || result.success !== true) {
    throw new Error(result.error || 'DG645 Output is unavailable');
  }
  return result;
}

export default function VD2Dg645Output({ compact = false, disabled, enableBlocked,
  onBurst, burstMode, burstEnableBlocked, burstBlocked, allowIdleBurst, lamp, onTriggerSource, renderLayout, secondaryTarget, outputLast = false }) {
  const [output, setOutput] = useState(null);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    if (pending) return undefined;
    const controller = new AbortController();
    let timer;
    const refresh = async () => {
      try {
        const result = await readOutput(await fetch(API, { signal: controller.signal, cache: 'no-store' }));
        if (!controller.signal.aborted) setOutput(result);
      } catch {
        if (!controller.signal.aborted) setOutput(null);
      } finally {
        if (!controller.signal.aborted) timer = window.setTimeout(refresh, 4000);
      }
    };
    refresh();
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [pending, burstMode]);

  const toggle = async enabled => {
    setPending(true);
    setError('');
    try {
      const response = await fetchWithHardwareApproval(API, {
        method: 'POST', credentials: 'include', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ enabled }),
      });
      const result = await readOutput(response);
      if (result.enabled !== enabled) throw new Error('DG645 did not confirm Output');
      setOutput(result);
    } catch (cause) {
      setOutput(null);
      setError(cause.message);
    } finally {
      setPending(false);
    }
  };

  const toggleBurst = async enabled => {
    setPending(true);
    setError('');
    try {
      if (await onBurst(enabled)) setOutput(current => ({ ...current, burst_enabled: enabled }));
    } finally {
      setPending(false);
    }
  };

  const selectTriggerSource = async source => {
    setPending(true);
    setError('');
    try {
      if (await onTriggerSource(source)) setOutput(current => ({
        ...current, selected_trigger_source: source,
        trigger_source: current.enabled ? source : current.trigger_source,
      }));
    } finally {
      setPending(false);
    }
  };

  const enabled = output?.enabled;
  const burst = output?.burst_enabled;
  const locked = disabled || pending || typeof enabled !== 'boolean';
  const selectedSource = output?.selected_trigger_source;
  const activeSource = SOURCES.find(([source]) => source === output?.trigger_source)?.[1];
  const burstBlockReason = (!(allowIdleBurst && selectedSource) && burstEnableBlocked)
    || ((selectedSource ?? output?.trigger_source) === 'Internal' ? 'Select an external trigger for Burst' : '');
  const status = pending ? 'Applying…' : !output ? 'Unavailable'
    : enabled === true ? ['On', activeSource, Number.isFinite(output.rate_hz) ? `${output.rate_hz} Hz` : ''].filter(Boolean).join(' · ')
    : enabled === false ? 'Off · Standby' : 'Other trigger mode';

  const triggerSource = onTriggerSource && (
    <select data-help="Choose the DG645 trigger source. Internal triggering is unavailable while Burst is active."
      id="vd2-dg645-trigger-source" value={selectedSource ?? (activeSource ? output.trigger_source : '')}
      disabled={locked || enableBlocked || !selectedSource} onChange={event => selectTriggerSource(event.target.value)}>
      <option value="" disabled>Unavailable</option>
      {SOURCES.map(([value, name]) => <option key={value} value={value}
        disabled={value === 'Internal' && burst}>{name}</option>)}
    </select>
  );
  const outputButton = <button type="button" className={`vd2-device-toggle vd2-output-toggle${compact ? '' : ' vd2-labeled-toggle'}${enabled === true ? ' is-active' : ''}`}
        aria-label="DG645 Output" aria-pressed={typeof enabled === 'boolean' ? enabled : undefined}
        title={`DG645 Output · ${status}`} disabled={locked || (enableBlocked && !enabled)}
        onClick={() => toggle(!enabled)}>
        {onBurst || !compact ? <><DeskIcon name="pulse" size={15} />DG645</> : <svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true" fill="none"
          stroke="currentColor" strokeWidth="2" strokeLinecap="round">
          <path d="M12 3v9m-4.9-6.2a8 8 0 1 0 9.8 0" />
        </svg>}
    </button>;
  const switches = (secondary = false) => <div className="vd2-dg645-output" role="group" aria-label="DG645 Output">
    {!secondary && !renderLayout && triggerSource && <label className="vd2-dg645-source">
      <span>Trigger source</span>{triggerSource}
    </label>}
    {!outputLast && outputButton}
    {!secondary && lamp}
    {onBurst && <button type="button"
      className={'vd2-device-toggle vd2-output-toggle vd2-labeled-toggle' + (burst === true ? ' is-active' : '')}
      aria-label="Burst" aria-pressed={typeof burst === 'boolean' ? burst : undefined}
      disabled={disabled || pending || burstBlocked || typeof burst !== 'boolean' || (!burst && Boolean(burstBlockReason))}
      title={burst ? enabled ? 'Burst on' : 'Burst armed · DG645 Output off' : burstBlockReason || 'Burst off'}
      onClick={() => toggleBurst(!burst)}>Burst</button>}
    {outputLast && outputButton}
    {error && <small role="alert">{error}</small>}
  </div>;
  return renderLayout ? renderLayout(switches(), triggerSource) : <>
    {switches()}
    {secondaryTarget && createPortal(switches(true), secondaryTarget)}
  </>;
}
