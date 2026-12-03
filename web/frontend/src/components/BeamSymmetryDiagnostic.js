import React, { useEffect, useMemo, useRef } from 'react';

export const decodeSymmetryMap = (diagnostics) => {
  if (!diagnostics) return null;
  const { map_rows: rows, map_columns: columns, map_base64: encoded,
    level_axis: levels, angle_deg: angles } = diagnostics;
  if (!Number.isInteger(rows) || !Number.isInteger(columns) || rows < 1 || rows > 13
    || columns < 1 || columns > 72 || !Array.isArray(levels) || levels.length !== rows
    || !Array.isArray(angles) || angles.length !== columns
    || !levels.every(Number.isFinite) || !angles.every(Number.isFinite)
    || typeof encoded !== 'string' || encoded.length > 1248) return null;
  try {
    const bytes = atob(encoded);
    if (bytes.length !== rows * columns) return null;
    return { rows, columns, levels, angles, bytes };
  } catch (_) { return null; }
};

export default function BeamSymmetryDiagnostic({ measurement }) {
  const canvas = useRef(null);
  const valid = measurement?.valid === true
    && Number.isFinite(measurement.symmetry_error_pct)
    && Number.isFinite(measurement.opposite_asymmetry_pct);
  const map = useMemo(() => valid ? decodeSymmetryMap(measurement.diagnostics) : null,
    [valid, measurement]);
  useEffect(() => {
    if (!map || !canvas.current) return;
    const context = canvas.current.getContext('2d');
    if (!context) return;
    const pixels = context.createImageData(map.columns, map.rows);
    for (let y = 0; y < map.rows; y += 1) {
      for (let x = 0; x < map.columns; x += 1) {
        const value = map.bytes.charCodeAt((map.rows - 1 - y) * map.columns + x) / 255 * 2 - 1;
        const color = value < 0 ? [41, 110, 180] : [200, 80, 45];
        const offset = (y * map.columns + x) * 4;
        color.forEach((channel, c) => { pixels.data[offset + c] = 255 + Math.abs(value) * (channel - 255); });
        pixels.data[offset + 3] = 255;
      }
    }
    context.putImageData(pixels, 0, 0);
  }, [map]);
  return (
    <section className="laser-symmetry-diagnostic" aria-label="Intensity symmetry diagnostic">
      <div className="laser-delta-heading"><strong>Intensity symmetry</strong><span>Latest displayed frame</span></div>
      <div className="laser-symmetry-values">
        <span>Deviation <strong>{valid ? `${measurement.symmetry_error_pct.toFixed(2)}%` : '—'}</strong></span>
        <span>Opposite sides <strong>{valid ? `${measurement.opposite_asymmetry_pct.toFixed(2)}%` : '—'}</strong></span>
      </div>
      {map ? <div className="laser-symmetry-map-wrap">
        <div className="laser-symmetry-levels"><span>{Math.round(map.levels[map.rows - 1] * 100)}%</span><span>Model level</span><span>{Math.round(map.levels[0] * 100)}%</span></div>
        <div className="laser-symmetry-map-main">
          <canvas ref={canvas} width={map.columns} height={map.rows} role="img"
            aria-label="Angular intensity deviation along fixed Gaussian ellipses" />
          <div className="laser-symmetry-angle-ticks"><span>0°</span><span>180°</span><span>360°</span></div>
          <div className="laser-symmetry-map-caption">Angle around fitted ellipse</div>
        </div>
      </div> : <div className="laser-convergence-empty">{measurement?.reason || measurement?.diagnostic_error || 'Waiting for a measured symmetry map'}</div>}
      <div className="laser-convergence-legend">Blue: dimmer · red: brighter · ±50% display scale</div>
    </section>
  );
}
