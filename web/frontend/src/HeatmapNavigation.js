import { useEffect, useState } from 'react';
import './plotNavigation.css';

// Plotly owns the axes. Keep the separately rendered selection bands in data coordinates.
export function useHeatmapNavigation(plotRef, shellRef, updateMetrics) {
  const [pan, setPan] = useState(false);
  useEffect(() => {
    const plot = plotRef.current;
    const shell = shellRef.current;
    if (!plot || !shell) return;
    let frame;
    function scheduleMetrics() {
      if (frame != null) return;
      frame = requestAnimationFrame(() => {
        frame = null;
        updateMetrics();
      });
    }
    function forwardWheel(event) {
      if (plot.contains(event.target) || event.target.closest('button')) return;
      const surface = plot.querySelector('.nsewdrag');
      if (!surface) return;
      event.preventDefault();
      surface.dispatchEvent(new WheelEvent('wheel', {
        clientX: event.clientX, clientY: event.clientY,
        deltaX: event.deltaX, deltaY: event.deltaY, deltaMode: event.deltaMode,
        cancelable: true, bubbles: true,
      }));
    }
    plot.on?.('plotly_relayouting', scheduleMetrics);
    plot.on?.('plotly_relayout', scheduleMetrics);
    shell.addEventListener('wheel', forwardWheel, { passive: false });
    return () => {
      plot.removeListener?.('plotly_relayouting', scheduleMetrics);
      plot.removeListener?.('plotly_relayout', scheduleMetrics);
      shell.removeEventListener('wheel', forwardWheel);
      if (frame != null) cancelAnimationFrame(frame);
    };
  }, [plotRef, shellRef, updateMetrics]);
  return { pan, setPan };
}

export function selectionClip(metrics) {
  if (!metrics) return undefined;
  const { xOffset, yOffset, innerWidth, innerHeight } = metrics;
  return { clipPath: `inset(${yOffset}px calc(100% - ${xOffset + innerWidth}px) calc(100% - ${yOffset + innerHeight}px) ${xOffset}px)` };
}

export function HeatmapPan({ pan, setPan }) {
  return <div className="plot-navigation">
    <button type="button" aria-pressed={pan} onClick={() => setPan(!pan)}
      title="Drag across selection bands to pan · Wheel to zoom · Double-click plot to reset">Pan</button>
  </div>;
}
