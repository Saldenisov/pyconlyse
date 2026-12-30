import { useEffect, useRef, useState } from 'react';

const methods = [
  ['mean', 'Average ABS/BASE'],
  ['spectral', 'Spectral correction ABS/BASE'],
];

export default function VD2OdDisplayToggle({ od, method, disabled, onToggle, onMethod }) {
  const [open, setOpen] = useState(false);
  const popup = useRef(null);
  const toggle = useRef(null);
  const menuOpen = open && Boolean(method) && !disabled;

  useEffect(() => {
    if (!menuOpen) return undefined;
    popup.current.querySelector('[aria-checked="true"]').focus();
    const dismissOutside = event => {
      if (!popup.current?.contains(event.target) && !toggle.current?.contains(event.target)) setOpen(false);
    };
    document.addEventListener('pointerdown', dismissOutside);
    return () => document.removeEventListener('pointerdown', dismissOutside);
  }, [menuOpen]);

  const openMenu = event => {
    if (!method || disabled) return;
    event.preventDefault();
    setOpen(true);
  };
  const closeMenu = () => {
    setOpen(false);
    toggle.current?.focus();
  };
  const navigateMenu = event => {
    if (event.key === 'Escape') {
      event.preventDefault();
      closeMenu();
    } else if (['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) {
      event.preventDefault();
      const buttons = Array.from(popup.current.querySelectorAll('button'));
      const current = buttons.indexOf(event.target);
      const index = event.key === 'Home' ? 0 : event.key === 'End' ? buttons.length - 1
        : (current + (event.key === 'ArrowDown' ? 1 : -1) + buttons.length) % buttons.length;
      buttons[index].focus();
    }
  };

  return (
    <div className="vd2-image-display">
      <button ref={toggle} type="button" className="vd2-image-display-toggle" aria-label="Show OD map" aria-pressed={od}
        aria-haspopup={method ? 'menu' : undefined} aria-expanded={method ? menuOpen : undefined}
        disabled={disabled} title={disabled ? 'Optical Density unavailable' : method ? 'Right-click to choose the OD calculation method' : 'Switch between Photons and OD'}
        onContextMenu={openMenu} onKeyDown={event => {
          if (event.key === 'ContextMenu' || (event.shiftKey && event.key === 'F10')) openMenu(event);
        }} onClick={() => { setOpen(false); onToggle(); }}>
        <span className={!od ? 'is-selected' : undefined}>Photons</span>
        <span className={od ? 'is-selected' : undefined}>OD</span>
      </button>
      {menuOpen && <div ref={popup} className="vd2-od-method-menu" role="menu" aria-label="OD calculation method"
        onKeyDown={navigateMenu} onBlur={event => { if (!event.currentTarget.contains(event.relatedTarget)) setOpen(false); }}>
        {methods.map(([value, label]) => <button data-help={value === "mean" ? "Calculate OD from the mean ABS and BASE signals." : "Use the pre-pulse region to correct ABS and BASE before computing OD."}
          key={value} type="button" role="menuitemradio" aria-checked={method === value}
          onClick={() => { closeMenu(); onMethod(value); }}>{label}</button>)}
      </div>}
    </div>
  );
}
