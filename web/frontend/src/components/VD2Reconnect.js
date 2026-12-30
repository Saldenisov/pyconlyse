import { createContext, useContext, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import HelpLink from '../operator-help/HelpLink';
import './VD2Reconnect.css';

const labels = {spectrograph:'Kymera', camera:'Streak camera', timing:'DG645', arduino:'Arduino'};
const busyText = {
  spectrograph:'Checking Kymera. Reopening the SDK can take up to 4 minutes.',
  camera:'Connecting to the streak head and checking the detector…',
  timing:'Checking DG645 communications…',
  arduino:'Reconnecting the Ethernet monitor…',
};
const Links = createContext(null);
export const useVD2Links = () => useContext(Links);

// The coordinator reports its own state, not the individual Tango links.
// Only read published device states here. Reconnect is an explicit operator action.
async function readLink(device, signal) {
  try {
    const response = await fetch('/api/device/' + device + '/state', {credentials:'include', cache:'no-store', signal});
    if (response.status === 401 || response.status === 403 || response.redirected) return null;
    const data = await response.json();
    if (!response.ok || data.success === false) return 'Unavailable';
    const state = String(data.state || '').split('.').pop().toUpperCase();
    if (['FAULT','OFF','DISABLE','UNKNOWN','STANDBY'].includes(state)) return state;
    return ['ON','MOVING','RUNNING'].includes(state) ? '' : null;
  } catch {
    return null;
  }
}

function useTangoLinks(enabled, lima) {
  const [links,setLinks] = useState({});
  useEffect(() => {
    if (!enabled) return;
    let timer;
    const controller = new AbortController();
    const {signal} = controller;
    const devices = {
      camera:['vd2/head/c13410', lima ? 'vd2/camera/lima' : 'vd2/camera/dcam'],
      spectrograph:['manip/CR/ANDOR_KYMERA1'],
      timing:['manip/sync/DG645'],
    };
    async function refresh() {
      if (!document.hidden) {
        await Promise.all(Object.entries(devices).map(async ([key,names]) => {
          const replies = await Promise.all(names.map(name => readLink(name,signal)));
          if (signal.aborted) return;
          const fault = replies.find(Boolean);
          const value = fault || (replies.includes(null) ? null : '');
          setLinks(old => old[key] === value ? old : {...old,[key]:value});
        }));
      }
      if (!signal.aborted) timer = window.setTimeout(refresh, 6000);
    }
    refresh();
    return () => { controller.abort(); window.clearTimeout(timer); };
  },[enabled,lima]);
  return links;
}

function faultInstrument(message) {
  if (!message) return null;
  if (/kymera|shamrock|andor_kym/i.test(message)) return 'spectrograph';
  if (/dg645|delay generator/i.test(message)) return 'timing';
  if (/c13410|dcam|streak head|hamamatsu|vd2\/camera/i.test(message)) return 'camera';
  return null;
}

function Menu({target, reason, dismiss, connect}) {
  const popup = useRef(null);
  useLayoutEffect(() => {
    const node = popup.current;
    const {width,height} = node.getBoundingClientRect();
    node.style.left = Math.max(4, Math.min(target.x, window.innerWidth-width-4)) + 'px';
    node.style.top = Math.max(4, Math.min(target.y, window.innerHeight-height-4)) + 'px';
    (node.querySelector('button:enabled') || node).focus({preventScroll:true});
  },[target,reason]);
  useEffect(() => {
    const close = () => dismiss(null);
    const outside = e => { if (!popup.current?.contains(e.target)) close(); };
    const escape = e => {
      if (e.key === 'Escape') { e.preventDefault(); close(); target.element.focus({preventScroll:true}); }
    };
    document.addEventListener('pointerdown',outside,true);
    document.addEventListener('focusin',outside);
    document.addEventListener('keydown',escape);
    window.addEventListener('resize',close);
    window.addEventListener('scroll',close,true);
    window.addEventListener('blur',close);
    return () => {
      document.removeEventListener('pointerdown',outside,true);
      document.removeEventListener('focusin',outside);
      document.removeEventListener('keydown',escape);
      window.removeEventListener('resize',close);
      window.removeEventListener('scroll',close,true);
      window.removeEventListener('blur',close);
    };
  },[target,dismiss]);
  const name = labels[target.key];
  return createPortal(<div className="vd2-link-menu" role="menu" aria-label={name} ref={popup}
    tabIndex={-1} onContextMenu={e => e.preventDefault()}>
    <small>{name}</small>
    <button data-help="Request a new connection to this instrument. Wait for a fresh readback."
      type="button" role="menuitem" disabled={Boolean(reason)} onClick={() => connect(target.key)}>
      <span aria-hidden="true">↻</span> Reconnect
    </button>
    {reason && <small>{reason}</small>}
  </div>,document.body);
}

export default function VD2Reconnect({onReconnect, disabled, live, lima, coordinator, lastError, children}) {
  const [menu,setMenu] = useState(null);
  const [pending,setPending] = useState('');
  const [notice,setNotice] = useState(null);
  const [arduino,setArduino] = useState(null);
  const [attempts,setAttempts] = useState({});
  const active = useRef(false);
  const ready = Boolean(onReconnect && coordinator?.prepared);
  const links = useTangoLinks(ready && (!disabled || live) && !pending, lima);
  const fault = coordinator?.state === 'FAULT' && faultInstrument(coordinator.error);
  const error = lastError?.source === 'Control' && Date.now() - lastError.timestamp < 30000 &&
    /communication|not connected|disconnected|unavailable|cannot connect|cantconnecttodevice|powered and initialized/i.test(lastError.message)
    && faultInstrument(lastError.message);

  function status(key) {
    if (key === pending) return 'Connecting…';
    if (key === 'arduino') return arduino === 'offline' ? 'Unavailable' : '';
    if (fault === key || (ready && links[key])) return 'Unavailable';
    const attempt = attempts[key];
    if (error === key && lastError.timestamp > (attempt?.time || 0)) return 'Connection error';
    return attempt?.failed ? 'Not confirmed' : '';
  }
  function blocked(key) {
    if (pending) return 'Connection check in progress.';
    if (key === 'camera' && lima) return 'Select DCAM for this connection check.';
    if (disabled || live) return 'Stop Live and wait for the current operation to finish.';
    if (!ready) return 'Prepare VD2 first.';
    return '';
  }
  async function connect(key) {
    if (active.current || blocked(key)) return;
    active.current = true;
    setMenu(null);
    setPending(key);
    setNotice(null);
    try {
      const response = await onReconnect(key);
      const detail = response?.reconnection;
      if (!detail || detail.error) throw new Error(detail?.error || response?.error || 'Connection not confirmed.');
      setAttempts(prev => ({...prev,[key]:{time:Date.now()}}));
      setNotice({warning:detail.warning, text:[detail.message,detail.warning].filter(Boolean).join(' · ')});
    } catch (e) {
      const failed = !/stop live|in use by|session|sign in|current measurement|already in progress|wait for/i.test(e.message);
      if (failed) setAttempts(prev => ({...prev,[key]:{time:Date.now(),failed:true}}));
      setNotice({warning:true,text:labels[key] + ' · ' + e.message});
    } finally {
      active.current = false;
      setPending('');
    }
  }
  function bind(key) {
    const description = status(key);
    const known = key === 'arduino' ? arduino : ready ? links[key] : undefined;
    const connection = pending === key ? 'Connecting'
      : description === 'Unavailable' ? 'Disconnected or unavailable'
      : description || (key === 'arduino' && known === 'unconfigured' ? 'Not configured'
        : key !== 'arduino' && !ready ? 'VD2 not prepared'
        : known === '' || known === 'online' ? (key === 'arduino' ? 'Connected' : 'Connected to Tango')
        : known === null || disabled ? 'Connection not confirmed' : 'Checking connection');
    const open = e => {
      e.preventDefault();
      const element = e.currentTarget;
      const rect = element.getBoundingClientRect();
      const mouse = e.type === 'contextmenu' && (e.clientX || e.clientY);
      setMenu({key,element,x:mouse ? e.clientX : rect.left,y:mouse ? e.clientY : rect.bottom});
    };
    return {
      'aria-haspopup':'menu',
      'aria-expanded':menu?.key === key,
      'data-vd2-link':pending === key ? 'pending' : description ? 'offline' : 'normal',
      'data-help':labels[key] + ' · ' + connection + '. Right-click and select Reconnect.' +
        (blocked(key) ? ' ' + blocked(key) : ''),
      onContextMenu:open,
      onKeyDown:e => { if (e.key === 'ContextMenu' || (e.shiftKey && e.key === 'F10')) open(e); },
    };
  }
  return <Links.Provider value={onReconnect ? {bind,status,setArduino} : null}>
    {onReconnect && (pending || notice) && <div className="vd2-link-feedback" role={notice?.warning ? 'alert' : 'status'}>
      {pending ? busyText[pending] : notice.text}
      {!pending && notice?.warning && <HelpLink area="vd2" message={notice.text} fallback="vd2-connection" />}
      {!pending && <button data-help="Hide the connection notice without retrying."
        type="button" aria-label="Dismiss connection message" onClick={() => setNotice(null)}>×</button>}
    </div>}
    {children}
    {onReconnect && menu && <Menu target={menu} reason={blocked(menu.key)} dismiss={setMenu} connect={connect} />}
  </Links.Provider>;
}
