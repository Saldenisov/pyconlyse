import { useEffect, useState } from 'react';
import { fetchWithHardwareApproval } from '../api/csrfRequest';

const API = '/api/pump-probe-vd2/dg645/output';

async function readOutput(response) {
  const result = await response.json();
  if (!response.ok || result.success !== true) {
    throw new Error(result.error || 'DG645 Output is unavailable');
  }
  return result;
}

export default function VD2Dg645Output({ compact = false, disabled, enableBlocked,
  onBurst, burstMode, burstEnableBlocked, burstBlocked }) {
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
    try {
      if (await onBurst(enabled)) setOutput(current => ({ ...current, burst_enabled: enabled }));
    } finally {
      setPending(false);
    }
  };

  const enabled = output?.enabled;
  const burst = output?.burst_enabled;
  const locked = disabled || pending || typeof enabled !== 'boolean';
  const activeSource = output?.trigger_source?.startsWith('Ext.')
    ? output.trigger_source : Number.isFinite(output?.rate_hz) ? `${output.rate_hz} Hz` : '';
  const status = pending ? 'Applying…' : !output ? 'Unavailable'
    : enabled === true ? (activeSource ? `On · ${activeSource}` : 'On')
    : enabled === false ? 'Standby' : 'Other trigger mode';

  return <div className="vd2-dg645-output" role="group" aria-label="DG645 Output">
    {compact ? (
      <button type="button" className={`vd2-device-toggle vd2-output-toggle${enabled === true ? ' is-active' : ''}`}
        aria-label="DG645 Output" aria-pressed={typeof enabled === 'boolean' ? enabled : undefined}
        title={`DG645 Output · ${status}`} disabled={locked || (enableBlocked && !enabled)}
        onClick={() => toggle(!enabled)}>
        {onBurst ? 'DG645' : <svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true" fill="none"
          stroke="currentColor" strokeWidth="2" strokeLinecap="round">
          <path d="M12 3v9m-4.9-6.2a8 8 0 1 0 9.8 0" />
        </svg>}
      </button>
    ) : <>
      <span>DG645 Output</span>
      <button type="button" aria-pressed={enabled === true}
        disabled={locked || enableBlocked || enabled === true} onClick={() => toggle(true)}>On</button>
      <button type="button" aria-pressed={enabled === false}
        disabled={locked || enabled === false} onClick={() => toggle(false)}>Off</button>
      <output aria-live="polite">{status}</output>
    </>}
    {onBurst && <button type="button"
      className={'vd2-device-toggle vd2-output-toggle' + (burst === true ? ' is-active' : '')}
      aria-label="Burst" aria-pressed={typeof burst === 'boolean' ? burst : undefined}
      disabled={disabled || pending || burstBlocked || typeof burst !== 'boolean' || (!burst && burstEnableBlocked)}
      title={burst ? 'Burst on' : burstEnableBlocked ? 'Start Alignment Live to enable Burst' : 'Burst off'}
      onClick={() => toggleBurst(!burst)}>Burst</button>}
    {error && <small role="alert">{error}</small>}
  </div>;
}
