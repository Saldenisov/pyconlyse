import React, { useCallback, useEffect, useState } from 'react';
import { fetchWithHardwareApproval } from '../api/csrfRequest';

const API_BASE = (process.env.REACT_APP_API_BASE || '/api').replace(/\/$/, '');

const buildPolyline = (yData, width = 900, height = 240) => {
  if (!yData?.length) {
    return '';
  }
  const minY = Math.min(...yData);
  const maxY = Math.max(...yData);
  const spanY = maxY - minY || 1;
  return yData.map((value, index) => {
    const x = (index / Math.max(1, yData.length - 1)) * width;
    const y = height - (((value - minY) / spanY) * height);
    return `${x.toFixed(2)},${y.toFixed(2)}`;
  }).join(' ');
};

const slitFields = [
  ['input_direct_slit_um', 'Direct input slit'],
  ['input_side_slit_um', 'Side input slit'],
  ['output_direct_slit_um', 'Direct output slit'],
  ['output_side_slit_um', 'Side output slit'],
];

const AndorSpectrographClient = ({ deviceName, settingsOnly = false, disabled = false, pauseRequired = false }) => {
  const [info, setInfo] = useState(null);
  const [busy, setBusy] = useState(false);
  const [form, setForm] = useState({
    wavelength_nm: 0,
    grating: 1,
    input_side_slit_um: 0,
    output_side_slit_um: 0,
  });
  const [error, setError] = useState('');
  const ready = info?.state === 'ON';
  const commandsDisabled = disabled || busy || pauseRequired;
  const settingsDisabled = commandsDisabled || (settingsOnly && !ready);

  const refresh = useCallback(async () => {
    if (!deviceName) {
      return;
    }
    try {
      const response = await fetch(`${API_BASE}/spectrograph/${encodeURIComponent(deviceName)}/info`, {
        credentials: 'include',
      });
      const payload = await response.json();
      if (!response.ok || !payload.success) {
        throw new Error(payload.error || `HTTP ${response.status}`);
      }
      setInfo(payload.spectrograph_info);
      setForm({
        ...payload.spectrograph_info,
        wavelength_nm: payload.spectrograph_info.wavelength_nm ?? 0,
        grating: payload.spectrograph_info.grating ?? 1,
        input_side_slit_um: payload.spectrograph_info.input_side_slit_um ?? 0,
        output_side_slit_um: payload.spectrograph_info.output_side_slit_um ?? 0,
      });
      setError('');
    } catch (err) {
      setError(err.message);
    }
  }, [deviceName]);

  useEffect(() => {
    refresh();
    const interval = settingsOnly ? null : window.setInterval(refresh, 1500);
    return () => window.clearInterval(interval);
  }, [refresh, settingsOnly]);

  const writeParameters = async (updates) => {
    if (settingsDisabled || Object.values(updates).some(value => !Number.isFinite(value))) return;
    if (settingsOnly && Object.entries(updates).every(([key, value]) => info?.[key] === value)) return;
    setBusy(true);
    try {
      const url = `${API_BASE}/spectrograph/${encodeURIComponent(deviceName)}/parameters`;
      const response = await fetchWithHardwareApproval(url, {
        method: 'POST',
        credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(updates),
      });
      const payload = await response.json();
      if (!response.ok || !payload.success) {
        throw new Error(payload.error || `HTTP ${response.status}`);
      }
      for (const [name, result] of Object.entries(payload.results || {})) {
        if (!result.success) throw new Error(result.error || `Could not set ${name}`);
      }
      await refresh();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const runCommand = async (commandName) => {
    if (commandsDisabled) return;
    setBusy(true);
    try {
      const url = `${API_BASE}/device/${encodeURIComponent(deviceName)}/command/${commandName}`;
      const response = await fetchWithHardwareApproval(url, {
        method: 'POST',
        credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({}),
      });
      const payload = await response.json();
      if (!response.ok || !payload.success) {
        throw new Error(payload.error || `HTTP ${response.status}`);
      }
      await refresh();
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className={`spectroscopy-card${settingsOnly ? ' spectroscopy-card-compact' : ''}`}>
      <div className="spectroscopy-card-header">
        <h2>{settingsOnly ? 'Andor Shamrock' : deviceName}</h2>
        <span>{info?.state || 'UNKNOWN'}</span>
        {settingsOnly && <button data-help="Read the current spectrograph configuration."
          type="button" disabled={busy} onClick={refresh}>Refresh</button>}
      </div>

      {error && <div className="error-alert"><strong>Error:</strong> {error}</div>}
      {pauseRequired && <p className="spectroscopy-readouts">Stop Newton to adjust Shamrock.</p>}

      {info && (
        <>
          {!settingsOnly && <div className="spectroscopy-info-grid">
            <div><strong>Serial:</strong> {info.serial_number}</div>
            <div><strong>Wavelength:</strong> {Number(info.wavelength_nm || 0).toFixed(2)} nm</div>
            <div><strong>Grating:</strong> {info.grating}</div>
            <div><strong>Range:</strong> {info.calibration?.length ? `${info.calibration[0].toFixed(1)} - ${info.calibration[info.calibration.length - 1].toFixed(1)} nm` : 'n/a'}</div>
          </div>}

          <div className="spectroscopy-controls">
            {(!settingsOnly || !ready) && <button data-help="Initialize the spectrograph through Tango." type="button" disabled={commandsDisabled}
              onClick={() => runCommand('turn_on')}>{settingsOnly ? 'Initialize' : 'On'}</button>}
            <button data-help="Request spectrograph shutdown."
              type="button" disabled={settingsDisabled} onClick={() => runCommand('turn_off')}>Off</button>
            <button data-help="Reload the pixel-to-wavelength calibration for the current optics."
              type="button" disabled={settingsDisabled} onClick={() => runCommand('RefreshCalibration')}>Refresh calibration</button>
            <button data-help="Move the grating to zero order. The dispersed spectrum will change."
              type="button" disabled={settingsDisabled} onClick={() => runCommand('GoToZeroOrder')}>Zero order</button>
          </div>

          <div className="spectroscopy-form-grid">
            <label>
              Center wavelength (nm)
              <input data-help="Central wavelength in nm. Leaving the field requests a move."
                type="number"
                disabled={settingsDisabled}
                step="0.001"
                value={form.wavelength_nm}
                onChange={(event) => setForm((prev) => ({ ...prev, wavelength_nm: event.target.value }))}
                onBlur={() => writeParameters({ wavelength_nm: parseFloat(form.wavelength_nm) })}
              />
            </label>
            <label>
              Grating
              {settingsOnly && info.gratings_number > 0 ? <select data-help="Selecting a grating sends the change immediately. Verify calibration afterward."
                disabled={settingsDisabled} value={form.grating}
                onChange={event => {
                  const grating = Number(event.target.value);
                  setForm(prev => ({ ...prev, grating }));
                  writeParameters({ grating });
                }}>
                {Array.from({ length: info.gratings_number }, (_, i) => <option key={i + 1}>{i + 1}</option>)}
              </select> : <input data-help="Enter the grating number. Leaving this field requests the change."
                type="number"
                disabled={settingsDisabled}
                min="1"
                value={form.grating}
                onChange={(event) => setForm((prev) => ({ ...prev, grating: event.target.value }))}
                onBlur={() => writeParameters({ grating: parseInt(form.grating, 10) })}
              />}
            </label>
            {settingsOnly ? slitFields.filter(([name]) => Number(info[name]) > 0).map(([name, label]) => (
              <label key={name}>{label} (µm)
                <input data-help="Slit width in µm. Leaving the field sends the new opening."
                  type="number" step="any" min="0" value={form[name] ?? ''} disabled={settingsDisabled}
                  onChange={event => setForm(prev => ({ ...prev, [name]: event.target.value }))}
                  onBlur={() => writeParameters({ [name]: parseFloat(form[name]) })} />
              </label>
            )) : <><label>
              Input slit (um)
              <input data-help="Entrance slit width in µm. Leaving the field moves the slit."
                type="number"
                disabled={settingsDisabled}
                min="0"
                value={form.input_side_slit_um}
                onChange={(event) => setForm((prev) => ({ ...prev, input_side_slit_um: event.target.value }))}
                onBlur={() => writeParameters({ input_side_slit_um: parseFloat(form.input_side_slit_um) })}
              />
            </label>
            <label>
              Output slit (um)
              <input data-help="Exit slit width in µm. Leaving the field moves the slit."
                type="number"
                disabled={settingsDisabled}
                min="0"
                value={form.output_side_slit_um}
                onChange={(event) => setForm((prev) => ({ ...prev, output_side_slit_um: event.target.value }))}
                onBlur={() => writeParameters({ output_side_slit_um: parseFloat(form.output_side_slit_um) })}
              />
            </label></>}
          </div>

          {!settingsOnly && <div className="spectroscopy-plot-card">
            <strong>Calibration axis</strong>
            <svg viewBox="0 0 900 240" className="spectroscopy-plot">
              <polyline
                fill="none"
                stroke="#1f77b4"
                strokeWidth="2"
                points={buildPolyline(info.calibration || [])}
              />
            </svg>
          </div>}
        </>
      )}
    </div>
  );
};

export default AndorSpectrographClient;
