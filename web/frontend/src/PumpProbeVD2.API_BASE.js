import MeasurementChecklist, { destinationChecks } from './operator-help/MeasurementChecklist';
import HelpLink from './operator-help/HelpLink';
import { useVD2Links } from './components/VD2Reconnect';
import useMeasurementPlan from './components/VD2MeasurementPlan';
import VD2MeasurementDemo from './components/VD2MeasurementDemo';
import { useContext, useEffect, useId, useRef, useState } from 'react';
import { VD2WorkspaceContext } from './components/VD2OperatorWorkspace';
import { DeskIcon, deviceSummary } from './components/VD2DeskGraphics';
import { cameraThumbnail, decodePreviewPixels, drawPreview, releasePreview } from './vd2PreviewPixels';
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

const instrumentHints = {
  mcp_gain: 'II-Gain amplifies the streak signal. Increase it in small steps and check for saturation.',
  gate_mode: 'Select the streak head gate mode for the planned timing.',
  time_range: 'Choose the streak sweep duration. The lamp mode follows this setting.',
  streak_mode: 'Choose Focus for a preview or Operate for synchronized acquisition.',
  streak_shutter: 'Open or close the streak camera shutter. The spectrograph shutter is separate.',
  streak_trigger_mode: 'Choose single or continuous triggering for the streak head.',
  streak_trigger_status: 'Request a reset of the camera trigger status.',
  focus_time_over: 'Set the camera timeout for Focus mode.',
  live_exposure_time: 'Exposure in ms for each Live preview.',
  acquire_exposure_time: 'Exposure in ms used by Acquire.',
  analog_integration_count: 'Number of integrations combined by the camera.',
  sequence_loops: 'Number of times the camera repeats the acquisition sequence.',
  delay_setting: 'Edit the delay generator setting for the current setup.',
  delay_burst_mode: 'Enable or disable a train of pulses for each accepted trigger.',
  delay_manual_control: 'Show or hide the manual delay controls.',
  wavelength_nm: 'Move the spectrograph to the selected center wavelength in nm. Review the reference afterward.',
  grating: 'Select the diffraction grating. Wait for motion to finish and check the wavelength calibration.',
  exit_mirror: 'Route the spectrograph output to the front or side port.',
  turret: 'Select the spectrograph turret position.',
  spectrograph_shutter: 'Choose the spectrograph shutter state or external control.',
  focus_mirror: 'Adjust the spectrograph focus mirror position.',
  side_entry_iris: 'Adjust the light admitted through the side entrance.',
  slit_width_um: 'Slit opening in µm. A narrower slit reduces the light reaching the detector.',
};

function instrumentHint(field) {
  if (field.readOnly && field.reason) return field.reason;
  if (field.help) return field.help;
  // Live converts delay values to microseconds. Hardware setup normally uses seconds.
  const description = /^delay_[a-h]$/.test(field.key)
    ? `${field.label} in ${field.unit || 's'} relative to its configured reference.`
    : instrumentHints[field.key === 'grating_index' ? 'grating' : field.key];
  if (!description || field.action || field.options || field.readOnly) return description;
  return `${description} Enter or leaving the field applies the edit. Esc cancels it.`;
}

export function EditableField({ field, value, onApply, busy }) {
  const help = instrumentHint(field);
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
      <button data-help={help} id={`vd2-${field.key}`} type="button" disabled={busy}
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
    if (!frame) return undefined;
    const canvas = ref.current;
    drawPreview(canvas, cameraThumbnail(frame), 'rainbow', 0, 255);
    return () => releasePreview(canvas);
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

function fluorescenceBruit(project, sample, values, plannedGain) {
  if (sample?.pending_bruit_reference) return null;
  const options = project?.bruit_options || [];
  const matches = item => {
    if (item.status !== 'completed') return false;
    const saved = item.fluorescence_settings;
    if (plannedGain != null && (saved?.mcp_gain == null || String(saved.mcp_gain) !== String(plannedGain))) return false;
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

function FluorescenceControls({ hardwareCheck, controls, protocol, settings, disabled, onChange, bruit, projectBruit, project, sampleHolder }) {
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
    (finished && sequence.step === 'noise' && protocol.phase === 'BRUIT' && protocol.artifact_id === sequence.reference));
  const converting = sameSample && ['queued', 'processing'].includes(protocol?.status);
  const waiting = openFaraday || closeFaraday || converting;
  const batch = useMeasurementPlan({sampleMap:controls.sampleMap, mode:'fluorescence', values:controls.values,
    measureBruit, defaultCount:settings.framesPerHis, noiseFrames, disabled:locked || waiting,
    reference:projectBruit?.id, referenceForGain:(gain,sweep) =>
      fluorescenceBruit(project, null, {...controls.values, mcp_gain:gain,
        time_range:sweep ?? controls.values.time_range}, gain)?.id, onRecord:controls.onRecord});
  const unavailable = locked || !ready || waiting || batch.running || batch.unresolved || settings.noteBusy || !settings.outputRoot.trim();
  const invalid = !settings.runName.trim() ? 'Enter a sample name.'
    : !settings.outputRoot.trim() ? 'Select a project folder.'
    : !valid(settings.framesPerHis) ? 'Set integrations between 1 and 65535.'
    : measureBruit && !valid(noiseFrames) ? 'Set Bruit frames between 1 and 65535.'
    : !measureBruit && !bruit ? 'No matching project Bruit. Select Measure Bruit.' : '';
  const begin = () => {
    if (settings.noteBusy) return;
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
      <label data-help="Number of fluorescence frames to average. Each integration adds one signal frame."><span>Integrations</span><input type="number" min="1" max="65535" step="1" disabled={locked || waiting}
        value={settings.framesPerHis} onChange={event => onChange('framesPerHis', event.target.value)} /></label>
      <label data-help="Number of dark frames to average and subtract from the mean signal."><span>Bruit frames</span><input type="number" min="1" max="65535" step="1" disabled={locked || waiting || !measureBruit}
        value={noiseFrames} onChange={event => setNoiseFrames(event.target.value)} /></label>
      <label className="vd2-paired-check" data-help="Record a fresh dark background. Clear this to reuse a compatible completed Bruit in this project."><input type="checkbox" checked={measureBruit} disabled={locked || waiting}
        onChange={event => setMeasureBruit(event.target.checked)} /> Measure Bruit</label>
    </div>
    {!busy && !waiting && !batch.running && <MeasurementChecklist mode="5 Hz · fluorescence" checks={[
      hardwareCheck,
      ...destinationChecks(settings.outputRoot, settings.runName, 'vd2-folder-check'),
      { label: 'Fluorescence', issue: !ready && 'Check mode, external sync and availability.',
        value: 'Operate · 5 Hz', topic: 'vd2-fluo-record' },
      { label: 'Integrations', issue: !valid(settings.framesPerHis) && 'Use 1 to 65535 signal frames.',
        value: settings.framesPerHis, topic: 'vd2-fluo-record' },
      { label: 'Bruit', issue: measureBruit ? !valid(noiseFrames) && 'Use 1 to 65535 dark frames.'
          : !bruit && 'Record a new background for these settings.',
        value: measureBruit ? 'New · ' + noiseFrames + ' dark frames' : 'Reuse · ' + bruit?.sample, topic: 'vd2-fluo-bruit' },
      batch.unresolved && { label: 'Plan', issue: 'Review the interrupted run.', topic: 'vd2-plan-check' },
      (locked || settings.noteBusy) && { label: 'Recording', issue: 'Check pending work and the start button.', topic: 'vd2-disabled' },
    ]}>
      Verify the sample position. Check Faraday at the apparatus before confirming each prompt.
    </MeasurementChecklist>}
    <div className="vd2-paired-live">{batch.button}
      <VD2MeasurementDemo disabled={unavailable || Boolean(invalid)} onStart={begin}
        disabledReason={invalid || (settings.noteBusy ? 'Wait for the sample note to finish saving.'
          : batch.unresolved ? 'Review the interrupted plan.'
          : waiting ? 'Check the current recording step for a prompt or processing status.'
          : !protocol?.fluorescence_available ? 'Check fluorescence availability in the recording panel.'
          : !controls.ready ? 'Check Operate mode and 5 Hz external synchronization.'
          : 'Check the current operation in the recording panel.')}
        plan={batch.menu} planBlocked={unavailable ? 'Check fluorescence readiness and the project folder.' : ''}
        onStartPlan={() => batch.menu.start()} />
    </div>
    {batch.warning && <small role="alert">{batch.warning}<HelpLink topic="vd2-plan-check" /></small>}
    {busy && protocol.phase_stop_available && <button data-help="Request an end to the current recording. Wait for the camera and conversion status."
      type="button" className="vd2-stop"
      disabled={protocol.stop_requested || protocol.status === 'saving'} onClick={controls.stop}>
      {protocol.stop_requested ? 'Stopping…' : 'Stop measurement'}</button>}
    <small role="status">{!protocol?.fluorescence_available ? 'Fluorescence requires the updated Web server.'
      : !controls.ready ? 'Select Operate and 5 Hz with external ELYSE synchronization.'
      : progress ? (protocol.phase_label || protocol.phase) + ' · ' + (protocol.status === 'acquiring' && protocol.frames_recorded != null
        ? protocol.frames_recorded + ' / ' + protocol.frames_per_his + ' frames' : progress.label)
      : invalid || (sameSample && protocol.status === 'failed' ? protocol.error
      : sameSample && protocol.phase === 'FLUORESCENCE' && protocol.status === 'completed'
        ? protocol.frame_count + ' frames saved · ' + protocol.h5_path
        : measureBruit ? 'Close Faraday before Do Measurement. Bruit is recorded first.'
        : 'Using Bruit from ' + bruit?.sample + '.')}
      {(!ready || (!progress && (invalid || (sameSample && protocol.status === 'failed')))) &&
        <HelpLink area="vd2" message={ready ? invalid || protocol.error : ''} fallback="vd2-fluo-record" />}
    </small>
    {sameSample && protocol.phase === 'FLUORESCENCE' && protocol.status === 'completed' && !protocol.treatment_warning &&
      fluorescenceTreatmentUrl(protocol.h5_path, protocol.dat_paths?.fluorescence) && <a data-help="Open the saved fluorescence result in Data Treatment in another tab."
        target="_blank" rel="noopener noreferrer"
        href={fluorescenceTreatmentUrl(protocol.h5_path, protocol.dat_paths?.fluorescence)}>Open fluorescence DAT in Data Treatment ↗</a>}
    {controls.continuous && <small>Keep the continuous probe light blocked for both recordings.</small>}
    {(openFaraday || closeFaraday) && <div className="vd2-modal-backdrop">
      <section className="vd2-phase-dialog" role="dialog" aria-modal="true" aria-label={openFaraday ? 'Open Faraday' : 'Close Faraday'}>
        <header><h2>{openFaraday ? 'Open Faraday' : 'Close Faraday'}</h2></header>
        <p>{openFaraday ? `${sequence.step === 'reuse' ? 'Using Bruit from ' + sequence.source + '.' : 'Bruit saved.'} Open Faraday and confirm to record ${sequence.frames} fluorescence frames for ${sequence.sample}.`
          : 'Fluorescence saved. Close Faraday when ready, or leave it open.'}</p>
        <footer>
          <button
            data-help={openFaraday ? "Cancel the pending fluorescence step." : "Dismiss the prompt with Faraday left open. This does not move it."} type="button" onClick={() => setSequence(null)}>{openFaraday ? 'Cancel' : 'Leave open'}</button>
          {openFaraday ? <button data-help="Confirm the actual open position and begin recording the signal."
            type="button" disabled={locked || !ready} onClick={confirm}>Faraday is open</button>
            : <button data-help="Confirm that Faraday is physically closed and finish this workflow."
              type="button" onClick={() => setSequence(null)}>Faraday is closed</button>}
        </footer>
      </section>
    </div>}
  </section>
  {controls.panels(locked || waiting)}
  </>;
}

export function Vd2PhaseProtocol({ hardwareCheck, pairedMode = false, fluorescence, showNoiseSource = true, triggerRate = 5, protocol, settings, disabled, settingsDisabled=disabled, onChange, onPhaseClick, onPhaseDoubleClick, project, flashLamp, sampleHolder, serverWorkspace }) {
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
          ? <button data-help="Show or hide the project path and sample settings."
            type="button" className="vd2-project-toggle" aria-expanded={projectExpanded} aria-controls={projectSettingsId}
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
          {serverWorkspace.error?<small role="alert">{serverWorkspace.error}<HelpLink area="vd2" message={serverWorkspace.error} /></small>:<small role="status">{serverWorkspace.message||'This window has its own session.'}</small>}
        </div>}
        <div className="vd2-protocol-settings vd2-desk-project-fields">
          <div className="vd2-project-folder" onContextMenu={event => openFolderMenu(event, plannedRunFolder(settings))}>
            {desk ? <button className="vd2-desk-path" type="button" aria-expanded={editPath}
              data-help={`Click to edit or browse. Right-click for folder actions. ${settings.outputRoot || 'Choose an Everest folder.'}`}
              onClick={() => setEditPath(open => !open)}>
              <DeskIcon name="folder" /><span>{settings.outputRoot || 'Choose Everest folder'}</span>
              <span aria-hidden="true">{editPath ? '▴' : '▾'}</span>
            </button> : <span>Everest folder</span>}
            {(!desk || editPath) && <VD2FolderPicker value={settings.outputRoot} disabled={settingsDisabled || active} onChange={value=>onChange('outputRoot',value)} />}
          </div>
          <div className="vd2-note-area">
            {foldSample && <button data-help="Show or hide the description and voice note for this sample."
              className="vd2-note-toggle" type="button" aria-expanded={moreSample}
              onClick={() => setMoreSample(open => !open)}>Sample details {moreSample ? '▴' : '▾'}</button>}
            {protocol?.sample_notes_version === 1 && <VD2VoiceNote description={settings.sampleDescription} note={settings.sampleVoice} busy={settings.noteBusy}
              disabled={settingsDisabled || active} onChange={onChange} onExpand={() => setMoreSample(true)} />}
        <div className="vd2-protocol-settings vd2-sample-details" hidden={foldSample && !moreSample}>
          <label><span>Sample details</span><textarea data-help="Enter observations to save with this sample. You can edit transcribed text here."
            rows="2" maxLength="4000" placeholder="Optional sample description" value={settings.sampleDescription || ''}
            disabled={settingsDisabled || active} onChange={event => onChange('sampleDescription', event.target.value)} /></label>
          {showNoiseSource && <label><span>Noise Source</span><select data-help="Choose whether to use the latest, a specific or a per-sample dark background."
            value={noiseSource} disabled={settingsDisabled || active}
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
          <button data-help="Review previous measurements and the files saved by this session."
            type="button" aria-expanded={showHistory} onClick={() => setShowHistory(open => !open)}>History &amp; files</button>
        </div>}
      </div>
      {fluorescence && <FluorescenceControls hardwareCheck={hardwareCheck} controls={fluorescence} protocol={protocol} settings={settings}
        onChange={onChange} disabled={disabled || settingsDisabled} sampleHolder={sampleHolder}
          project={project} projectBruit={fluorescenceBruit(project, null, fluorescence.values)}
        bruit={fluorescenceBruit(project, sampleRecord, fluorescence.values)} />}
      {!pairedMode && !fluorescence && !active && <MeasurementChecklist mode={triggerRate + ' Hz · manual phases'} checks={[
        hardwareCheck,
        ...destinationChecks(settings.outputRoot, settings.runName, 'vd2-folder-check'),
        { label: 'Frames per HIS', issue: !(Number.isInteger(Number(settings.framesPerHis)) &&
            settings.framesPerHis >= 1 && settings.framesPerHis <= 100000) && 'Use 1 to 100000 frames.',
          value: settings.framesPerHis, topic: 'vd2-phases' },
        { label: 'Bruit source', issue: needsSampleBruit ? 'Record a sample background before Base or Absorption.'
            : explicitSource && !selectedSource && 'Review the selected background.',
          value: selectedSource?.sample || boundSource?.sample || 'Latest requested · check project', topic: 'vd2-background' },
        (disabled || protocol?.queue_full || settings.noteBusy) &&
          { label: 'Recording', issue: 'Check the camera and pending work.', topic: 'vd2-phases' },
      ]}>
        Verify the stage position and select each phase separately. Check the background before recording Base or Absorption.
      </MeasurementChecklist>}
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
        <summary data-help="Show recordings found in this project folder.">Previous measurements{project?.samples?.length?` · ${project.samples.length} samples`:''}</summary>
        {protocol?.manifest_path&&serverPathParent(protocol.manifest_path)!==cleanServerPath(settings.outputRoot)&&
          <button data-help="Switch the form to the folder and sample of the last measured project."
            type="button" disabled={settingsDisabled||active} onClick={()=>{
            onChange('outputRoot',serverPathParent(protocol.manifest_path));
            if(protocol.sample_name)onChange('runName',protocol.sample_name);
          }}>Open last measured project</button>}
        {!project?.samples?.length&&<p>Choose the project folder to view its saved measurements.</p>}
        {project?.samples?.map(sample=><article key={sample.name}>
          <header><button data-help="Copy the saved name and description into the form without moving the stage."
            type="button" disabled={settingsDisabled||active} onClick={()=>{
            onChange('runName',sample.name);onChange('sampleDescription',sample.description||'');
          }}>{sample.name}</button>
          <a data-help="Review this sample in Data Treatment in a new tab."
            target="_blank" rel="noopener noreferrer" href={sampleFluorescenceUrl(sample) || manifestTreatmentUrl(project.manifest_path,sample.name)}>View in Data Treatment ↗</a></header>
          {(sample.measurements||[]).map(item=><div key={item.id}
            tabIndex={canUseBruit(item) ? 0 : undefined}
            title={canUseBruit(item) ? 'Right-click to use this Bruit' : undefined}
            onContextMenu={event => openBruitMenu(event, item)}
            onKeyDown={event => {
              if (event.key === 'ContextMenu' || (event.shiftKey && event.key === 'F10')) openBruitMenu(event, item);
            }}>
            <strong>{PHASE_PROTOCOLS[item.phase]?.label||item.phase}</strong> · {item.status} · {item.frames} frames
            {item.recorded_at&&<small> · {new Date(item.recorded_at).toLocaleString()}</small>}{!item.selected&&<small> · previous version</small>}
            {item.error&&<span role="alert"> · {item.error}<HelpLink area="treatment" message={item.error} /></span>}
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
          {protocol.manifest_path && <a data-help="Open this project manifest in Data Treatment."
            target="_blank" rel="noopener noreferrer" href={manifestTreatmentUrl(protocol.manifest_path)}>Project manifest ↗</a>}
          <details><summary data-help="List the files produced by this recording.">Files</summary>{protocol.source_his_retained !== false && <span>{protocol.his_path}</span>}{protocol.h5_path && <span>{protocol.h5_path}</span>}</details>
          {protocol.error && <strong>{protocol.error}<HelpLink area="vd2" message={protocol.error} /></strong>}
          {protocol.cleanup_warning && <strong role="alert">{protocol.cleanup_warning}<HelpLink area="treatment" message={protocol.cleanup_warning} /></strong>}
          {protocol.treatment_status === 'processing' && <span>Calculating DAT files…</span>}
          {protocol.treatment_warning && <strong role="alert">{protocol.treatment_warning}<HelpLink area="treatment" message={protocol.treatment_warning} /></strong>}
        </footer>
      )}
      {folderMenu && <div className="vd2-folder-menu" role="menu" style={{ left: folderMenu.x, top: folderMenu.y }}>
        {folderMenu.bruitId ? <button data-help="Use this recording as the dark background for the selected sample."
          type="button" role="menuitem" autoFocus disabled={settingsDisabled || active}
          onClick={() => { onChange('reuseBruit', folderMenu.bruitId); setFolderMenu(null); }}>Use this Bruit</button>
          : <a data-help="Open this folder in Data Treatment in another tab."
            role="menuitem" target="_blank" rel="noopener noreferrer" href={treatmentUrl(folderMenu.folder)}>Open in Data Treatment</a>}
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
        <header><h2>{definition.label}</h2><button data-help="Close this prompt without recording the phase."
          type="button" disabled={starting} onClick={onCancel}>Cancel</button></header>
        <p>{automaticBruit && prepared.phase === 'BRUIT'
          ? 'Flashes stop automatically when Bruit starts. Press Space to start.' : definition.instruction}</p>
        {remaining > 0 && <strong className="vd2-countdown">{remaining} s</strong>}
        <footer>
          <button data-help="Return to the form without recording the phase." type="button" disabled={starting} onClick={onCancel}>Cancel</button>
          <button data-help="Begin the indicated phase now. Space also starts recording."
            type="button" data-vd2-phase-start onClick={() => onStart(prepared.phase)} disabled={starting}>Start (Space)</button>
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
      <footer><button data-help="Keep the existing recording and cancel this repeat." type="button" disabled={starting} onClick={onCancel}>Cancel</button>
        <button data-help="Record in a new folder and retain the existing measurement."
          type="button" disabled={starting} onClick={()=>onChoose(conflict.plan.choices.new_folder)}>New folder: {conflict.plan.choices.new_folder.run_name}</button>
        <button data-help="Replace the existing data for the indicated phase. Use a new folder to keep both."
          type="button" disabled={starting} onClick={()=>onChoose(conflict.plan.choices.replace)}>Overwrite {label}</button></footer>
    </section>
  </div>;
}

export {
  API_BASE, CARDS, PHASE_PROTOCOLS, valueText, defaultVd2RunName, ParameterCard,
  phaseProgress, Vd2PhaseDialog, Vd2RepeatDialog,
};

// Keep the entry points used by existing VD2 views.
export { LUT_PALETTES, clamp, rainbowColor, buildLut, drawPreview, decodePreviewPixels } from './vd2PreviewPixels';
export { ROI_TOOLS, roiBounds, activeOdRoi, roiProfiles, ROI_COLORS, roiColor, updateRoisFromBounds } from './vd2Roi';
export { LutControl } from './components/VD2LutControl';
export { ProfilePlot, RoiProfiles } from './components/VD2RoiProfiles';
