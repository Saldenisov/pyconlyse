import React, { useEffect, useMemo, useState } from 'react';
import { fetchWithHardwareApproval } from '../api/csrfRequest';

const API_BASE = (process.env.REACT_APP_API_BASE || '/api').replace(/\/$/, '');

const buildPolyline = (xData, yData, width = 900, height = 260) => {
  if (!xData?.length || !yData?.length || xData.length !== yData.length) {
    return '';
  }

  const minX = Math.min(...xData);
  const maxX = Math.max(...xData);
  const minY = Math.min(...yData);
  const maxY = Math.max(...yData);
  const spanX = maxX - minX || 1;
  const spanY = maxY - minY || 1;

  return yData.map((value, index) => {
    const x = ((xData[index] - minX) / spanX) * width;
    const y = height - (((value - minY) / spanY) * height);
    return `${x.toFixed(2)},${y.toFixed(2)}`;
  }).join(' ');
};

const trackColors = ['#1f77b4', '#d62728', '#2ca02c', '#9467bd'];

const AndorNewtonClient = ({ cameraName, panelTitle = 'Andor Newton CCD', settingsOnly = false,
  disabled = false, onInfo, beforeStop }) => {
  const [cameraInfo, setCameraInfo] = useState(null);
  const [imageData, setImageData] = useState([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [revision, setRevision] = useState(0);
  const [form, setForm] = useState({
    exposure_time: 0.001,
    gain: 0,
    number_kinetics: 1,
    trigger_mode: 1,
  });

  useEffect(() => {
    if (!cameraName) {
      return undefined;
    }

    let cancelled = false;

    const refresh = async () => {
      try {
        const [infoResponse, imageResponse] = await Promise.all([
          fetch(`${API_BASE}/camera/${encodeURIComponent(cameraName)}/info`, { credentials: 'include' }),
          settingsOnly ? null : fetch(`${API_BASE}/camera/${encodeURIComponent(cameraName)}/image`, { credentials: 'include' }),
        ]);

        const infoPayload = await infoResponse.json();
        if (!infoResponse.ok || !infoPayload.success) throw new Error(infoPayload.error || 'Camera readback unavailable');
        if (!cancelled && infoPayload.success) {
          setCameraInfo(infoPayload.camera_info);
          onInfo?.(infoPayload.camera_info);
          setError('');
          setForm({
            exposure_time: infoPayload.camera_info.exposure_time ?? 0.001,
            gain: infoPayload.camera_info.gain ?? 0,
            number_kinetics: infoPayload.camera_info.number_kinetics ?? 1,
            trigger_mode: infoPayload.camera_info.trigger_mode ?? 1,
            temperature_target: infoPayload.camera_info.temperature_target ?? '',
            track_count: infoPayload.camera_info.track_count ?? '',
          });
        }

        const imagePayload = await imageResponse?.json();
        if (!cancelled && imagePayload?.success) {
          setImageData(Array.isArray(imagePayload.image) ? imagePayload.image : []);
        }
      } catch (err) {
        if (!cancelled) {
          setError(err.message);
        }
      }
    };

    refresh();
    const interval = settingsOnly ? null : window.setInterval(refresh, 1000);
    return () => {
      cancelled = true;
      window.clearInterval(interval);
    };
  }, [cameraName, revision, settingsOnly, onInfo]);

  const runGrabbingAction = async (action) => {
    if (!cameraName || disabled) {
      return;
    }
    setLoading(true);
    setError('');
    try {
      if (action === 'stop') await beforeStop?.();
      const initializing = action === 'initialize';
      const name = encodeURIComponent(cameraName);
      const url = initializing ? `${API_BASE}/device/${name}/command/turn_on`
        : `${API_BASE}/camera/${name}/grabbing`;
      const response = await fetchWithHardwareApproval(url, {
        method: 'POST',
        credentials: 'include',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(initializing ? {} : {
          action, ...(settingsOnly && { command_variant: `${action}_grabbing` }),
        }),
      });
      const payload = await response.json();
      if (!response.ok || !payload.success) {
        throw new Error(payload.error || `HTTP ${response.status}`);
      }
      if (settingsOnly) setRevision(value => value + 1);
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  };

  const writeSetting = async (name, value) => {
    if (disabled || loading || cameraInfo?.[name] === value) return;
    setLoading(true);
    setError('');
    try {
      const response = await fetchWithHardwareApproval(
        `${API_BASE}/device/${encodeURIComponent(cameraName)}/attribute/${name}`, {
          method: 'POST', credentials: 'include', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ value }),
        });
      const payload = await response.json();
      if (!response.ok || !payload.success) throw new Error(payload.error || `HTTP ${response.status}`);
      if (payload.value !== value) throw new Error(`${name} readback did not confirm the requested value`);
      setRevision(current => current + 1);
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  };

  const writeParameters = async (updates) => {
    if (!cameraName || disabled || Object.values(updates).some(value => !Number.isFinite(value))) {
      return;
    }
    if (settingsOnly && Object.entries(updates).every(([key, value]) => cameraInfo?.[key] === value)) return;
    setLoading(true);
    setError('');
    try {
      const url = `${API_BASE}/camera/${encodeURIComponent(cameraName)}/parameters`;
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
      if (settingsOnly) setRevision(value => value + 1);
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  };

  const spectralPayload = useMemo(() => {
    if (!cameraInfo || !Array.isArray(imageData) || imageData.length === 0) {
      return { wavelengths: [], tracks: [] };
    }

    const wavelengths = Array.isArray(cameraInfo.wavelengths_axis) && cameraInfo.wavelengths_axis.length > 0
      ? cameraInfo.wavelengths_axis
      : imageData[0]?.map((_, index) => index) || [];

    const tracks = imageData.map((track) => Array.isArray(track) ? track : []);
    return { wavelengths, tracks };
  }, [cameraInfo, imageData]);

  const ready = ['ON', 'RUNNING'].includes(cameraInfo?.state);
  const settingsDisabled = disabled || loading || (settingsOnly && !ready);
  return (
    <div className={`spectroscopy-card${settingsOnly ? ' spectroscopy-card-compact' : ''}`}>
      <div className="spectroscopy-card-header">
        <h2>{panelTitle}</h2>
        <span>{settingsOnly ? cameraInfo?.state : cameraName || 'No camera selected'}</span>
        {settingsOnly && <button data-help="Request current detector status and settings."
          type="button" disabled={loading} onClick={() => setRevision(value => value + 1)}>Refresh</button>}
      </div>

      {error && <div className="error-alert"><strong>Error:</strong> {error}</div>}

      {cameraInfo && (
        <>
          {!settingsOnly && <div className="spectroscopy-info-grid">
            <div><strong>Model:</strong> {cameraInfo.camera_model_name}</div>
            <div><strong>Serial:</strong> {cameraInfo.camera_serial_number}</div>
            <div><strong>State:</strong> {cameraInfo.state}</div>
            <div><strong>Tracks:</strong> {cameraInfo.track_count}</div>
            <div><strong>Pixels:</strong> {cameraInfo.width}</div>
            <div><strong>Cooling:</strong> {String(cameraInfo.cooler_on)}</div>
          </div>}
          {settingsOnly && <div className="spectroscopy-readouts">
            <span>CCD {Number.isFinite(cameraInfo.temperature_current)
              ? `${cameraInfo.temperature_current.toFixed(1)} °C` : '—'}</span>
            <span>{cameraInfo.temperature_status}</span>
          </div>}

          <div className="spectroscopy-controls">
            {settingsOnly && !ready ? <button data-help="Initialize the CCD through Tango." type="button" disabled={disabled || loading}
              onClick={() => runGrabbingAction('initialize')}>Initialize</button>
              : <button data-help="Begin acquiring frames with the current trigger and exposure."
                type="button" disabled={settingsDisabled || (settingsOnly && cameraInfo.isgrabbing)}
                onClick={() => runGrabbingAction('start')}>Start</button>}
            <button data-help="Request an end to the current CCD acquisition."
              type="button" disabled={settingsDisabled || (settingsOnly && !cameraInfo.isgrabbing)}
              onClick={() => runGrabbingAction('stop')}>
              Stop
            </button>
            {settingsOnly && <button data-help="Switch the CCD cooler on or off. Check the temperature readback afterward."
              type="button" aria-pressed={cameraInfo.cooler_on === true}
              disabled={settingsDisabled || typeof cameraInfo.cooler_on !== 'boolean'}
              onClick={() => writeSetting('cooler_on', !cameraInfo.cooler_on)}>
              Cooler {cameraInfo.cooler_on ? 'on' : 'off'}
            </button>}
          </div>

          <div className="spectroscopy-form-grid">
            {settingsOnly && <>
              <label>Setpoint (°C)
                <input data-help="Target temperature in °C. Leaving this field sends the new setpoint."
                  type="number" step="1" value={form.temperature_target} disabled={settingsDisabled}
                  onChange={event => setForm(prev => ({ ...prev, temperature_target: event.target.value }))}
                  onBlur={() => {
                    if (form.temperature_target !== '' && Number.isInteger(Number(form.temperature_target))) {
                      writeSetting('temperature_target', Number(form.temperature_target));
                    }
                  }} />
              </label>
              <label>Tracks
                <input type="number" min="1" step="1" value={form.track_count}
                  disabled={settingsDisabled || cameraInfo.isgrabbing !== false}
                  title="Stop Newton before changing tracks. V0 spectra use two tracks."
                  onChange={event => setForm(prev => ({ ...prev, track_count: event.target.value }))}
                  onBlur={() => {
                    if (Number.isInteger(Number(form.track_count)) && Number(form.track_count) > 0) {
                      writeSetting('track_count', Number(form.track_count));
                    }
                  }} />
              </label>
            </>}
            <label>
              Exposure (s)
              <input data-help="Exposure time in seconds. Leaving the field writes the value to the CCD."
                type="number"
                disabled={settingsDisabled}
                step="0.000001"
                value={form.exposure_time}
                onChange={(event) => setForm((prev) => ({ ...prev, exposure_time: event.target.value }))}
                onBlur={() => writeParameters({ exposure_time: parseFloat(form.exposure_time) })}
              />
            </label>
            <label>
              Gain
              <input data-help="Detector gain. Leaving this field sends the integer value."
                type="number"
                disabled={settingsDisabled}
                value={form.gain}
                onChange={(event) => setForm((prev) => ({ ...prev, gain: event.target.value }))}
                onBlur={() => writeParameters({ gain: parseInt(form.gain, 10) })}
              />
            </label>
            <label>
              Kinetics
              <input data-help="Frames in a kinetic series. Leaving the field writes the count."
                type="number"
                disabled={settingsDisabled}
                min="1"
                value={form.number_kinetics}
                onChange={(event) => setForm((prev) => ({ ...prev, number_kinetics: event.target.value }))}
                onBlur={() => writeParameters({ number_kinetics: parseInt(form.number_kinetics, 10) })}
              />
            </label>
            <label>
              Trigger
              <select data-help="Choose the trigger mode. Selection immediately sends the new mode."
                disabled={settingsDisabled}
                value={form.trigger_mode}
                onChange={(event) => {
                  const nextValue = parseInt(event.target.value, 10);
                  setForm((prev) => ({ ...prev, trigger_mode: nextValue }));
                  writeParameters({ trigger_mode: nextValue });
                }}
              >
                <option value={0}>Internal</option>
                <option value={1}>External</option>
                <option value={6}>External start</option>
                <option value={7}>External exposure</option>
                <option value={9}>External FVB EM</option>
                <option value={10}>Software</option>
              </select>
            </label>
          </div>

          {!settingsOnly && <div className="spectroscopy-plot-card">
            <div className="spectroscopy-plot-header">
              <strong>Live spectral tracks</strong>
              <span>
                Linked spectrograph: {cameraInfo.linked_spectrograph_device || 'none'}
              </span>
            </div>
            <svg viewBox="0 0 900 260" className="spectroscopy-plot">
              {spectralPayload.tracks.map((track, index) => (
                <polyline
                  key={`track-${index}`}
                  fill="none"
                  stroke={trackColors[index % trackColors.length]}
                  strokeWidth="2"
                  points={buildPolyline(spectralPayload.wavelengths, track)}
                />
              ))}
            </svg>
          </div>}
        </>
      )}
    </div>
  );
};

export default AndorNewtonClient;
