import { useRef, useState } from 'react';
import usePlotWheel from '../usePlotWheel';
import '../plotNavigation.css';

const original = { scale: 1, x: 0, y: 0 };

// Offsets are fractions of the viewport, so resizing a docked panel keeps the same centre.
function bounded(scale, x, y) {
  const limit = offset => Math.max(1 - scale, Math.min(0, offset));
  return { scale, x: limit(x), y: limit(y) };
}

export default function VD2ImageStage({ children, enabled = true, editable = true }) {
  const stage = useRef(null);
  const drag = useRef(null);
  const [view, setView] = useState(original);
  const [pan, setPan] = useState(false);
  const moving = pan || !editable;
  usePlotWheel(stage, (event, factor) => {
    const box = stage.current.getBoundingClientRect();
    if (!enabled || !box.width || !box.height) return false;
    if (drag.current || event.buttons) return true;
    const x = (event.clientX - box.left) / box.width;
    const y = (event.clientY - box.top) / box.height;
    setView(current => {
      const scale = Math.min(32, Math.max(1, current.scale / factor));
      const ratio = scale / current.scale;
      return bounded(scale, x + (current.x - x) * ratio, y + (current.y - y) * ratio);
    });
    return true;
  });

  function start(event) {
    if (!enabled || event.target.closest('button, input, select')) return;
    if (event.button !== 1 && !(event.button === 0 && (moving || event.shiftKey))) return;
    event.preventDefault();
    event.stopPropagation();
    stage.current.setPointerCapture?.(event.pointerId);
    drag.current = { id: event.pointerId, x: event.clientX, y: event.clientY, view };
  }
  function move(event) {
    const origin = drag.current;
    if (!origin || origin.id !== event.pointerId) return;
    const box = stage.current.getBoundingClientRect();
    setView(bounded(origin.view.scale, origin.view.x + (event.clientX - origin.x) / box.width,
      origin.view.y + (event.clientY - origin.y) / box.height));
  }
  function stop() { drag.current = null; }
  function reset() {
    stop();
    setView(original);
    setPan(false);
  }

  return <div ref={stage} className={`vd2-image-stage${moving ? ' is-panning' : ''}`}
    style={{ '--image-transform': `translate(${view.x * 100}%, ${view.y * 100}%) scale(${view.scale})` }}
    onPointerDownCapture={start} onPointerMove={move} onPointerUp={stop}
    onPointerCancel={stop} onLostPointerCapture={stop}>
    {children}
    {enabled && <div className="plot-navigation">
      {editable && <button type="button" aria-label="Pan image" aria-pressed={pan}
        title="Drag to pan · Shift + drag for temporary pan · Wheel to zoom"
        onClick={() => setPan(!pan)}>Pan</button>}
      {view.scale > 1 && <button type="button" aria-label="Reset image zoom" title="Reset image zoom"
        onClick={reset}>Reset</button>}
    </div>}
  </div>;
}
