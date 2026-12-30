import React, { useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react';
import TreatmentPreviewPlots from './TreatmentPreviewPlots';
import TreatmentSelectionBands from './TreatmentSelectionBands';
import { HeatmapPan, selectionClip, useHeatmapNavigation } from './HeatmapNavigation';
import { safePlot, safePurge, safeResize } from './treatmentPlotly';
import { TreatmentContext } from './DataWindowVD2';
import { fetchSelection, postTreatment, updateSelectionConfig } from './api/treatmentClient';
import { capturePreviewRanges, previewCurve } from './treatmentPreviewCurves';
import './css/TopSection.css';
import TreatmentError from './components/TreatmentError';

const NO_COMPARISON_CURVES = { kinetics: [], spectrum: [] };
const HEATMAP_MARGIN = { t: 14, r: 8, b: 8, l: 8 };
const FULL_HEATMAP_MARGIN = { t: 12, r: 56, b: 46, l: 62 };
const HEATMAP_X_DOMAIN = [0.15, 0.83];
const HEATMAP_Y_DOMAIN = [0.18, 0.8];

function clampCursor(value, fallback) {
  const parsed = Number.parseInt(value, 10);
  if (Number.isNaN(parsed)) {
    return fallback;
  }
  return parsed;
}

function interpolateValue(index, fullLength, values) {
  if (!values?.length) {
    return index;
  }
  if (values.length === 1 || fullLength <= 1) {
    return values[0];
  }

  const position = (Math.max(0, Math.min(fullLength - 1, index)) / (fullLength - 1)) *
    (values.length - 1);
  const left = Math.floor(position);
  const right = Math.min(values.length - 1, left + 1);
  const fraction = position - left;
  return values[left] + (values[right] - values[left]) * fraction;
}

function nearestFullIndex(value, fullLength, values) {
  if (!values?.length || fullLength <= 1) {
    return Math.max(0, Math.round(value || 0));
  }

  let nearestIndex = 0;
  let nearestDistance = Number.POSITIVE_INFINITY;
  values.forEach((candidate, index) => {
    const distance = Math.abs(candidate - value);
    if (distance < nearestDistance) {
      nearestDistance = distance;
      nearestIndex = index;
    }
  });

  const ratio = values.length <= 1 ? 0 : nearestIndex / (values.length - 1);
  return Math.max(0, Math.min(fullLength - 1, Math.round(ratio * (fullLength - 1))));
}

function moveBand(start, end, length, delta, toPixel, toIndex, mode) {
  if (length <= 1 || delta === 0) return [start, end];
  const first = toPixel(start);
  const last = toPixel(end);
  if (mode === 'start') return [toIndex(first + delta), end];
  if (mode === 'end') return [start, toIndex(last + delta)];

  const edges = [toPixel(0), toPixel(length - 1)];
  const minimumShift = Math.min(...edges) - Math.min(first, last);
  const maximumShift = Math.max(...edges) - Math.max(first, last);
  const shift = Math.max(minimumShift, Math.min(maximumShift, delta));
  return [toIndex(first + shift), toIndex(last + shift)];
}

export function SelectionHeatmap({ selection, onSelectRange, onPreviewRange, fillPanel,
  reference, drawingReference, onReference, selectionDisabled = false }) {
  const shellRef = useRef(null);
  const plotRef = useRef(null);
  const dragStateRef = useRef(null);
  const visualSelectionRef = useRef(null);
  const pendingPreviewRef = useRef(null);
  const previewFrameRef = useRef(null);
  const [metrics, setMetrics] = useState(null);
  const [visualSelection, setVisualSelection] = useState(null);
  const [referenceDraft, setReferenceDraft] = useState(null);
  const margin = fillPanel ? FULL_HEATMAP_MARGIN : HEATMAP_MARGIN;

  const readPlotMetrics = useCallback((rect) => {
    const plotNode = plotRef.current;
    const xAxis = plotNode?._fullLayout?.xaxis;
    const yAxis = plotNode?._fullLayout?.yaxis;
    const xOffset = Number.isFinite(xAxis?._offset) ? xAxis._offset : margin.l;
    const yOffset = Number.isFinite(yAxis?._offset) ? yAxis._offset : margin.t;
    const innerWidth = Number.isFinite(xAxis?._length)
      ? xAxis._length
      : rect.width - margin.l - margin.r;
    const innerHeight = Number.isFinite(yAxis?._length)
      ? yAxis._length
      : rect.height - margin.t - margin.b;

    return {
      width: rect.width,
      height: rect.height,
      xOffset,
      yOffset,
      innerWidth: Math.max(1, innerWidth),
      innerHeight: Math.max(1, innerHeight),
    };
  }, [margin]);

  useEffect(() => {
    if (dragStateRef.current) {
      const { captureTarget, pointerId } = dragStateRef.current;
      dragStateRef.current = null;
      if (captureTarget?.hasPointerCapture?.(pointerId)) {
        captureTarget.releasePointerCapture(pointerId);
      }
      if (previewFrameRef.current) {
        window.cancelAnimationFrame(previewFrameRef.current);
        previewFrameRef.current = null;
      }
      pendingPreviewRef.current = null;
      setReferenceDraft(null);
    }
    if (!selection?.cursors) {
      visualSelectionRef.current = null;
      setVisualSelection(null);
      return;
    }

    const nextVisualSelection = {
      x1: selection.cursors.x1,
      x2: selection.cursors.x2,
      y1: selection.cursors.y1,
      y2: selection.cursors.y2,
    };
    visualSelectionRef.current = nextVisualSelection;
    setVisualSelection(nextVisualSelection);
  }, [selection]);

  useEffect(() => {
    const plotNode = plotRef.current;
    return () => {
      if (previewFrameRef.current) {
        window.cancelAnimationFrame(previewFrameRef.current);
      }
      safePurge(plotNode);
    };
  }, []);

  const schedulePreview = (nextSelection) => {
    if (!onPreviewRange) {
      return;
    }

    pendingPreviewRef.current = nextSelection;
    if (previewFrameRef.current) {
      return;
    }

    previewFrameRef.current = window.requestAnimationFrame(() => {
      previewFrameRef.current = null;
      if (pendingPreviewRef.current) {
        onPreviewRange(pendingPreviewRef.current);
      }
    });
  };

  useEffect(() => {
    const shellNode = shellRef.current;
    if (!shellNode) {
      return undefined;
    }

    const updateMetrics = () => {
      const rect = shellNode.getBoundingClientRect();
      setMetrics(readPlotMetrics(rect));
    };

    updateMetrics();
    const resizeObserver = new ResizeObserver(updateMetrics);
    resizeObserver.observe(shellNode);
    return () => resizeObserver.disconnect();
  }, [readPlotMetrics]);

  const heatmapForPlot = selection?.heatmap;
  const timeScaleForPlot = selection?.kinetics?.time_scale || '';
  const updateMetricsFromShell = useCallback(() => {
    const shellNode = shellRef.current;
    if (shellNode) {
      setMetrics(readPlotMetrics(shellNode.getBoundingClientRect()));
    }
  }, [readPlotMetrics]);

  useEffect(() => {
    const plotNode = plotRef.current;
    if (!plotNode || !heatmapForPlot) {
      return undefined;
    }

    const timeTitle = timeScaleForPlot && timeScaleForPlot !== '??'
      ? `Time delay, ${timeScaleForPlot}`
      : 'Time delay';
    safePlot(
      plotNode,
      [
        {
          z: heatmapForPlot.z,
          x: heatmapForPlot.wavelengths,
          y: heatmapForPlot.timedelays,
          type: 'heatmap',
          colorscale: 'Viridis',
          colorbar: fillPanel ? { x: 1, y: 0.5, len: 1, thickness: 14 } : {
            x: 0.9,
            y: 0.49,
            len: 0.62,
            thickness: 22,
          },
        },
      ],
      {
        margin,
        paper_bgcolor: 'rgba(0,0,0,0)',
        plot_bgcolor: 'rgba(0,0,0,0)',
        font: { color: '#e5e7eb' },
        xaxis: {
          domain: fillPanel ? [0, 1] : HEATMAP_X_DOMAIN,
          title: fillPanel ? { text: 'Wavelength, nm' } : 'Wavelength, nm',
          gridcolor: 'rgba(148, 163, 184, 0.26)',
          zerolinecolor: 'rgba(148, 163, 184, 0.35)',
        },
        yaxis: {
          domain: fillPanel ? [0, 1] : HEATMAP_Y_DOMAIN,
          title: fillPanel ? { text: timeTitle } : `Time delay, ${timeScaleForPlot}`.trim(),
          gridcolor: 'rgba(148, 163, 184, 0.26)',
          zerolinecolor: 'rgba(148, 163, 184, 0.35)',
        },
        dragmode: 'pan',
        uirevision: timeTitle,
      },
      {
        responsive: true,
        displayModeBar: false,
        doubleClick: 'reset+autosize',
        scrollZoom: true,
      }
    ).then(updateMetricsFromShell);
  }, [fillPanel, heatmapForPlot, margin, timeScaleForPlot, updateMetricsFromShell]);

  useEffect(() => {
    const plotNode = plotRef.current;
    const resizeObserver = new ResizeObserver(() => {
      safeResize(plotNode).then(updateMetricsFromShell);
    });
    resizeObserver.observe(plotNode);

    return () => resizeObserver.disconnect();
  }, [updateMetricsFromShell]);

  const navigation = useHeatmapNavigation(plotRef, shellRef, updateMetricsFromShell);

  const getClampedLocalPoint = (event) => {
    const shellNode = shellRef.current;
    if (!shellNode) {
      return null;
    }

    const rect = shellNode.getBoundingClientRect();
    const plotMetrics = readPlotMetrics(rect);
    const { xOffset, yOffset, innerWidth, innerHeight } = plotMetrics;
    if (innerWidth <= 0 || innerHeight <= 0) {
      return null;
    }

    const localX = Math.min(
      Math.max(event.clientX - rect.left, xOffset),
      xOffset + innerWidth
    );
    const localY = Math.min(
      Math.max(event.clientY - rect.top, yOffset),
      yOffset + innerHeight
    );

    return {
      localX,
      localY,
      xOffset,
      yOffset,
      innerWidth,
      innerHeight,
    };
  };

  const normalizeSelectionIndexes = (nextSelection) => {
    const xLength = selection?.file_info?.wavelengths_length || 0;
    const yLength = selection?.file_info?.timedelays_length || 0;
    if (xLength === 0 || yLength === 0) {
      return null;
    }

    const normalizePair = (start, end, length) => {
      if (length === 1) return [0, 1];
      let left = Math.max(0, Math.min(length - 1, start));
      let right = Math.max(0, Math.min(length - 1, end));
      if (left > right) {
        [left, right] = [right, left];
      }
      if (left === right) {
        if (right < length - 1) {
          right += 1;
        } else if (left > 0) {
          left -= 1;
        }
      }
      return [left, right];
    };

    const [x1, x2] = normalizePair(nextSelection.x1, nextSelection.x2, xLength);
    const [y1, y2] = normalizePair(nextSelection.y1, nextSelection.y2, yLength);
    return { x1, x2, y1, y2 };
  };

  const xIndexFromPoint = (point) => {
    const xLength = selection?.file_info?.wavelengths_length || 0;
    if (xLength === 0 || !point) {
      return 0;
    }

    const xAxis = plotRef.current?._fullLayout?.xaxis;
    const xValues = selection?.heatmap?.wavelengths || [];
    if (xAxis?.p2l && xValues.length > 0) {
      const fullAxis = selection?.spectrum?.x;
      return nearestFullIndex(xAxis.p2l(point.localX - point.xOffset), xLength,
        fullAxis?.length === xLength ? fullAxis : xValues);
    }

    const ratio = (point.localX - point.xOffset) / Math.max(1, point.innerWidth);
    return Math.round(Math.max(0, Math.min(1, ratio)) * (xLength - 1));
  };

  const yIndexFromPoint = (point) => {
    const yLength = selection?.file_info?.timedelays_length || 0;
    if (yLength === 0 || !point) {
      return 0;
    }

    const yAxis = plotRef.current?._fullLayout?.yaxis;
    const yValues = selection?.heatmap?.timedelays || [];
    if (yAxis?.p2l && yValues.length > 0) {
      const value = yAxis.p2l(point.localY - point.yOffset);
      const fullAxis = selection?.kinetics?.x;
      if (fullAxis?.length === yLength) return nearestFullIndex(value, yLength, fullAxis);
      return nearestFullIndex(value, yLength, yValues);
    }

    const ratio = (point.localY - point.yOffset) / Math.max(1, point.innerHeight);
    return Math.round((1 - Math.max(0, Math.min(1, ratio))) * (yLength - 1));
  };

  const handleRegionPointerDown = (event, axis, mode) => {
    if (selectionDisabled || event.button !== 0 || dragStateRef.current) {
      return;
    }

    event.preventDefault();
    const point = getClampedLocalPoint(event);
    if (!point) {
      return;
    }

    const startSelection = visualSelectionRef.current || {
      x1: selection.cursors.x1,
      x2: selection.cursors.x2,
      y1: selection.cursors.y1,
      y2: selection.cursors.y2,
    };

    const captureTarget = event.currentTarget;
    dragStateRef.current = {
      axis,
      mode,
      point,
      pointerId: event.pointerId,
      captureTarget,
      selection: startSelection,
    };
    captureTarget.setPointerCapture?.(event.pointerId);
  };

  const dragSelection = (point, dragState) => {
    const { selection: start, axis, mode } = dragState;
    const next = { ...start };
    if (axis !== 'y') {
      [next.x1, next.x2] = moveBand(start.x1, start.x2, selection.file_info.wavelengths_length,
        point.localX - dragState.point.localX, valueToX,
        pixel => xIndexFromPoint({ ...point, localX: pixel }), mode);
    }
    if (axis !== 'x') {
      [next.y1, next.y2] = moveBand(start.y1, start.y2, selection.file_info.timedelays_length,
        point.localY - dragState.point.localY, valueToY,
        pixel => yIndexFromPoint({ ...point, localY: pixel }), mode);
    }
    return normalizeSelectionIndexes(next);
  };

  const handlePointerMove = (event) => {
    const dragState = dragStateRef.current;
    if (selectionDisabled || !dragState || event.pointerId !== dragState.pointerId) return;
    const point = getClampedLocalPoint(event);
    if (!point) return;
    if (dragState.mode === 'reference') {
      const end = yIndexFromPoint(point);
      setReferenceDraft({ start: Math.min(end, dragState.startYIndex), stop: Math.max(end, dragState.startYIndex) });
      return;
    }
    const normalizedSelection = dragSelection(point, dragState);
    if (normalizedSelection && Object.keys(normalizedSelection).some(key =>
      normalizedSelection[key] !== visualSelectionRef.current?.[key])) {
      visualSelectionRef.current = normalizedSelection;
      setVisualSelection(normalizedSelection);
      schedulePreview(normalizedSelection);
    }
  };

  const finishDrag = (event) => {
    const dragState = dragStateRef.current;
    if (!dragState || event.pointerId !== dragState.pointerId) return;
    dragStateRef.current = null;
    const { captureTarget, pointerId } = dragState;
    if (captureTarget?.hasPointerCapture?.(pointerId)) {
      captureTarget.releasePointerCapture(pointerId);
    }
    const point = !selectionDisabled && event.type !== 'pointercancel' && getClampedLocalPoint(event);
    if (dragState.mode === 'reference') {
      setReferenceDraft(null);
      if (!point) return;
      const end = yIndexFromPoint(point);
      const start = Math.min(end, dragState.startYIndex);
      const stop = Math.max(end, dragState.startYIndex);
      if (stop > start) onReference?.({ start, stop });
      return;
    }

    if (previewFrameRef.current) {
      window.cancelAnimationFrame(previewFrameRef.current);
      previewFrameRef.current = null;
    }
    const hadPreview = Boolean(pendingPreviewRef.current);
    pendingPreviewRef.current = null;
    const original = dragState.selection;
    const next = (point && dragSelection(point, dragState)) || original;
    visualSelectionRef.current = next;
    setVisualSelection(next);
    if (Object.keys(next).some(key => next[key] !== original[key])) {
      onSelectRange?.(next);
    } else if (hadPreview) {
      onPreviewRange?.(null);
    }
  };

  useEffect(() => {
    window.addEventListener('pointermove', handlePointerMove);
    window.addEventListener('pointerup', finishDrag);
    window.addEventListener('pointercancel', finishDrag);
    return () => {
      window.removeEventListener('pointermove', handlePointerMove);
      window.removeEventListener('pointerup', finishDrag);
      window.removeEventListener('pointercancel', finishDrag);
    };
  });

  const valueToX = (value) => {
    const xLength = selection?.file_info?.wavelengths_length || 0;
    if (!metrics || xLength === 0) {
      return HEATMAP_MARGIN.l;
    }
    if (xLength <= 1) {
      return metrics.xOffset;
    }
    const xAxis = plotRef.current?._fullLayout?.xaxis;
    if (xAxis?.l2p) {
      return metrics.xOffset + xAxis.l2p(
        selection?.spectrum?.x?.[value] ?? interpolateValue(value, xLength, selection?.heatmap?.wavelengths || [])
      );
    }
    return metrics.xOffset + (value / (xLength - 1)) * metrics.innerWidth;
  };

  const valueToY = (value) => {
    const yLength = selection?.file_info?.timedelays_length || 0;
    if (!metrics || yLength === 0) {
      return HEATMAP_MARGIN.t;
    }
    if (yLength <= 1) {
      return metrics.yOffset;
    }
    const yAxis = plotRef.current?._fullLayout?.yaxis;
    if (yAxis?.l2p) {
      return metrics.yOffset + yAxis.l2p(
        selection?.kinetics?.x?.[value] ?? interpolateValue(value, yLength, selection?.heatmap?.timedelays || [])
      );
    }
    return metrics.yOffset + (1 - value / (yLength - 1)) * metrics.innerHeight;
  };

  const referenceBand = referenceDraft || reference;

  return (
    <div className="selection-heatmap-shell" ref={shellRef}>
      <div className="imshow-graph" ref={plotRef}></div>
      {!drawingReference && <HeatmapPan {...navigation} />}
      <div className={`selection-overlay${navigation.pan && !drawingReference ? ' plot-pan-active' : ''}`}
        style={selectionClip(metrics)}>
        {metrics && referenceBand && (
          <div className="spectral-reference-band" style={{
            left: metrics.xOffset, width: metrics.innerWidth,
            top: Math.min(valueToY(referenceBand.start), valueToY(referenceBand.stop)),
            height: Math.max(2, Math.abs(valueToY(referenceBand.start) - valueToY(referenceBand.stop))),
          }} />
        )}
        {metrics && drawingReference && <div className="spectral-reference-draw" style={{
          left: metrics.xOffset, width: metrics.innerWidth, top: metrics.yOffset, height: metrics.innerHeight,
        }} onPointerDown={event => {
          if (selectionDisabled || event.button !== 0 || dragStateRef.current) return;
          event.preventDefault();
          dragStateRef.current = { mode: 'reference', pointerId: event.pointerId, captureTarget: event.currentTarget,
            startYIndex: yIndexFromPoint(getClampedLocalPoint(event)) };
          event.currentTarget.setPointerCapture?.(event.pointerId);
        }} />}
        {metrics && visualSelection && !drawingReference && <TreatmentSelectionBands
          x1={valueToX(visualSelection.x1)} x2={valueToX(visualSelection.x2)}
          y1={valueToY(visualSelection.y1)} y2={valueToY(visualSelection.y2)}
          metrics={metrics} disabled={selectionDisabled} onDrag={handleRegionPointerDown} />}
      </div>
    </div>
  );
}

function clampSampleIndex(fullIndex, fullLength, sampleLength) {
  if (sampleLength <= 1 || fullLength <= 1) {
    return 0;
  }
  const ratio = Math.max(0, Math.min(1, fullIndex / (fullLength - 1)));
  return Math.round(ratio * (sampleLength - 1));
}

function mean(values) {
  const finiteValues = values.filter((value) => Number.isFinite(value));
  if (finiteValues.length === 0) {
    return null;
  }
  return finiteValues.reduce((total, value) => total + value, 0) / finiteValues.length;
}

function buildPreviewCurves(selection, selectedRange) {
  const z = selection?.heatmap?.z || [];
  const wavelengths = selection?.heatmap?.wavelengths || [];
  const timedelays = selection?.heatmap?.timedelays || [];
  const xLength = selection?.file_info?.wavelengths_length || wavelengths.length;
  const yLength = selection?.file_info?.timedelays_length || timedelays.length;

  if (!selectedRange || z.length === 0 || wavelengths.length === 0 || timedelays.length === 0) {
    return null;
  }

  const x1 = clampSampleIndex(selectedRange.x1, xLength, wavelengths.length);
  const x2 = clampSampleIndex(selectedRange.x2 - 1, xLength, wavelengths.length);
  const y1 = clampSampleIndex(selectedRange.y1, yLength, timedelays.length);
  const y2 = clampSampleIndex(selectedRange.y2 - 1, yLength, timedelays.length);
  const xStart = Math.min(x1, x2);
  const xEnd = Math.max(x1, x2);
  const yStart = Math.min(y1, y2);
  const yEnd = Math.max(y1, y2);

  const kinetics = z.map((row) => mean((row || []).slice(xStart, xEnd + 1)));
  const spectrum = wavelengths.map((_, colIndex) => {
    const values = [];
    for (let rowIndex = yStart; rowIndex <= yEnd; rowIndex += 1) {
      values.push(z[rowIndex]?.[colIndex]);
    }
    return mean(values);
  });

  return {
    kinetics: {
      x: timedelays,
      y: kinetics,
      time_scale: selection.kinetics?.time_scale || '',
    },
    spectrum: {
      x: wavelengths,
      y: spectrum,
    },
  };
}

const TopSection = ({ fillPanel = false }) => {
  const treatmentContext = useContext(TreatmentContext);
  const treatmentSessionId = treatmentContext?.treatmentSessionId || '';
  const selectionRefreshToken = treatmentContext?.selectionRefreshToken || 0;
  const requestSelectionRefresh = treatmentContext?.requestSelectionRefresh;
  const comparisonCurves = treatmentContext?.comparisonCurves || NO_COMPARISON_CURVES;
  const setComparisonCurves = treatmentContext?.setComparisonCurves;

  const [loadedSelection, setLoadedSelection] = useState(null);
  const selection = loadedSelection?.sessionId === treatmentSessionId ? loadedSelection.data : null;
  const [error, setError] = useState('');
  const [isLoading, setIsLoading] = useState(true);
  const [isSaving, setIsSaving] = useState(false);
  const [previewRange, setPreviewRange] = useState(null);
  const [referenceDraw, setReferenceDraw] = useState(null);
  const [lockedRanges, setLockedRanges] = useState(null);
  const rangeLock = useRef(null);

  function setRangeLock(ranges) {
    rangeLock.current = ranges;
    setLockedRanges(ranges);
  }
  const [draft, setDraft] = useState({
    activeDataType: '',
    mapIndex: 0,
    x1: 0,
    x2: 1,
    y1: 0,
    y2: 1,
  });

  const previewBusy = isLoading || isSaving;
  const current = useMemo(() => selection && previewCurve(selection), [selection]);
  const active = useMemo(() => {
    const previewCurves = buildPreviewCurves(selection, previewRange);
    return previewCurves ? { ...current, ...previewCurves } : current;
  }, [current, selection, previewRange]);

  useEffect(() => {
    let cancelled = false;

    setIsLoading(true);
    const requestedRanges = rangeLock.current;
    const pendingSelection = requestedRanges
      ? fetchSelection(treatmentSessionId, requestedRanges)
      : fetchSelection(treatmentSessionId);
    pendingSelection.then((payload) => {
        if (cancelled) {
          return;
        }

        const selected = payload.selection;
        const nextSelection = /_(?:fluo|fluorescence(?:_v\d+)?)\.dat$/i.test(selected.file_info?.file_path)
          ? { ...selected, fluorescence: true, kinetics: { ...selected.kinetics, time_scale: 'µs' } }
          : selected;
        const lockApplied = !requestedRanges || nextSelection.locked_ranges_status;
        setLoadedSelection({
          sessionId: treatmentSessionId,
          data: lockApplied ? nextSelection : { ...nextSelection, locked_ranges_status: 'unavailable' },
        });
        setDraft({
          activeDataType: nextSelection.active_data_type,
          mapIndex: nextSelection.map_index,
          x1: nextSelection.cursors.x1,
          x2: nextSelection.cursors.x2,
          y1: nextSelection.cursors.y1,
          y2: nextSelection.cursors.y2,
        });
        setPreviewRange(null);
        setError('');
      })
      .catch((err) => {
        if (!cancelled) {
          setLoadedSelection(null);
          setError(err.message === 'Assign at least one input file before using selection tools'
            ? '' : err.message);
        }
      })
      .finally(() => {
        if (!cancelled) {
          setIsLoading(false);
        }
      });

    return () => {
      cancelled = true;
    };
  }, [selectionRefreshToken, treatmentSessionId]);

  const applySelection = async () => {
    setIsSaving(true);
    try {
      await updateSelectionConfig(treatmentSessionId, {
        active_data_type: draft.activeDataType,
        map_index: clampCursor(draft.mapIndex, 0),
        selection: {
          x1: clampCursor(draft.x1, 0),
          x2: clampCursor(draft.x2, 1),
          y1: clampCursor(draft.y1, 0),
          y2: clampCursor(draft.y2, 1),
        },
      });
      setError('');
      if (requestSelectionRefresh) {
        requestSelectionRefresh();
      }
    } catch (err) {
      setError(err.message);
    } finally {
      setIsSaving(false);
    }
  };

  const handleHeatmapSelection = async (nextSelection) => {
    if (!selection) {
      return;
    }

    setPreviewRange(null);
    setDraft((current) => ({
      ...current,
      x1: nextSelection.x1,
      x2: nextSelection.x2,
      y1: nextSelection.y1,
      y2: nextSelection.y2,
    }));
    setIsSaving(true);
    try {
      await updateSelectionConfig(treatmentSessionId, {
        active_data_type: draft.activeDataType || selection.active_data_type,
        map_index: clampCursor(draft.mapIndex, selection.map_index),
        selection: nextSelection,
      });
      if (rangeLock.current) setRangeLock(capturePreviewRanges(selection, nextSelection));
      setError('');
      requestSelectionRefresh?.();
    } catch (err) {
      setError(err.message);
    } finally {
      setIsSaving(false);
    }
  };

  const handleHeatmapPreview = (nextSelection) => {
    setPreviewRange(nextSelection);
    const range = nextSelection || selection.cursors;
    setDraft((current) => ({
      ...current,
      x1: range.x1,
      x2: range.x2,
      y1: range.y1,
      y2: range.y2,
    }));
  };

  const stepMap = async (direction) => {
    if (!selection) {
      return;
    }

    const nextMapIndex = Math.max(
      0,
      Math.min(
        selection.file_info.number_maps - 1,
        clampCursor(draft.mapIndex, selection.map_index) + direction
      )
    );

    setDraft((current) => ({
      ...current,
      mapIndex: String(nextMapIndex),
    }));

    setIsSaving(true);
    try {
      await updateSelectionConfig(treatmentSessionId, {
        active_data_type: draft.activeDataType,
        map_index: nextMapIndex,
        selection: {
          x1: clampCursor(draft.x1, 0),
          x2: clampCursor(draft.x2, 1),
          y1: clampCursor(draft.y1, 0),
          y2: clampCursor(draft.y2, 1),
        },
      });
      setError('');
      if (requestSelectionRefresh) {
        requestSelectionRefresh();
      }
    } catch (err) {
      setError(err.message);
    } finally {
      setIsSaving(false);
    }
  };

  const renderContent = () => {
    if (!selection) {
      if (isLoading) return <p>Loading selection preview...</p>;
      return (
        <div style={{ padding: '16px' }}>
          {error ? <><TreatmentError message={error} /><button data-help="Request the selected preview again."
            type="button" onClick={requestSelectionRefresh}>Retry preview</button></> : (
            <p>{treatmentContext?.treatmentProfile === 'V0'
              ? 'Open a V0 H5 recording or OD DAT file from the folder tree.'
              : 'Choose a folder or manifest, then assign input files to preview.'}</p>
          )}
        </div>
      );
    }

    const lockStatus = lockedRanges && selection.locked_ranges_status;
    const lockUnavailable = ['incompatible_time_unit', 'outside_axes', 'unavailable'].includes(lockStatus);
    const lockMessage = {
      incompatible_time_unit: 'Locked delay range uses an incompatible time unit.',
      outside_axes: 'Locked ranges are outside this file’s axes.',
      unavailable: 'The server did not apply the locked ranges.',
      clipped: 'Locked ranges are clipped to this file’s axes.',
    }[lockStatus];

    const referenceSource = treatmentContext?.treatmentProfile === 'VD2' && selection.spectral_reference_source;
    const drawingReference = Boolean(referenceSource && referenceDraw === referenceSource);
    const reference = referenceSource && selection.spectral_reference?.source === referenceSource
      ? selection.spectral_reference : null;
    const saveReference = async (range) => {
      setReferenceDraw(null);
      setIsSaving(true);
      try {
        const payload = await postTreatment(treatmentSessionId, '/api/treatment/session/config', {
          spectral_reference: range && { ...range, source: referenceSource },
        });
        treatmentContext?.setReferenceSession?.(payload);
        setError('');
        requestSelectionRefresh?.();
      } catch (err) {
        setError(err.message);
      } finally {
        setIsSaving(false);
      }
    };
    return (
      <>
        <div className="selection-controls">
          <label>
            Data
            <select data-help="Choose the input to display when you apply the selection."
              value={draft.activeDataType}
              disabled={previewBusy}
              onChange={(event) =>
                setDraft((current) => ({
                  ...current,
                  activeDataType: event.target.value,
                }))
              }
            >
              {selection.assigned_data_types.map((item) => (
                <option key={item} value={item}>
                  {item}
                </option>
              ))}
            </select>
          </label>
          <label>
            Map
            <input data-help="Enter the index of the map to inspect."
              type="number"
              min="0"
              max={Math.max(0, selection.file_info.number_maps - 1)}
              value={draft.mapIndex}
              disabled={previewBusy}
              onChange={(event) =>
                setDraft((current) => ({
                  ...current,
                  mapIndex: event.target.value,
                }))
              }
            />
          </label>
          <button data-help="Select the preceding map."
            onClick={() => stepMap(-1)}
            disabled={previewBusy || selection.file_info.number_maps <= 1}
          >
            Prev
          </button>
          <button data-help="Select the following map."
            onClick={() => stepMap(1)}
            disabled={previewBusy || selection.file_info.number_maps <= 1}
          >
            Next
          </button>
          <button data-help="Refresh the preview with the selected input and map number." onClick={applySelection} disabled={previewBusy}>
            Apply
          </button>
          {referenceSource && <button data-help="Toggle drawing a pre-pulse reference on the preview."
            type="button" aria-pressed={drawingReference} disabled={previewBusy}
            onClick={() => setReferenceDraw(drawingReference ? null : referenceSource)}>
            {drawingReference ? 'Cancel drawing' : 'Draw pre-pulse window'}
          </button>}
          {reference && <button data-help="Remove the current pre-pulse window." type="button" disabled={previewBusy} onClick={() => saveReference(null)}>
            Clear pre-pulse window
          </button>}
          <label className="treatment-lock-ranges" title="Keep the wavelength and delay ranges when opening another file">
            <input type="checkbox" checked={Boolean(lockedRanges)} disabled={previewBusy}
              onChange={(event) => setRangeLock(event.target.checked ? capturePreviewRanges(selection) : null)} />
            Lock ranges
          </label>
        </div>
        <div className="selection-path">{selection.fluorescence && <strong>Fluorescence · mean − Bruit (counts) · </strong>}{selection.file_info.file_path}</div>
        {lockMessage && <p role="status">{lockMessage}</p>}
        {drawingReference && <p role="status">Drag along the time axis to mark a window before the pulse.</p>}
        {reference && <small>Pre-pulse: {selection.kinetics.x[reference.start]?.toPrecision(5)}–{selection.kinetics.x[reference.stop]?.toPrecision(5)} {selection.kinetics.time_scale}</small>}
        <TreatmentError message={error} />
        <div className="top-plot-grid">
          <div className="left-column">
            <div className="imshow-wrapper">
              <SelectionHeatmap
                selection={selection}
                fillPanel={fillPanel}
                onSelectRange={handleHeatmapSelection}
                onPreviewRange={handleHeatmapPreview}
                selectionDisabled={previewBusy}
                reference={reference}
                drawingReference={drawingReference}
                onReference={saveReference}
              />
            </div>
          </div>
          <TreatmentPreviewPlots active={active} comparisons={comparisonCurves} setComparisons={setComparisonCurves}
            addDisabled={previewBusy || Boolean(previewRange) || lockUnavailable} />
        </div>
      </>
    );
  };

  return <div className={`top-section-container${!selection ? ' is-empty' : ''}`} aria-busy={previewBusy}>
    {renderContent()}
  </div>;
};

export default TopSection;
