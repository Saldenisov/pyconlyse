import React from 'react';
import { act, fireEvent, queryHelpers, render, screen, waitFor, within } from '@testing-library/react';
import LaserPointingController, {
  CameraPreview,
  ApertureCaptureTrace,
  ConvergenceChart,
  DeltaVectorChart,
  alignmentActivityText,
  actuatorGroupForPoint,
  actuatorGroupForRole,
  actuatorVisualState,
  cameraVisibilityWarning,
  formatOpticalStatusValue,
  laserSnapshotErrorMessage,
  measuredProfileSnapshot,
  pointAperture,
  pointNumber,
  roundnessError,
  centeringError,
  gaussianPrincipalAxes,
  gaussianModelEllipses,
  drawBeamOverlays,
  measuredImageDelta,
  symmetryError,
} from './LaserPointingController';

describe('LaserPointing optical point presentation', () => {
  const originalFetch = global.fetch;

  afterEach(() => {
    global.fetch = originalFetch;
  });

  test('alignment mode follows the controller even in the other tab', async () => {
    const snapshot = {
      device: 'manip/V0/LaserPointing-Cam2',
      rules: {}, groups: {}, camera: { state: 'OFF' },
      capabilities: { interlocked_motion: true, save_current_alignment_reference: true },
      alignment_mode: 'automatic',
      automatic_search: { status: 'paused', progress: {} },
    };
    const originalFetch = global.fetch;
    global.fetch = jest.fn(async () => ({
      ok: true, json: async () => ({ success: true, snapshot }),
    }));
    try {
      render(<LaserPointingController deviceName={snapshot.device} />);
      const mode = await screen.findByRole('status', { name: 'Current alignment mode' });
      expect(mode).toHaveTextContent('Automatic alignment · paused');
      fireEvent.click(screen.getByRole('tab', { name: 'Manual' }));
      expect(mode).toHaveTextContent('Automatic alignment · paused');
      expect(screen.getByRole('button', { name: 'Save current manual alignment as next-day reference' })).toBeDisabled();
    } finally {
      global.fetch = originalFetch;
    }
  });

  test('an applying preset exposes Cancel and keeps the delay line locked until the stop completes', async () => {
    const snapshot = {
      device: 'manip/V0/LaserPointing-Cam2',
      rules: { point3: { TranslationStage1: [3, 0] } }, groups: {}, camera: { state: 'OFF' },
      capabilities: { apply_point: true, interlocked_motion: true, cancel_search_keep_current: true },
      manual_devices: [{ role: 'TranslationStage1', device: 'manip/general/DS_OWIS_Aggregator',
        state: 'ON', ready: true, move_supported: true, axes: [{ axis: 3, position: -300 }] }],
      pair_initialization: { phase: 'point_applying' },
      automatic_search: { status: 'idle', progress: { phase: 'applying_point' } },
    };
    const originalFetch = global.fetch;
    global.fetch = jest.fn(async (url) => {
      if (url.endsWith('/command/cancel_automatic_search')) {
        snapshot.pair_initialization = { phase: 'point_application_cancelled' };
        snapshot.automatic_search.progress.phase = 'manual_point_cancelled';
      }
      return { ok: true, json: async () => ({ success: true, snapshot: JSON.parse(JSON.stringify(snapshot)) }) };
    });
    try {
      render(<LaserPointingController deviceName={snapshot.device} />);
      const cancel = await screen.findByRole('button', { name: 'Cancel point — keep current' });
      expect(screen.getByRole('button', { name: 'Move delay line to target' })).toBeDisabled();
      fireEvent.click(cancel);
      await waitFor(() => expect(screen.getByRole('button', { name: 'Move delay line to target' })).toBeEnabled());
      expect(global.fetch).toHaveBeenCalledWith(
        '/api/device/manip%2FV0%2FLaserPointing-Cam2/command/cancel_automatic_search',
        expect.objectContaining({ method: 'POST' })
      );
    } finally {
      global.fetch = originalFetch;
    }
  });

  test('opt-in intensity symmetry starts a sensitive run with the Gaussian centre guard', async () => {
    const snapshot = { device: 'manip/V0/LaserPointing-Cam1', rules: {}, groups: {},
      camera: { state: 'OFF' }, capabilities: { automatic_search: true, automatic_preparation: true,
        elliptical_symmetry_alignment: true }, automatic_search: { status: 'idle', progress: {}, config: {
          mode: 'sensitive', alignment_objective: 'roundness', radius: 15, samples: 3,
          max_evaluations: 10, roundness_tolerance_pct: 7, centering_tolerance_px: 3,
          measurement_repetitions: 3, step_schedule: [10, 6, 5],
        } } };
    const originalFetch = global.fetch;
    global.fetch = jest.fn(async () => ({ ok: true,
      json: async () => ({ success: true, snapshot: JSON.parse(JSON.stringify(snapshot)) }) }));
    try {
      render(<LaserPointingController deviceName={snapshot.device} />);
      fireEvent.click(await screen.findByRole('checkbox', { name: 'Intensity symmetry', exact: true }));
      fireEvent.click(screen.getByRole('button', { name: 'Start automatic search' }));
      await waitFor(() => expect(global.fetch.mock.calls.some(([url]) => url.endsWith('/command/start_automatic_search'))).toBe(true));
      const options = global.fetch.mock.calls.find(([url]) => url.endsWith('/command/start_automatic_search'))[1];
      expect(JSON.parse(JSON.parse(options.body).args)).toEqual(expect.objectContaining({
        mode: 'sensitive', shape_metric: 'elliptical_intensity', alignment_objective: 'centering',
        centering_strategy: 'learned_response', centering_tolerance_px: 3,
      }));
      expect(screen.getByText('Intensity symmetry over time')).toBeInTheDocument();
    } finally { global.fetch = originalFetch; }
  });

  test('sends independent descending step schedules for the three capture stages', async () => {
    const snapshot = {
      device: 'manip/V0/LaserPointing-Cam1', rules: {}, groups: {}, camera: { state: 'OFF' },
      capabilities: { automatic_search: true, automatic_preparation: true, coarse_aperture_capture: true },
      automatic_search: { status: 'idle', progress: {}, config: {
        mode: 'capture_staged', alignment_objective: 'roundness', radius: 15, samples: 3,
        max_evaluations: 10, roundness_tolerance_pct: 12, step_schedule: [10, 6, 2], stage_step_schedules: {},
      } },
    };
    const originalFetch = global.fetch;
    global.fetch = jest.fn(async () => ({ ok: true, json: async () => ({ success: true, snapshot }) }));
    try {
      render(<LaserPointingController deviceName={snapshot.device} />);
      expect(await screen.findByLabelText('P1 / P4 steps')).toHaveValue('15, 10, 5');
      expect(screen.getByLabelText('P2 / P5 steps')).toHaveValue('8, 5, 2');
      expect(screen.getByLabelText('P3 / P6 steps')).toHaveValue('2, 1');
      fireEvent.click(screen.getByRole('button', { name: 'Start automatic search' }));
      const start = () => global.fetch.mock.calls.find(([url]) => url.endsWith('/command/start_automatic_search'));
      await waitFor(() => expect(start()).toBeDefined());
      expect(JSON.parse(JSON.parse(start()[1].body).args)).toEqual(expect.objectContaining({
        mode: 'capture_staged', roundness_tolerance_pct: 12,
        stage_step_schedules: { capture: [15, 10, 5], medium: [8, 5, 2], sensitive: [2, 1] },
      }));
    } finally { global.fetch = originalFetch; }
  });

  test('symmetry convergence uses its own measured percentage without inventing an acceptance line', () => {
    expect(symmetryError({ roundness_error_pct: 2, symmetry_error_pct: null })).toBeNull();
    expect(symmetryError({ symmetry_error_pct: 0 })).toBe(0);
    render(<ConvergenceChart objective="symmetry" history={[
      { elapsed_s: 1, symmetry_error_pct: 5, centering_error_px: 2, actuator_group: 1 },
      { elapsed_s: 2, symmetry_error_pct: 4, centering_error_px: 3, actuator_group: 2 },
    ]} />);
    const chart = screen.getByRole('img', { name: 'Intensity symmetry convergence in percent' });
    expect(chart).toBeInTheDocument();
    expect(screen.getByText('Intensity deviation (%)')).toBeInTheDocument();
    expect(queryHelpers.queryByAttribute('class', chart, /(?:^|\s)laser-chart-tolerance(?:\s|$)/)).not.toBeInTheDocument();
    expect(screen.getByText(/5.00% intensity deviation/)).toBeInTheDocument();
  });
  test('Gaussian principal axes cross at the fitted centre, follow rotation and span four sigma', () => {
    const fit = { valid: true, centre: [40, 60], sigma_major_px: 12,
      sigma_minor_px: 5, major_axis_angle_deg: 37 };
    const axes = gaussianPrincipalAxes(fit);
    const vectors = axes.map(axis => axis.to.map((value, index) => value-axis.from[index]));
    axes.forEach(axis => expect(axis.to.map((value, index) => (value+axis.from[index])/2)).toEqual([40, 60]));
    expect(Math.hypot(...vectors[0])).toBeCloseTo(48);
    expect(Math.hypot(...vectors[1])).toBeCloseTo(20);
    expect(vectors[0][0]*vectors[1][0]+vectors[0][1]*vectors[1][1]).toBeCloseTo(0);
    expect(gaussianPrincipalAxes({ ...fit, valid: false, reason: 'Gaussian fit did not converge' })).toEqual([]);
  });
  test('Gaussian ellipses share the fitted centre and rotated covariance at 20/50/80 percent', () => {
    const fit = { valid: true, centre: [40, 60], sigma_major_px: 12,
      sigma_minor_px: 5, major_axis_angle_deg: 37 };
    const contours = gaussianModelEllipses(fit);
    expect(contours.map(c => c.relative_height)).toEqual([.2, .5, .8]);
    contours.forEach(c => {
      expect(c.centre).toEqual(fit.centre);
      expect(c.major_axis_angle_deg).toBe(37);
      expect(c.semi_major_px/c.semi_minor_px).toBeCloseTo(12/5);
      expect(Math.exp(-.5*(c.semi_major_px/12)**2)).toBeCloseTo(c.relative_height);
    });
    expect(gaussianModelEllipses({ ...fit, valid: false })).toEqual([]);
  });
  test('overlay axes stay opaque, ellipses are faint and the master switch removes every overlay', () => {
    const alpha = [];
    const ctx = { save: jest.fn(), restore: jest.fn(), beginPath: jest.fn(), setLineDash: jest.fn(),
      moveTo: jest.fn(), lineTo: jest.fn(), ellipse: jest.fn(), arc: jest.fn(),
      stroke: jest.fn(() => alpha.push(ctx.globalAlpha)) };
    const fit = { valid: true, centre: [40, 60], sigma_major_px: 12, sigma_minor_px: 5, major_axis_angle_deg: 37 };
    drawBeamOverlays(ctx, 448, { X: 40, Y: 60 }, gaussianModelEllipses(fit), fit.centre, fit,
      { enabled: true, axes: true, ellipses: true, opacity: .12 });
    expect(alpha).toEqual([1, 1, .12, .12, .12]);
    expect(ctx.arc).not.toHaveBeenCalled();
    ctx.stroke.mockClear(); ctx.ellipse.mockClear();
    drawBeamOverlays(ctx, 448, null, gaussianModelEllipses(fit), null, fit, { enabled: false });
    expect(ctx.stroke).not.toHaveBeenCalled();
    expect(ctx.ellipse).not.toHaveBeenCalled();
  });
  test('diagnostics accepts measured pixel vectors and never infers a vector from motor positions', () => {
    expect(measuredImageDelta({ actuator_position: [100, 20], centering_error_px: 2 })).toBeNull();
    expect(measuredImageDelta({ residual_px: [null, null] })).toBeNull();
    expect(measuredImageDelta({ beam_shape: { residual_px: [-3, 4] }, point: 'point5' }))
      .toEqual({ deltaX: -3, deltaY: 4, error: 5, group: 2 });
    render(<DeltaVectorChart history={[{ centering_error_px: 2, actuator_position: [100, 20] }]}
      progress={{ verification: [{ point: 'point2', residual_px: [-.75, 1] }] }} />);
    expect(screen.getByText('-0.75 px')).toBeInTheDocument();
    expect(screen.getByText('+1.00 px')).toBeInTheDocument();
    expect(screen.getByText('1.25 px')).toBeInTheDocument();
    expect(screen.queryByText('No measured open/closed comparison yet')).not.toBeInTheDocument();
  });
  test('starts the learned DM sequence and shows only completed diaphragm rechecks for each step', async () => {
    const snapshot = {
      device: 'manip/V0/LaserPointing-Cam1', rules: {}, groups: {},
      camera: { device: 'manip/V0/Cam1', state: 'OFF' },
      capabilities: { automatic_search: true, automatic_preparation: true, source_staged_alignment: true },
      automatic_search: { status: 'idle', progress: {}, config: {
        mode: 'sensitive', alignment_objective: 'roundness', source_aperture_target_pct: 32,
        restore_point: 'working', radius: 30, samples: 3, max_evaluations: 16, roundness_tolerance_pct: 7,
      } },
    };
    const originalFetch = global.fetch;
    global.fetch = jest.fn(async (_url, options) => {
      if (options.method === 'POST') {
        snapshot.automatic_search.status = 'running';
        snapshot.automatic_search.progress = { source_stages: [
          { target_pct: 20, actual_pct: 20, stage: 'coarse_check', status: 'verified', verification: [
            { diaphragm: 1, centering_passed: true, centering_worst_px: 0.21 },
            { diaphragm: 2, centering_passed: true, centering_worst_px: 0.34 },
          ] },
          { target_pct: 9, actual_pct: 9, stage: 'capture', status: 'verifying', verification: [
            { diaphragm: 1, centering_passed: false, centering_worst_px: 1.24 },
          ] },
        ] };
      }
      return { ok: true, json: async () => ({ success: true, snapshot: JSON.parse(JSON.stringify(snapshot)) }) };
    });
    try {
      render(<LaserPointingController deviceName={snapshot.device} />);
      const sequence = await screen.findByLabelText('Sequence');
      fireEvent.change(sequence, { target: { value: 'source_staged' } });
      expect(screen.getByLabelText('Objective')).toBeDisabled();
      expect(screen.queryByLabelText('DM opening for automatic search')).not.toBeInTheDocument();
      expect(screen.queryByLabelText('Repeat measurements')).not.toBeInTheDocument();
      fireEvent.click(screen.getByRole('button', { name: 'Start automatic search' }));
      const results = await screen.findByRole('table', { name: 'DM step results' });
      const request = global.fetch.mock.calls.find(([url]) => url.endsWith('/command/start_automatic_search'))[1];
      expect(JSON.parse(JSON.parse(request.body).args)).toEqual(expect.objectContaining({
        mode: 'source_staged', alignment_objective: 'centering', centering_strategy: 'learned_response',
        source_aperture_target_pct: null, restore_point: '',
      }));
      expect(within(results).getByRole('row', { name: /Coarse.*20%.*Passed.*Passed/ })).toBeInTheDocument();
      expect(within(results).getByRole('row', { name: /P1\/P4.*9%.*Failed.*—/ })).toHaveAttribute('aria-current', 'step');
    } finally {
      global.fetch = originalFetch;
    }
  });

  test('fast measurements do not claim repeated confirmation', () => {
    expect(alignmentActivityText({ phase: 'confirming_centering', fast_alignment: true }).title)
      .toBe('Measuring open/closed displacement');
    expect(alignmentActivityText({ phase: 'centering_confirmed', fast_alignment: true }).title)
      .toBe('Measured improvement kept');
  });

  test('capture trace distinguishes a visible boundary from reaching the nominal target', () => {
    render(<ApertureCaptureTrace capture={{ stage: 'capture', point4: {
      role: 'CrimpingDiaphragm2', point: 'point4', nominal: 15,
      closed: 31.5, target_reached: false, phase: 'captured', samples: [
        { position: 100, visible: true, area: 1200, centroid: [42, 51] },
        { position: 15, visible: false },
      ],
    } }} progress={{ message: 'Restoring the last visible iris opening' }} />);
    expect(screen.getByLabelText('Automatic aperture capture trace')).toBeInTheDocument();
    expect(screen.getByText(/31.50%.*target 15%.*target not reached/)).toBeInTheDocument();
    expect(screen.getByText('lost')).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('Restoring the last visible iris opening');
    expect(screen.queryByText(/target reached/)).not.toBeInTheDocument();
  });
  test('centering is never inferred from percent-valued legacy roundness', () => {
    expect(centeringError({ centering_error_px: 0.25, roundness_error_pct: 25 })).toBe(0.25);
    expect(centeringError({ roundness_error_pct: 25, error_px: 25 })).toBeNull();
  });

  test('centering verification does not claim ellipse convergence', () => {
    expect(alignmentActivityText({ phase: 'finished', alignment_objective: 'centering',
      centering_converged: true, ellipticity_passed: false })).toEqual({
      title: 'Centering verified for selected points',
      detail: 'Repeated centering checks passed; ellipticity remains outside its separate tolerance',
    });
    expect(alignmentActivityText({ phase: 'centering_probe_rejected', centering_error_px: 0.1,
      ellipticity_error_pct: 20 }).title).toBe('Unconfirmed improvement rejected');
  });

  test('centering chart uses pixels and labels rejected candidates', () => {
    render(<ConvergenceChart objective="centering" tolerance={1} history={[
      { elapsed_s: 1, actuator_group: 1, centering_error_px: 0.25,
        roundness_error_pct: 25, confirmed: false },
    ]} />);
    expect(screen.getByRole('img', { name: 'Centering error convergence in pixels' })).toBeInTheDocument();
    expect(screen.getByText('Center spread (px)')).toBeInTheDocument();
    expect(screen.getByText(/0.25 px center spread.*rejected: not confirmed/)).toBeInTheDocument();
  });

  test('extracts numeric point names without treating working as a plane point', () => {
    expect(pointNumber('point1')).toBe(1);
    expect(pointNumber('POINT6')).toBe(6);
    expect(pointNumber('working')).toBeNull();
  });

  test('selects the smaller active diaphragm aperture from each preset', () => {
    expect(pointAperture({ CrimpingDiaphragm1: 40, CrimpingDiaphragm2: 60 })).toBe(40);
    expect(pointAperture({ CrimpingDiaphragm1: 30, CrimpingDiaphragm2: 10 })).toBe(10);
    expect(pointAperture({ CrimpingDiaphragm1: 10, CrimpingDiaphragm2: 20 })).toBe(10);
    expect(pointAperture({ CrimpingDiaphragm1: 6.5, CrimpingDiaphragm2: 20 })).toBe(6.5);
    expect(pointAperture({ CrimpingDiaphragm1: 20, CrimpingDiaphragm2: 7.5 })).toBe(7.5);
    expect(pointAperture({ TranslationStage1: [3, -700] })).toBeNull();
  });

  test('maps optical points and roles to the protected Standa pair', () => {
    const groups = {
      'Actuators 1': ['ActuatorX1', 'ActuatorY1'],
      'Actuators 2': ['ActuatorX2', 'ActuatorY2'],
    };

    expect(actuatorGroupForPoint('point1')).toBe(1);
    expect(actuatorGroupForPoint('point3')).toBe(1);
    expect(actuatorGroupForPoint('point4')).toBe(2);
    expect(actuatorGroupForPoint('point6')).toBe(2);
    expect(actuatorGroupForPoint('working')).toBe(0);
    expect(actuatorGroupForRole('ActuatorY1', groups)).toBe(1);
    expect(actuatorGroupForRole('ActuatorX2', groups)).toBe(2);
  });

  test('physical disconnection overrides passive STANDBY presentation', () => {
    expect(actuatorVisualState({
      state: 'STANDBY',
      hardware_connection_state: 'DISCONNECTED',
      initialization_state: 'NOT_REQUESTED',
    })).toBe('disconnected');
    expect(actuatorVisualState({
      state: 'STANDBY',
      hardware_connection_state: 'CONNECTED',
      initialization_state: 'NOT_REQUESTED',
    })).toBe('standby');
    expect(actuatorVisualState({
      state: 'ON',
      hardware_connection_state: 'READY',
      initialization_state: 'SUCCEEDED',
    })).toBe('ready');
  });

  test('presents Tango serialization timeouts as an automatic retry', () => {
    expect(laserSnapshotErrorMessage(new Error(
      'API_CommandTimedOut: Not able to acquire serialization monitor'
    ))).toBe('LaserPointing controller is busy; retrying automatically…');
  });

  test('distinguishes excessive room light from a dark camera', () => {
    expect(cameraVisibilityWarning({
      ambient_light_high: true,
      centroid_valid: false,
      device: 'manip/V0/Cam2_V0',
      beam_background: 134.3,
      beam_foreground_fraction: 0.9997,
    })).toBe(
      'Camera 2 cannot be used for alignment: external room light is blocking beam detection. '
      + 'Background is 134/255 and 100% of the image is bright. Switch off the room light or '
      + 'shield Camera 2. Automatic alignment is blocked until a distinct beam is visible.'
    );
    expect(cameraVisibilityWarning({
      ambient_light_high: false,
      centroid_valid: false,
      beam_visibility_message: 'No separable laser beam is visible.',
    })).toMatch(/^No separable laser beam is visible\./);
    expect(cameraVisibilityWarning({
      ambient_light_high: false,
      centroid_valid: true,
    })).toBe('');
  });

  test('uses beam roundness for automatic convergence while retaining legacy history', () => {
    expect(roundnessError({ roundness_error_pct: 6.5, error_px: 99 })).toBe(6.5);
    expect(roundnessError({ error_px: 4.25 })).toBe(4.25);

    render(
      <ConvergenceChart
        tolerance={7}
        history={[
          { elapsed_s: 0, roundness_error_pct: 12, error_px: 88, actuator_group: 1 },
          { elapsed_s: 4.5, roundness_error_pct: 5.5, error_px: 77, actuator_group: 2 },
        ]}
      />
    );

    expect(screen.getByRole('img', {
      name: /beam roundness error convergence over elapsed time/i,
    })).toBeInTheDocument();
    expect(screen.getByText('Roundness error (%)')).toBeInTheDocument();
    expect(screen.getByText('Roundness tolerance')).toBeInTheDocument();
    expect(screen.getAllByText(/Diaphragm 1 · Standa pair 1/i).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/Diaphragm 2 · Standa pair 2/i).length).toBeGreaterThan(0);
  });

  test('describes point changes, actuator corrections and profile calculations for the operator', () => {
    expect(alignmentActivityText({
      phase: 'applying_point', point: 'point3', optical_role: 'CrimpingDiaphragm1', optical_target: 10,
    })).toEqual({ title: 'Moving optics to point 3', detail: 'CrimpingDiaphragm1 → 10' });
    expect(alignmentActivityText({
      phase: 'moving_actuators', group: 'group1',
      actuator_roles: ['ActuatorX3', 'ActuatorY3'], move_delta: [5, 0],
    })).toEqual({ title: 'Adjusting group1', detail: 'ActuatorX3 +5.00 · ActuatorY3 +0.00' });
    expect(alignmentActivityText({
      phase: 'calculating_profiles', point: 'point6',
    })).toEqual({
      title: 'Calculating profiles at point 6',
      detail: 'Fitting nine iso-intensity contours from the outer beam to the core',
    });
    expect(alignmentActivityText({
      phase: 'cycling_aperture', aperture_role: 'CrimpingDiaphragm2', aperture_cycle: 2,
    })).toEqual({ title: 'Cycling CrimpingDiaphragm2', detail: 'Cycle 2' });
    expect(alignmentActivityText({
      phase: 'cancelling_keep_current', message: 'Waiting for current move',
    })).toEqual({
      title: 'Stopping — keeping current positions',
      detail: 'Waiting for current move',
    });
    expect(alignmentActivityText({
      phase: 'restoring_initial_state', restoring_role: 'ActuatorY2',
    })).toEqual({
      title: 'Restoring pre-search alignment',
      detail: 'ActuatorY2',
    });
  });

  test('binds fitted contours to their measured camera frame and centroid', () => {
    const snapshot = measuredProfileSnapshot({
      measured_point: 'point6',
      beam_shape: {
        preview_data_url: 'data:image/png;base64,AAAA',
        preview_centroid: [143.5, 207.25],
      },
    });

    expect(snapshot).toEqual({
      dataUrl: 'data:image/png;base64,AAAA',
      centroid: { X: 143.5, Y: 207.25 },
      point: 'point6',
    });
    expect(measuredProfileSnapshot({
      beam_shape: { preview_data_url: 'https://example.test/stale.png' },
    })).toBeNull();
  });

  test('formats the desktop-equivalent passive optical readback', () => {
    expect(formatOpticalStatusValue('Shutter2', -1)).toBe('−1');
    expect(formatOpticalStatusValue('Shutter2', 1)).toBe('+1');
    expect(formatOpticalStatusValue('Shutter2', 0)).toBe('UNKNOWN');
    expect(formatOpticalStatusValue('Shutter2', 'UP_BLOCKED')).toBe('UP · BLOCKED');
    expect(formatOpticalStatusValue('Shutter2', 'DOWN_CLEAR')).toBe('DOWN · CLEAR');
    expect(formatOpticalStatusValue('Shutter2', 'LEFT')).toBe('UP · BLOCKED');
    expect(formatOpticalStatusValue('Shutter2', 'RIGHT')).toBe('DOWN');
    expect(formatOpticalStatusValue('CrimpingDiaphragm1', 40)).toBe('40%');
    expect(formatOpticalStatusValue('HalfWavePlate1', 20.5)).toBe('20.5%');
  });

  test('renders signed XY delta values and a true centred vector view', () => {
    render(
      <DeltaVectorChart
        tolerance={2}
        history={[
          { delta_px: [7, -4], error_px: 8.06, actuator_group: 1 },
          { delta_px: [1.25, -0.5], error_px: 99, actuator_group: 2 },
        ]}
      />
    );

    expect(screen.getByRole('img', {
      name: /xy delta vector and trajectory centred on zero/i,
    })).toBeInTheDocument();
    expect(screen.getByText('+1.25 px')).toBeInTheDocument();
    expect(screen.getByText('-0.50 px')).toBeInTheDocument();
    expect(screen.getByText('1.35 px')).toBeInTheDocument();
  });

  test('lets the operator start an off camera from the preview', async () => {
    const originalFetch = global.fetch;
    const onRefresh = jest.fn().mockResolvedValue(undefined);
    global.fetch = jest.fn().mockImplementation((url, options = {}) => {
      if (url.endsWith('/info')) {
        return Promise.resolve({
          ok: true,
          json: async () => ({
            success: true,
            camera_info: {
              exposure_time: 1500,
              gain: 2,
              gain_min: 0,
              gain_max: 3,
              width: 1280,
              height: 1024,
              offsetX: 16,
              offsetY: 24,
              center_gravity_threshold: 120,
              trigger_mode: 0,
              format_pixel: 'Mono8',
            },
          }),
        });
      }
      if (url.endsWith('/parameters')) {
        return Promise.resolve({
          ok: true,
          json: async () => ({
            success: true,
            results: { offsetX: { success: true, value: 32 } },
          }),
        });
      }
      return Promise.resolve({
        ok: true,
        json: async () => ({ success: true, grabbing: true, state_confirmed: true }),
      });
    });

    const view = render(
      <CameraPreview
        camera="manip/V0/Cam1_V0"
        controllerName="manip/V0/LaserPointing-Cam1"
        enabled={false}
        state="OFF"
        onRefresh={onRefresh}
      />
    );

    expect(screen.queryByLabelText('Offset X')).not.toBeInTheDocument();
    await waitFor(() => expect(global.fetch).toHaveBeenCalledWith(
      '/api/camera/manip%2FV0%2FCam1_V0/info',
      { credentials: 'include' }
    ));
    const threshold = await screen.findByLabelText(
      'manip/V0/LaserPointing-Cam1 threshold CG'
    );
    expect(threshold).toHaveValue(120);

    fireEvent.click(screen.getByRole('button', { name: 'Start camera' }));

    await waitFor(() => expect(global.fetch).toHaveBeenCalledWith(
      '/api/camera/manip%2FV0%2FCam1_V0/grabbing',
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({ action: 'start' }),
      })
    ));
    await waitFor(() => expect(onRefresh).toHaveBeenCalledTimes(1));

    fireEvent.click(screen.getByText('Camera controls'));
    const offsetX = await screen.findByLabelText('Offset X');
    expect(threshold).toHaveValue(120);
    expect(offsetX).toHaveValue(16);
    const preview = screen.getByRole('region', { name: 'Camera preview' });
    const controls = queryHelpers.queryByAttribute('class', preview, 'laser-camera-controls');
    expect(within(controls).getAllByRole('spinbutton')).toHaveLength(7);
    expect(screen.queryByLabelText('Trigger mode')).not.toBeInTheDocument();
    const gain = screen.getByLabelText('Gain');
    fireEvent.change(gain, { target: { value: '10' } });
    fireEvent.blur(gain);
    expect(await screen.findByText('Gain must be at most 3.')).toBeInTheDocument();
    expect(global.fetch).not.toHaveBeenCalledWith(
      '/api/camera/manip%2FV0%2FCam1_V0/parameters',
      expect.objectContaining({ body: JSON.stringify({ gain: 10 }) })
    );
    fireEvent.change(threshold, { target: { value: '125' } });
    fireEvent.blur(threshold);
    await waitFor(() => expect(global.fetch).toHaveBeenCalledWith(
      '/api/camera/manip%2FV0%2FCam1_V0/parameters',
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({ center_gravity_threshold: 125 }),
      })
    ));
    fireEvent.change(offsetX, { target: { value: '32' } });
    fireEvent.blur(offsetX);
    await waitFor(() => expect(global.fetch).toHaveBeenCalledWith(
      '/api/camera/manip%2FV0%2FCam1_V0/parameters',
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({ offsetX: 32 }),
      })
    ));

    view.unmount();
    global.fetch = originalFetch;
  });

  test('keeps visible threshold writes scoped to the selected LaserPointing camera', async () => {
    const originalFetch = global.fetch;
    global.fetch = jest.fn().mockImplementation((url, options = {}) => {
      if (url.endsWith('/info')) {
        return Promise.resolve({
          ok: true,
          json: async () => ({
            success: true,
            camera_info: {
              center_gravity_threshold: url.includes('Cam1_V0') ? 20 : 50,
            },
          }),
        });
      }
      if (url.endsWith('/parameters')) {
        const requested = JSON.parse(options.body);
        return Promise.resolve({
          ok: true,
          json: async () => ({
            success: true,
            results: {
              center_gravity_threshold: {
                success: true,
                value: requested.center_gravity_threshold,
              },
            },
          }),
        });
      }
      return Promise.resolve({ ok: true, json: async () => ({ success: true }) });
    });

    const view = render(
      <>
        <CameraPreview
          camera="manip/V0/Cam1_V0"
          controllerName="manip/V0/LaserPointing-Cam1"
          enabled={false}
        />
        <CameraPreview
          camera="manip/V0/Cam2_V0"
          controllerName="manip/V0/LaserPointing-Cam2"
          enabled={false}
        />
      </>
    );

    const cam1Threshold = await screen.findByLabelText(
      'manip/V0/LaserPointing-Cam1 threshold CG'
    );
    const cam2Threshold = await screen.findByLabelText(
      'manip/V0/LaserPointing-Cam2 threshold CG'
    );
    expect(cam1Threshold).toHaveValue(20);
    expect(cam2Threshold).toHaveValue(50);

    fireEvent.change(cam2Threshold, { target: { value: '55' } });
    fireEvent.blur(cam2Threshold);

    await waitFor(() => expect(global.fetch).toHaveBeenCalledWith(
      '/api/camera/manip%2FV0%2FCam2_V0/parameters',
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({ center_gravity_threshold: 55 }),
      })
    ));
    expect(global.fetch).not.toHaveBeenCalledWith(
      '/api/camera/manip%2FV0%2FCam1_V0/parameters',
      expect.objectContaining({
        body: JSON.stringify({ center_gravity_threshold: 55 }),
      })
    );

    view.unmount();
    global.fetch = originalFetch;
  });

  test('keeps preview reads suspended after the operator stops the camera', async () => {
    const originalFetch = global.fetch;
    const onRefresh = jest.fn().mockResolvedValue(undefined);
    global.fetch = jest.fn().mockImplementation((url) => {
      if (url.endsWith('/info')) {
        return Promise.resolve({
          ok: true,
          json: async () => ({ success: true, camera_info: {} }),
        });
      }
      if (url.includes('/image?')) {
        return Promise.resolve({
          ok: true,
          json: async () => ({ success: true, image: [] }),
        });
      }
      return Promise.resolve({
        ok: true,
        json: async () => ({ success: true, grabbing: false, state_confirmed: true }),
      });
    });

    const view = render(
      <CameraPreview
        camera="manip/V0/Cam1_V0"
        enabled
        state="ON"
        onRefresh={onRefresh}
      />
    );

    fireEvent.click(screen.getByRole('button', { name: 'Stop camera' }));

    await waitFor(() => expect(global.fetch).toHaveBeenCalledWith(
      '/api/camera/manip%2FV0%2FCam1_V0/grabbing',
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({ action: 'stop' }),
      })
    ));
    expect(await screen.findByRole('button', { name: 'Start camera' })).toBeInTheDocument();

    view.unmount();
    global.fetch = originalFetch;
  });

  test('draws Gaussian rings and fitted peak on the same current frame during alignment', async () => {
    const originalFetch = global.fetch;
    const originalGetContext = HTMLCanvasElement.prototype.getContext;
    HTMLCanvasElement.prototype.getContext = jest.fn(() => ({
      createImageData: (width, height) => ({ data: new Uint8ClampedArray(width * height * 4) }),
      putImageData: jest.fn(),
      strokeStyle: '',
      lineWidth: 1,
      beginPath: jest.fn(),
      arc: jest.fn(),
      moveTo: jest.fn(),
      lineTo: jest.fn(),
      ellipse: jest.fn(),
      stroke: jest.fn(),
      save: jest.fn(),
      restore: jest.fn(),
      setLineDash: jest.fn(),
    }));
    global.fetch = jest.fn().mockImplementation((url) => {
      if (url.endsWith('/info')) {
        return Promise.resolve({
          ok: true,
          json: async () => ({ success: true, camera_info: {} }),
        });
      }
      return Promise.resolve({
        ok: true,
        json: async () => ({
          success: true,
          image: [[0, 0], [0, 0], [0, 0], [0, 0], [0, 0], [0, 0]],
          cg_position: { X: 1, Y: 1 },
          gaussian_fit: { valid: true, centre: [0.75, 1.25], relative_rmse: 0.043,
            sigma_major_px: 1, sigma_minor_px: .5, major_axis_angle_deg: 0 },
          contours: [{
            relative_height: 0.2,
            centre: [1, 1],
            radius_px: 0.5,
            axis_roundness_pct: 95,
            major_axis_angle_deg: 0,
            semi_major_px: 0.9,
            semi_minor_px: 0.4,
          }],
        }),
      });
    });

    const view = render(
      <CameraPreview
        camera="manip/V0/Cam2_V0"
        enabled
        state="ON"
        showAutomaticContours
      />
    );

    await waitFor(() => expect(global.fetch).toHaveBeenCalledWith(
      '/api/camera/manip%2FV0%2FCam2_V0/image?format=png&contours=gaussian&symmetry=1',
      expect.objectContaining({ credentials: 'include', signal: expect.any(AbortSignal) })
    ));
    expect(await screen.findByText('Gaussian fit · residual 4.3%')).toBeInTheDocument();
    const contexts = HTMLCanvasElement.prototype.getContext.mock.results.map(result => result.value);
    expect(contexts.every(context => context.arc.mock.calls.length === 0)).toBe(true);
    expect(contexts.some(context => context.ellipse.mock.calls.some(call => call[0] === .75 && call[1] === 1.25))).toBe(true);
    expect(await screen.findByText('X 0.75 px · Y 1.25 px')).toBeInTheDocument();

    view.unmount();
    HTMLCanvasElement.prototype.getContext = originalGetContext;
    global.fetch = originalFetch;
  });

  test.each(['smooth', 'oscillatory'])('uses common radial centre and measured profile for a %s beam', async (kind) => {
    const originalFetch = global.fetch;
    const originalGetContext = HTMLCanvasElement.prototype.getContext;
    const context = { createImageData: (w, h) => ({ data: new Uint8ClampedArray(w*h*4) }),
      putImageData: jest.fn(), beginPath: jest.fn(), arc: jest.fn(), moveTo: jest.fn(),
      lineTo: jest.fn(), ellipse: jest.fn(), stroke: jest.fn(), save: jest.fn(),
      restore: jest.fn(), setLineDash: jest.fn() };
    HTMLCanvasElement.prototype.getContext = jest.fn(() => context);
    const fit = { valid: true, method: 'radial_profile', profile_kind: kind,
      centre: [.8, 1.3], gaussian_centre: [.7, 1.1],
      profile_radii_px: [0, 1, 2, 3], profile_intensity: [90, 60, 70, 20],
      bright_radii_px: kind === 'smooth' ? [] : [2], dark_radii_px: kind === 'smooth' ? [] : [1] };
    global.fetch = jest.fn(async (url) => ({ ok: true, json: async () => url.endsWith('/info')
      ? { success: true, camera_info: {} } : { success: true,
        image: Array.from({ length: 6 }, () => [0, 0]),
        beam_centre: fit, gaussian_fit: { valid: false, centre: [.7, 1.1] },
        contours: kind === 'smooth' ? [] : [{ centre: fit.centre, radius_px: 1, kind: 'dark', model: 'radial_profile' }],
      } }));
    let view;
    try {
      view = render(<CameraPreview camera="camera/radial/1" enabled radialOverlay />);
      await screen.findByText(`Radial profile · ${kind}${kind === 'oscillatory' ? ' · 1 dark rings' : ''}`, { selector: '.laser-profile-frame-label' });
      expect(global.fetch).toHaveBeenCalledWith('/api/camera/camera%2Fradial%2F1/image?format=png&contours=radial', expect.any(Object));
      expect(context.arc).not.toHaveBeenCalled();
      expect(screen.getByRole('img', { name: 'Measured radial intensity profile', hidden: true })).toBeInTheDocument();
      expect(context.ellipse.mock.calls.length > 0).toBe(kind === 'oscillatory');
      expect(screen.queryByText(/Gaussian overlay unavailable/)).not.toBeInTheDocument();
    } finally {
      view?.unmount();
      HTMLCanvasElement.prototype.getContext = originalGetContext;
      global.fetch = originalFetch;
    }
  });

  test('draws a binary camera frame without parsing a pixel JSON array and releases it', async () => {
    const originalFetch = global.fetch;
    const originalDecode = global.createImageBitmap;
    const originalGetContext = HTMLCanvasElement.prototype.getContext;
    const bitmap = { width: 2, height: 2, close: jest.fn() };
    const drawImage = jest.fn();
    const pixelJson = jest.fn();
    HTMLCanvasElement.prototype.getContext = jest.fn(() => ({ drawImage }));
    global.createImageBitmap = jest.fn().mockResolvedValue(bitmap);
    global.fetch = jest.fn().mockImplementation((url) => Promise.resolve(url.endsWith('/info')
      ? { ok: true, json: async () => ({ success: true, camera_info: {} }) }
      : {
        ok: true,
        headers: { get: (name) => ({
          'Content-Type': 'image/png',
          'X-Camera-Metadata': '{"success":true}',
          'X-Camera-Frame-Id': 'native-frame-1',
        }[name]) },
        blob: async () => new Blob(), json: pixelJson,
      }));
    const view = render(<CameraPreview camera="manip/V0/Cam1_V0" enabled state="ON" />);
    try {
      await waitFor(() => expect(drawImage).toHaveBeenCalledWith(bitmap, 0, 0));
      expect(pixelJson).not.toHaveBeenCalled();
      expect(global.fetch).toHaveBeenCalledWith(
        '/api/camera/manip%2FV0%2FCam1_V0/image?format=png',
        expect.objectContaining({ signal: expect.any(AbortSignal) })
      );
    } finally {
      view.unmount();
      global.fetch = originalFetch;
      global.createImageBitmap = originalDecode;
      HTMLCanvasElement.prototype.getContext = originalGetContext;
    }
    expect(bitmap.close).toHaveBeenCalled();
  });

  test('disposes a decoded frame that completes after preview unmount', async () => {
    const originalFetch = global.fetch;
    const originalDecode = global.createImageBitmap;
    let completeDecode;
    const bitmap = { width: 2, height: 2, close: jest.fn() };
    global.createImageBitmap = jest.fn(() => new Promise((resolve) => { completeDecode = resolve; }));
    global.fetch = jest.fn().mockImplementation((url) => Promise.resolve(url.endsWith('/info')
      ? { ok: true, json: async () => ({ success: true, camera_info: {} }) }
      : {
        ok: true,
        headers: { get: (name) => ({
          'Content-Type': 'image/png', 'X-Camera-Metadata': '{"success":true}',
          'X-Camera-Frame-Id': 'late-frame',
        }[name]) },
        blob: async () => new Blob(),
      }));
    const view = render(<CameraPreview camera="manip/V0/Cam1_V0" enabled state="ON" />);
    try {
      await waitFor(() => expect(global.createImageBitmap).toHaveBeenCalled());
      view.unmount();
      completeDecode(bitmap);
      await waitFor(() => expect(bitmap.close).toHaveBeenCalledTimes(1));
    } finally {
      view.unmount();
      global.fetch = originalFetch;
      global.createImageBitmap = originalDecode;
    }
  });

  test('bounds concurrent previews and never replaces a newer frame with a late decode', async () => {
    const originalFetch = global.fetch;
    const originalDecode = global.createImageBitmap;
    const originalGetContext = HTMLCanvasElement.prototype.getContext;
    const decoders = [];
    const older = { width: 2, height: 2, close: jest.fn() };
    const newer = { width: 2, height: 2, close: jest.fn() };
    const drawImage = jest.fn();
    let imageRequests = 0;
    HTMLCanvasElement.prototype.getContext = jest.fn(() => ({ drawImage }));
    global.createImageBitmap = jest.fn(() => new Promise(resolve => { decoders.push(resolve); }));
    global.fetch = jest.fn().mockImplementation((url) => {
      if (url.endsWith('/info')) return Promise.resolve({ ok: true, json: async () => ({ success: true, camera_info: {} }) });
      const number = ++imageRequests;
      if (number > 2) return new Promise(() => {});
      return Promise.resolve({ ok: true, blob: async () => new Blob(), headers: {
        get: (name) => ({
          'Content-Type': 'image/png',
          'X-Camera-Metadata': JSON.stringify({ success: true, observed_at: number }),
          'X-Camera-Frame-Id': `frame-${number}`,
        }[name]),
      } });
    });
    const view = render(<CameraPreview camera="manip/V0/Cam1_V0" enabled state="ON" progress={{}} />);
    try {
      await waitFor(() => expect(decoders).toHaveLength(2));
      await act(() => new Promise(resolve => setTimeout(resolve, 130)));
      expect(imageRequests).toBe(2);
      await act(async () => { decoders[1](newer); });
      await waitFor(() => expect(drawImage).toHaveBeenCalledWith(newer, 0, 0));
      await act(async () => { decoders[0](older); });
      await waitFor(() => expect(older.close).toHaveBeenCalledTimes(1));
      expect(drawImage).not.toHaveBeenCalledWith(older, 0, 0);
      const preview = screen.getByRole('region', { name: 'Camera preview' });
      const canvas = within(preview).getByText('', { selector: 'canvas' });
      expect(canvas).toHaveAttribute('data-preview-frame-id', 'frame-2');
    } finally {
      view.unmount();
      global.fetch = originalFetch;
      global.createImageBitmap = originalDecode;
      HTMLCanvasElement.prototype.getContext = originalGetContext;
    }
  });

  function renderLaserPointingSnapshot(snapshot) {
    const fetchMock = jest.fn().mockResolvedValue({
      ok: true,
      json: async () => ({ success: true, snapshot }),
    });
    global.fetch = fetchMock;
    render(<LaserPointingController deviceName={snapshot.device} />);
    return { fetchMock };
  }

  async function renderOpticalControls() {
    const snapshot = {
      device: 'manip/V0/LaserPointing-Cam2',
      state: 'ON',
      rules: {
        point3: { CrimpingDiaphragm1: 10, TranslationStage1: [3, 0] },
        point6: { CrimpingDiaphragm2: 10, TranslationStage1: [3, -700] },
        working: {
          HalfWavePlate1: 20.5,
          CrimpingDiaphragm1: 100,
          CrimpingDiaphragm2: 100,
          Shutter1: 1,
          Shutter2: 1,
        },
      },
      groups: {
        'Actuators 1': ['ActuatorX1', 'ActuatorY1'],
        'Actuators 2': ['ActuatorX2', 'ActuatorY2'],
      },
      capabilities: {
        automatic_search: true,
        automatic_preparation: true,
        pause_search: true,
        resume_search: true,
        cancel_search_keep_current: true,
        accept_alignment_reference: true,
        save_current_alignment_reference: true,
        apply_point: true,
        manual_point_selection: true,
        initialize_active_pair: true,
        interlocked_motion: true,
      },
      automatic_search: {
        status: 'idle',
        progress: {
          phase: 'measuring',
          reference_roundness_pct: 96,
          test_roundness_pct: 91,
          roundness_error_pct: 9,
        },
        history: [{ elapsed_s: 1, roundness_error_pct: 9, error_px: 9, actuator_group: 1 }],
        pending_reference: {},
        reference: {
          accepted_at_utc: '2026-09-18T08:00:00Z',
          actuators: { ActuatorX1: { position: 1.25 } },
        },
        reference_revision: 1,
        config: {
          mode: 'sensitive',
          source_aperture_target_pct: 9.2,
          step_schedule: [10, 6, 2],
          radius: 30,
          tolerance_px: 2,
          roundness_tolerance_pct: 7,
          max_evaluations: 16,
          samples: 3,
        },
      },
      pair_initialization: { phase: 'idle', message: 'Select a point' },
      active_point: '',
      camera: { device: 'manip/V0/Cam2', state: 'OFF', centroid_valid: false },
      actuators: [
        {
          role: 'ActuatorX1', device: 'manip/V0/x1', state: 'ON', position: 1.5, ready: true, move_supported: true,
        },
        {
          role: 'ActuatorY1', device: 'manip/V0/y1', state: 'ON', position: -2, ready: true, move_supported: true,
        },
      ],
      manual_devices: [{
        role: 'TranslationStage1',
        device: 'manip/general/DS_OWIS_Aggregator',
        state: 'ON',
        ready: true,
        move_supported: true,
        axes: [{ axis: 3, position: -700 }],
      }],
      other_devices: [
        { role: 'CrimpingDiaphragm2', device: 'manip/V0/dv03', state: 'ON', position: 15,
          ready: true, move_supported: true, stop_supported: true, control_type: 'diaphragm' },
        {
          role: 'CrimpingDiaphragm1',
          control_type: 'diaphragm',
          friendly_name: 'IrisExp_1',
          device: 'manip/V0/dv01',
          state: 'ON',
          position: 40,
          preset_positions: [0, 5, 10, 15, 25, 40, 100],
          unit: '%',
          ready: true,
          move_supported: true,
          stop_supported: true,
        },
        {
          role: 'HalfWavePlate1',
          control_type: 'half_wave_plate',
          friendly_name: 'Lambda_2_Exp',
          device: 'manip/V0/L-2_1',
          state: 'ON',
          position: 100,
          preset_positions: [0, 5, 10, 15, 20, 50, 100],
          unit: '%',
          ready: true,
          move_supported: true,
          stop_supported: true,
        },
        {
          role: 'Shutter1',
          control_type: 'flipper',
          friendly_name: 'ShutterExp_1',
          device: 'manip/V0/s1',
          state: 'ON',
          position: 0,
          commanded_flipper_state: 'UP_BLOCKED',
          unit: 'state',
          ready: true,
          move_supported: true,
          stop_supported: true,
        },
        {
          role: 'Shutter2',
          control_type: 'flipper',
          friendly_name: 'ShutterExp_2',
          device: 'manip/V0/s2',
          state: 'ON',
          position: -1,
          commanded_flipper_state: 'UP_BLOCKED',
          preset_positions: [-1, 1],
          unit: 'state',
          ready: true,
          move_supported: true,
          stop_supported: true,
        },
      ],
    };
    const { fetchMock } = renderLaserPointingSnapshot(snapshot);
    await screen.findByRole('tab', { name: 'Automatic' });
    return { fetchMock };
  }

  test('separates automatic visualization from manual Standa and OWIS controls', async () => {
    const { fetchMock } = await renderOpticalControls();
    expect(screen.getByRole('tab', { name: 'Automatic' })).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByText('Convergence over time')).toBeInTheDocument();
    expect(screen.getByLabelText('Roundness error (%)')).toHaveValue(7);
    expect(screen.queryByRole('option', { name: /Learned DM alignment/ })).not.toBeInTheDocument();
    expect(screen.getByLabelText('Coarse step')).toHaveAttribute('max', '50');
    expect(screen.getByLabelText('Radius')).toHaveAttribute('max', '100');
    expect(screen.getByLabelText('Evaluations')).toHaveAttribute('max', '500');
    expect(screen.getByLabelText('Samples')).toHaveAttribute('max', '5');
    expect(screen.getByRole('img', { name: /beam roundness error convergence/i })).toBeInTheDocument();
    expect(screen.getByLabelText('Current beam roundness metrics')).toHaveTextContent('Reference 96.00%');
    expect(screen.getByLabelText('Accepted alignment reference')).toHaveTextContent('Revision 1');
    expect(screen.queryByText('Active Standa pair')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Initialize.*pair/i })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Start automatic search' })).toBeEnabled();
    fireEvent.click(screen.getByRole('button', { name: 'Start automatic search' }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      '/api/device/manip%2FV0%2FLaserPointing-Cam2/command/start_automatic_search',
      expect.objectContaining({ method: 'POST', body: expect.any(String) })
    ));
    const searchRequest = fetchMock.mock.calls.find(([url]) => url.endsWith('/command/start_automatic_search'))[1];
    expect(JSON.parse(JSON.parse(searchRequest.body).args).source_aperture_target_pct).toBe(9.2);
    expect(fetchMock.mock.calls.some(([url]) => url.endsWith('/command/initialize_active_pair'))).toBe(false);
    expect(screen.getByRole('button', { name: 'Pause' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Cancel + restore' })).toBeDisabled();
    expect(screen.queryByRole('button', {
      name: 'Save current manual alignment as next-day reference',
    })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('tab', { name: 'Manual' }));
    await waitFor(() => expect(screen.getByRole('button', {
      name: 'Save current manual alignment as next-day reference',
    })).toBeEnabled());
    fireEvent.click(screen.getByRole('button', {
      name: 'Save current manual alignment as next-day reference',
    }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      '/api/device/manip%2FV0%2FLaserPointing-Cam2/command/save_current_alignment_reference',
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({ args: JSON.stringify({ client: 'web' }) }),
      })
    ));
    fireEvent.click(screen.getByRole('tab', { name: 'Automatic' }));
    expect(screen.queryByText('Standa alignment mounts')).not.toBeInTheDocument();
    expect(screen.getByText('Layout')).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Main components live status' })).not.toBeInTheDocument();
    expect(screen.getByLabelText('D2 opening (%)')).toHaveValue(40);
  });

  test('applies a point and moves and stops the OWIS delay line', async () => {
    const { fetchMock } = await renderOpticalControls();
    const pointPreset = screen.getByRole('button', { name: 'Point 3 preset' });
    expect(pointPreset).toBeEnabled();
    fireEvent.click(pointPreset);
    expect(screen.getByLabelText('point3 optical state')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'D2 aperture · CrimpingDiaphragm1' })).toBeInTheDocument();
    expect(screen.getByLabelText('D2 opening (%)')).toHaveValue(40);
    expect(screen.getByLabelText('Delay line current position')).toHaveTextContent('-700.000');
    expect(screen.getByRole('button', { name: 'Move delay line to target' })).toBeInTheDocument();
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      '/api/device/manip%2FV0%2FLaserPointing-Cam2/command/apply_controller_point',
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({ args: 'point3' }),
      })
    ));

    await waitFor(() => expect(screen.getByRole('button', { name: 'Move delay line to target' })).toBeEnabled());
    fireEvent.change(screen.getByLabelText('Delay line target'), { target: { value: '-699' } });
    fireEvent.click(screen.getByRole('button', { name: 'Move delay line to target' }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      '/api/device/manip%2Fgeneral%2FDS_OWIS_Aggregator/command/move_axis',
      expect.objectContaining({ method: 'POST', body: JSON.stringify({ args: [3, -699] }) })
    ));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Stop delay line' })).toBeEnabled());
    fireEvent.click(screen.getByRole('button', { name: 'Stop delay line' }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      '/api/device/manip%2Fgeneral%2FDS_OWIS_Aggregator/command/stop_axis',
      expect.objectContaining({ method: 'POST', body: JSON.stringify({ args: 3 }) })
    ));
  });

  test('moves a Standa actuator from the manual panel', async () => {
    const { fetchMock } = await renderOpticalControls();
    fireEvent.click(screen.getByRole('tab', { name: 'Manual' }));
    expect(screen.getByText('Standa alignment mounts')).toBeInTheDocument();
    expect(screen.getAllByText('TranslationStage1').length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText('Axis 3')).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Camera preview' })).toBeInTheDocument();
    expect(screen.getByText('Centroid diagnostic')).toBeInTheDocument();
    expect(screen.getByText('Gaussian centre unavailable')).toBeInTheDocument();
    expect(screen.getByText('Layout')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Point 3 preset' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Point 6 preset' })).toBeInTheDocument();
    expect(screen.queryByText('Active Standa pair')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Initialize active pair/i })).not.toBeInTheDocument();
    expect(screen.queryByText('Convergence over time')).not.toBeInTheDocument();

    const standaStep = screen.getByLabelText('ActuatorX1 step size');
    expect(standaStep).toBeEnabled();
    fireEvent.change(standaStep, { target: { value: '0.5' } });
    await waitFor(() => expect(screen.getByRole('button', {name:'Increase ActuatorX1 by 0.5'})).toBeEnabled());
    fireEvent.click(screen.getByRole('button', { name: 'Increase ActuatorX1 by 0.5' }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      '/api/device/manip%2FV0%2FLaserPointing-Cam2/command/move_active_actuator',
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({ args: JSON.stringify({ role: 'ActuatorX1', target: 2 }) }),
      })
    ));
  });

  test('controls each flipper and the selected diaphragm from the Other panel', async () => {
    const { fetchMock } = await renderOpticalControls();
    const pointPreset = screen.getByRole('button', { name: 'Point 3 preset' });
    expect(pointPreset).toBeEnabled();
    fireEvent.click(pointPreset);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      '/api/device/manip%2FV0%2FLaserPointing-Cam2/command/apply_controller_point',
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({ args: 'point3' }),
      })
    ));

    fireEvent.click(screen.getByRole('tab', { name: 'Other' }));
    const otherControls = screen.getByRole('tabpanel', { name: 'Other optical controls' });
    expect(otherControls).toBeInTheDocument();
    expect(screen.getByText('Layout')).toBeInTheDocument();
    expect(screen.getByLabelText('point3 optical state')).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Camera preview' })).toBeInTheDocument();
    expect(screen.getByText(/controller-owned flippers/i)).toBeInTheDocument();
    expect(screen.getAllByText('CrimpingDiaphragm1').length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText('λ/2 plate · HalfWavePlate1')).toBeInTheDocument();
    expect(screen.getByText('Camera flipper · Shutter1')).toBeInTheDocument();
    expect(screen.getByText('Camera flipper · Shutter2')).toBeInTheDocument();
    expect(screen.getAllByText('Last completed command')).toHaveLength(2);
    const cards = queryHelpers.queryAllByAttribute('class', otherControls, /\blaser-diaphragm-card\b/);
    const firstFlipper = cards.find(card => within(card).queryByText('Camera flipper · Shutter1'));
    const firstFlipperButton = within(firstFlipper).getByRole('button', { name: '+1 · Lower / clear' });
    await waitFor(() => expect(firstFlipperButton).toBeEnabled());
    fireEvent.click(firstFlipperButton);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      '/api/device/manip%2FV0%2Fs1/command/move_axis_abs',
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({ args: 1 }),
      })
    ));
    const secondFlipper = cards.find(card => within(card).queryByText('Camera flipper · Shutter2'));
    const secondFlipperButton = within(secondFlipper).getByRole('button', { name: '+1 · Lower / clear' });
    await waitFor(() => expect(secondFlipperButton).toBeEnabled());
    fireEvent.click(secondFlipperButton);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      '/api/device/manip%2FV0%2Fs2/command/move_axis_abs',
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({ args: 1 }),
      })
    ));
    expect(screen.getByText('40.00 %')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Set CrimpingDiaphragm1 to 25 %' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Set HalfWavePlate1 to 50 %' })).toBeInTheDocument();
    const target = screen.getByLabelText('CrimpingDiaphragm1 target');
    const moveDiaphragm = screen.getByRole('button', { name: 'Move CrimpingDiaphragm1 to target' });
    await waitFor(() => expect(target).toBeEnabled());
    await waitFor(() => expect(moveDiaphragm).toBeEnabled());
    fireEvent.change(target, { target: { value: '20' } });
    fireEvent.click(moveDiaphragm);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      '/api/device/manip%2FV0%2Fdv01/command/move_axis_abs',
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({ args: 20 }),
      })
    ));
  });

  test('requires acceptance or restore before a finished alignment can be changed', async () => {
    const snapshot = {
      device: 'manip/V0/LaserPointing-Cam1',
      state: 'ON',
      rules: {},
      groups: {},
      capabilities: {
        automatic_search: true,
        automatic_preparation: true,
        pause_search: true,
        resume_search: true,
        cancel_search_keep_current: true,
        accept_alignment_reference: true,
        save_current_alignment_reference: true,
        apply_point: true,
        manual_point_selection: true,
        initialize_active_pair: true,
        interlocked_motion: true,
      },
      automatic_search: {
        status: 'awaiting acceptance',
        progress: { phase: 'finished', acceptance_required: true },
        history: [],
        pending_reference: { session_id: 'session-3', converged: true },
        reference: {},
        reference_revision: 0,
        config: {
          mode: 'sensitive', step_schedule: [10, 6, 2], radius: 30,
          tolerance_px: 2, roundness_tolerance_pct: 7,
          max_evaluations: 16, samples: 3,
        },
      },
      pair_initialization: {},
      active_point: '',
      camera: {
        device: 'manip/V0/Cam1_V0', state: 'OFF', grabbing: false,
        centroid_valid: true,
      },
      actuators: [],
      other_devices: [],
      manual_devices: [],
    };
    const { fetchMock } = renderLaserPointingSnapshot(snapshot);
    expect(await screen.findByRole('button', { name: 'Accept as next-day reference' })).toBeEnabled();
    expect(screen.getByRole('button', { name: 'Keep current alignment' })).toBeEnabled();
    expect(screen.getByRole('button', { name: 'Discard and restore' })).toBeEnabled();
    expect(screen.getByRole('button', { name: 'Start automatic search' })).toBeDisabled();

    fireEvent.click(screen.getByRole('button', { name: 'Accept as next-day reference' }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      '/api/device/manip%2FV0%2FLaserPointing-Cam1/command/accept_alignment_reference',
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({ args: JSON.stringify({ client: 'web' }) }),
      })
    ));

    const keepAlignment = screen.getByRole('button', { name: 'Keep current alignment' });
    await waitFor(() => expect(keepAlignment).toBeEnabled());
    fireEvent.click(keepAlignment);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      '/api/device/manip%2FV0%2FLaserPointing-Cam1/command/cancel_automatic_search',
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({}),
      })
    ));
  });
});
