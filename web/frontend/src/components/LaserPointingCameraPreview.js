import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { fetchWithHardwareApproval } from '../api/csrfRequest';
import useFrameDisplayRate from '../useFrameDisplayRate';
import BeamOverlaySettings, { gaussianDisplayEllipses, useBeamOverlaySettings } from './BeamOverlaySettings';
import BeamSymmetryDiagnostic from './BeamSymmetryDiagnostic';
import FrameDisplayRate from './FrameDisplayRate';
import {
  BeamProfileSummary, DeltaVectorChart, PROFILE_COLORS, alignmentActivityText, measuredProfileSnapshot,
} from './LaserPointingDiagnostics';
import { API_BASE, finiteNumber } from './laserPointingShared';

const CAMERA_NUMERIC_PARAMETERS = [
  {
    name: 'center_gravity_threshold',
    label: 'Threshold CG',
    minValue: 0,
    maxValue: 255,
  },
  { name: 'offsetX', label: 'Offset X' },
  { name: 'offsetY', label: 'Offset Y' },
  { name: 'exposure_time', label: 'Exposure (µs)', min: 'exposure_min', max: 'exposure_max', step: 'any' },
  { name: 'gain', label: 'Gain', min: 'gain_min', max: 'gain_max', step: 'any' },
  { name: 'width', label: 'Width', min: 'width_min', max: 'width_max' },
  { name: 'height', label: 'Height', min: 'height_min', max: 'height_max' },
];

const CAMERA_PARAMETER_NAMES = CAMERA_NUMERIC_PARAMETERS.map(({ name }) => name);

const CAMERA_ADVANCED_PARAMETERS = CAMERA_NUMERIC_PARAMETERS.filter(
  ({ name }) => name !== 'center_gravity_threshold'
);

export const gaussianPrincipalAxes = (fit) => {
  if (!fit?.valid && fit?.reason !== 'Gaussian model does not describe this spot reliably') return [];
  const [x, y] = fit.centre || [];
  const major = Number(fit.sigma_major_px);
  const minor = Number(fit.sigma_minor_px);
  const angle = Number(fit.major_axis_angle_deg) * Math.PI / 180;
  if (![x, y, major, minor, angle].every(Number.isFinite) || minor <= 0 || major < minor) return [];
  return [[2 * major, angle], [2 * minor, angle + Math.PI / 2]].map(([length, direction]) => ({
    from: [x - length * Math.cos(direction), y - length * Math.sin(direction)],
    to: [x + length * Math.cos(direction), y + length * Math.sin(direction)],
  }));
};

export const gaussianModelEllipses = (fit) => {
  return gaussianDisplayEllipses(fit, 3);
};

export const drawBeamOverlays = (context, width, marker, contours, gaussianSeed = null, gaussianFit = null, settings = {}) => {
  if (settings.enabled === false) return;
  (settings.axes === false ? [] : gaussianPrincipalAxes(gaussianFit)).forEach((axis, index) => {
    context.save();
    context.globalAlpha = 1;
    context.strokeStyle = index ? '#00e5ff' : '#ffdf59';
    context.lineWidth = 1.5;
    context.setLineDash([]);
    context.beginPath();
    context.moveTo(...axis.from);
    context.lineTo(...axis.to);
    context.stroke();
    context.restore();
  });
  (settings.ellipses === false ? [] : contours).forEach((contour, index) => {
    const centreX = finiteNumber(contour?.centre?.[0]);
    const centreY = finiteNumber(contour?.centre?.[1]);
    const radius = finiteNumber(contour?.radius_px);
    const axisRatio = Math.max(0.05, Math.min(1, (finiteNumber(contour?.axis_roundness_pct) ?? 100) / 100));
    if (centreX === null || centreY === null || radius === null || radius <= 0) return;
    const major = finiteNumber(contour?.semi_major_px) ?? radius / Math.sqrt(axisRatio);
    const minor = finiteNumber(contour?.semi_minor_px) ?? radius * Math.sqrt(axisRatio);
    const angle = ((finiteNumber(contour?.major_axis_angle_deg) ?? 0) * Math.PI) / 180;
    context.save();
    context.globalAlpha = settings.opacity ?? .12;
    context.strokeStyle = contour.model === 'gaussian_2d' ? '#d798ff' : contour.kind === 'dark' ? '#00e5ff'
      : contour.kind === 'bright' ? '#ffdf59' : PROFILE_COLORS[index % PROFILE_COLORS.length];
    context.lineWidth = Math.max(1.3, width / 500);
    context.setLineDash(contour.model === 'radial_profile'
      ? (contour.kind === 'dark' ? [5, 3] : []) : (index % 2 ? [5, 3] : []));
    context.beginPath();
    context.ellipse(centreX, centreY, major, minor, angle, 0, Math.PI * 2);
    context.stroke();
    context.restore();
  });
};

const RadialProfile = ({ fit }) => {
  const radii = fit?.profile_radii_px;
  const intensity = fit?.profile_intensity;
  if (!fit?.valid || !Array.isArray(radii) || radii.length < 2
    || !Array.isArray(intensity) || intensity.length !== radii.length) return null;
  const lower = Math.min(...intensity);
  const span = Math.max(1, Math.max(...intensity) - lower);
  const maxRadius = Math.max(1, radii[radii.length - 1]);
  const x = (radius) => 30 + 280 * radius / maxRadius;
  const y = (value) => 102 - 84 * (value - lower) / span;
  return (
    <details className="laser-radial-profile">
      <summary data-help="Inspect how image intensity varies with distance from the beam center.">Radial profile · {fit.profile_kind}</summary>
      <svg viewBox="0 0 330 128" role="img" aria-label="Measured radial intensity profile"
        style={{ width: '100%', maxHeight: 160 }}>
        <path d="M30 12 V102 H310" fill="none" stroke="currentColor" />
        <polyline points={radii.map((radius, i) => `${x(radius)},${y(intensity[i])}`).join(' ')}
          fill="none" stroke="#b26700" strokeWidth="1.5" />
        {['bright', 'dark'].flatMap((kind) => (fit[`${kind}_radii_px`] || []).map((radius) => (
          <line key={`${kind}-${radius}`} x1={x(radius)} x2={x(radius)} y1="12" y2="102"
            stroke={kind === 'dark' ? '#008ba3' : '#b26700'} strokeDasharray={kind === 'dark' ? '3 3' : '1 3'} />
        )))}
        <text x="170" y="121" textAnchor="middle" fontSize="10">Radius (px)</text>
        <text x="24" y="14" textAnchor="end" fontSize="9">{Math.max(...intensity).toFixed(0)}</text>
        <text x="24" y="103" textAnchor="end" fontSize="9">{lower.toFixed(0)}</text>
      </svg>
    </details>
  );
};

function CameraDiagnostics({compact,children}) {
  return compact ? <details className="pp-pointing-tools"><summary data-help="Review the measured center and symmetry of the spot.">Centroid &amp; symmetry</summary>{children}</details> : children;
}

export const CameraPreview = ({
  compact = false,
  camera,
  controllerName = '',
  enabled = true,
  state = 'UNKNOWN',
  history = [],
  progress = {},
  tolerance = 0,
  hasTranslation = false,
  showAutomaticContours = false,
  gaussianOverlay = false,
  radialOverlay = false,
  onRefresh,
  onFrame,
}) => {
  const canvasRef = useRef(null);
  const frameRequestsInFlight = useRef(0);
  const frameRequestNumber = useRef(0);
  const lastAcceptedFrame = useRef({ order: -Infinity, id: null, request: 0 });
  const displayedFrames = useRef({ id: null, count: 0 });
  const [frame, setFrame] = useState(null);
  const [centroid, setCentroid] = useState(null);
  const [liveContours, setLiveContours] = useState([]);
  const [liveGaussianFit, setLiveGaussianFit] = useState(null);
  const [liveSymmetry, setLiveSymmetry] = useState(null);
  const [overlaySettings, setOverlaySettings] = useBeamOverlaySettings(camera);
  const [liveBeamCentre, setLiveBeamCentre] = useState(null);
  const [gaussianFitError, setGaussianFitError] = useState('');
  const [frameError, setFrameError] = useState('');
  const [controlError, setControlError] = useState('');
  const [cameraAction, setCameraAction] = useState('');
  const [cameraInfo, setCameraInfo] = useState({});
  const [parameters, setParameters] = useState({});
  const [parameterBusy, setParameterBusy] = useState('');
  const [cameraControlsLoaded, setCameraControlsLoaded] = useState(false);
  const [cameraInfoLoading, setCameraInfoLoading] = useState(false);
  const [requestedGrabbing, setRequestedGrabbing] = useState(null);
  const previewEnabled = requestedGrabbing ?? enabled;
  const activity = alignmentActivityText(progress);
  const beamContours = useMemo(
    () => (Array.isArray(progress?.beam_shape?.contours)
      ? progress.beam_shape.contours : []),
    [progress]
  );
  const profileSnapshot = useMemo(
    () => measuredProfileSnapshot(progress),
    [progress]
  );
  const useGaussianOverlay = radialOverlay || gaussianOverlay || showAutomaticContours;
  const displayedContours = useMemo(() => {
    if (!overlaySettings.enabled || !overlaySettings.ellipses) return [];
    return useGaussianOverlay
      ? (radialOverlay ? liveContours : gaussianDisplayEllipses(liveGaussianFit, overlaySettings.count))
      : beamContours;
  }, [overlaySettings.enabled, overlaySettings.ellipses, overlaySettings.count,
    useGaussianOverlay, radialOverlay, liveGaussianFit, liveContours, beamContours]);
  const useMeasuredSnapshot = !useGaussianOverlay && profileSnapshot && beamContours.length > 0;
  const { hz, frameDisplayed } = useFrameDisplayRate(camera,
    Boolean(previewEnabled && !useMeasuredSnapshot));

  useEffect(() => {
    if (requestedGrabbing !== null
      && enabled === requestedGrabbing
      && !cameraAction) {
      setRequestedGrabbing(null);
    }
  }, [cameraAction, enabled, requestedGrabbing]);

  const loadCameraInfo = useCallback(async () => {
    if (!camera) return;
    try {
      const response = await fetch(
        `${API_BASE}/camera/${encodeURIComponent(camera)}/info`,
        { credentials: 'include' }
      );
      const payload = await response.json();
      if (!response.ok || !payload.success) {
        throw new Error(payload.error || `Camera information failed (${response.status})`);
      }
      const nextInfo = payload.camera_info || {};
      const nextParameters = {};
      CAMERA_PARAMETER_NAMES.forEach((name) => {
        if (nextInfo[name] !== undefined && nextInfo[name] !== null) {
          nextParameters[name] = nextInfo[name];
        }
      });
      setCameraInfo(nextInfo);
      setParameters(nextParameters);
    } catch (requestError) {
      setControlError(requestError.message);
    }
  }, [camera]);

  useEffect(() => {
    lastAcceptedFrame.current = { order: -Infinity, id: null, request: 0 };
    displayedFrames.current = { id: null, count: 0 };
    setFrame(null);
    setLiveGaussianFit(null);
    setLiveSymmetry(null);
    setLiveBeamCentre(null);
    setGaussianFitError('');
    setCameraInfo({});
    setParameters({});
    setCameraControlsLoaded(false);
    setCameraInfoLoading(false);
  }, [camera]);

  useEffect(() => {
    if (camera) loadCameraInfo();
  }, [camera, loadCameraInfo]);

  const handleCameraControlsToggle = async (event) => {
    if (!event.currentTarget.open || cameraControlsLoaded) return;
    setCameraControlsLoaded(true);
    setCameraInfoLoading(true);
    await loadCameraInfo();
    setCameraInfoLoading(false);
  };

  const loadFrame = useCallback(async (signal) => {
    // Keep transport moving while the previous PNG is decoded, with a bounded
    // window rather than a growing request/frame queue.
    if (!camera || frameRequestsInFlight.current >= 2) return;
    frameRequestsInFlight.current += 1;
    const requestNumber = ++frameRequestNumber.current;
    try {
      const requestedAt = performance.now();
      const response = await fetch(
        `${API_BASE}/camera/${encodeURIComponent(camera)}/image?format=png${useGaussianOverlay ? `&contours=${radialOverlay ? 'radial' : 'gaussian'}${radialOverlay ? '' : '&symmetry=1'}` : ''}`,
        { credentials: 'include', signal }
      );
      const binaryFrame = response.ok
        && response.headers?.get('Content-Type')?.includes('image/png');
      const payload = binaryFrame
        ? JSON.parse(response.headers.get('X-Camera-Metadata') || '{}')
        : await response.json();
      if (signal?.aborted) return;
      if (!response.ok || !payload.success) {
        if (response.status === 409 && payload.grabbing === false) {
          setFrame(null);
          setCentroid(null);
          setLiveContours([]);
          setLiveSymmetry(null);
          setFrameError('');
          return;
        }
        throw new Error(payload.error || `Image request failed (${response.status})`);
      }
      if (binaryFrame) {
        const blob = await response.blob();
        if (signal?.aborted) return;
        const id = response.headers.get('X-Camera-Frame-Id');
        const order = Number(payload.observed_at ?? requestNumber);
        if (!id || !Number.isFinite(order)) throw new Error('Camera frame identity is missing');
        if (order < lastAcceptedFrame.current.order) return;
        if (id === lastAcceptedFrame.current.id) {
          lastAcceptedFrame.current = { order, id, request: Math.max(requestNumber, lastAcceptedFrame.current.request) };
          return;
        }
        const receivedAt = performance.now();
        const bitmap = await createImageBitmap(blob);
        if (signal?.aborted || order < lastAcceptedFrame.current.order
          || id === lastAcceptedFrame.current.id) {
          bitmap.close();
          return;
        }
        lastAcceptedFrame.current = { order, id, request: Math.max(requestNumber, lastAcceptedFrame.current.request) };
        setFrame({ bitmap, id, width: bitmap.width, height: bitmap.height,
          transferMs: receivedAt - requestedAt, decodeMs: performance.now() - receivedAt,
          readyAt: performance.now(), serverTiming: response.headers.get('Server-Timing') || '' });
      } else {
        setFrame(payload.image);
      }
      const fit = radialOverlay ? payload.beam_centre : payload.gaussian_fit;
      setCentroid(useGaussianOverlay
        ? (fit?.valid ? { X: fit.centre[0], Y: fit.centre[1] } : null)
        : payload.cg_position || null);
      setLiveContours(useGaussianOverlay && fit?.valid && Array.isArray(payload.contours) ? payload.contours : []);
      setLiveGaussianFit(payload.gaussian_fit || null);
      setLiveSymmetry(payload.elliptical_symmetry || null);
      setLiveBeamCentre(payload.beam_centre || null);
      setGaussianFitError(useGaussianOverlay ? payload.contour_error || '' : '');
      setFrameError('');
    } catch (requestError) {
      if (signal?.aborted || requestNumber < lastAcceptedFrame.current.request) return;
      setFrameError(requestError.message);
    } finally {
      frameRequestsInFlight.current -= 1;
    }
  }, [camera, useGaussianOverlay, radialOverlay]);

  useEffect(() => {
    if (!previewEnabled) {
      lastAcceptedFrame.current = { order: -Infinity, id: null, request: 0 };
      setFrame(null);
      setCentroid(null);
      setLiveContours([]);
      setLiveGaussianFit(null);
      setLiveSymmetry(null);
      setLiveBeamCentre(null);
      setGaussianFitError('');
      setFrameError('');
      return undefined;
    }
    const controller = new AbortController();
    const poll = () => { loadFrame(controller.signal); };
    poll();
    const timer = setInterval(poll, 50);
    return () => { clearInterval(timer); controller.abort(); };
  }, [previewEnabled, loadFrame]);

  useEffect(() => () => frame?.bitmap?.close(), [frame]);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return undefined;

    if (useMeasuredSnapshot) {
      let active = true;
      const measuredImage = new Image();
      measuredImage.onload = () => {
        if (!active) return;
        canvas.width = measuredImage.naturalWidth;
        canvas.height = measuredImage.naturalHeight;
        const context = canvas.getContext('2d');
        context.drawImage(measuredImage, 0, 0);
        drawBeamOverlays(
          context,
          measuredImage.naturalWidth,
          profileSnapshot.centroid,
          beamContours, null, null, overlaySettings
        );
      };
      measuredImage.src = profileSnapshot.dataUrl;
      return () => {
        active = false;
      };
    }

    if (!frame?.bitmap
      && (!Array.isArray(frame) || !frame.length || !Array.isArray(frame[0]))) return undefined;
    const height = frame?.bitmap ? frame.height : Math.floor(frame.length / 3);
    const width = frame?.bitmap ? frame.width : frame[0].length;
    if (!height || !width) return undefined;

    canvas.width = width;
    canvas.height = height;
    const context = canvas.getContext('2d');
    if (frame.bitmap) {
      context.drawImage(frame.bitmap, 0, 0);
      if (displayedFrames.current.id !== frame.id) {
        displayedFrames.current = { id: frame.id, count: displayedFrames.current.count + 1 };
      }
      // Passive diagnostics: verify actual delivery/decode/draw timings without
      // adding controls or extra requests to the operator's live view.
      Object.assign(canvas.dataset, {
        previewFrameId: frame.id,
        previewFrameCount: String(displayedFrames.current.count),
        previewTransferMs: frame.transferMs.toFixed(2),
        previewDecodeMs: frame.decodeMs.toFixed(2),
        previewRenderWaitMs: (performance.now() - frame.readyAt).toFixed(2),
        previewServerTiming: frame.serverTiming,
      });
    } else {
      const image = context.createImageData(width, height);
      for (let y = 0; y < height; y += 1) {
        for (let x = 0; x < width; x += 1) {
          const offset = (y * width + x) * 4;
          image.data[offset] = frame[y][x];
          image.data[offset + 1] = frame[y + height][x];
          image.data[offset + 2] = frame[y + 2 * height][x];
          image.data[offset + 3] = 255;
        }
      }
      context.putImageData(image, 0, 0);
    }
    drawBeamOverlays(context, width, centroid, displayedContours,
      radialOverlay && liveBeamCentre?.valid ? liveBeamCentre.gaussian_centre : null,
      useGaussianOverlay ? liveGaussianFit : null, overlaySettings);
    frameDisplayed(frame.id || frame, camera);
    if (onFrame) onFrame(canvas.toDataURL('image/png'));
    return undefined;
  }, [frame, centroid, beamContours, displayedContours, profileSnapshot, useMeasuredSnapshot, frameDisplayed, camera, onFrame, radialOverlay, liveBeamCentre, liveGaussianFit, useGaussianOverlay, overlaySettings]);

  const setCameraGrabbing = async (action) => {
    if (!camera || cameraAction) return;
    const expectedGrabbing = action === 'start';
    if (!expectedGrabbing) {
      // Stop preview reads before sending StopGrabbing.  Reading the Tango
      // image attribute while stopped is active behavior: it starts grabbing.
      setRequestedGrabbing(false);
    }
    setCameraAction(action);
    setControlError('');
    try {
      const response = await fetchWithHardwareApproval(
        `${API_BASE}/camera/${encodeURIComponent(camera)}/grabbing`,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          credentials: 'include',
          body: JSON.stringify({ action }),
        }
      );
      const payload = await response.json();
      if (!response.ok || !payload.success) {
        throw new Error(payload.error || `Camera ${action} failed (${response.status})`);
      }
      if (Boolean(payload.grabbing) !== expectedGrabbing || payload.state_confirmed === false) {
        throw new Error(
          `${action === 'start' ? 'Start' : 'Stop'} command sent, but the camera still reports grabbing ${payload.grabbing ? 'ON' : 'OFF'}.`
        );
      }
      setRequestedGrabbing(expectedGrabbing);
      if (onRefresh) await onRefresh();
      await loadCameraInfo();
    } catch (requestError) {
      setRequestedGrabbing(null);
      setControlError(requestError.message);
    } finally {
      setCameraAction('');
    }
  };

  const writeParameter = async (name, nextValue) => {
    const rawValue = nextValue ?? parameters[name];
    if (!camera || parameterBusy || rawValue === undefined || rawValue === '') return;
    const value = name === 'format_pixel' ? rawValue : Number(rawValue);
    if (name !== 'format_pixel' && !Number.isFinite(value)) {
      setControlError(`${name} must be a number.`);
      return;
    }
    const definition = CAMERA_NUMERIC_PARAMETERS.find((item) => item.name === name);
    const minimum = finiteNumber(definition?.minValue ?? cameraInfo[definition?.min]);
    const maximum = finiteNumber(definition?.maxValue ?? cameraInfo[definition?.max]);
    if (name !== 'format_pixel' && minimum !== null && value < minimum) {
      setControlError(`${definition?.label || name} must be at least ${minimum}.`);
      return;
    }
    if (name !== 'format_pixel' && maximum !== null && value > maximum) {
      setControlError(`${definition?.label || name} must be at most ${maximum}.`);
      return;
    }
    if (String(value) === String(cameraInfo[name])) return;

    setParameterBusy(name);
    setControlError('');
    try {
      const response = await fetchWithHardwareApproval(
        `${API_BASE}/camera/${encodeURIComponent(camera)}/parameters`,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          credentials: 'include',
          body: JSON.stringify({ [name]: value }),
        }
      );
      const payload = await response.json();
      const result = payload.results?.[name];
      if (!response.ok || !payload.success || result?.success === false) {
        throw new Error(result?.error || payload.error || `${name} update failed (${response.status})`);
      }
      const confirmedValue = result?.value ?? value;
      setCameraInfo((current) => ({ ...current, [name]: confirmedValue }));
      setParameters((current) => ({ ...current, [name]: confirmedValue }));
      if (onRefresh) await onRefresh();
    } catch (requestError) {
      setControlError(requestError.message);
    } finally {
      setParameterBusy('');
    }
  };

  return (
    <section className="laser-camera-panel" aria-label="Camera preview">
      {camera && (
        <div className="laser-camera-toolbar">
          <span>{previewEnabled ? 'Grabbing' : `Acquisition stopped · device ${state}`}</span>
          <div className="laser-camera-actions">
            <button data-help={previewEnabled ? "Request a stop on this pointing camera." : "Start acquiring images from this pointing camera."}
              type="button"
              onClick={() => setCameraGrabbing(previewEnabled ? 'stop' : 'start')}
              disabled={Boolean(cameraAction)}
            >
              {['start', 'stop'].includes(cameraAction)
                ? `${cameraAction === 'start' ? 'Starting' : 'Stopping'} camera…`
                : `${previewEnabled ? 'Stop' : 'Start'} camera`}
            </button>
          </div>
        </div>
      )}
      <div className="laser-camera-frame">
        <canvas ref={canvasRef} />
        <FrameDisplayRate hz={hz} />
        {radialOverlay && liveBeamCentre?.valid && (
          <div className="laser-profile-frame-label">
            Radial profile · {liveBeamCentre.profile_kind}
            {liveBeamCentre.profile_kind === 'oscillatory' && ` · ${liveBeamCentre.dark_radii_px.length} dark rings`}
          </div>
        )}
        {!radialOverlay && useGaussianOverlay && liveGaussianFit?.valid && displayedContours.length > 0 && (
          <div className="laser-profile-frame-label">
            Gaussian fit · residual {(100 * liveGaussianFit.relative_rmse).toFixed(1)}%
          </div>
        )}
        {useMeasuredSnapshot && (
          <div className="laser-profile-frame-label">
            {`Measured profile frame${profileSnapshot.point ? ` · ${String(profileSnapshot.point).replace(/point/i, 'point ')}` : ''}`}
          </div>
        )}
        {activity && (
          <div className={`laser-camera-activity phase-${String(progress.phase || '').replace(/_/g, '-')}`}>
            <strong>{activity.title}</strong>
            {activity.detail && <span>{activity.detail}</span>}
          </div>
        )}
        {!useGaussianOverlay && displayedContours.length > 0 && (
          <div className="laser-profile-legend" aria-hidden="true">
            {displayedContours.map((contour, index) => (
              <span key={`${contour.relative_height}-${index}`}>
                <i style={{ backgroundColor: contour.model === 'gaussian_2d' ? '#d798ff' : contour.kind === 'dark' ? '#00e5ff' : contour.kind === 'bright' ? '#ffdf59' : PROFILE_COLORS[index % PROFILE_COLORS.length] }} />
                {contour.model === 'radial_profile' ? `${contour.kind} ${Number(contour.radius_px).toFixed(1)} px`
                  : `${contour.model === 'gaussian_2d' ? 'G ' : ''}${Math.round(Number(contour.relative_height) * 100)}%`}
              </span>
            ))}
          </div>
        )}
        {!frame && !profileSnapshot && (
          <div className="laser-camera-placeholder">
            <span>{previewEnabled
              ? 'Waiting for camera frame…'
              : `Acquisition stopped · device ${state}`}</span>
          </div>
        )}
      </div>
      {controlError && <div className="laser-inline-error">{controlError}</div>}
      {frameError && <div className="laser-inline-error">{frameError}</div>}
      {gaussianFitError && <div className="laser-fit-note" role="status">{radialOverlay ? 'Centre unavailable' : 'Gaussian overlay unavailable'}: {gaussianFitError}</div>}
      <BeamOverlaySettings settings={overlaySettings} setSettings={setOverlaySettings} />
      {radialOverlay ? <RadialProfile fit={liveBeamCentre} /> : <BeamProfileSummary progress={progress} />}
      {camera && (
        <details className="laser-camera-controls" onToggle={handleCameraControlsToggle}>
          <summary data-help="Show camera parameters and beam detection settings.">Camera controls</summary>
          <div className="laser-camera-actions">
            <label className="laser-threshold-control">
              <span>Threshold CG</span>
              <input data-help="Pixels below this level are excluded from center detection. Leaving the field applies the threshold."
                aria-label={`${controllerName || camera} threshold CG`}
                type="number"
                value={parameters.center_gravity_threshold ?? ''}
                min={0}
                max={255}
                step={1}
                disabled={Boolean(parameterBusy) || cameraInfoLoading}
                onChange={(event) => setParameters((current) => ({
                  ...current,
                  center_gravity_threshold: event.target.value,
                }))}
                onBlur={() => writeParameter('center_gravity_threshold')}
                onKeyDown={(event) => {
                  if (event.key === 'Enter') event.currentTarget.blur();
                }}
              />
            </label>
            <button
              type="button"
              aria-label="Apply beam detection threshold"
              title="Detection threshold, 0–255. Lower values include weaker pixels."
              onMouseDown={(event) => event.preventDefault()}
              onClick={() => writeParameter('center_gravity_threshold')}
              disabled={Boolean(parameterBusy) || cameraInfoLoading}
            >
              Apply threshold
            </button>

          </div>
          {cameraInfoLoading && (
            <div className="laser-camera-saving">Loading camera settings…</div>
          )}
          {cameraControlsLoaded && !cameraInfoLoading && (
            <div className="laser-camera-parameter-grid">
            {CAMERA_ADVANCED_PARAMETERS.map((parameter) => (
              <label key={parameter.name}>
                <span>{parameter.label}</span>
                <input data-help="Leaving the field writes this setting to the pointing camera."
                  aria-label={parameter.label}
                  type="number"
                  value={parameters[parameter.name] ?? ''}
                  min={parameter.minValue ?? cameraInfo[parameter.min]}
                  max={parameter.maxValue ?? cameraInfo[parameter.max]}
                  step={parameter.step || 1}
                  disabled={Boolean(parameterBusy)}
                  onChange={(event) => setParameters((current) => ({
                    ...current,
                    [parameter.name]: event.target.value,
                  }))}
                  onBlur={() => writeParameter(parameter.name)}
                />
              </label>
            ))}
            </div>
          )}
          {parameterBusy && <div className="laser-camera-saving">Saving {parameterBusy}…</div>}
        </details>
      )}
      <CameraDiagnostics compact={compact}>
      <div className="laser-diagnostics-grid">
      <section aria-label="Centre displacement diagnostic">
      <div className="laser-delta-heading">
        <strong>Centroid diagnostic</strong>
          <span>{useGaussianOverlay && !radialOverlay ? (liveGaussianFit?.valid
            ? `X ${liveGaussianFit.centre[0].toFixed(2)} px · Y ${liveGaussianFit.centre[1].toFixed(2)} px`
            : 'Gaussian centre unavailable')
            : radialOverlay ? 'Absolute camera position is diagnostic · alignment compares open/closed radial centres'
            : progress.score_metric === 'centering_error_px'
            ? 'Absolute camera position is diagnostic · alignment compares contour and aperture centers'
            : 'Display only · automatic alignment minimizes beam roundness error'}</span>
      </div>
      <DeltaVectorChart
        history={history}
        progress={progress}
        tolerance={tolerance}
        hasTranslation={hasTranslation}
      />
      </section>
      <BeamSymmetryDiagnostic measurement={liveSymmetry} />
      </div>
      </CameraDiagnostics>
    </section>
  );
};
