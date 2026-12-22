import React from 'react';

export default function VD2CameraServer({ backend, switchable, disabled, onChange }) {
  const hint = switchable
    ? 'Select the camera server before preparing VD2. LIMA supports dark checkout only.'
    : 'Unprepare VD2 to change the camera server.';
  return <label className="vd2-camera-server" title={hint}>
    <span>Camera server</span>
    <select value={backend} disabled={disabled || !switchable}
      onChange={event => onChange(event.target.value)}>
      <option value="dcam">DCAM · default</option>
      <option value="lima">LIMA · dark only</option>
    </select>
  </label>;
}
