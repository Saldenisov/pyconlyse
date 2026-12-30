import { createContext, useCallback, useContext, useEffect, useId, useLayoutEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import './PumpProbeHelp.css';

const HOVER_DELAY_MS = 850;

// A standalone instrument view can supply its own surface. In the full site
// the outer surface delegates events for all pages, including lazy routes.
const InHelpSurface = createContext(false);

export default function PumpProbeHelp({ as: Element = 'main', ...props }) {
  const nested = useContext(InHelpSurface);
  if (nested) return <Element {...props} />;
  return <InHelpSurface.Provider value={true}>
    <HelpSurface element={Element} {...props} />
  </InHelpSurface.Provider>;
}

function HelpSurface({ element: Element, children, ...props }) {
  const timer = useRef(null);
  const target = useRef(null);
  const bubble = useRef(null);
  const tooltipId = useId();
  const [tooltip, setTooltip] = useState(null);

  const dismiss = useCallback(() => {
    window.clearTimeout(timer.current);
    target.current = null;
    setTooltip(null);
  }, []);

  useLayoutEffect(() => {
    if (!tooltip) return;
    const box = tooltip.source.getBoundingClientRect();
    const tip = bubble.current;
    const { width, height } = tip.getBoundingClientRect();
    const clamp = (position, limit) => Math.max(12, Math.min(position, limit - 12));
    const below = box.bottom + 8;
    const above = box.top - height - 8;
    tip.style.left = clamp((box.left + box.right - width) / 2, window.innerWidth - width) + 'px';
    tip.style.top = clamp(below + height <= window.innerHeight - 12 ? below : above, window.innerHeight - height) + 'px';
  }, [tooltip]);

  useEffect(() => {
    const hide = event => {
      if (target.current && (event.type !== 'keydown' || event.key === 'Escape')) dismiss();
    };
    window.addEventListener('keydown', hide, true);
    window.addEventListener('scroll', hide, true);
    window.addEventListener('resize', hide);
    window.addEventListener('blur', hide);
    return () => {
      window.clearTimeout(timer.current);
      window.removeEventListener('keydown', hide, true);
      window.removeEventListener('scroll', hide, true);
      window.removeEventListener('resize', hide);
      window.removeEventListener('blur', hide);
    };
  }, [dismiss]);

  useEffect(() => {
    if (!tooltip) return undefined;
    const control = tooltip.control;
    const previousDescription = control.getAttribute('aria-describedby');
    control.setAttribute('aria-describedby', [previousDescription, tooltipId].filter(Boolean).join(' '));
    // A hardware readback can change while the pointer stays on the same instrument.
    const observer = new MutationObserver(() => {
      if (target.current !== tooltip.source) return;
      const text = tooltip.source.dataset.help;
      if (!control.isConnected || !text) dismiss();
      else if (text !== tooltip.text) setTooltip(current => current?.source === tooltip.source && current.text !== text
        ? {...current, text} : current);
    });
    observer.observe(tooltip.source, {attributes:true, attributeFilter:['data-help'], childList: control !== tooltip.source});
    // Detect a control being removed without observing the whole live image tree.
    for (let node = control.parentElement; node; node = node.parentElement) {
      if (node !== tooltip.source) observer.observe(node, { childList: true });
    }
    return () => {
      observer.disconnect();
      const remaining = control.getAttribute('aria-describedby')?.split(/\s+/).filter(id => id !== tooltipId).join(' ');
      if (remaining) control.setAttribute('aria-describedby', remaining);
      else control.removeAttribute('aria-describedby');
    };
  }, [dismiss, tooltip, tooltipId]);

  function enter(event) {
    if (event.pointerType === 'touch') return;
    const describedControl = event.target;
    const control = describedControl.closest?.('[data-help]');
    if (!control?.dataset.help || control === target.current) return;
    dismiss();
    target.current = control;
    timer.current = window.setTimeout(() => {
      if (!describedControl.isConnected || !control.dataset.help) return;
      setTooltip({
        source: control,
        control: event.type === 'focus' ? describedControl : control,
        text: control.dataset.help,
      });
    }, control.hasAttribute('data-vd2-link') ? 350 : HOVER_DELAY_MS);
  }

  function leave(event) {
    if (!target.current || target.current.contains(event.relatedTarget instanceof Node ? event.relatedTarget : null)) {
      return;
    }
    dismiss();
  }

  return <Element {...props} onPointerOver={enter} onPointerOut={leave} onFocus={enter} onBlur={leave}
    onPointerDownCapture={dismiss} onContextMenuCapture={dismiss} onClickCapture={dismiss}>
    {children}
    {tooltip && createPortal(<output ref={bubble} role="tooltip" id={tooltipId}
      className="pp-help-tooltip">{tooltip.text}</output>, tooltip.source.closest('dialog[open]') || document.body)}
  </Element>;
}
