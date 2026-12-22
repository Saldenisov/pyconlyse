import { useLayoutEffect, useRef } from 'react';

// React delegates wheel events passively. Only consume scrolling inside a plot.
export default function usePlotWheel(target, zoom) {
  const callback = useRef(zoom);
  useLayoutEffect(() => { callback.current = zoom; });
  useLayoutEffect(() => {
    const node = target.current;
    if (!node) return;
    function wheel(event) {
      if (!event.deltaY || event.target.closest('button, input, select')) return;
      const pixels = event.deltaY * (event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? 400 : 1);
      const factor = Math.exp(Math.max(-1, Math.min(1, pixels * 0.002)));
      if (callback.current(event, factor)) event.preventDefault();
    }
    node.addEventListener('wheel', wheel, { passive: false });
    return () => node.removeEventListener('wheel', wheel);
  }, [target]);
}
