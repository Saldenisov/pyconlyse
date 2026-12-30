import { LUT_PALETTES } from '../vd2PreviewPixels';

export function LutControl({ palette, range, preview, onPaletteChange, onRangeChange, onAutoscale }) {
  const maximum = Math.max(range.maximum, range.minimum + 1);
  return (
    <section className={`vd2-lut is-${palette}`} aria-label="LUT control">
      <div className="vd2-lut-heading">
        <span>LUT control</span>
        <select data-help="Change the map colors without changing the recorded values."
          aria-label="LUT palette" value={palette} onChange={(event) => onPaletteChange(event.target.value)}>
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
          <input data-help="Set the low end of the display scale."
            type="range"
            min="0"
            max="254"
            value={range.minimum}
            onChange={(event) => onRangeChange('minimum', Number(event.target.value))}
          />
        </label>
        <label>
          <span>High {maximum}</span>
          <input data-help="Set the high end of the display scale."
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
