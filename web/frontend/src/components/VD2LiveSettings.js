import { useContext, useState } from 'react';
import { CARDS, EditableField, ParameterCard, directVd2Card } from '../PumpProbeVD2.API_BASE';
import { PanelTools, VD2WorkspaceContext } from './VD2OperatorWorkspace';
import { DeskIcon, deviceSummary } from './VD2DeskGraphics';
import VD2FlashLamp from './VD2FlashLamp';
import VD2Dg645Output from './VD2Dg645Output';

const delays = Array.from('abcdefgh', channel => `delay_${channel}`);
const cameraFields = ['time_range', 'gate_mode', 'streak_mode', 'mcp_gain'];
const quickFields = new Set([...cameraFields, 'streak_shutter',
  'wavelength_nm', 'grating', 'spectrograph_shutter', 'slit_width_um',
  'delay_a', 'delay_b', 'delay_e', 'delay_g', 'delay_burst_mode']);
const pairedGroups = {
  camera: cameraFields,
  delays: ['delay_a', 'delay_e', 'delay_g'],
};
const alignmentGroups = { camera: cameraFields, delays: ['delay_a', 'delay_e'] };
const liveFields = {
  camera: [...cameraFields, 'streak_shutter',
    'streak_trigger_mode', 'streak_trigger_status', 'live_exposure_time'],
  timing: delays,
  spectrograph: ['wavelength_nm', 'grating', 'spectrograph_shutter', 'focus_mirror', 'exit_mirror', 'slit_width_um'],
};

const liveCards = CARDS.map(card => ({
  ...card,
  title: card.tone === 'spectrograph' ? 'Kymera' : card.title,
  fields: liveFields[card.tone].map(key => card.fields.find(field => field.key === key)).map(field => {
    if (field.key === 'streak_mode') return {
      ...field, options: [{value: 'Focus', label: 'Live'}, 'Operate'], keepSelect: true,
      help: 'Live uses Focus preview with the shutters closed on Tango. Operate uses synchronized acquisition. Stop Live before changing mode.',
    };
    return delays.includes(field.key) ? { ...field, unit: 'µs', step: 0.000005 } : field;
  }),
}));

export default function VD2LiveSettings({ values, onApply, disabled, live, directTango, flashLamp, manualOutput,
  kymeraActivity, enabledWhileBusy, timingSlot, paired = false, cameraOnly = false, alignment = false, fluorescence = false }) {
  const desk = useContext(VD2WorkspaceContext);
  const [allFields, setAllFields] = useState(false);
  const liveValues = { ...values };
  if (directTango && liveValues.slit_width_um == null) liveValues.slit_width_um = 'Readback unavailable';
  for (const key of delays) {
    const seconds = values[key];
    if (seconds != null && seconds !== '' && Number.isFinite(Number(seconds))) {
      liveValues[key] = Number((Number(seconds) * 1e6).toFixed(6));
    }
  }

  const apply = (key, value) => {
    if (delays.includes(key)) {
      const microseconds = Number(value);
      if (value === '' || !Number.isFinite(microseconds)) return;
      onApply(key, String(microseconds / 1e6));
    } else {
      onApply(key, value);
    }
  };

  if (paired || cameraOnly || alignment || fluorescence) {
    const fields = new Map(liveCards.flatMap(card =>
      (directTango ? directVd2Card(card, values, live) : card).fields.map(field => [field.key, field])));
    const layout = alignment ? alignmentGroups
      : cameraOnly ? {camera: cameraFields} : pairedGroups;
    const groups = Object.entries(layout).map(([group, keys]) => <div key={group} className={`vd2-paired-${group}`}>
        {keys.map(key => {
          const field = fields.get(key);
          const gainLocked = key === 'mcp_gain' && field?.readOnly;
          return field && <label key={key} htmlFor={`vd2-${key}`}>
            <span>{field.label}</span>
            <EditableField field={gainLocked ? { ...field, keepInput: true } : field}
              value={liveValues[field.valueKey ?? key]} onApply={apply}
              busy={(disabled && !enabledWhileBusy?.has(key)) || (!directTango && live && key === 'time_range')} />
          </label>;
        })}
      </div>);
    if (alignment) return <section className="vd2-alignment-instruments" aria-label="Alignment instruments">
      <div className="vd2-paired-instruments vd2-protocol-settings" role="group" aria-label="Live camera controls">
        <h2><DeskIcon name="camera" />Streak camera</h2>{groups[0]}
        <h2><DeskIcon name="timing" />DG645</h2>{groups[1]}
      </div>
    </section>;
    if (desk || fluorescence) return groups.map((fields, index) => {
      const tone = index === 0 ? 'camera' : 'timing';
      return <details key={tone} className="vd2-quick-instruments" open={tone === 'camera'}>
        <summary data-help="Inspect the live controls and their current settings."><DeskIcon name={tone} />{index === 0 ? 'Streak camera' : 'DG645'}<span>{deviceSummary(tone, values)}</span></summary>
        {tone === 'timing' && timingSlot && <div className="vd2-acquisition-output" ref={timingSlot} />}
        {tone === 'timing' && manualOutput && <VD2Dg645Output compact {...manualOutput} />}
        <div className="vd2-paired-instruments vd2-protocol-settings" {...(fluorescence && tone === 'timing'
          ? {role:'group', 'aria-label':'DG645 fluorescence delays'} : {})}>{fields}</div>
      </details>;
    });
    return <div className="vd2-paired-instruments vd2-protocol-settings" role="group"
      aria-label={cameraOnly ? 'Live camera controls' : 'Paired instrument settings'}>{groups}</div>;
  }

  return (
    <aside className="vd2-live-settings" aria-label="Live instrument settings" {...desk?.pane('settings')}>
      {desk && <div className="vd2-dock-title"><PanelTools name="settings" /><strong>Live controls</strong>
        <button data-help="Toggle between the compact controls and the complete parameter list."
          type="button" aria-expanded={allFields} onClick={() => setAllFields(show => !show)}>
          {allFields ? 'Show fewer' : 'All settings'}
        </button>
      </div>}
      {kymeraActivity && <small role="status">{kymeraActivity}</small>}
      {(desk ? [liveCards[0], liveCards[2], liveCards[1]] : liveCards).map(card => {
        const available = directTango ? directVd2Card(card, values, live) : card;
        const settings = !desk || allFields ? available : {
          ...available, fields: available.fields.filter(field => quickFields.has(field.key)),
        };
        const renderCard = (switches, triggerSource) => <ParameterCard key={card.tone} card={settings}
          values={liveValues} onApply={apply} compact busy={disabled} enabledWhileBusy={enabledWhileBusy}
          disabledFields={!directTango && live ? ['time_range'] : undefined}
          leadingRow={triggerSource && <div className="vd2-table-row" role="row">
            <label role="cell" htmlFor="vd2-dg645-trigger-source">Trigger source</label>
            <div role="cell">{triggerSource}</div>
          </div>}>
          {switches && <div className="vd2-timing-switches">{switches}</div>}
        </ParameterCard>;
        if (card.tone !== 'timing') return renderCard();
        const lamp = manualOutput?.lamp ?? (flashLamp && <VD2FlashLamp compact {...flashLamp} />);
        return manualOutput
          ? <VD2Dg645Output key={card.tone} compact {...manualOutput} lamp={lamp} renderLayout={renderCard} />
          : renderCard(lamp);
      })}
    </aside>
  );
}
