import {useEffect, useRef, useState} from 'react';
import {createPortal} from 'react-dom';
import './StageJog.css';

const standard = ['0.01', '0.1', '1'];
const fine = ['0.001', '0.005', '0.01', '0.05', '0.1', '1'];

export default function useStageJog({axis, label, position, min, max, ready, move, actions = [], precision = 5,
  unit = 'mm', choices = axis === 'nd' ? fine : standard, defaultStep = '0.01'}) {
  const key = 'pyconlyse:jog-' + unit + ':' + axis;
  const [step, setStep] = useState(() => {
    try {
      const value = localStorage.getItem(key);
      if (choices.includes(value)) return value;
    } catch { /* Storage is optional. */ }
    return defaultStep;
  });
  const [point, setPoint] = useState(null);
  const popup = useRef(null);
  const choose = value => {
    if (!choices.includes(value)) return;
    setStep(value);
    try { localStorage.setItem(key, value); } catch { /* Keep the step for this view. */ }
    setPoint(null);
  };
  useEffect(() => {
    if (!point) return;
    const outside = e => { if (!popup.current?.contains(e.target)) setPoint(null); };
    const escape = e => { if (e.key === 'Escape') setPoint(null); };
    const close = () => setPoint(null);
    document.addEventListener('pointerdown', outside, true);
    document.addEventListener('keydown', escape, true);
    window.addEventListener('resize', close);
    window.addEventListener('blur', close);
    popup.current?.querySelector('[aria-checked=true]')?.focus({preventScroll:true});
    return () => {
      document.removeEventListener('pointerdown', outside, true);
      document.removeEventListener('keydown', escape, true);
      window.removeEventListener('resize', close);
      window.removeEventListener('blur', close);
    };
  }, [point]);
  function open(event) {
    event.preventDefault();
    event.stopPropagation();
    const rect = event.currentTarget.getBoundingClientRect();
    setPoint({left: Math.max(0, Math.min(event.clientX || rect.left, window.innerWidth - 180)),
      top: Math.max(0, Math.min(event.clientY || rect.bottom, window.innerHeight - 42 - (actions.length + choices.length) * 32))});
  }
  function targetKeyDown(event) {
    if (event.key === 'ContextMenu' || (event.shiftKey && event.key === 'F10')) open(event);
  }
  const controls = <div className="stage-jog" onContextMenu={open}>
    <div className="stage-arrows">
      {[1, -1].map(sign => {
        const destination = Number((Number(position) + sign * Number(step)).toFixed(precision));
        const allowed = ready && [min, max, position].every(Number.isFinite)
          && position >= min && position <= max && destination >= min && destination <= max;
        return <button type="button" key={sign} disabled={!allowed}
          aria-label={(sign > 0 ? 'Increase ' : 'Decrease ') + label + ' position'}
          title={(sign > 0 ? '+' : '−') + step + ' ' + unit + ' · Right-click for step'}
          onClick={() => { if (allowed) move(destination); }}>{sign > 0 ? '▲' : '▼'}</button>;
      })}
    </div>
    {point && createPortal(<div role="menu" aria-label={label + ' options'} ref={popup}
      className="stage-popup" style={point} onContextMenu={event=>{event.preventDefault();event.stopPropagation();}}
      onBlur={event=>{if (!event.currentTarget.contains(event.relatedTarget)) setPoint(null);}}>
      {actions.map(([name, run, disabled]) => <button type="button" role="menuitem" key={name}
        data-help={name === 'Define samples' ? 'Edit the holder layout and sample positions.'
          : name === 'Move to sample' ? 'Choose a saved sample position for the stage.'
          : 'Open the device configuration for this axis.'}
        disabled={disabled} onClick={()=>{setPoint(null);run();}}>{name}</button>)}
      {actions.length > 0 && <div role="separator" />}
      {choices.map(n=><button data-help="Choose the distance for subsequent jog steps." type="button" role="menuitemradio" key={n}
        aria-checked={n===step} onClick={()=>choose(n)}>{n} {unit}</button>)}
    </div>, document.body)}
  </div>;
  return {controls, open, targetKeyDown};
}
