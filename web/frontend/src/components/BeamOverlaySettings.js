import React, { useCallback, useEffect, useMemo, useState } from 'react';

export const DEFAULT_BEAM_OVERLAY_SETTINGS = Object.freeze({
  enabled: true,
  axes: true,
  ellipses: true,
  count: 3,
  opacity: 0.12,
});

const STORAGE_PREFIX = 'pyconlyse.beam-overlay:';

const boundedNumber = (value, fallback, minimum, maximum, integer = false) => {
  if (typeof value !== 'number' || !Number.isFinite(value)) return fallback;
  return Math.min(maximum, Math.max(minimum, integer ? Math.round(value) : value));
};

const normalizeSettings = (value) => {
  const source = value && typeof value === 'object' && !Array.isArray(value) ? value : {};
  const defaults = DEFAULT_BEAM_OVERLAY_SETTINGS;
  return {
    enabled: typeof source.enabled === 'boolean' ? source.enabled : defaults.enabled,
    axes: typeof source.axes === 'boolean' ? source.axes : defaults.axes,
    ellipses: typeof source.ellipses === 'boolean' ? source.ellipses : defaults.ellipses,
    count: boundedNumber(source.count, defaults.count, 1, 9, true),
    opacity: boundedNumber(source.opacity, defaults.opacity, 0, 1),
  };
};

const readSettings = (key) => {
  try {
    return normalizeSettings(JSON.parse(window.localStorage.getItem(key)));
  } catch (_) {
    return { ...DEFAULT_BEAM_OVERLAY_SETTINGS };
  }
};

/** Per-camera display preferences. Storage never triggers camera commands. */
export const useBeamOverlaySettings = (camera) => {
  const key = `${STORAGE_PREFIX}${encodeURIComponent(String(camera || 'default'))}`;
  const [state, setState] = useState(() => ({ key, settings: readSettings(key), dirty: false }));
  const settings = useMemo(
    () => state.key === key ? state.settings : readSettings(key),
    [key, state],
  );

  useEffect(() => {
    setState((previous) => previous.key === key
      ? previous : { key, settings: readSettings(key), dirty: false });
  }, [key]);

  useEffect(() => {
    if (!state.dirty) return;
    try {
      // Persist using the key belonging to this value, never a newly selected
      // camera's key while React is still hydrating its preferences.
      window.localStorage.setItem(state.key, JSON.stringify(state.settings));
    } catch (_) {
      // Display controls remain usable if browser storage is unavailable.
    }
  }, [state]);

  const setSettings = useCallback((update) => {
    setState((previous) => {
      const base = previous.key === key ? previous.settings : readSettings(key);
      const patch = typeof update === 'function' ? update(base) : update;
      return { key, settings: normalizeSettings({ ...base, ...patch }), dirty: true };
    });
  }, [key]);

  return [settings, setSettings];
};

/** Exact covariance contours of a valid elliptical Gaussian, not camera isophotes. */
export const gaussianDisplayEllipses = (fit, count = 3) => {
  if (fit?.valid !== true || !Array.isArray(fit.centre) || fit.centre.length !== 2) return [];
  const [x, y] = fit.centre;
  const major = fit.sigma_major_px;
  const minor = fit.sigma_minor_px;
  const angle = fit.major_axis_angle_deg;
  if (![x, y, major, minor, angle].every(Number.isFinite) || minor <= 0 || major < minor) return [];
  const number = boundedNumber(count, 3, 1, 9, true);
  return Array.from({ length: number }, (_, index) => {
    const level = number === 1 ? 0.5 : 0.2 + 0.6 * index / (number - 1);
    const scale = Math.sqrt(-2 * Math.log(level));
    const semiMajor = major * scale;
    const semiMinor = minor * scale;
    return {
      model: 'gaussian_2d',
      relative_height: level,
      centre: [x, y],
      radius_px: Math.sqrt(semiMajor * semiMinor),
      semi_major_px: semiMajor,
      semi_minor_px: semiMinor,
      major_axis_angle_deg: angle,
    };
  });
};

export const BeamOverlaySettings = ({ settings = DEFAULT_BEAM_OVERLAY_SETTINGS, setSettings, onChange }) => {
  const current = normalizeSettings(settings);
  const update = setSettings || onChange;
  const change = (patch) => update?.(patch);
  return (
    <details className="laser-camera-controls laser-beam-overlay-settings">
      <summary data-help="Adjust graphics drawn over the camera preview.">Beam overlay</summary>
      <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: '8px 14px', padding: '8px 0' }}>
        <label>
          <input data-help="Show or hide the beam markings without changing camera data."
            type="checkbox" checked={current.enabled} onChange={(event) => change({ enabled: event.target.checked })} />
          {' '}Show overlays
        </label>
        <label>
          <input data-help="Show the fitted principal axes of the beam." type="checkbox" checked={current.axes} disabled={!current.enabled}
            onChange={(event) => change({ axes: event.target.checked })} />
          {' '}Gaussian axes
        </label>
        <label>
          <input data-help="Draw contours from the Gaussian fit." type="checkbox" checked={current.ellipses} disabled={!current.enabled}
            onChange={(event) => change({ ellipses: event.target.checked })} />
          {' '}Gaussian ellipses
        </label>
        <label>
          Ellipse count{' '}
          <input data-help="Number of fitted contours drawn over the image."
            aria-label="Ellipse count" type="number" min="1" max="9" step="1" value={current.count}
            disabled={!current.enabled || !current.ellipses} style={{ width: '4em' }}
            onChange={(event) => change({ count: boundedNumber(Number(event.target.value), 3, 1, 9, true) })} />
        </label>
        <label style={{ display: 'inline-flex', alignItems: 'center', gap: '6px' }}>
          Ellipse opacity
          <input data-help="Adjust contour visibility without changing the fit."
            aria-label="Ellipse opacity" type="range" min="0" max="1" step="0.01" value={current.opacity}
            disabled={!current.enabled || !current.ellipses} style={{ width: '90px' }}
            onChange={(event) => change({ opacity: boundedNumber(Number(event.target.value), 0.12, 0, 1) })} />
          <output aria-label="Ellipse opacity value">{Math.round(current.opacity * 100)}%</output>
        </label>
      </div>
    </details>
  );
};

export default BeamOverlaySettings;
