import { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { DeskIcon } from './VD2DeskGraphics';
import demoVideo from '../assets/vd2-measurement-demo.webm';
import './VD2MeasurementDemo.css';

const chapters = [
  [0, 'Prepare VD2'],
  [12, 'Read preparation errors'],
  [21, 'DG645 and Flash Lamp in Hardware setup'],
  [30, 'Flash Lamp beside Acquisition Live'],
  [35, 'Choose the folder and name the sample'],
  [44, 'Move the sample stage'],
  [48, 'Start Live from Acquisition'],
  [61, 'Set II-Gain to 30'],
  [66, 'Cherenkov and spectral reference'],
  [75, 'Restore normal gain'],
  [79, 'Draw the OD region'],
  [84, 'Start guided ABS/BASE recording'],
  [89, 'Verify Burst during 10 Hz Bruit'],
  [102, 'Verify Burst during 10 Hz ABS/BASE'],
  [110, 'Change the grating'],
  [115, 'Switch to the continuous lamp'],
  [130, 'Continuous-lamp Bruit'],
];

function Walkthrough({ onClose }) {
  const dialog = useRef(null);
  const video = useRef(null);

  useEffect(() => {
    const element = dialog.current;
    if (element.showModal) element.showModal();
    else element.setAttribute('open', '');
    return () => {
      if (element.open && element.close) element.close();
    };
  }, []);
  function close() {
    if (dialog.current.close) dialog.current.close();
    else dialog.current.removeAttribute('open');
    onClose();
  }

  return createPortal(<dialog ref={dialog} className="vd2-demo-dialog" aria-labelledby="vd2-demo-title"
    onCancel={event => { event.preventDefault(); close(); }}
    onKeyDown={event => {
      if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); close(); }
    }}>
    <header>
      <h2 id="vd2-demo-title">VD2 measurement walkthrough</h2>
      <button type="button" onClick={close}>Close</button>
    </header>
    <p>Full application screens with simulated equipment responses and camera data. Use the player’s full-screen control to enlarge the interface.</p>
    <video src={demoVideo} ref={video} controls playsInline preload="metadata"
      aria-label="VD2 measurement walkthrough video" />
    <nav aria-label="Video chapters">
      {chapters.map(([time, title]) => <button type="button" key={time}
        onClick={() => { video.current.currentTime = time; }}>
        <time>{`${Math.floor(time / 60)}:${String(Math.floor(time % 60)).padStart(2, '0')}`}</time> {title}
      </button>)}
    </nav>
  </dialog>, document.body);
}

export default function VD2MeasurementDemo({ disabled, onStart, children }) {
  const trigger = useRef(null);
  const group = useRef(null);
  const menuItem = useRef(null);
  const [menuOpen, setMenuOpen] = useState(false);
  const [demoOpen, setDemoOpen] = useState(false);

  function focusTrigger() {
    (disabled ? group.current : trigger.current)?.focus();
  }

  useEffect(() => {
    if (!menuOpen) return undefined;
    menuItem.current?.focus();
    const dismissOutside = event => {
      if (!group.current?.contains(event.target)) setMenuOpen(false);
    };
    document.addEventListener('pointerdown', dismissOutside);
    return () => document.removeEventListener('pointerdown', dismissOutside);
  }, [menuOpen]);

  function openMenu(event) {
    event.preventDefault();
    setMenuOpen(true);
  }

  return <span ref={group} className="vd2-measure-action" role="group" aria-label="Measurement controls"
    tabIndex={disabled ? 0 : undefined} aria-keyshortcuts={disabled ? "Shift+F10" : undefined}
    data-help="Start guided Bruit and paired ABS/BASE recording. Right-click for the video walkthrough."
    onContextMenu={openMenu} onKeyDown={event => {
      if (event.key === 'ContextMenu' || (event.shiftKey && event.key === 'F10')) openMenu(event);
      if (event.key === 'Escape' && menuOpen) {
        event.stopPropagation();
        setMenuOpen(false);
        focusTrigger();
      }
    }}>
    <button ref={trigger} type="button" className="vd2-measure-button" disabled={disabled} onClick={onStart}
      aria-keyshortcuts="Shift+F10" aria-haspopup="menu" aria-expanded={menuOpen}><DeskIcon name="measure" />Do Measurement</button>
    {children}
    {menuOpen && <span className="vd2-demo-menu" role="menu" aria-label="Measurement help">
      <button type="button" role="menuitem" ref={menuItem}
        onBlur={() => setMenuOpen(false)}
        onContextMenu={event => event.preventDefault()}
        onClick={() => { setMenuOpen(false); setDemoOpen(true); }}>Show step-by-step demo</button>
    </span>}
    {demoOpen && <Walkthrough onClose={() => {
      setDemoOpen(false);
      focusTrigger();
    }} />}
  </span>;
}
