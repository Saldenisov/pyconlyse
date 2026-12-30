import React, { createContext, useContext, useEffect, useRef, useState } from 'react';
import { useVD2Links } from './VD2Reconnect';
import { DeskIcon, deviceSummary } from './VD2DeskGraphics';
import { useOperatorAppearance } from './operatorAppearance';

// Layout is local to this browser and account. It never grants equipment permissions.
const chartNames = { kinetics: 'Kinetics', spectrum: 'Spectrum' };
const titles = { ...chartNames, map: 'Image', settings: 'Settings' };
const positions = ['Below image', 'Above image', 'Above settings', 'Below settings'];
const initial = { right: false, width: 0, kinetics: 0, spectrum: 0, spectrumFirst: false };
export const VD2WorkspaceContext = createContext(null);

function readLayout(storageKey, tab) {
  try {
    const saved = JSON.parse(localStorage.getItem(storageKey + tab));
    if (saved && typeof saved.right === 'boolean' && typeof saved.spectrumFirst === 'boolean'
        && Number.isInteger(saved.width) && (saved.width === 0 || (saved.width >= 28 && saved.width <= 75))
        && Object.keys(chartNames).every(k => Number.isInteger(saved[k]) && positions[saved[k]])) {
      return saved;
    }
  } catch { /* Storage is optional. */ }
  return initial;
}

// Classic layout has no desk, but its sample holder and plans still belong to the operator.
export function useOperatorSession(tab) {
  const account = useOperatorAppearance();
  const desk = useDesk(tab, account);
  return {account, desk};
}

export function useOperatorWorkspace(tab) {
  return useOperatorSession(tab).desk;
}

function useDesk(tab, account) {
  const storageKey = account && 'pyconlyse.vd2.' + encodeURIComponent(account.username) + '.layout.v1.';
  const [layouts, setLayouts] = useState({});
  const [focused, setFocused] = useState(null);
  const [instrument, setInstrument] = useState('camera');
  const [editing, setEditing] = useState(false);
  const [mapTool, setMapTool] = useState('');
  const [liveSlot, setLiveSlot] = useState(null);
  // Keep the draft in this page only. Navigation must not start a new measurement.
  const [pairedDraft, setPairedDraft] = useState(null);
  const source = useRef(null);
  const resize = useRef(null);
  const frame = useRef(null);
  const alignment = tab === 'alignment';
  const layout = layouts[tab] || initial;
  const { right, width } = layout;

  useEffect(() => {
    if (storageKey) setLayouts(Object.fromEntries(['acquisition', 'live', 'alignment']
      .map(key => [key, readLayout(storageKey, key)])));
  }, [storageKey]);

  useEffect(() => {
    setFocused(null);
    setEditing(false);
    setMapTool('');
    source.current = null;
    resize.current = null;
  }, [tab, account?.theme]);

  useEffect(() => {
    if (focused && frame.current) {
      const enlarged = frame.current.querySelector('[data-enlarged], .vd2-alignment-kinetics');
      enlarged?.scrollIntoView?.({ block: 'nearest' });
    }
  }, [focused]);

  useEffect(() => {
    if (!focused && !editing) return undefined;
    const exit = event => {
      if (event.key === 'Escape' && !document.querySelector('.vd2-page [aria-modal="true"]')) {
        setFocused(null);
        setEditing(false);
      }
    };
    window.addEventListener('keydown', exit);
    return () => window.removeEventListener('keydown', exit);
  }, [focused, editing]);

  if (!account || account.theme === 'classic') return null;
  function update(patch, persist = true) {
    const next = { ...layout, ...patch };
    setLayouts(current => ({ ...current, [tab]: next }));
    if (persist) {
      try { localStorage.setItem(storageKey + tab, JSON.stringify(next)); }
      catch { /* Keep the layout in memory. */ }
    }
  }
  const swap = () => update({ right: !right });
  const percent = width || (alignment ? 39 : 66);
  const limit = value => Math.max(28, Math.min(75, Math.round(value)));
  const dragWidth = event => {
    const box = resize.current;
    if (!box || !box.width) return;
    const value = 100 * (event.clientX - box.left) / box.width;
    update({ width: limit(right ? 100 - value : value) }, event.type === 'pointerup');
  };
  const splitter = {
    'aria-valuemin': 28, 'aria-valuemax': 75, 'aria-valuenow': percent,
    'aria-valuetext': percent + '% image width',
    onPointerDown(event) {
      if (event.button !== 0) return;
      event.currentTarget.setPointerCapture(event.pointerId);
      resize.current = event.currentTarget.parentElement.getBoundingClientRect();
    },
    onPointerMove: dragWidth,
    onPointerUp(event) { dragWidth(event); resize.current = null; },
    onLostPointerCapture() { resize.current = null; },
    onKeyDown(event) {
      if (!['ArrowLeft', 'ArrowRight'].includes(event.key)) return;
      event.preventDefault();
      update({ width: limit(percent + (event.key === 'ArrowRight' ? 2 : -2) * (right ? -1 : 1)) });
    },
  };
  function drop(event) {
    const moving = source.current;
    if (!moving) return;
    event.preventDefault();
    source.current = null;
    const box = event.currentTarget.getBoundingClientRect();
    const onRight = (event.clientX - box.left) / box.width > (right ? 1 - percent / 100 : percent / 100);
    if (moving === 'settings' || moving === 'map') {
      update({ right: moving === 'map' ? onRight : !onRight });
      return;
    }
    const target = event.target.closest('[data-vd2-pane]');
    const key = target?.dataset.vd2Pane;
    if (key === moving) return;
    if (chartNames[key]) {
      const reverse = layout[moving] === layout[key];
      update({ [moving]: layout[key], spectrumFirst: reverse ? !layout.spectrumFirst : moving === 'spectrum' });
      return;
    }
    const rect = target?.getBoundingClientRect() || box;
    const top = event.clientY < rect.top + rect.height / 2;
    update({ [moving]: onRight === right ? (top ? 1 : 0) : (top ? 2 : 3) });
  }
  const styles = {
    '--vd2-main-width': percent + '%',
    '--vd2-image-cols': right ? '3 / 5' : '1 / 3',
    '--vd2-settings-cols': right ? '1 / 2' : '4 / 5',
    '--vd2-split-col': right ? 2 : 3,
  };
  const pane = key => {
    const active = focused === key;
    const props = { 'data-vd2-pane': key, 'data-enlarged': active || undefined };
    if (!chartNames[key] || alignment) return props;
    const position = layout[key];
    const other = key === 'kinetics' ? 'spectrum' : 'kinetics';
    const first = (key === 'spectrum') === layout.spectrumFirst;
    const beside = layout[other] === position && position < 2;
    const column = beside && focused !== other ? (right ? 3 : 1) + (first ? 0 : 1)
      : position < 2 ? 'var(--vd2-image-cols)' : 'var(--vd2-settings-cols)';
    const row = [5, 2, 2, 5][position] + (position >= 2 && !first ? 1 : 0);
    return { ...props, 'data-dock': position < 2 ? 'image' : 'settings',
      style: { '--pane-col': column, '--pane-row': row, '--stack-row': row + (beside && !first ? 1 : 0),
        '--mobile-order': [2, -1, 4, 7][position] + (first ? 0 : 1) } };
  };
  return {
    username: account.username, theme: account.theme, pairedDraft, setPairedDraft, liveSlot, setLiveSlot, mapTool,
    toggleTool: key => setMapTool(current => current === key ? '' : key),
    tab, alignment, layout, focused, instrument, setInstrument, editing, setEditing,
    pane, update, swap, splitter, source, focus: key => setFocused(current => current === key ? null : key),
    frame: {
      ref: frame, style: styles, onDrop: drop, 'data-image-side': right ? 'right' : 'left',
      onDragOver: event => { if (source.current) event.preventDefault(); },
    },
  };
}

export function PanelTools({ name }) {
  const desk = useContext(VD2WorkspaceContext);
  if (!desk) return null;
  const title = titles[name];
  const expanded = desk.focused === name;
  const text = (expanded ? 'Restore ' : 'Expand ') + title.toLowerCase();
  return <div className="vd2-dock-tools">
    {!expanded && !(desk.alignment && name === 'kinetics') &&
      <button type="button" className="vd2-dock-grip" draggable aria-label={'Move ' + title.toLowerCase()}
        title="Drag to reposition or click for layout options"
        onClick={() => desk.setEditing(!desk.editing)}
        onDragStart={event => {
          desk.source.current = name;
          event.dataTransfer.effectAllowed = 'move';
          event.dataTransfer.setData('text/plain', title);
        }} onDragEnd={() => { desk.source.current = null; }}><DeskIcon name="grip" /></button>}
    {name !== 'settings' && <button type="button" title={text} aria-label={text} aria-pressed={expanded}
      onClick={() => desk.focus(name)}><DeskIcon name={expanded ? 'restore' : 'expand'} /></button>}
  </div>;
}

export function LayoutOptions({ desk }) {
  if (!desk?.editing) return null;
  return <div role="group" aria-label="VD2 panel layout" className="vd2-layout-options">
    <button data-help="Exchange the positions of the image and control panels." type="button" onClick={desk.swap}>Swap sides</button>
    {!desk.alignment && <>
      {Object.entries(chartNames).map(([key, title]) =>
        <label key={key}>{title}
          <select data-help="Choose where this plot appears in the workspace."
            value={desk.layout[key]} onChange={event => desk.update({ [key]: Number(event.target.value) })}>
            {positions.map((label, index) => <option key={label} value={index}>{label}</option>)}
          </select>
        </label>)}
      <button data-help="Exchange the positions of kinetics and spectrum."
        type="button" onClick={() => desk.update({ spectrumFirst: !desk.layout.spectrumFirst })}>Swap plots</button>
    </>}
    <button data-help="Restore the standard panel layout without changing the experiment."
      type="button" onClick={() => desk.update(initial)}>Default layout</button>
    <button data-help="Finish arranging the workspace." type="button" onClick={() => desk.setEditing(false)}>Done</button>
  </div>;
}

export function InstrumentPicker({ desk, values }) {
  const links = useVD2Links();
  return <nav className="vd2-instrument-picker" aria-label="Choose instrument">
    {[['camera', 'Streak camera'], ['spectrograph', 'Kymera'], ['timing', 'DG645'], ['arduino', 'Arduino']].map(([key, label]) =>
      <button data-help="Show the settings for this instrument." type="button" key={key} aria-pressed={desk.instrument === key}
        aria-label={label} {...links?.bind(key)} onClick={() => desk.setInstrument(key)}>
        <DeskIcon name={key} size={22} />
        <span>{label}<small>{links?.status(key) || deviceSummary(key, values)}</small></span>
      </button>)}
  </nav>;
}
