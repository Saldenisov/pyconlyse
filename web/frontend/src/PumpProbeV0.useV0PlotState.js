import { useEffect, useMemo, useRef } from 'react';
import { heatmapAxis, selectionAround, physicalSelection } from './pump-probe-v0/heatmapAxes';
import { ACQUISITION_WAVELENGTH_RANGE, acquisitionWavelengthLayout } from './pump-probe-v0/acquisitionWavelength';
import { STAGE_MIN_MM, STAGE_MAX_MM, MM_PER_PS, clamp, indexesInRange, averageRows, averageColumns, nearestIndex } from './pump-probe-v0/shared';

const EMPTY_SPECTRA = { signal: [], reference: [], background_available: false };

function sameValues(left, right) {
  return left.length === right.length && left.every((value, index) => value === right[index]);
}

function useAcquisitionOdTrace(wavelengths, row, name) {
  const previous = useRef(null);
  const indexes = indexesInRange(wavelengths, ACQUISITION_WAVELENGTH_RANGE);
  const x = indexes.map(index => wavelengths[index]);
  const y = indexes.map(index => row[index] ?? null);
  const trace = previous.current;
  if (!trace || trace.name !== name || !sameValues(trace.x, x) || !sameValues(trace.y, y)) {
    previous.current = { x, y, name, type: 'scatter', mode: 'lines', line: { color: '#7ee787', width: 2.4 } };
  }
  return previous.current;
}

export function useV0PlotState({
  settings, hardwareConfig, samplePositionMm, sampleTargetMm, backendState,
  localPositionMm, setLocalPositionMm, localElectronState, localFaradayClosed,
  selectedWavelengthRange, selectedDelayRange,
  plotRevision, hardwareInitStatus, treatmentPreview, spectraViewMode,
  savedKinetics, setSavedKinetics, kineticCounter, setKineticCounter, savedOdSpectra,
  setSavedOdSpectra, odSpectrumCounter, setOdSpectrumCounter, displayedOdDataset,
  fileOdLoaded, liveWavelengths, wavelengths, visibleRawDataset, delays, heatmap, liveOd,
  currentIndex, activeCurrentIndex,
}) {
  const realTime = backendState?.real_time ?? false;
  const faradayClosed = backendState?.faraday_closed ?? localFaradayClosed;
  const electronState = backendState?.electron_state || localElectronState;
  const positionMm = backendState?.position_mm ?? localPositionMm;
  const setPositionMm = backendState?.set_position_mm ?? localPositionMm;
  const activeControlMode = hardwareConfig.controlMode;
  const hardwareChecks = hardwareInitStatus?.checks || [];
  const failedHardwareChecks = hardwareChecks.filter((check) => !check.ok);
  const sampleDisplayPositionMm = activeControlMode === 'tango'
    ? (backendState?.sample_position_mm ?? samplePositionMm)
    : samplePositionMm;
  const sampleDisplayTargetMm = activeControlMode === 'tango'
    ? (backendState?.sample_set_position_mm ?? sampleTargetMm)
    : sampleTargetMm;
  const delayStats = useMemo(() => {
    const finiteDelays = delays.filter((value) => Number.isFinite(value));
    if (!finiteDelays.length) {
      return { pointCount: 0, kineticPs: 0, totalPs: 0 };
    }
    const minDelay = Math.min(...finiteDelays);
    const maxDelay = Math.max(...finiteDelays);
    return {
      pointCount: finiteDelays.length,
      kineticPs: Math.max(0, maxDelay),
      totalPs: maxDelay - minDelay,
    };
  }, [delays]);

  useEffect(() => {
    if (backendState) {
      return;
    }
    const delayPs = delays[currentIndex] || 0;
    setLocalPositionMm(clamp(-(delayPs + settings.realZeroPs) * MM_PER_PS, STAGE_MIN_MM, STAGE_MAX_MM));
  }, [backendState, currentIndex, delays, settings.realZeroPs]);

  const spectra = backendState?.spectra || EMPTY_SPECTRA;

  const completedHeatmap = backendState || fileOdLoaded
    ? heatmap
    : heatmap.map((row, index) => (
      index <= activeCurrentIndex ? row : row.map(() => null)
    ));
  const kineticWavelength = 445;
  const kineticIndex = wavelengths.reduce((bestIndex, wavelength, index) => (
    Math.abs(wavelength - kineticWavelength) < Math.abs(wavelengths[bestIndex] - kineticWavelength)
      ? index
      : bestIndex
  ), 0);
  const delayStep = Math.abs((delays[1] ?? delays[0] + 1) - (delays[0] ?? 0)) || 1;
  const wavelengthAxis = heatmapAxis(wavelengths);
  const delayAxis = heatmapAxis(delays);
  const defaultWavelengthRange = selectionAround(wavelengthAxis, kineticIndex, wavelengthAxis.positional ? 0.49 : 10);
  const defaultDelayRange = selectionAround(delayAxis, activeCurrentIndex, delayAxis.positional ? 0.49 : delayStep);
  const activeWavelengthRange = selectedWavelengthRange || defaultWavelengthRange;
  const activeDelayRange = selectedDelayRange || defaultDelayRange;
  const selectedWavelengthIndexes = indexesInRange(wavelengthAxis.coordinates, activeWavelengthRange);
  const selectedDelayIndexes = indexesInRange(delayAxis.coordinates, activeDelayRange);
  const safeWavelengthIndexes = selectedWavelengthIndexes.length
    ? selectedWavelengthIndexes
    : [kineticIndex];
  const safeDelayIndexes = selectedDelayIndexes.length
    ? selectedDelayIndexes
    : [activeCurrentIndex];
  const selectedRowsOd = averageRows(heatmap, safeDelayIndexes);
  const selectedRowsHaveData = selectedRowsOd.some((value) => value !== null && value !== undefined);
  const selectedOd = fileOdLoaded ? selectedRowsOd : (selectedRowsHaveData ? selectedRowsOd : (liveOd || selectedRowsOd));
  const kineticTrace = averageColumns(heatmap, safeWavelengthIndexes);
  const selectedPhysicalWavelengths = physicalSelection(wavelengths, safeWavelengthIndexes);
  const selectedPhysicalDelays = physicalSelection(delays, safeDelayIndexes);
  const selectedWavelengthLabel = `${selectedPhysicalWavelengths[0].toFixed(1)}-${selectedPhysicalWavelengths[1].toFixed(1)} nm${wavelengthAxis.positional ? `; pixels ${safeWavelengthIndexes[0]}-${safeWavelengthIndexes[safeWavelengthIndexes.length - 1]}` : ''}`;
  const selectedDelayLabel = `${selectedPhysicalDelays[0].toFixed(2)}-${selectedPhysicalDelays[1].toFixed(2)} ps${delayAxis.positional ? `; rows ${safeDelayIndexes[0]}-${safeDelayIndexes[safeDelayIndexes.length - 1]}` : ''}`;
  const acquisitionOdTrace = useAcquisitionOdTrace(
    wavelengths, averageRows(completedHeatmap, safeDelayIndexes), `selection ${selectedDelayLabel}`,
  );
  const acquisitionOdAvailable = acquisitionOdTrace.y.some(Number.isFinite);
  const rawDelayIndexes = fileOdLoaded ? safeDelayIndexes : visibleRawDataset?.delays?.length
    ? indexesInRange(visibleRawDataset.delays, selectedPhysicalDelays)
    : [];
  const rawSafeDelayIndexes = rawDelayIndexes.length
    ? rawDelayIndexes
    : (visibleRawDataset?.delays?.length
      ? [nearestIndex(visibleRawDataset.delays, (selectedPhysicalDelays[0] + selectedPhysicalDelays[1]) / 2)]
      : []);
  const showRawSpectra = spectraViewMode === 'raw' && visibleRawDataset?.channels?.length;
  const rawColors = ['#f1c84b', '#33c5ff', '#f05d5e', '#c798ff', '#7ee787', '#ff9f43'];
  const savedKineticColors = ['#33c5ff', '#f1c84b', '#c798ff', '#ff9f43', '#7ee787', '#ff6b9a', '#9fb7ff'];
  const currentOdSource = fileOdLoaded
    ? `${displayedOdDataset.file_name || 'OD file'}${treatmentPreview ? ' (preview)' : ''}`
    : 'live';

  const addKineticTrace = () => {
    const nextIndex = kineticCounter;
    const nextColor = savedKineticColors[(nextIndex - 1) % savedKineticColors.length];
    setSavedKinetics((current) => ([
      ...current,
      {
        id: `kinetic-${Date.now()}-${nextIndex}`,
        label: `K${nextIndex}`,
        source: currentOdSource,
        wavelengthRange: [...activeWavelengthRange],
        wavelengthLabel: selectedWavelengthLabel,
        x: [...delays],
        y: kineticTrace.map((value) => (value ?? null)),
        color: nextColor,
      },
    ]));
    setKineticCounter((value) => value + 1);
  };

  const removeKineticTrace = (id) => {
    setSavedKinetics((current) => current.filter((trace) => trace.id !== id));
  };

  const addOdSpectrumTrace = () => {
    if (!acquisitionOdAvailable) return;
    const nextIndex = odSpectrumCounter;
    const nextColor = savedKineticColors[(nextIndex - 1) % savedKineticColors.length];
    setSavedOdSpectra((current) => ([
      ...current,
      {
        id: `od-spectrum-${Date.now()}-${nextIndex}`,
        label: `S${nextIndex}`,
        source: currentOdSource,
        delayRange: [...activeDelayRange],
        delayLabel: selectedDelayLabel,
        x: [...acquisitionOdTrace.x],
        y: [...acquisitionOdTrace.y],
        color: nextColor,
      },
    ]));
    setOdSpectrumCounter((value) => value + 1);
  };

  const removeOdSpectrumTrace = (id) => {
    setSavedOdSpectra((current) => current.filter((trace) => trace.id !== id));
  };

  const plotTheme = useMemo(() => ({
    paper_bgcolor: '#11151b',
    plot_bgcolor: '#07090d',
    font: { color: '#d9dde4', family: 'Segoe UI, Arial, sans-serif' },
    margin: { l: 58, r: 18, t: 20, b: 48 },
    uirevision: `pump-probe-v0-${plotRevision}`,
    dragmode: 'pan',
    xaxis: {
      gridcolor: '#26313b',
      zerolinecolor: '#59636d',
      title: { text: 'Wavelength, nm' },
    },
    yaxis: {
      gridcolor: '#26313b',
      zerolinecolor: '#59636d',
    },
  }), [plotRevision]);

  const spectraData = showRawSpectra
    ? visibleRawDataset.channels.map((channel, index) => ({
      x: visibleRawDataset.wavelengths,
      y: averageRows(channel.values || [], rawSafeDelayIndexes),
      type: 'scatter',
      mode: 'lines',
      name: channel.label || channel.key,
      line: { color: rawColors[index % rawColors.length], width: index < 3 ? 2 : 1.5 },
    }))
    : [
      {
        x: liveWavelengths,
        y: spectra.signal,
        type: 'scatter',
        mode: 'lines',
        name: spectra.signal_label || 'Is',
        line: { color: '#f05d5e', width: 2 },
      },
      {
        x: liveWavelengths,
        y: spectra.reference,
        type: 'scatter',
        mode: 'lines',
        name: spectra.reference_label || 'Ir',
        line: { color: '#33c5ff', width: 2 },
      },
      ...(spectra.background_available === false ? [] : [{
        x: liveWavelengths,
        y: spectra.background,
        type: 'scatter',
        mode: 'lines',
        name: spectra.background_label || 'BG',
        line: { color: '#f1c84b', width: 1.5 },
      }]),
    ];
  const spectraTitle = showRawSpectra
    ? `Raw spectrum (${visibleRawDataset.file_name || 'ZIP'})`
    : 'Current spectra';

  const spectraLayout = {
    ...plotTheme,
    yaxis: { ...plotTheme.yaxis, title: { text: 'Amplitude' } },
    legend: { orientation: 'h', y: 1.16, x: 0 },
  };

  const savedOdSpectrumData = useMemo(() => savedOdSpectra.map((trace) => ({
    x: trace.x,
    y: trace.y,
    type: 'scatter',
    mode: 'lines',
    name: `${trace.label} ${trace.delayLabel}`,
    line: { color: trace.color, width: 1.8, dash: 'dot' },
    hovertemplate: `${trace.label}<br>%{x:.1f} nm<br>OD=%{y:.5f}<extra>${trace.source}</extra>`,
  })), [savedOdSpectra]);
  const odSpectrumData = [
    ...savedOdSpectrumData,
    {
      x: wavelengths,
      y: selectedOd,
      type: 'scatter',
      mode: 'lines',
      name: `selection ${selectedDelayLabel}`,
      line: { color: '#7ee787', width: 2.4 },
    },
  ];

  const odSpectrumLayout = useMemo(() => ({
    ...plotTheme,
    yaxis: { ...plotTheme.yaxis, title: { text: 'delta O.D.' }, range: [-0.006, 0.006] },
  }), [plotTheme]);

  const acquisitionCurrentOd = useMemo(
    () => acquisitionOdAvailable ? [acquisitionOdTrace] : [],
    [acquisitionOdAvailable, acquisitionOdTrace],
  );
  const acquisitionOdSpectra = useMemo(
    () => [...savedOdSpectrumData, ...acquisitionCurrentOd], [savedOdSpectrumData, acquisitionCurrentOd],
  );
  const acquisitionOdLayout = useMemo(() => acquisitionWavelengthLayout(odSpectrumLayout), [odSpectrumLayout]);

  const savedKineticsData = savedKinetics.map((trace) => ({
    x: trace.x,
    y: trace.y,
    type: 'scatter',
    mode: 'lines',
    name: `${trace.label} ${trace.wavelengthLabel}`,
    line: { color: trace.color, width: 1.8, dash: 'dot' },
    hovertemplate: `${trace.label}<br>%{x:.2f} ps<br>OD=%{y:.5f}<extra>${trace.source}</extra>`,
  }));
  const kineticsData = [
    ...savedKineticsData,
    {
      x: delays,
      y: kineticTrace,
      type: 'scatter',
      mode: 'lines',
      name: `selection ${selectedWavelengthLabel}`,
      line: { color: '#f05d5e', width: 2.4 },
    },
    {
      x: [delays[activeCurrentIndex]],
      y: [kineticTrace[activeCurrentIndex]],
      type: 'scatter',
      mode: 'markers',
      name: 'current',
      marker: { color: '#f1c84b', size: 9 },
    },
  ];

  const kineticsLayout = {
    ...plotTheme,
    xaxis: { ...plotTheme.xaxis, title: { text: 'Time delay, ps' } },
    yaxis: { ...plotTheme.yaxis, title: { text: 'delta O.D.' }, range: [-0.18, 0.28] },
    legend: { orientation: 'h', y: 1.16, x: 0 },
  };

  const heatmapData = [
    {
      x: wavelengthAxis.coordinates,
      y: delayAxis.coordinates,
      z: completedHeatmap,
      customdata: delays.map((delay, row) => wavelengths.map((wavelength, column) =>
        [wavelength, delay, column, row, displayedOdDataset?.source_row_indices?.[row] ?? row])),
      type: 'heatmap',
      colorscale: [
        [0, '#13294b'],
        [0.35, '#1f8f7a'],
        [0.55, '#f0d34f'],
        [1, '#e6462e'],
      ],
      zmin: -0.12,
      zmax: 0.25,
      colorbar: { title: 'delta O.D.' },
      hovertemplate: 'wl=%{customdata[0]:.1f} nm<br>delay=%{customdata[1]:.2f} ps<br>pixel=%{customdata[2]}, row=%{customdata[3]} (source %{customdata[4]})<br>OD=%{z:.4f}<extra></extra>',
    },
  ];

  const heatmapLayout = {
    ...plotTheme,
    margin: { l: 64, r: 78, t: 20, b: 48 },
    xaxis: {
      ...plotTheme.xaxis,
      range: wavelengthAxis.range,
      ...wavelengthAxis.ticks,
      title: { text: wavelengthAxis.positional ? 'Wavelength, nm [pixel]' : 'Wavelength, nm' },
    },
    yaxis: {
      ...plotTheme.yaxis,
      title: { text: delayAxis.positional ? 'Time delay, ps [row]' : 'Time delay, ps' },
      range: delayAxis.range,
      ...delayAxis.ticks,
    },
  };
  const heatmapConfig = useMemo(() => ({
    responsive: true,
    displaylogo: false,
    displayModeBar: false,
    doubleClick: 'reset',
    scrollZoom: true,
  }), []);
  const delayPreviewData = [
    {
      x: delays.map((_delay, index) => index + 1),
      y: delays,
      type: 'scatter',
      mode: 'lines+markers',
      name: 'delay',
      line: { color: '#33c5ff', width: 1.5 },
      marker: { color: '#f1c84b', size: 3 },
      hovertemplate: 'point=%{x}<br>delay=%{y:.3f} ps<extra></extra>',
    },
  ];
  const delayPreviewLayout = {
    ...plotTheme,
    margin: { l: 48, r: 12, t: 8, b: 34 },
    xaxis: { ...plotTheme.xaxis, title: { text: 'Point' } },
    yaxis: { ...plotTheme.yaxis, title: { text: 'Delay, ps' } },
    showlegend: false,
  };
  const delayPreviewConfig = useMemo(() => ({
    responsive: true,
    displaylogo: false,
    displayModeBar: false,
    scrollZoom: true,
  }), []);
  const chartConfig = useMemo(() => ({
    responsive: true,
    displaylogo: false,
    displayModeBar: true,
    modeBarButtonsToRemove: ['select2d', 'lasso2d', 'autoScale2d', 'resetScale2d'],
    scrollZoom: true,
  }), []);
  const plotInteractionProps = {
  };

  return {
    realTime, faradayClosed, electronState, positionMm, setPositionMm, activeControlMode,
    hardwareChecks, failedHardwareChecks,
    sampleDisplayPositionMm, sampleDisplayTargetMm, delayStats,
    activeWavelengthRange, activeDelayRange, safeWavelengthIndexes, safeDelayIndexes,
    selectedWavelengthLabel, selectedDelayLabel, currentOdSource, addKineticTrace,
    removeKineticTrace, addOdSpectrumTrace, removeOdSpectrumTrace, spectraData,
    spectraTitle, spectraLayout, odSpectrumData, odSpectrumLayout, kineticsData,
    acquisitionCurrentOd, acquisitionOdSpectra, acquisitionOdLayout, acquisitionOdAvailable,
    kineticsLayout, heatmapData, heatmapLayout, heatmapConfig, delayPreviewData,
    delayPreviewLayout, delayPreviewConfig, chartConfig, plotInteractionProps,
  };
}
