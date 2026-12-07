import { CARDS, ParameterCard, directVd2Card } from '../PumpProbeVD2.API_BASE';
import VD2FlashLamp from './VD2FlashLamp';
import VD2Dg645Output from './VD2Dg645Output';

const delays = Array.from('abcdefgh', channel => `delay_${channel}`);
const liveFields = {
  camera: ['time_range', 'streak_mode', 'gate_mode', 'mcp_gain', 'streak_shutter',
    'streak_trigger_mode', 'streak_trigger_status', 'live_exposure_time'],
  timing: delays,
  spectrograph: ['wavelength_nm', 'grating', 'spectrograph_shutter', 'focus_mirror', 'exit_mirror', 'slit_width_um'],
};

const liveCards = CARDS.map(card => ({
  ...card,
  title: card.tone === 'spectrograph' ? 'Kymera' : card.title,
  fields: card.fields.filter(field => liveFields[card.tone].includes(field.key)).map(field => (
    delays.includes(field.key) ? { ...field, unit: 'µs', step: 0.000005 } : field
  )),
}));

export default function VD2LiveSettings({ values, onApply, disabled, live, directTango, flashLamp, manualOutput,
  kymeraActivity, enabledWhileBusy }) {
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

  return (
    <aside className="vd2-live-settings" aria-label="Live instrument settings">
      {kymeraActivity && <small role="status">{kymeraActivity}</small>}
      {liveCards.map(card => {
        const settings = directTango ? directVd2Card(card, values, live) : card;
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
