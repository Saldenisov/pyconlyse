import { useVD2Links } from './components/VD2Reconnect';
import useMeasurementPlan from './components/VD2MeasurementPlan';
import { useContext, useEffect, useId, useMemo, useRef, useState } from 'react';
import { PanelTools, VD2WorkspaceContext } from './components/VD2OperatorWorkspace';
import { DeskIcon, deviceSummary } from './components/VD2DeskGraphics';
import { profileTicks, profileLabel } from './vd2ProfileAxes';
import usePlotWheel from './usePlotWheel';
import { fetchWithHardwareApproval } from './api/csrfRequest';
import VD2ConversionQueue from './components/VD2ConversionQueue';
import VD2FolderPicker from './components/VD2FolderPicker';
import VD2VoiceNote from './components/VD2VoiceNote';
import ServerSessionPicker from './components/ServerSessionPicker';
import { cleanServerPath, fluorescenceTreatmentUrl, manifestTreatmentUrl, sampleFluorescenceUrl, serverPathParent } from './serverPaths';
import { exposureMilliseconds, plannedRunFolder, protocolHardwareBusy, treatmentFolderUrl } from './vd2AlignmentMath';

const API_BASE = '/api/pump-probe-vd2';

export function fetchVd2(url, options = {}) {
  return fetchWithHardwareApproval(url, options);
}

export async function refreshVd2Passive(loadState, loadStartupReadiness) {
  await loadState();
  await loadStartupReadiness();
}

export const TIME_RANGES = [
  '0.5 ns', '1 ns', '2 ns', '5 ns', '10 ns', '20 ns', '50 ns', '100 ns',
  '200 ns', '500 ns', '1 us', '2 us', '5 us', '10 us', '20 us', '50 us',
  '100 us', '200 us', '500 us', '1 ms', '2 ms',
];

export function usesContinuousLamp(timeRange) {
  const sweep = String(timeRange ?? '').trim().match(/^(\d+(?:\.\d+)?)\s*(ns|[uµμ]s|ms)$/i);
  if (!sweep) return false;
  const unit = sweep[2].toLowerCase();
  const inMicroseconds = Number(sweep[1]) * (unit === 'ms' ? 1000 : unit === 'ns' ? 0.001 : 1);
  return inMicroseconds > 5;
}

export function guidedMeasurementActive(status) {
  return ['awaiting_bruit_block', 'bruit', 'awaiting_faraday', 'paired'].includes(status);
}

const CARDS = [
  {
    title: 'Streak camera',
    subtitle: 'Hamamatsu C7700 / HPD-TA RemoteEx',
    tone: 'camera',
    fields: [
      { key: 'time_range', label: 'Time range', options: TIME_RANGES },
      { key: 'streak_mode', label: 'Mode', options: ['Focus', 'Operate'] },
      { key: 'gate_mode', label: 'Gate mode', options: ['Normal', 'Gate', 'Open Fixed'] },
      { key: 'mcp_gain', label: 'II-Gain', type: 'number', min: 0, max: 255, step: 1 },
      { key: 'streak_shutter', label: 'Shutter', options: ['Closed', 'Open'] },
      { key: 'streak_trigger_mode', label: 'Trig. mode', options: ['Single', 'Cont'] },
      { key: 'streak_trigger_status', label: 'Trigger status', action: 'Do Reset' },
      { key: 'focus_time_over', label: 'Focus TimeOver', type: 'number', step: 1 },
      { key: 'live_exposure_time', label: 'Live exposure', type: 'number', min: 1, step: 1, unit: 'ms', duration: true, decimals: 2 },
      { key: 'acquire_exposure_time', label: 'Acquire exposure', type: 'number', min: 1, step: 1, unit: 'ms', duration: true },
      { key: 'analog_integration_count', label: 'Integrations', type: 'number', min: 1, step: 1 },
      { key: 'sequence_loops', label: 'Sequence loops', type: 'number', min: 1, step: 1 },
    ],
  },
  {
    title: 'DG645 delay generator',
    subtitle: 'Live uses the current A and E. Changing Time range applies calibrated E.',
    tone: 'timing',
    fields: [
      { key: 'delay_setting', label: 'Setting' },
      ...['a', 'b', 'c', 'd', 'e', 'f', 'g', 'h'].map((channel) => ({
        key: `delay_${channel}`,
        label: `Delay ${channel.toUpperCase()}`,
        type: 'number',
        step: 0.000000001,
        unit: 's',
      })),
      { key: 'delay_ss_trigger', label: 'SS trigger', readOnly: true },
      { key: 'delay_burst_mode', label: 'Burst mode', options: ['Off', 'On'] },
      { key: 'delay_manual_control', label: 'Man. ctrl', options: ['Hide', 'Show'] },
    ],
  },
  {
    title: 'Spectrograph',
    subtitle: 'Spectrograph coupled to the streak camera',
    tone: 'spectrograph',
    fields: [
      { key: 'wavelength_nm', label: 'Wavelength', type: 'number', min: 0, max: 2000, step: 0.1, unit: 'nm', decimals: 2 },
      { key: 'grating', label: 'Grating', options: ['50 g/mm', '150 g/mm', '300 g/mm', '600 g/mm', '1200 g/mm'] },
      { key: 'blaze', label: 'Blaze', readOnly: true },
      { key: 'ruling', label: 'Ruling', readOnly: true },
      { key: 'exit_mirror', label: 'Exit mirror', options: ['Front', 'Side'] },
      { key: 'turret', label: 'Turret', type: 'number', min: 1, max: 3, step: 1 },
      { key: 'spectrograph_shutter', label: 'Shutter', options: ['Closed', 'Open', 'External BNC'] },
      { key: 'focus_mirror', label: 'Focus mirror', type: 'number', step: 1 },
      { key: 'side_entry_iris', label: 'Side entry iris', type: 'number', min: 0, max: 100, step: 1 },
      { key: 'slit_width_um', label: 'Slit width', type: 'number', min: 0, max: 3000, step: 1, unit: 'um' },
    ],
  },
];

const directParameters = new Set([
  'time_range', 'streak_mode', 'mcp_gain', 'streak_shutter', 'live_exposure_time',
  ...Array.from('abcdefgh', channel => `delay_${channel}`),
  'wavelength_nm', 'grating', 'spectrograph_shutter',
]);

export const VD2_CAMERA_SETTINGS_AFTER_KYMERA_MOVE = new Set(['mcp_gain', 'live_exposure_time']);
export const VD2_HEAD_CONTROLS = new Set(['gate_mode', 'streak_trigger_mode', 'streak_trigger_status']);

export function directVd2Card(card, values, live) {
  const lima = values.camera_backend === 'lima';
  return {
    ...card,
    subtitle: card.tone === 'camera' ? `Hamamatsu C13410 / ${lima ? 'LIMA' : 'DCAM'}` : card.subtitle,
    fields: card.fields.map(field => {
      if (lima && (VD2_HEAD_CONTROLS.has(field.key)
          || ['streak_shutter', 'spectrograph_shutter', 'mcp_gain'].includes(field.key))) {
        return { ...field, readOnly: true, reason: 'Fixed during LIMA dark checkout' };
      }
      const readOnly = field.readOnly || !directParameters.has(field.key);
      switch (field.key) {
        case 'streak_mode':
          return { ...field, readOnly: live };
        case 'mcp_gain': {
          const configured = values.operating_mcp_gain != null;
          const max = (configured ? values.operating_mcp_gain_max : null) ?? values.live_mcp_gain_max;
          // With a parked head, SetOperatingMcpGain checks the camera limit
          // before accepting a target, even on servers that omit it until Live.
          const idleTarget = !live && configured && values.idle_gain_available === true;
          const readOnly = (max == null ? !idleTarget : !(max > 0))
            || (live ? values.streak_mode === 'Focus' : !configured || values.idle_gain_available === false);
          return { ...field, max: max ?? undefined, valueKey: configured ? 'operating_mcp_gain' : field.key,
            readOnly, reason: live ? 'II-Gain requires synchronized Operate Live' : 'Prepare standard VD2 to set II-Gain' };
        }
        case 'gate_mode':
        case 'streak_trigger_mode':
          return { ...field, selection: values.recording_head_profile ? values.manual_head_modes?.[field.key] : undefined,
            recording: values.recording_head_profile };
        case 'streak_trigger_status':
          return { ...field, feedback: values.trigger_reset_feedback };
        case 'time_range':
          return { ...field, options: field.options.filter(value => value !== '0.5 ns') };
        case 'live_exposure_time':
          return { ...field, max: 25, step: 0.01 };
        case 'spectrograph_shutter':
          return { ...field, options: ['Closed', 'Open'] };
        default:
          return { ...field, readOnly };
      }
    }),
  };
}

const PHASE_PROTOCOLS = {
  BRUIT: {
    label: 'Bruit',
    file: 'BRUIT.his',
    instruction: 'Block the probe light for Bruit. You have 10 s to prepare. Press Space to start immediately.',
    preparationSeconds: 10,
    tone: 'bruit',
  },
  BASE: {
    label: 'Base',
    file: 'BASE.his',
    instruction: 'Close Faraday cup, then start.',
    preparationSeconds: 0,
    tone: 'base',
  },
  ABSORPTION: {
    label: 'Absorption',
    file: 'ABS.his',
    instruction: 'Open Faraday cup, then start.',
    preparationSeconds: 0,
    tone: 'absorption',
  },
};

function valueText(value) {
  return value === null || value === undefined || value === '' ? '-' : String(value);
}

function defaultVd2RunName() {
  const now = new Date();
  const date = [now.getFullYear(), String(now.getMonth() + 1).padStart(2, '0'), String(now.getDate()).padStart(2, '0')].join('');
  const time = [now.getHours(), now.getMinutes(), now.getSeconds()].map((value) => String(value).padStart(2, '0')).join('');
  return `VD2_${date}_${time}`;
}

export function EditableField({ field, value, onApply, busy }) {
  const help = field.help ?? {
    mcp_gain: 'II-Gain amplifies the streak signal. Increase it in small steps and check for saturation.',
    gate_mode: 'Select the streak head gate mode for the planned timing.',
    time_range: 'Choose the streak sweep duration. The lamp mode follows this setting.',
  }[field.key];
  const normalizedValue = field.duration ? exposureMilliseconds(value) : valueText(value);
  const numericValue = Number(normalizedValue);
  const showDecimals = field.decimals != null && normalizedValue !== '' && Number.isFinite(numericValue);
  const displayValue = showDecimals ? numericValue.toFixed(field.decimals) : normalizedValue;
  const [draft, setDraft] = useState(displayValue);
  const cancelEdit = useRef(false);
  const [editing, setEditing] = useState(false);

  useEffect(() => {
    if (!editing) {
      setDraft(displayValue);
    }
  }, [editing, displayValue]);

  if (field.readOnly && !field.keepSelect && !field.keepInput) {
    const readback = showDecimals ? [displayValue, field.unit].filter(Boolean).join(' ') : valueText(value);
    return <output id={`vd2-${field.key}`} className="vd2-readonly" title={field.reason}>{readback}</output>;
  }
  if (field.action) {
    return <><output>{valueText(value)}</output>{' '}
      <button id={`vd2-${field.key}`} type="button" disabled={busy}
        onClick={() => onApply(field.key, field.action)}>{field.action}</button>
      {field.feedback && <small>{field.feedback}</small>}</>;
  }

  const apply = event => {
    const invalidGain = field.key === 'mcp_gain' && !event.currentTarget.validity.valid;
    if (cancelEdit.current || busy || field.readOnly || invalidGain || (field.type === 'number' && draft === '')) {
      cancelEdit.current = false;
      setDraft(displayValue);
    } else if (draft !== displayValue) {
      onApply(field.key, field.duration ? `${draft} ms` : draft);
    }
    setEditing(false);
  };

  if (field.options) {
    const options = field.options.map((option) =>
      typeof option === 'string' ? { value: option, label: option } : option);
    const selected = options.find((option) => String(option.value) === String(field.selection ?? displayValue));
    const placeholder = field.fixedOptions ? '' : displayValue;
    return (
      <><select
        id={`vd2-${field.key}`}
        data-help={help}
        title={field.help}
        aria-label={field.label}
        value={selected?.value ?? placeholder}
        disabled={busy || field.readOnly}
        onChange={(event) => {
          const option = options.find((item) => String(item.value) === event.target.value);
          if (option) onApply(field.key, option.value);
        }}
      >
        {!selected && <option value={placeholder} disabled={field.fixedOptions}>{displayValue}</option>}
        {options.map(({ value, label }) => <option value={value} key={value}>{label}</option>)}
      </select>{field.recording && <small>Recording: {displayValue}. Selection applies after recording.</small>}</>
    );
  }

  return (
    <div className="vd2-editable-input">
      <input
        id={`vd2-${field.key}`}
        data-help={help}
        aria-label={field.label}
        type={field.type || 'text'}
        min={field.min}
        max={field.max}
        step={field.step}
        value={draft === '-' ? '' : draft}
        disabled={busy || field.readOnly}
        onFocus={() => setEditing(true)}
        onChange={(event) => setDraft(event.target.value)}
        onBlur={apply}
        onKeyDown={(event) => {
          if (event.key === 'Enter') {
            event.currentTarget.blur();
          }
          if (event.key === 'Escape') {
            cancelEdit.current = true;
            setDraft(displayValue);
            event.currentTarget.blur();
          }
        }}
      />
      {field.unit && <span>{field.unit}</span>}
    </div>
  );
}

function CameraThumbnail({ preview }) {
  const ref = useRef(null);
  const frame = preview && preview.display_mode !== 'od' && decodePreviewPixels(preview) ? preview : null;
  useEffect(() => {
    if (frame) drawPreview(ref.current, frame, 'rainbow', 0, 255);
  }, [frame]);
  return frame ? <canvas ref={ref} aria-label="Last camera frame" /> : <DeskIcon name="camera" size={57} />;
}

function ParameterCard({ card, values, onApply, busy, compact = false, disabledFields, enabledWhileBusy, leadingRow, children, preview }) {
  const desk = useContext(VD2WorkspaceContext);
  const links = useVD2Links();
  const fields = card.fields.map((field) => (
    field.key === 'grating' && Array.isArray(values.grating_options)
      ? { ...field, key: 'grating_index', options: values.grating_options, fixedOptions: true }
      : field
  ));
  return (
    <section className={`vd2-card vd2-card-${card.tone}`}>
      <header>
        <h2 {...links?.bind(card.tone)} tabIndex={links && !desk ? 0 : undefined}>
          {desk && <DeskIcon name={card.tone} />}{desk && card.tone === 'spectrograph' ? 'Kymera' : card.title}
        </h2>
        {!compact && card.subtitle && <p>{card.subtitle}</p>}
      </header>
      {desk && !compact && card.tone === 'spectrograph' && <div className="vd2-kymera-graphic">
        <div aria-hidden="true" /><output>{deviceSummary(card.tone, values)}</output>
      </div>}
      {desk && !compact && card.tone === 'camera' && <div className="vd2-camera-graphic">
        <CameraThumbnail preview={preview} />
        <div><strong>{deviceSummary('camera', values)}</strong>
          {preview && <span>{preview.width} × {preview.height} px</span>}
          <span>{values.streak_mode} {values.gate_mode && '· ' + values.gate_mode}</span>
        </div>
      </div>}
      {children}
      <div className="vd2-table" role="table" aria-label={`${card.title} parameters`}>
        {!compact && <div className="vd2-table-head" role="row">
          <span role="columnheader">Parameter</span>
          <span role="columnheader">Value</span>
        </div>}
        {leadingRow}
        {fields.map((field) => (
          <div className="vd2-table-row" role="row" key={field.key} data-field={desk ? field.key : undefined}>
            <label role="cell" htmlFor={`vd2-${field.key}`}>{field.label}</label>
            <div role="cell">
              <EditableField field={field} value={values[field.valueKey ?? field.key]} onApply={onApply}
                busy={(busy && !enabledWhileBusy?.has(field.key)) || disabledFields?.includes(field.key)} />
            </div>
          </div>
        ))}
      </div>
    </section>
  );
}

const LUT_PALETTES = {
  rainbow: 'Rainbow',
  grayscale: 'Grayscale',
};

const ROI_TOOLS = {
  vertical: { label: 'Vertical', color: '#f1c84b', profile: 'Kinetics' },
  horizontal: { label: 'Horizontal', color: '#61c7ec', profile: 'Spectrum' },
  rectangle: { label: 'Rectangle', color: '#ec76c1', profile: 'Both' },
};

function clamp(value, minimum, maximum) {
  return Math.min(Math.max(value, minimum), maximum);
}

function rainbowColor(value) {
  const anchors = [
    [0, [0, 0, 44]],
    [0.18, [0, 0, 255]],
    [0.38, [0, 220, 255]],
    [0.56, [0, 255, 80]],
    [0.76, [255, 245, 0]],
    [1, [255, 32, 0]],
  ];
  const upperIndex = anchors.findIndex(([stop]) => value <= stop);
  const upper = anchors[Math.max(1, upperIndex)];
  const lower = anchors[Math.max(0, anchors.indexOf(upper) - 1)];
  const mix = (value - lower[0]) / (upper[0] - lower[0]);
  return lower[1].map((component, index) => Math.round(component + mix * (upper[1][index] - component)));
}

function buildLut(palette, minimum, maximum) {
  const lut = new Uint8ClampedArray(256 * 3);
  const span = Math.max(1, maximum - minimum);
  for (let intensity = 0; intensity < 256; intensity += 1) {
    const normalized = clamp((intensity - minimum) / span, 0, 1);
    let color;
    if (palette === 'od') {
      const zero = [242, 242, 242];
      const edge = intensity < 128 ? [38, 89, 190] : [192, 34, 57];
      const amount = Math.abs(intensity - 128) / 127;
      color = intensity === 0 ? [25, 27, 32]
        : zero.map((component, index) => Math.round(component + amount * (edge[index] - component)));
    } else {
      color = palette === 'grayscale' ? Array(3).fill(Math.round(normalized * 255)) : rainbowColor(normalized);
    }
    const index = intensity * 3;
    lut[index] = color[0];
    lut[index + 1] = color[1];
    lut[index + 2] = color[2];
  }
  return lut;
}

const previewSurfaces = new WeakMap();
const decodedPreviewPixels = new WeakMap();

function drawPreview(canvas, preview, palette, minimum, maximum) {
  const pixels = decodePreviewPixels(preview);
  if (!canvas || !pixels) return false;
  const { width, height } = preview;
  let surface = previewSurfaces.get(canvas);
  if (!surface || canvas.width !== width || canvas.height !== height) {
    canvas.width = width;
    canvas.height = height;
    const context = canvas.getContext('2d', { alpha: false });
    if (!context) return false;
    const image = context.createImageData(width, height);
    surface = { context, image, rgba: new Uint32Array(image.data.buffer),
      colors: new Uint32Array(256) };
    previewSurfaces.set(canvas, surface);
  }
  if (surface.palette !== palette || surface.minimum !== minimum || surface.maximum !== maximum) {
    const lut = buildLut(palette, minimum, maximum);
    const bytes = new Uint8Array(surface.colors.buffer);
    for (let index = 0; index < 256; index += 1) {
      const color = index * 3;
      bytes.set(lut.subarray(color, color + 3), index * 4);
      bytes[index * 4 + 3] = 255;
    }
    Object.assign(surface, { palette, minimum, maximum });
  }
  for (let index = 0; index < pixels.length; index += 1) surface.rgba[index] = surface.colors[pixels[index]];
  surface.context.putImageData(surface.image, 0, 0);
  return true;
}

function LutControl({ palette, range, preview, onPaletteChange, onRangeChange, onAutoscale }) {
  const maximum = Math.max(range.maximum, range.minimum + 1);
  return (
    <section className={`vd2-lut is-${palette}`} aria-label="LUT control">
      <div className="vd2-lut-heading">
        <span>LUT control</span>
        <select aria-label="LUT palette" value={palette} onChange={(event) => onPaletteChange(event.target.value)}>
          {Object.entries(LUT_PALETTES).map(([value, label]) => <option value={value} key={value}>{label}</option>)}
        </select>
        <button
          type="button"
          className="vd2-lut-autoscale"
          title="Autoscale LUT range from current frame"
          aria-label="Autoscale LUT range"
          onClick={onAutoscale}
          disabled={!preview}
        >
          *
        </button>
      </div>
      <div className="vd2-lut-gradient" aria-hidden="true" />
      <div className="vd2-lut-range">
        <label>
          <span>Low {range.minimum}</span>
          <input
            type="range"
            min="0"
            max="254"
            value={range.minimum}
            onChange={(event) => onRangeChange('minimum', Number(event.target.value))}
          />
        </label>
        <label>
          <span>High {maximum}</span>
          <input
            type="range"
            min="1"
            max="255"
            value={maximum}
            onChange={(event) => onRangeChange('maximum', Number(event.target.value))}
          />
        </label>
      </div>
    </section>
  );
}

function roiBounds(roi, width, height) {
  const x0 = clamp(Math.min(roi.x0, roi.x1), 0, width - 1);
  const x1 = clamp(Math.max(roi.x0, roi.x1), 0, width - 1);
  const y0 = clamp(Math.min(roi.y0, roi.y1), 0, height - 1);
  const y1 = clamp(Math.max(roi.y0, roi.y1), 0, height - 1);
  return { x0, x1, y0, y1 };
}

export function activeOdRoi(rois, selectedId, width, height) {
  const roi = rois.find(item => item.id === selectedId) || rois.at(-1);
  return roi && { id: roi.id, key: Object.values(roiBounds(roi, width, height)).join(',') };
}

function decodePreviewPixels(preview) {
  if (preview?.pixels) return preview.pixels;
  if (!preview?.pixels_b64) return null;
  const cached = decodedPreviewPixels.get(preview);
  if (cached) return cached;
  const encoded = window.atob(preview.pixels_b64);
  if (encoded.length !== preview.width * preview.height) return null;
  const pixels = new Uint8Array(encoded.length);
  for (let index = 0; index < encoded.length; index += 1) {
    pixels[index] = encoded.charCodeAt(index);
  }
  decodedPreviewPixels.set(preview, pixels);
  return pixels;
}

function roiProfiles(preview, roi) {
  const pixels = decodePreviewPixels(preview);
  if (!pixels || !roi) return null;
  const { width, height } = preview;
  const { x0, x1, y0, y1 } = roiBounds(roi, width, height);
  const spectrum = [];
  const kinetics = [];

  for (let x = x0; x <= x1; x += 1) {
    let sum = 0;
    for (let y = y0; y <= y1; y += 1) sum += pixels[y * width + x];
    spectrum.push(sum / (y1 - y0 + 1));
  }
  for (let y = y0; y <= y1; y += 1) {
    let sum = 0;
    for (let x = x0; x <= x1; x += 1) sum += pixels[y * width + x];
    kinetics.push(sum / (x1 - x0 + 1));
  }
  return { spectrum, kinetics, bounds: { x0, x1, y0, y1 } };
}

const ROI_COLORS = ['#ffe176', '#70e7ff', '#f38fb9', '#9ee480', '#c6a0ff', '#ffab70'];

const roiColor = index => ROI_COLORS[index % ROI_COLORS.length];

export function updateRoisFromBounds(rois, id, next, linked, width, height) {
  const selected = rois.find(roi => roi.id === id);
  if (!selected) return rois;
  const old = roiBounds(selected, width, height);
  if (linked && next.x0 - old.x0 === next.x1 - old.x1 && next.y0 - old.y0 === next.y1 - old.y1) {
    const movableX = rois.filter(roi => roi.type !== 'horizontal').map(roi => roiBounds(roi, width, height));
    const movableY = rois.filter(roi => roi.type !== 'vertical').map(roi => roiBounds(roi, width, height));
    const dx = movableX.length ? clamp(next.x0 - old.x0, -Math.min(...movableX.map(b => b.x0)), width - 1 - Math.max(...movableX.map(b => b.x1))) : 0;
    const dy = movableY.length ? clamp(next.y0 - old.y0, -Math.min(...movableY.map(b => b.y0)), height - 1 - Math.max(...movableY.map(b => b.y1))) : 0;
    return rois.map(roi => ({ ...roi, x0: roi.x0 + (roi.type === 'horizontal' ? 0 : dx), x1: roi.x1 + (roi.type === 'horizontal' ? 0 : dx),
      y0: roi.y0 + (roi.type === 'vertical' ? 0 : dy), y1: roi.y1 + (roi.type === 'vertical' ? 0 : dy) }));
  }
  return rois.map(roi => {
    if (roi.id === id) return { ...roi, ...roiBounds(next, width, height) };
    if (!linked) return roi;
    const bounds = roiBounds(roi, width, height);
    const adjusted = Object.fromEntries(Object.keys(bounds).map(key => [key, bounds[key] + next[key] - old[key]]));
    if (roi.type === 'vertical') { adjusted.y0 = 0; adjusted.y1 = height - 1; }
    if (roi.type === 'horizontal') { adjusted.x0 = 0; adjusted.x1 = width - 1; }
    return { ...roi, ...roiBounds(adjusted, width, height) };
  });
}

function ProfilePlot({ title, series, axis, yAxis, selectedId, onSelect, scale, hideLegend = false, summary, unit, zero, peak, zoomable, pane }) {
  const desk = useContext(VD2WorkspaceContext);
  const docked = desk && pane && !desk.alignment;
  const allowZoom = zoomable || Boolean(pane);
  const [pan, setPan] = useState(false);
  const [logRequested, setLogRequested] = useState(false);
  const drag = useRef(null);
  const container = useRef(null);
  const clip = useId();
  const [zoom, setZoom] = useState(null);
  const [selection, setSelection] = useState(null);
  const [size, setSize] = useState({ width: 600, height: 400 });
  useEffect(() => {
    container.current.style.removeProperty('height');
    if (typeof ResizeObserver === 'undefined') return undefined;
    const observer = new ResizeObserver(entries => {
      const { width, height } = entries[0].contentRect;
      if (width > 0 && height > 0) setSize({ width, height });
    });
    observer.observe(container.current);
    return () => observer.disconnect();
  }, [scale]);
  const { width, height } = size;
  const padding = { left: yAxis ? 56 : 42, right: 15, top: 14, bottom: 34 };
  const points = series.flatMap(trace => trace.points).filter(p => Number.isFinite(p.y));
  const errorAt = point => Number.isFinite(point.error) ? point.error : 0;
  const hasPositive = points.some(p => p.y > 0);
  const log = pane === 'kinetics' && logRequested && hasPositive;
  const visible = y => Number.isFinite(y) && (!log || y > 0);
  const transform = y => log ? Math.log10(y) : y;
  const invert = y => log ? 10 ** y : y;
  const valid = points.filter(p => visible(p.y));
  const view = zoom?.log === log ? zoom : null;
  const lower = Math.min(zero && !log ? 0 : Infinity, ...valid.map(p => transform(
    visible(p.y - errorAt(p)) ? p.y - errorAt(p) : p.y)));
  const upper = Math.max(zero && !log ? 0 : -Infinity, ...valid.map(p => transform(p.y + errorAt(p))));
  const minimum = view?.y[0] ?? (log ? Math.floor(lower) : lower);
  const maximum = view?.y[1] ?? (log ? Math.max(minimum + 1, Math.ceil(upper)) : upper);
  const coordinates = series.flatMap(trace => trace.points.map(p => p.x));
  const xmin = view?.x[0] ?? Math.min(...coordinates);
  const xmax = view?.x[1] ?? Math.max(...coordinates);
  const span = maximum - minimum || 1;
  const graphWidth = Math.max(1, width - padding.left - padding.right);
  const graphHeight = Math.max(1, height - padding.top - padding.bottom);
  const plotArea = useRef(null);
  usePlotWheel(container, (event, factor) => {
    const box = plotArea.current?.getBoundingClientRect();
    if (!allowZoom || !box?.width || !box.height || !valid.length) return false;
    const x = (event.clientX - box.left) / box.width;
    const y = 1 - (event.clientY - box.top) / box.height;
    if (x < 0 || x > 1 || y < 0 || y > 1) return false;
    if (drag.current || selection) return true;
    function scaleRange([low, high], fraction) {
      const range = high - low || 1;
      const anchor = low + range * fraction;
      const next = range * factor;
      if (!Number.isFinite(next) || next < Math.max(1, Math.abs(anchor)) * 1e-12) return [low, high];
      return [anchor - fraction * next, anchor + (1 - fraction) * next];
    }
    setZoom(previous => {
      const current = previous?.log === log ? previous : null;
      return { log, x: scaleRange(current?.x ?? [xmin, xmax], x),
        y: scaleRange(current?.y ?? [minimum, maximum], y) };
    });
    return true;
  });
  const px = x => padding.left + (x - xmin) / (xmax - xmin || 1) * graphWidth;
  const py = y => padding.top + (1 - (transform(y) - minimum) / span) * graphHeight;
  const divisions = log && span >= 1 && span <= 9 && Number.isInteger(span) ? span : 6;
  const innerPoint = event => {
    const box = event.currentTarget.getBoundingClientRect();
    return [clamp((event.clientX - box.left) / box.width, 0, 1), clamp((event.clientY - box.top) / box.height, 0, 1)];
  };
  const zoomTo = (left, right, top, bottom) => setZoom({
    log,
    x: [xmin + left * (xmax - xmin), xmin + right * (xmax - xmin)],
    y: [minimum + (1 - bottom) * span, minimum + (1 - top) * span],
  });
  const completeZoom = event => {
    if (drag.current) { drag.current = null; return; }
    if (!selection) return;
    const [x, y] = innerPoint(event);
    const [x0, y0] = selection.start;
    setSelection(null);
    if (Math.abs(x - x0) * graphWidth < 5) return;
    const vertical = Math.abs(y - y0) * graphHeight >= 5;
    zoomTo(Math.min(x0, x), Math.max(x0, x), vertical ? Math.min(y0, y) : 0, vertical ? Math.max(y0, y) : 1);
  };

  return (
    <section className="vd2-profile" aria-label={title} {...(docked ? desk.pane(pane) : {})}>
      <header>{docked && <PanelTools name={pane} />}<strong>{title}</strong>
        {allowZoom && <div className="vd2-plot-zoom">
          {pane === 'kinetics' && <button type="button" aria-pressed={log} disabled={!hasPositive}
            title="Logarithmic signal axis · positive values only" onClick={() => { setLogRequested(!log); setZoom(null); }}>
            Log Y</button>}
          <button type="button" aria-pressed={pan} title="Drag the graph to move both axes"
            onClick={() => setPan(!pan)}>Pan</button>
          <button type="button" aria-label={`Zoom in ${title}`} onClick={() => zoomTo(.2, .8, .2, .8)}>+</button>
          <button type="button" aria-label={`Reset zoom ${title}`} disabled={!zoom} onClick={() => setZoom(null)}>Reset</button>
        </div>}
        {(!zoomable || summary) && <span>{summary ?? `${invert(minimum).toFixed(1)} – ${invert(maximum).toFixed(1)}${unit ? ` ${unit}` : ''}`}</span>}
      </header>
      {!hideLegend && <div className="vd2-roi-legend" aria-label={`${title} regions`}>
        {series.map(trace => <button type="button" key={trace.id} aria-pressed={trace.id === selectedId}
          style={{ color: trace.color }} onClick={() => onSelect?.(trace.id)}>ROI {trace.index + 1}</button>)}
      </div>}
      <div ref={container} className="vd2-profile-plot" style={{ aspectRatio: `3 / ${2 * scale}` }}>
      <svg viewBox={`0 0 ${width} ${height}`} role="img" aria-label={`${title} dynamic profile`}
        onDoubleClick={() => setZoom(null)}>
        <rect ref={plotArea} fill="none" pointerEvents="none" x={padding.left} y={padding.top}
          width={graphWidth} height={graphHeight} />
        {allowZoom && <defs><clipPath id={clip}>
          <rect x={padding.left} y={padding.top} width={graphWidth} height={graphHeight} />
        </clipPath></defs>}
        <line x1={padding.left} y1={padding.top} x2={padding.left} y2={height - padding.bottom} />
        <line x1={padding.left} y1={height - padding.bottom} x2={width - padding.right} y2={height - padding.bottom} />
        <g aria-label="X axis divisions">
          {profileTicks(xmin, xmax, graphWidth).map(value => <g key={value}>
            <line x1={px(value)} x2={px(value)} y1={padding.top} y2={height - padding.bottom + 4} className="vd2-roi-grid" />
            <text x={px(value)} y={height - 17} textAnchor="middle">{profileLabel(value)}</text>
          </g>)}
        </g>
        {Array.from({ length: divisions + 1 }, (_, i) => {
          const value = invert(minimum + span * i / divisions);
          return <g key={i}><line x1={padding.left - 4} y1={py(value)} x2={width - padding.right} y2={py(value)} className="vd2-roi-grid" />
            <text x={padding.left - 7} y={py(value) + 3} textAnchor="end">{log || span < 1 ? Number(value.toPrecision(3)) : value.toFixed(1)}</text></g>;
        })}
        <g clipPath={allowZoom ? `url(#${clip})` : undefined}>
        {zero && !log && <line aria-label="0 mOD baseline" x1={padding.left} y1={py(0)}
          x2={width - padding.right} y2={py(0)} strokeDasharray="4 3" />}
        {zero && xmin <= 0 && xmax >= 0 && <line aria-label="Calibrated time zero" x1={px(0)} y1={padding.top}
          x2={px(0)} y2={height - padding.bottom} strokeDasharray="4 3" />}
        {series.filter(trace => trace.points.every(point => Number.isFinite(point.error) && visible(point.y) && visible(point.y - point.error))).map(trace =>
          <polygon key={trace.id} aria-label="Pointwise standard error" fill={trace.color} fillOpacity={0.22}
            points={[...trace.points.map(p => `${px(p.x)},${py(p.y + p.error)}`),
              ...trace.points.slice().reverse().map(p => `${px(p.x)},${py(p.y - p.error)}`)].join(' ')} />)}
        {series.map(trace => <path key={trace.id} role={onSelect ? 'button' : undefined} tabIndex={onSelect ? 0 : undefined} fill="none"
          aria-label={trace.label || `ROI ${trace.index + 1} ${title.toLowerCase()}`} aria-pressed={onSelect ? trace.id === selectedId : undefined}
          d={trace.points.map((p, index) => {
            if (!visible(p.y)) return '';
            const coordinate = `${px(p.x).toFixed(1)},${py(p.y).toFixed(1)}`;
            if (trace.markers) return `M${coordinate}h0.01`;
            return `${visible(trace.points[index - 1]?.y) ? 'L' : 'M'}${coordinate}`;
          }).join(' ')}
          stroke={trace.color} strokeLinecap={trace.markers ? 'round' : undefined}
          style={{ strokeWidth: trace.strokeWidth ?? (trace.id === selectedId ? 2.5 : 1.5) }}
          onClick={() => onSelect?.(trace.id)} onKeyDown={event => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); onSelect?.(trace.id); } }} />)}
        {series.filter(trace => !trace.markers).map(trace => trace.points.map((p, i, all) =>
          visible(p.y) && !visible(all[i - 1]?.y) && !visible(all[i + 1]?.y)
            ? <circle key={i} cx={px(p.x)} cy={py(p.y)} r={3} fill={trace.color} /> : null))}
        {peak && visible(peak.y) && <g aria-label={peak.fitted ? 'Fitted peak marker' : 'Measured peak marker'}>
          <title>{Number(peak.x.toPrecision(4))} {peak.timeUnit}</title>
          <circle cx={px(peak.x)} cy={py(peak.y)} r={4} fill="#ffe176" />
        </g>}
        </g>
        {(zoomable || pan) && <>
          {selection && <rect className="vd2-plot-selection"
            x={padding.left + Math.min(selection.start[0], selection.end[0]) * graphWidth}
            y={padding.top + Math.min(selection.start[1], selection.end[1]) * graphHeight}
            width={Math.abs(selection.start[0] - selection.end[0]) * graphWidth}
            height={Math.abs(selection.start[1] - selection.end[1]) * graphHeight} />}
          <rect className="vd2-plot-interaction" x={padding.left} y={padding.top} width={graphWidth} height={graphHeight}
            style={{ cursor: pan ? 'grab' : 'crosshair' }}
            onPointerDown={event => {
              if (event.button !== 0) return;
              event.currentTarget.setPointerCapture?.(event.pointerId);
              const start = innerPoint(event);
              if (pan) { drag.current = { start, xmin, xmax, minimum, span }; return; }
              setSelection({ start, end: start });
            }} onPointerMove={event => {
              const origin = drag.current;
              if (origin) {
                const [x, y] = innerPoint(event);
                const dx = (origin.start[0] - x) * (origin.xmax - origin.xmin);
                const dy = (y - origin.start[1]) * origin.span;
                setZoom({ log, x: [origin.xmin + dx, origin.xmax + dx],
                  y: [origin.minimum + dy, origin.minimum + origin.span + dy] });
                return;
              }
              if (selection) setSelection({ ...selection, end: innerPoint(event) });
            }} onPointerUp={completeZoom} onPointerCancel={() => { drag.current = null; setSelection(null); }} />
        </>}
        {yAxis && <text x={11} y={height / 2} textAnchor="middle" transform={`rotate(-90 11 ${height / 2})`}>{yAxis}</text>}
        <text x={yAxis ? padding.left + graphWidth / 2 : padding.left} y={height - 6}
          textAnchor={yAxis ? 'middle' : undefined}>{axis}</text>
        <text x={padding.left} y={height - 17}>{Number(xmin.toPrecision(6))}</text><text x={width - padding.right} y={height - 17} textAnchor="end">{Number(xmax.toPrecision(6))}</text>
      </svg>
      </div>
    </section>
  );
}

export function RoiProfiles({ preview, rois, selectedId, onSelect, calibratedAxes = false, odView = false, acquisition = false }) {
  const [scale, setScale] = useState(1);
  const profiles = useMemo(() => {
    if (!odView) return rois.map((roi, index) => ({ roi, index, profile: roiProfiles(preview, roi) }))
      .filter(item => item.profile);
    const data = preview?.od_profiles;
    if ((!acquisition && preview?.display_mode !== 'od') || !data) return [];
    const active = activeOdRoi(rois, selectedId, preview.width, preview.height);
    if (!active || data.bounds?.join(',') !== active.key) return [];
    const index = rois.findIndex(roi => roi.id === active.id);
    const [x0, , y0] = data.bounds;
    return [{ roi: rois[index], index, profile: { ...data, bounds: { x0, y0 } } }];
  }, [preview, rois, selectedId, odView, acquisition]);
  if (!profiles.length) {
    return <div className="vd2-profile-empty">{acquisition && preview?.od_profile_message ? preview.od_profile_message
      : odView && rois.length ? 'Waiting for an OD profile for the selected region.'
      : 'Draw an ROI, then select it to inspect its live profile.'}</div>;
  }
  const calibration = calibratedAxes ? preview.calibration : null;
  const wavelengthAxis = calibration?.wavelengths;
  const timeAxis = calibration?.timedelays;
  const wavelengths = wavelengthAxis?.length === preview.width && wavelengthAxis.every(Number.isFinite) ? wavelengthAxis : null;
  const times = timeAxis?.length === preview.height && timeAxis.every(Number.isFinite) && calibration.time_unit ? timeAxis : null;
  const traces = (kind, excluded, offset, coordinates) => profiles.filter(item => item.roi.type !== excluded).map(({ roi, index, profile }) => ({
    id: roi.id, index, color: roiColor(index), points: profile[kind].map((y, i) => {
      const pixel = profile.bounds[offset] + i;
      return { x: coordinates ? coordinates[pixel] : pixel, y };
    }),
  })).filter(trace => trace.points.some(point => Number.isFinite(point.y)));
  const spectra = traces('spectrum', 'vertical', 'x0', wavelengths);
  const kinetics = traces('kinetics', 'horizontal', 'y0', times);
  if (acquisition) {
    const region = activeOdRoi(rois, selectedId, preview.width, preview.height)?.key;
    const common = { hideLegend: true, zoomable: true, scale: 1, yAxis: 'ΔOD (mOD)' };
    return <div className="vd2-paired-profiles" key={region}>
      {kinetics.length > 0 && <ProfilePlot {...common} pane="kinetics" title="OD kinetics" series={kinetics}
        axis={times ? `Time (${calibration.time_unit === 'us' ? 'µs' : calibration.time_unit})` : 'Camera Y (px)'} />}
      {spectra.length > 0 && <ProfilePlot {...common} pane="spectrum" title="OD spectrum" series={spectra}
        axis={wavelengths ? 'Wavelength (nm)' : 'Camera X (px)'} />}
    </div>;
  }
  return (
    <div className="vd2-profiles">
      <label className="vd2-profile-height">Plot height<input aria-label="ROI plot height" type="range" min="0.75" max="2" step="0.05" value={scale} onChange={event => setScale(Number(event.target.value))} /></label>
      {spectra.length > 0 && <ProfilePlot pane="spectrum" title="Spectrum" series={spectra} axis={wavelengths ? 'Wavelength, nm' : 'camera X, px'} selectedId={selectedId} onSelect={onSelect} scale={scale} unit={odView ? 'mOD' : undefined} />}
      {kinetics.length > 0 && <ProfilePlot pane="kinetics" title="Kinetics" series={kinetics} axis={times ? 'Time, ' + calibration.time_unit : 'camera Y, px'} selectedId={selectedId} onSelect={onSelect} scale={scale} unit={odView ? 'mOD' : undefined} />}
      {odView && !spectra.length && !kinetics.length && <p className="vd2-profile-empty">No valid OD values in the selected region.</p>}
    </div>
  );
}

function phaseProgress(job) {
  if (job?.status === 'processing') return { label: `Process ${job.process_percent ?? 0}%`, percent: job.process_percent ?? 0, processing: true };
  if (job?.status === 'queued') return { label: 'H5 queued', percent: 0, processing: true };
  if (job?.status === 'saving') return { label: 'Saving HIS', percent: 100 };
  if (job?.status !== 'acquiring') return null;
  const started = Date.parse(job.capture_started_at), rate = Number.parseFloat(job.capture_rate);
  if (!Number.isFinite(started) || !(rate > 0) || !job.frames_per_his) return { label: 'ACQ …', percent: 0 };
  const percent = Math.min(99, Math.max(0, Math.floor((Date.now() - started) * rate / (10 * job.frames_per_his))));
  return { label: `ACQ ≈${percent}%`, percent };
}

function fluorescenceBruit(project, sample, values) {
  if (sample?.pending_bruit_reference) return null;
  const options = project?.bruit_options || [];
  const matches = item => {
    if (item.status !== 'completed') return false;
    const saved = item.fluorescence_settings;
    if (!saved) return item.id === sample?.bruit_reference && item.sample === sample?.name;
    return ['time_range', 'gate_mode', 'mcp_gain', 'wavelength_nm', 'grating'].every(key => {
      const current = key === 'grating' ? values.grating_index : values[key];
      if (current == null || saved[key] == null) return true;
      return key === 'wavelength_nm' ? Math.abs(current - saved[key]) < 1e-6 : String(current) === String(saved[key]);
    });
  };
  if (sample?.bruit_reference) return options.find(item => item.id === sample.bruit_reference && matches(item));
  return options.filter(matches).sort((a,b) => (b.completed_at || '').localeCompare(a.completed_at || ''))[0];
}

function FluorescenceControls({ controls, protocol, settings, disabled, onChange, bruit, projectBruit, sampleHolder }) {
  const [noiseFrames, setNoiseFrames] = useState('100');
  const [measureBruit, setMeasureBruit] = useState(true);
  const [sequence, setSequence] = useState(null);
  const valid = value => /^[1-9]\d*$/.test(value) && Number(value) <= 65535;
  const busy = protocolHardwareBusy(protocol);
  const locked = disabled || busy || protocol?.queue_full;
  const sameSample = protocol?.sample_name === settings.runName;
  const progress = sameSample && phaseProgress(protocol);
  const ready = controls.ready && protocol?.fluorescence_available;
  const current = sequence && sequence.sample === settings.runName && sequence.root === settings.outputRoot;
  const matching = current && sequence.job && sequence.job === protocol?.job_id;
  const finished = matching && protocol.status === 'completed';
  const closeFaraday = finished && sequence.step === 'signal' && protocol.phase === 'FLUORESCENCE';
  const openFaraday = current && (sequence.step === 'reuse' ||
    finished && sequence.step === 'noise' && protocol.phase === 'BRUIT' && protocol.artifact_id === sequence.reference);
  const converting = sameSample && ['queued', 'processing'].includes(protocol?.status);
  const waiting = openFaraday || closeFaraday || converting;
  const batch = useMeasurementPlan({sampleMap:controls.sampleMap, mode:'fluorescence', values:controls.values,
    measureBruit, defaultCount:settings.framesPerHis, noiseFrames, disabled:locked || waiting,
    reference:projectBruit?.id, onRecord:controls.onRecord});
  const invalid = batch.warning ? batch.warning
    : !batch.selected && !settings.runName.trim() ? 'Enter a sample name.'
    : !settings.outputRoot.trim() ? 'Select a project folder.'
    : !batch.selected && !valid(settings.framesPerHis) ? 'Set integrations between 1 and 65535.'
    : measureBruit && !valid(noiseFrames) ? 'Set Bruit frames between 1 and 65535.'
    : !measureBruit && !(batch.selected ? projectBruit : bruit) ? 'No matching project Bruit. Select Measure Bruit.' : '';
  const begin = () => {
    if (settings.noteBusy) return;
    if (batch.selected) return batch.start();
    const plan = { root: settings.outputRoot, sample: settings.runName, frames: settings.framesPerHis };
    if (!measureBruit) {
      setSequence({ ...plan, step: 'reuse', reference: bruit.id, source: bruit.sample });
      return;
    }
    controls.onRecord('FLUORESCENCE_BRUIT', { frames: noiseFrames, bruit: 'none',
      onAccepted: job => setSequence({ ...plan, step: 'noise', job: job.job_id,
        sample: job.sample_name, reference: job.artifact_id }) });
  };
  const confirm = () => {
    setSequence(null);
    controls.onRecord('FLUORESCENCE', { frames: sequence.frames, bruit: sequence.reference,
      onAccepted: job => setSequence({ ...sequence, step: 'signal', job: job.job_id, sample: job.sample_name }) });
  };
  return <>
  <section className="vd2-phase-protocol vd2-paired-capture vd2-fluorescence" aria-label="Fluorescence recording">
    <div className="vd2-desk-sources">{controls.output}</div>
    {sampleHolder && <fieldset className="vd2-fluorescence-stage" aria-label="Sample translation stage" disabled={disabled || busy || waiting}>
      {sampleHolder}
    </fieldset>}
    <div className="vd2-protocol-settings vd2-paired-settings">
      <label><span>Integrations</span><input type="number" min="1" max="65535" step="1" disabled={locked || waiting}
        value={settings.framesPerHis} onChange={event => onChange('framesPerHis', event.target.value)} /></label>
      <label><span>Bruit frames</span><input type="number" min="1" max="65535" step="1" disabled={locked || waiting || !measureBruit}
        value={noiseFrames} onChange={event => setNoiseFrames(event.target.value)} /></label>
      <label className="vd2-paired-check"><input type="checkbox" checked={measureBruit} disabled={locked || waiting}
        onChange={event => setMeasureBruit(event.target.checked)} /> Measure Bruit</label>
    </div>
    <div className="vd2-paired-live">{batch.button}<span className="vd2-measure-action">
      <button type="button" className="vd2-measure-button" disabled={locked || !ready || waiting || batch.running || Boolean(invalid)}
        onClick={begin}>Do Measurement</button>
    </span></div>
    {busy && protocol.phase_stop_available && <button type="button" className="vd2-stop"
      disabled={protocol.stop_requested || protocol.status === 'saving'} onClick={controls.stop}>
      {protocol.stop_requested ? 'Stopping…' : 'Stop measurement'}</button>}
    <small role="status">{!protocol?.fluorescence_available ? 'Fluorescence requires the updated Web server.'
      : !controls.ready ? 'Select Operate and 5 Hz with external ELYSE synchronization.'
      : progress ? (protocol.phase_label || protocol.phase) + ' · ' + (protocol.status === 'acquiring' && protocol.frames_recorded != null
        ? protocol.frames_recorded + ' / ' + protocol.frames_per_his + ' frames' : progress.label)
      : invalid || (sameSample && protocol.status === 'failed' ? protocol.error
      : sameSample && protocol.phase === 'FLUORESCENCE' && protocol.status === 'completed'
        ? protocol.frame_count + ' frames saved · ' + protocol.h5_path
        : batch.selected ? 'Plan ready. Do Measurement starts the sequence.'
        : measureBruit ? 'Close Faraday before Do Measurement. Bruit is recorded first.'
        : 'Using Bruit from ' + bruit?.sample + '.')}</small>
    {sameSample && protocol.phase === 'FLUORESCENCE' && protocol.status === 'completed' && !protocol.treatment_warning &&
      fluorescenceTreatmentUrl(protocol.h5_path, protocol.dat_paths?.fluorescence) && <a target="_blank" rel="noopener noreferrer"
        href={fluorescenceTreatmentUrl(protocol.h5_path, protocol.dat_paths?.fluorescence)}>Open fluorescence DAT in Data Treatment ↗</a>}
    {controls.continuous && <small>Keep the continuous probe light blocked for both recordings.</small>}
    {(openFaraday || closeFaraday) && <div className="vd2-modal-backdrop">
      <section className="vd2-phase-dialog" role="dialog" aria-modal="true" aria-label={openFaraday ? 'Open Faraday' : 'Close Faraday'}>
        <header><h2>{openFaraday ? 'Open Faraday' : 'Close Faraday'}</h2></header>
        <p>{openFaraday ? `${sequence.step === 'reuse' ? 'Using Bruit from ' + sequence.source + '.' : 'Bruit saved.'} Open Faraday and confirm to record ${sequence.frames} fluorescence frames for ${sequence.sample}.`
          : 'Fluorescence saved. Close Faraday when ready, or leave it open.'}</p>
        <footer>
          <button type="button" onClick={() => setSequence(null)}>{openFaraday ? 'Cancel' : 'Leave open'}</button>
          {openFaraday ? <button type="button" disabled={locked || !ready} onClick={confirm}>Faraday is open</button>
            : <button type="button" onClick={() => setSequence(null)}>Faraday is closed</button>}
        </footer>
      </section>
    </div>}
  </section>
  {controls.panels(locked || waiting)}
  </>;
}

export function Vd2PhaseProtocol({ pairedMode = false, fluorescence, showNoiseSource = true, triggerRate = 5, protocol, settings, disabled, settingsDisabled=disabled, onChange, onPhaseClick, onPhaseDoubleClick, project, flashLamp, sampleHolder, serverWorkspace }) {
  const desk = useContext(VD2WorkspaceContext);
  const [moreSample, setMoreSample] = useState(false);
  const foldSample = Boolean(desk);
  const [editPath, setEditPath] = useState(false);
  const [showHistory, setShowHistory] = useState(false);
  const active = protocolHardwareBusy(protocol);
  const [folderMenu, setFolderMenu] = useState(null);
  const [projectExpanded, setProjectExpanded] = useState(true);
  const projectSettingsId = useId();
  const actualFolder = protocol?.sample_folder || protocol?.his_path?.replace(/[\\/][^\\/]+$/, '') || plannedRunFolder(settings);
  const treatmentUrl=folder=>protocol?.is_replacement&&protocol?.manifest_path&&folder===actualFolder
    ?`/datatreatment?${new URLSearchParams({profile:'VD2',manifest:protocol.manifest_path})}`:treatmentFolderUrl(folder);
  const sampleRecord=project?.samples?.find(sample=>sample.name===settings.runName);
  const boundBruit=sampleRecord?.bruit_reference||sampleRecord?.pending_bruit_reference;
  const boundSource = project?.bruit_options?.find(item => item.id === boundBruit);
  const noiseSource = settings.reuseBruit || 'latest';
  const explicitSource = noiseSource !== 'latest' && noiseSource !== 'none';
  const selectedSource = project?.bruit_options?.find(item => item.id === noiseSource);
  const needsSampleBruit = noiseSource === 'none' && boundSource?.sample !== settings.runName;
  useEffect(() => {
    if (!folderMenu) return undefined;
    const close = () => setFolderMenu(null);
    const onKey = e => { if (e.key === 'Escape') close(); };
    window.addEventListener('click', close);
    window.addEventListener('keydown', onKey);
    return () => { window.removeEventListener('click', close); window.removeEventListener('keydown', onKey); };
  }, [folderMenu]);
  const openFolderMenu = (event, folder) => {
    event.preventDefault();
    setFolderMenu({ x: Math.min(event.clientX, window.innerWidth - 225), y: Math.min(event.clientY, window.innerHeight - 50), folder });
  };
  const canUseBruit = item => item.phase === 'BRUIT' && item.status === 'completed'
    && !settingsDisabled && !active && (pairedMode || !boundBruit || boundBruit === item.id);
  const openBruitMenu = (event, item) => {
    if (!canUseBruit(item)) return;
    event.preventDefault();
    const bounds = event.currentTarget.getBoundingClientRect();
    setFolderMenu({ bruitId: item.id, x: Math.min(event.clientX ?? bounds.left, window.innerWidth - 225),
      y: Math.min(event.clientY ?? bounds.bottom, window.innerHeight - 50) });
  };
  return (
    <section className="vd2-phase-protocol vd2-project" aria-label="VD2 Bruit Base Absorption protocol">
      {(!desk || active || protocol?.status === 'failed') && <header>
        <h2>{desk ? 'Sample' : pairedMode
          ? <button type="button" className="vd2-project-toggle" aria-expanded={projectExpanded} aria-controls={projectSettingsId}
            onClick={() => setProjectExpanded(current => !current)}><span aria-hidden="true">{projectExpanded ? '▾' : '▸'}</span> Project and sample</button>
          : fluorescence ? 'Project and sample' : `Standard measurement · ${triggerRate} Hz`}</h2>
        {pairedMode && !projectExpanded && <span className="vd2-project-sample" title={settings.runName}>{settings.runName}</span>}
        <div className={`vd2-protocol-state is-${protocol?.status || 'idle'}`}>
          {active ? `${protocol.phase_label || protocol.phase} ${protocol.status}` : (protocol?.status || 'idle')}
        </div>
      </header>}
      <div id={projectSettingsId} className={desk ? 'vd2-desk-project-body' : undefined} hidden={!desk && pairedMode && !projectExpanded}>
        {serverWorkspace&&<div className="vd2-server-workspace" hidden={foldSample && !serverWorkspace.error}>
          {!desk && <ServerSessionPicker load={serverWorkspace.history} onRestore={serverWorkspace.restore} disabled={settingsDisabled||active} />}
          {serverWorkspace.error?<small role="alert">{serverWorkspace.error}</small>:<small role="status">{serverWorkspace.message||'This window has its own session.'}</small>}
        </div>}
        <div className="vd2-protocol-settings vd2-desk-project-fields">
          <div className="vd2-project-folder" onContextMenu={event => openFolderMenu(event, plannedRunFolder(settings))}>
            {desk ? <button className="vd2-desk-path" type="button" aria-expanded={editPath}
              title={settings.outputRoot || 'Choose Everest folder'} onClick={() => setEditPath(open => !open)}>
              <DeskIcon name="folder" /><span>{settings.outputRoot || 'Choose Everest folder'}</span>
              <span aria-hidden="true">{editPath ? '▴' : '▾'}</span>
            </button> : <span>Everest folder</span>}
            {(!desk || editPath) && <VD2FolderPicker value={settings.outputRoot} disabled={settingsDisabled || active} onChange={value=>onChange('outputRoot',value)} />}
          </div>
          <div className="vd2-note-area">
            {foldSample && <button className="vd2-note-toggle" type="button" aria-expanded={moreSample}
              onClick={() => setMoreSample(open => !open)}>Sample details {moreSample ? '▴' : '▾'}</button>}
            {protocol?.sample_notes_version === 1 && <VD2VoiceNote description={settings.sampleDescription} note={settings.sampleVoice} busy={settings.noteBusy}
              disabled={settingsDisabled || active} onChange={onChange} onExpand={() => setMoreSample(true)} />}
        <div className="vd2-protocol-settings vd2-sample-details" hidden={foldSample && !moreSample}>
          <label><span>Sample details</span><textarea rows="2" maxLength="4000" placeholder="Optional sample description" value={settings.sampleDescription || ''}
            disabled={settingsDisabled || active} onChange={event => onChange('sampleDescription', event.target.value)} /></label>
          {showNoiseSource && <label><span>Noise Source</span><select value={noiseSource} disabled={settingsDisabled || active}
            onChange={event => onChange('reuseBruit', event.target.value)}>
            <option value="latest">Latest completed Bruit in project</option>
            <option value="none">Bruit for each sample</option>
            {explicitSource && <option value={noiseSource}>
              {selectedSource ? `Bruit from ${selectedSource.sample}` : 'Selected Bruit'}
            </option>}
          </select></label>}
        </div>
          </div>
          <label data-help="Name the sample for the output and the project manifest.">
            <span>Sample name</span>
            <input value={settings.runName} disabled={settingsDisabled || active || settings.noteBusy} onChange={(event) => onChange('runName', event.target.value)} />
          </label>
        </div>
        {foldSample && <div className="vd2-desk-project-options">
          <button type="button" aria-expanded={showHistory} onClick={() => setShowHistory(open => !open)}>History &amp; files</button>
        </div>}
      </div>
      {fluorescence && <FluorescenceControls controls={fluorescence} protocol={protocol} settings={settings}
        onChange={onChange} disabled={disabled || settingsDisabled} sampleHolder={sampleHolder}
        projectBruit={fluorescenceBruit(project, null, fluorescence.values)}
        bruit={fluorescenceBruit(project, sampleRecord, fluorescence.values)} />}
      {!pairedMode && !fluorescence && <div className="vd2-phase-buttons">
        {Object.entries(PHASE_PROTOCOLS).map(([phase, definition]) => {
          const latest = protocol?.phase === phase && protocol.sample_name === settings.runName ? protocol
            : protocol?.processing_jobs?.findLast(job => job.phase === phase && job.sample_name === settings.runName);
          const progress = phaseProgress(latest);
          return (
          <button
            type="button"
            key={phase}
            className={`vd2-phase-button is-${definition.tone}${progress?.processing ? ' is-processing' : ''}`}
            style={progress ? { '--vd2-phase-progress': `${progress.percent}%` } : undefined}
            title={phase !== 'BRUIT' && needsSampleBruit ? 'Record Bruit for this sample first' : `${definition.label} · ${definition.file}`}
            disabled={disabled || active || Boolean(protocol?.queue_full) || (phase !== 'BRUIT' && needsSampleBruit)}
            onClick={() => onPhaseClick(phase)}
            onDoubleClick={() => onPhaseDoubleClick(phase)}
          >
            <strong>{definition.label}</strong>
            {progress && <small>{progress.label}</small>}
          </button>
        );})}
        {flashLamp}
        {sampleHolder}
      </div>}
      <VD2ConversionQueue jobs={desk ? protocol?.processing_jobs?.filter(job => ['queued', 'processing', 'failed'].includes(job.status)) : protocol?.processing_jobs} />
      <details className="vd2-project-history" hidden={desk ? !showHistory : pairedMode && !projectExpanded}>
        <summary>Previous measurements{project?.samples?.length?` · ${project.samples.length} samples`:''}</summary>
        {protocol?.manifest_path&&serverPathParent(protocol.manifest_path)!==cleanServerPath(settings.outputRoot)&&
          <button type="button" disabled={settingsDisabled||active} onClick={()=>{
            onChange('outputRoot',serverPathParent(protocol.manifest_path));
            if(protocol.sample_name)onChange('runName',protocol.sample_name);
          }}>Open last measured project</button>}
        {!project?.samples?.length&&<p>Choose the project folder to view its saved measurements.</p>}
        {project?.samples?.map(sample=><article key={sample.name}>
          <header><button type="button" disabled={settingsDisabled||active} onClick={()=>{
            onChange('runName',sample.name);onChange('sampleDescription',sample.description||'');
          }}>{sample.name}</button>
          <a target="_blank" rel="noopener noreferrer" href={sampleFluorescenceUrl(sample) || manifestTreatmentUrl(project.manifest_path,sample.name)}>View in Data Treatment ↗</a></header>
          {(sample.measurements||[]).map(item=><div key={item.id}
            tabIndex={canUseBruit(item) ? 0 : undefined}
            title={canUseBruit(item) ? 'Right-click to use this Bruit' : undefined}
            onContextMenu={event => openBruitMenu(event, item)}
            onKeyDown={event => {
              if (event.key === 'ContextMenu' || (event.shiftKey && event.key === 'F10')) openBruitMenu(event, item);
            }}>
            <strong>{PHASE_PROTOCOLS[item.phase]?.label||item.phase}</strong> · {item.status} · {item.frames} frames
            {item.recorded_at&&<small> · {new Date(item.recorded_at).toLocaleString()}</small>}{!item.selected&&<small> · previous version</small>}
            {item.error&&<span role="alert"> · {item.error}</span>}
          </div>)}
          {(sample.paired_runs || []).map(item => <div key={item.job_id}>
            <strong>Paired ABS/BASE</strong> · {item.status} · {item.pairs_recorded} pairs
            <small> · {item.h5.path}</small>
          </div>)}
          {!fluorescence && !sample.ready && !sample.paired_runs?.length && !sampleFluorescenceUrl(sample) && <small>{sample.error}</small>}
        </article>)}
      </details>
      {protocol?.queue_full&&<small role="status">H5 conversion queue is full. Wait for one conversion to finish.</small>}
      {protocol?.his_path && (!desk || showHistory || protocol.error || protocol.cleanup_warning ||
        protocol.treatment_warning || protocol.lossless_verified === false || protocol.treatment_status === 'processing') && (
        <footer>
          <a target="_blank" rel="noopener noreferrer" href={treatmentUrl(actualFolder)} onContextMenu={event => openFolderMenu(event, actualFolder)} title={actualFolder}>Run folder ↗</a>
          {protocol.h5_path && <span>{protocol.frame_count} frames · {protocol.lossless_verified===false?'H5 verification failed':'Lossless H5 verified'}
            {protocol.source_his_retained === false ? ' · HIS removed'
              : protocol.source_his_cleanup_pending ? ' · Removing HIS…'
                : protocol.source_his_retained === true ? ' · HIS retained' : ''}</span>}
          {protocol.manifest_path && <a target="_blank" rel="noopener noreferrer" href={manifestTreatmentUrl(protocol.manifest_path)}>Project manifest ↗</a>}
          <details><summary>Files</summary>{protocol.source_his_retained !== false && <span>{protocol.his_path}</span>}{protocol.h5_path && <span>{protocol.h5_path}</span>}</details>
          {protocol.error && <strong>{protocol.error}</strong>}
          {protocol.cleanup_warning && <strong role="alert">{protocol.cleanup_warning}</strong>}
          {protocol.treatment_status === 'processing' && <span>Calculating DAT files…</span>}
          {protocol.treatment_warning && <strong role="alert">{protocol.treatment_warning}</strong>}
        </footer>
      )}
      {folderMenu && <div className="vd2-folder-menu" role="menu" style={{ left: folderMenu.x, top: folderMenu.y }}>
        {folderMenu.bruitId ? <button type="button" role="menuitem" autoFocus disabled={settingsDisabled || active}
          onClick={() => { onChange('reuseBruit', folderMenu.bruitId); setFolderMenu(null); }}>Use this Bruit</button>
          : <a role="menuitem" target="_blank" rel="noopener noreferrer" href={treatmentUrl(folderMenu.folder)}>Open in Data Treatment</a>}
      </div>}
    </section>
  );
}

function Vd2PhaseDialog({ prepared, remaining, starting, automaticBruit, onCancel, onStart }) {
  if (!prepared) return null;
  const definition = PHASE_PROTOCOLS[prepared.phase];
  return (
    <div className="vd2-modal-backdrop" onClick={()=>{if(!starting)onCancel();}}>
      <section className="vd2-phase-dialog" role="dialog" aria-modal="true" tabIndex="-1" onClick={(event) => event.stopPropagation()} aria-label={`${definition.label} preparation`}>
        <header><h2>{definition.label}</h2><button type="button" disabled={starting} onClick={onCancel}>Cancel</button></header>
        <p>{automaticBruit && prepared.phase === 'BRUIT'
          ? 'Flashes stop automatically when Bruit starts. Press Space to start.' : definition.instruction}</p>
        {remaining > 0 && <strong className="vd2-countdown">{remaining} s</strong>}
        <footer>
          <button type="button" disabled={starting} onClick={onCancel}>Cancel</button>
          <button type="button" data-vd2-phase-start onClick={() => onStart(prepared.phase)} disabled={starting}>Start (Space)</button>
        </footer>
      </section>
    </div>
  );
}

function Vd2RepeatDialog({conflict,starting,onCancel,onChoose}) {
  const dialog=useRef(null),latest=useRef(null),opened=Boolean(conflict);
  latest.current={starting,onCancel};
  useEffect(()=>{
    if(!opened)return undefined;
    const previous=document.activeElement;
    dialog.current?.querySelector('footer button:last-child')?.focus();
    const onKey=event=>{
      if(event.key==='Escape'){event.preventDefault();event.stopPropagation();if(!latest.current.starting)latest.current.onCancel();}
      if(event.key==='Tab') {
        const buttons=Array.from(dialog.current?.querySelectorAll('button:not(:disabled)')||[]);
        const index=buttons.indexOf(document.activeElement);
        event.preventDefault();(buttons[(index+(event.shiftKey?-1:1)+buttons.length)%buttons.length]||dialog.current)?.focus();
      }
    };
    document.addEventListener('keydown',onKey,true);
    return()=>{document.removeEventListener('keydown',onKey,true);if(previous?.isConnected)previous.focus();};
  },[opened]);
  if(!conflict)return null;
  const label=conflict.body.phase === 'FLUORESCENCE' ? 'Fluorescence' :
    conflict.body.phase === 'FLUORESCENCE_BRUIT' ? 'Bruit' : PHASE_PROTOCOLS[conflict.body.phase].label;
  return <div className="vd2-modal-backdrop" onClick={()=>{if(!starting)onCancel();}}>
    <section ref={dialog} tabIndex="-1" role="dialog" aria-modal="true" aria-label={`Repeat ${label}`} className="vd2-phase-dialog vd2-repeat-dialog" onClick={event=>event.stopPropagation()}>
      <h2>{label} already exists</h2><p>{conflict.body.run_name} · {conflict.body.frames_per_his} frames</p>
      <p>Overwrite this phase, or record in a new numbered folder?</p>
      <small>Previous versions remain in history. A new folder starts a separate sample run.</small>
      <footer><button type="button" disabled={starting} onClick={onCancel}>Cancel</button>
        <button type="button" disabled={starting} onClick={()=>onChoose(conflict.plan.choices.new_folder)}>New folder: {conflict.plan.choices.new_folder.run_name}</button>
        <button type="button" disabled={starting} onClick={()=>onChoose(conflict.plan.choices.replace)}>Overwrite {label}</button></footer>
    </section>
  </div>;
}

export {
  API_BASE, CARDS, PHASE_PROTOCOLS, valueText, defaultVd2RunName, ParameterCard,
  LUT_PALETTES, ROI_TOOLS, clamp, rainbowColor, buildLut, drawPreview, LutControl,
  roiBounds, decodePreviewPixels, roiProfiles, ROI_COLORS, roiColor, ProfilePlot,
  phaseProgress, Vd2PhaseDialog, Vd2RepeatDialog,
};
