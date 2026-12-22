import { useCallback, useEffect, useId, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import './PumpProbeHelp.css';

const HOVER_DELAY_MS = 850;

export default function PumpProbeHelp({ children, ...props }) {
  const timer = useRef(null);
  const target = useRef(null);
  const tooltipId = useId();
  const [tooltip, setTooltip] = useState(null);

  const dismiss = useCallback(() => {
    window.clearTimeout(timer.current);
    target.current = null;
    setTooltip(null);
  }, []);

  useEffect(() => () => window.clearTimeout(timer.current), []);
  useEffect(() => {
    if (!tooltip) return undefined;
    const control = tooltip.control;
    const previousDescription = control.getAttribute('aria-describedby');
    control.setAttribute('aria-describedby', [previousDescription, tooltipId].filter(Boolean).join(' '));
    // A hardware readback can change while the pointer stays on the same instrument.
    const observer = new MutationObserver(() => {
      setTooltip(current => current?.source === tooltip.source
        ? {...current, text:tooltip.source.dataset.help} : current);
    });
    observer.observe(tooltip.source, {attributes:true, attributeFilter:['data-help']});
    const hide = event => {
      if (event.type !== 'keydown' || event.key === 'Escape') dismiss();
    };
    window.addEventListener('keydown', hide);
    window.addEventListener('scroll', hide, true);
    window.addEventListener('resize', hide);
    return () => {
      observer.disconnect();
      window.removeEventListener('keydown', hide);
      window.removeEventListener('scroll', hide, true);
      window.removeEventListener('resize', hide);
      if (previousDescription) control.setAttribute('aria-describedby', previousDescription);
      else control.removeAttribute('aria-describedby');
    };
  }, [dismiss, tooltip, tooltipId]);

  function enter(event) {
    const describedControl = event.target;
    const control = describedControl.closest?.('[data-help]');
    if (!control || control === target.current) return;
    dismiss();
    target.current = control;
    timer.current = window.setTimeout(() => {
      if (!control.isConnected) return;
      const { left, right, bottom, top } = control.getBoundingClientRect();
      const below = bottom + 88 <= window.innerHeight;
      setTooltip({
        source: control,
        control: event.type === 'focus' ? describedControl : control,
        text: control.dataset.help,
        x: Math.max(12, Math.min((left + right) / 2 - 150, window.innerWidth - 312)),
        y: below ? bottom + 8 : top - 8,
        above: !below,
      });
    }, control.hasAttribute('data-vd2-link') ? 350 : HOVER_DELAY_MS);
  }

  function leave(event) {
    if (!target.current || target.current.contains(event.relatedTarget instanceof Node ? event.relatedTarget : null)) {
      return;
    }
    dismiss();
  }

  return <main {...props} onPointerOver={enter} onPointerOut={leave} onFocus={enter} onBlur={leave}
    onPointerDown={dismiss} onContextMenu={dismiss} onKeyDown={event => {
      if (event.key === 'Escape') dismiss();
    }}>
    {children}
    {tooltip && createPortal(<output role="tooltip" id={tooltipId}
      className={`pp-help-tooltip${tooltip.above ? ' pp-help-tooltip-above' : ''}`}
      style={{ left: tooltip.x, top: tooltip.y }}>{tooltip.text}</output>, document.body)}
  </main>;
}
