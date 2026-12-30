import { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { DeskIcon } from './VD2DeskGraphics';
import { vd2VideoChapters } from '../operator-help/vd2VideoChapters';
import demoVideo from '../assets/vd2-measurement-demo.webm';
import './VD2MeasurementDemo.css';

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
      <button data-help="Exit the walkthrough and return to the measurement page." type="button" onClick={close}>Close</button>
    </header>
    <p>Full application screens with simulated equipment responses and camera data. Use the player’s full-screen control to enlarge the interface.</p>
    <video src={demoVideo} ref={video} controls playsInline preload="metadata"
      aria-label="VD2 measurement walkthrough video" />
    <nav aria-label="Video chapters">
      {vd2VideoChapters.map(([time, title]) => <button data-help="Jump to this step in the recording demonstration." type="button" key={time}
        onClick={() => { video.current.currentTime = time; }}>
        <time>{`${Math.floor(time / 60)}:${String(Math.floor(time % 60)).padStart(2, '0')}`}</time> {title}
      </button>)}
    </nav>
  </dialog>, document.body);
}

export default function VD2MeasurementDemo({ disabled, disabledReason, onStart, plan, planBlocked, onStartPlan, children }) {
  const trigger = useRef(null);
  const group = useRef(null);
  const menu = useRef(null);
  const [menuOpen, setMenuOpen] = useState(false);
  const [demoOpen, setDemoOpen] = useState(false);

  const canStartPlan = Boolean(plan?.count && !plan.blocked && !plan.warning && !planBlocked);
  const items = () => [...menu.current.querySelectorAll('button:not(:disabled)')];
  function focusTrigger() {
    (disabled ? group.current : trigger.current)?.focus();
  }

  useEffect(() => {
    if (!menuOpen) return undefined;
    items()[0]?.focus();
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
    data-help={menuOpen || demoOpen ? undefined : disabled && disabledReason
      ? `${disabledReason} Right-click or press Shift+F10 for more options.`
      : plan ? "Click for one measurement. Right-click or press Shift+F10 for a saved plan or the walkthrough."
      : "Start one measurement. Right-click or press Shift+F10 for the walkthrough."}
    onContextMenu={openMenu} onKeyDown={event => {
      if (event.key === 'ContextMenu' || (event.shiftKey && event.key === 'F10')) openMenu(event);
      if (menuOpen && ['ArrowDown','ArrowUp','Home','End'].includes(event.key)) {
        event.preventDefault();
        event.stopPropagation();
        const choices = items();
        const i = choices.indexOf(document.activeElement);
        const next = event.key === 'Home' ? 0 : event.key === 'End' ? choices.length - 1
          : (i + (event.key === 'ArrowDown' ? 1 : -1) + choices.length) % choices.length;
        choices[next]?.focus();
      }
      if (event.key === 'Escape' && menuOpen) {
        event.stopPropagation();
        setMenuOpen(false);
        focusTrigger();
      }
    }}>
    <button ref={trigger} type="button" className="vd2-measure-button" disabled={disabled}
      onClick={() => { setMenuOpen(false); onStart(); }}
      aria-keyshortcuts="Shift+F10" aria-haspopup="menu" aria-expanded={menuOpen}>
      <DeskIcon name="measure" />Do Measurement
      {plan?.count > 0 && <small aria-hidden="true">Right-click for plan</small>}
    </button>
    {children}
    {menuOpen && <span ref={menu} className="vd2-demo-menu" role="menu" aria-label="Measurement options"
      onBlur={event => { if (!event.currentTarget.contains(event.relatedTarget)) setMenuOpen(false); }}
      onContextMenu={event => { event.preventDefault(); event.stopPropagation(); }}>
      {plan && <>
        <button type="button" role="menuitem" disabled={!canStartPlan}
          data-help={canStartPlan ? 'Review the saved rows and current instrument settings before confirming the plan.'
            : plan.warning || (!plan.count ? 'Create a plan first.' : planBlocked || 'Finish the current operation before starting the plan.')}
          onClick={() => { setMenuOpen(false); onStartPlan(); }}>Start measurement according to plan</button>
        <small>{plan.warning || (!plan.count ? 'Create a plan first.' :
          plan.count + (plan.count === 1 ? ' measurement' : ' measurements') + ' · ' + plan.title)}</small>
        {plan.count > 0 && !plan.warning && planBlocked && <small>{planBlocked}</small>}
        <button type="button" role="menuitem" disabled={plan.blocked}
          data-help="Review the samples, positions and frame counts saved in this browser."
          onClick={() => { setMenuOpen(false); plan.edit(); }}>{plan.count ? 'Edit plan' : 'Plan Measurement'}</button>
      </>}
      <button type="button" role="menuitem"
        data-help="Watch the recording procedure without sending any commands."
        onClick={() => { setMenuOpen(false); setDemoOpen(true); }}>Show step-by-step demo</button>
    </span>}
    {demoOpen && <Walkthrough onClose={() => {
      setDemoOpen(false);
      focusTrigger();
    }} />}
  </span>;
}
