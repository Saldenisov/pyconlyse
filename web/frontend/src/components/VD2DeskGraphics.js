import React from 'react';

const paths = {
  pulse: 'M1 12h5l3-9 5 18 3-9h6',
  camera: 'M3 6h4l2-3h6l2 3h4q1 0 1 1v12q0 1-1 1H3q-1 0-1-1V7q0-1 1-1ZM16 13a4 4 0 1 1-8 0 4 4 0 1 1 8 0Z',
  spectrograph: 'M2 17v-2a10 10 0 0 1 20 0v2M6 17v-2a6 6 0 0 1 12 0v2M10 17v-2a2 2 0 0 1 4 0v2',
  timing: 'M1 15h4V6h6v9h5V6h6v9h1',
  arduino: 'M5 5h14v14H5zM9 9h6v6H9zM9 2v3m6-3v3M9 19v3m6-3v3M2 9h3m-3 6h3M19 9h3m-3 6h3',
  power: 'M12 2v10M6 5a9 9 0 1 0 12 0',
  layout: 'M3 4h18v16H3zM15 4v16M3 14h12',
  folder: 'M2 6q0-2 2-2h5l3 3h8q2 0 2 2v9q0 2-2 2H4q-2 0-2-2z',
  roi: 'M3 9V4h5m8 0h5v5M3 15v5h5m8 0h5v-5M7 12h10',
  play: 'M6 4l13 8-13 8Z',
  stop: 'M5 5h14v14H5z',
  stage: 'M2 12h20m-5-5 5 5-5 5M7 7l-5 5 5 5',
  filter: 'M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0ZM12 2v20m4-18v16m3-13v10',
  magnet: 'M4 3v10a8 8 0 0 0 16 0V3h-5v10a3 3 0 0 1-6 0V3ZM4 8h5m6 0h5',
  expand: 'M14 4h6v6m0-6-7 7M4 14v6h6m-6 0 7-7',
  restore: 'M20 10h-6V4m0 6 7-7M10 20v-6H4m6 0-7 7',
  grip: 'M9 5v.1M15 5v.1M9 12v.1M15 12v.1M9 19v.1M15 19v.1',
  measure: 'M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0ZM16 12a4 4 0 1 1-8 0 4 4 0 1 1 8 0Z',
};

export function DeskIcon({ name, size = 17 }) {
  return <svg className="vd2-desk-icon" width={size} height={size} viewBox="0 0 24 24"
    aria-hidden="true" fill="none" stroke="currentColor" strokeWidth={name === 'grip' ? 3.2 : 1.8}
    strokeLinecap="round" strokeLinejoin="round"><path d={paths[name]} /></svg>;
}

export function RailPosition({ value, min, max }) {
  if (!Number.isFinite(min) || !Number.isFinite(max) || max <= min) return null;
  return <div className="vd2-rail-position" aria-hidden="true">
    {Number.isFinite(value) && value >= min && value <= max &&
      <span style={{ left: (100 * (value - min) / (max - min)) + '%' }}><DeskIcon name="stage" /></span>}
  </div>;
}

export function deviceSummary(tone, values) {
  const { time_range: sweep, mcp_gain: readback, wavelength_nm: centre, grating_index: grating } = values;
  const gain = values.operating_mcp_gain ?? readback;
  const parts = {
    camera: [sweep && String(sweep).replace('us', 'µs'), gain != null && 'Gain ' + gain],
    spectrograph: [grating != null && 'Grating ' + grating,
      centre != null && centre !== '' && Number.isFinite(Number(centre)) && Number(centre).toFixed(2) + ' nm'],
    timing: [values.delay_ss_trigger, values.delay_burst_mode && 'Burst ' + values.delay_burst_mode],
    arduino: ['Ethernet', 'D2'],
  };
  return parts[tone]?.filter(Boolean).join(' · ') || '—';
}
