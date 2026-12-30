import { useContext, useEffect, useState } from 'react';
import { VD2WorkspaceContext } from './VD2OperatorWorkspace';
import { fetchWithHardwareApproval } from '../api/csrfRequest';

const API = '/api/pump-probe-vd2/flash-lamp';

async function readLamp(response) {
  const result = await response.json();
  if (!response.ok || result.success !== true) throw new Error(result.error || 'Flash lamp control unavailable');
  return result;
}

export default function VD2FlashLamp({ continuous = false, keepBulb = false, ...props }) {
  if (continuous) return keepBulb ? <VD2FlashLampControl {...props} continuous />
    : <span className="vd2-status">Continuous lamp</span>;
  return <VD2FlashLampControl {...props} />;
}

function VD2FlashLampControl({ compact = false, disabled, enableBlocked, continuous = false, continuousReason }) {
  const desk = useContext(VD2WorkspaceContext);
  const [lamp, setLamp] = useState(null);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    if (pending || continuous) return undefined;
    const controller = new AbortController();
    let timer;
    async function refresh() {
      try {
        const result = await readLamp(await fetch(API, { signal: controller.signal, cache: 'no-store' }));
        if (!controller.signal.aborted) setLamp(result);
      } catch {
        if (!controller.signal.aborted) setLamp(null);
      } finally {
        if (!controller.signal.aborted) timer = window.setTimeout(refresh, 1000);
      }
    }
    refresh();
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [pending, continuous]);

  async function toggle(enabled) {
    setPending(true);
    setError('');
    try {
      const response = await fetchWithHardwareApproval(API, {
        method: 'POST', credentials: 'include', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ enabled }),
      });
      setLamp(await readLamp(response));
    } catch (cause) {
      setLamp(null);
      setError(cause.message);
    } finally {
      setPending(false);
    }
  }

  const active = !continuous && lamp?.relay_requested === true;
  const monitorOnly = lamp?.simmer_source === 'A0_MONITOR';
  const locked = disabled || pending || !lamp?.configured || lamp.managed || (monitorOnly && !active);
  const status = pending ? 'Applying…' : !lamp ? 'Unavailable' : !lamp.configured ? 'Flash gate not configured'
    : lamp.managed ? (active ? 'Flash permit on · Acquisition' : 'Acquisition controls lamp')
    : active ? 'Flash permit on' : lamp.relay_requested === false ? 'Flash permit off' : 'Flash permit unverified';
  const glow = monitorOnly ? 'A0 monitor only · ARM blocked' : lamp?.glow_present === true ? 'Simmer detected'
    : lamp?.glow_present === false ? 'Simmer not confirmed' : null;
  const action = active ? 'Deactivate Flash Lamp' : 'Activate Flash Lamp';
  const bulb = <svg viewBox="0 0 24 24" width="21" height="21" aria-hidden="true">
    <path fill="currentColor" d="M12 5a5 5 0 0 0-3.4 8.7c.8.7 1.2 1.5 1.4 2.3h4c.2-.8.6-1.6 1.4-2.3A5 5 0 0 0 12 5Zm-2 13h4v1.5h-4Zm.6 3h2.8a1.5 1.5 0 0 1-2.8 0Z" />
    {active && <path d="M12 1v2m6.3.8-1.4 1.4M21 10h2M3 10H1m4.7-6.2 1.4 1.4"
      stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" fill="none" />}
  </svg>;

  return <div className="vd2-flash-lamp" role="group" aria-label="Flash Lamp">
    {!compact && <span>Flash Lamp</span>}
    <button type="button" className={`vd2-device-toggle vd2-flash-bulb${active ? ' is-active' : ''}`}
      aria-pressed={continuous ? false : typeof lamp?.relay_requested === 'boolean' ? active : undefined}
      aria-label="Flash Lamp" title={continuous ? continuousReason || 'Continuous lamp' : [action, status, glow].filter(Boolean).join(' · ')}
      disabled={continuous || locked || (!active && enableBlocked)} onClick={() => toggle(!active)}>{bulb}
      {desk && (continuous ? 'Continuous' : 'Flash')}</button>
    {!compact && <>
      <button data-help="Request flash activation and check the reported permit."
        type="button" disabled={locked || active || enableBlocked} onClick={() => toggle(true)}>Flash Active</button>
      <button data-help="Request flash deactivation and check the relay status."
        type="button" disabled={locked || lamp?.relay_requested === false} onClick={() => toggle(false)}>Flash Deactivate</button>
      <output aria-live="polite">{[status, glow].filter(Boolean).join(' · ')}</output>
    </>}
    {!continuous && (error || lamp?.error) && <small role="alert">{error || lamp.error}</small>}
  </div>;
}
