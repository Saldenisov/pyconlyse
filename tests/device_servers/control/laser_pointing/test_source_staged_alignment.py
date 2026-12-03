"""Run the source ladder with fake motors and a synthetic Basler image stream."""

from threading import Event
from types import SimpleNamespace

import numpy as np
import pytest

from DeviceServers.control.laser_pointing.beam_metrics import cv2
from DeviceServers.control.laser_pointing.DS_LaserPointing import DS_LaserPointing
from DeviceServers.control.laser_pointing.automatic_search import SearchResult
from DeviceServers.control.laser_pointing.learned_response import OpticalReturnUnconfirmed
import importlib


DM = "MainLaserDiaphragm1"
D1, D2 = "CrimpingDiaphragm1", "CrimpingDiaphragm2"
M1, M2 = ("ActuatorX1", "ActuatorY1"), ("ActuatorX2", "ActuatorY2")


@pytest.fixture
def optical_simulation():
    def build(dark_at=None, on_ready=None, configuration=None):
        controller = object.__new__(DS_LaserPointing)
        camera = SimpleNamespace(width=97, height=97, offsetX=0, offsetY=0,
                                 exposure_time=1000., gain=0., center_gravity_threshold=8., isgrabbing=True)
        controller.ds_dict = {role: role for role in ("Camera", "Shutter1", DM, D1, D2, *M1, *M2)}
        controller.devices = {"Camera": camera}
        controller.groups = {"Actuators 1": M1, "Actuators 2": M2}
        controller.pid_groups = {"near": ("point1", "point3"), "far": ("point4", "point6")}
        controller.controller_rules = {
            f"point{i}": {"Shutter1": -1, DM: 9.2, D1: d1, D2: d2}
            for i, (d1, d2) in enumerate([(10, 100), (6.5, 100), (5, 100),
                                          (100, 15), (100, 10), (100, 7.5)], start=1)
        }
        positions = {DM: 55., D1: 10., D2: 100., **dict.fromkeys((*M1, *M2), 0.)}
        motion, passes, saved, accepted = [], [], [], []

        def motor(role):
            def move(target):
                if role == DM:
                    assert positions[D1] == positions[D2] == 100.
                if role in (D1, D2) and target < 100.:
                    assert positions[D2 if role == D1 else D1] == 100.
                if role in (*M1, *M2):
                    assert -15. <= target <= 15.
                motion.append((positions[DM], role, target))
                positions[role] = target
                return 0
            return SimpleNamespace(role=role, move_axis_abs=move, important_parameters=(-15., 15.))

        controller.devices.update({role: motor(role) for role in positions})
        controller._fresh_position_and_state = lambda device: (positions[device.role], "ON")
        flipper = SimpleNamespace(commanded="DOWN_CLEAR")

        def route(target):
            assert target == -1.
            flipper.commanded = "UP_BLOCKED"
            motion.append((positions[DM], "Shutter1", target))
            return 0

        flipper.move_axis_abs = route
        controller.devices["Shutter1"] = flipper
        controller._fresh_flipper_command_state = lambda device: device.commanded
        controller._prepare_search_axes = lambda _: None
        controller._capture_alignment_state = lambda: {"positions": dict(positions),
            "actuators": {role: {'position':positions[role], 'state':'ON'} for role in (*M1,*M2)}}
        controller._store_pending_reference = saved.append
        controller._accept_pending_alignment_reference = lambda value: accepted.append(value) or 1
        controller._record_alignment_event = lambda *_args, **_kwargs: None
        controller._search_stop, controller._search_pause = Event(), Event()
        controller._active_point, controller._search_session_id = "", "offline-optics"
        controller._search_started_at = None
        controller._search_history, controller._search_progress = [], {}
        controller._interruptible_sleep = lambda _duration: controller._raise_if_cancelled()
        controller.warn = lambda *_: None
        controller.error = lambda message: pytest.fail(message)

        fy, fx = np.indices((camera.height, camera.width))
        rng = np.random.default_rng(121)

        def frame(_camera):
            assert flipper.commanded == "UP_BLOCKED"
            source = positions[DM]
            noise = rng.normal(0., .13, fx.shape)
            if dark_at is not None and source <= dark_at:
                return np.uint8(np.clip(np.rint(2. + noise), 0, 255))
            m1 = np.array([positions[axis] for axis in M1])
            m2 = np.array([positions[axis] for axis in M2])
            # Both mounts affect both pupil planes. Start with asymmetric
            # clipping of opposite signs, and change spot size with DM.
            d1_error = np.array([8., -5.]) + m1 + .44 * m2
            d2_error = np.array([-6., 5.]) + .32 * m1 + m2
            cx, cy = 48. + .15 * (m1 + m2)
            x, y = fx - cx, fy - cy
            sigma = 5. + .08 * source
            beam = 205. * np.exp(-((x / sigma)**2 + (y / (.88 * sigma))**2) / 2.)
            for role, (dx, dy) in ((D1, d1_error), (D2, d2_error)):
                radius = 2. + .54 * positions[role]
                distance = np.hypot(x + dx, y + dy)
                beam *= np.clip(radius - distance + .5, 0, 1)
            return np.uint8(np.clip(np.rint(beam + 2. + noise), 0, 255))

        controller._fresh_camera_image = frame
        verify = controller._verify_search_pairs

        def verify_both(pairs, config):
            result = verify(pairs, config)
            passes.append((positions[DM], result))
            return result

        controller._verify_search_pairs = verify_both
        config = controller._normalise_search_config({
            "mode": "source_staged", "step_schedule": [8.], "max_evaluations": 22,
            "adaptive_learning": False, "max_cycles": 6, "samples": 2,
            "aperture_sweep_enabled": False, "invalid_frame_retries": 1,
            "centering_tolerance_px": .65, "centering_minimum_improvement_px": .03,
            "response_probe_step": 1.,
            "response_measurement_noise_px": .03,
            **(configuration or {}),
        })
        if on_ready:
            controller._search_status = "running"
            controller.cgc = True
            on_ready(controller)
        controller._automatic_search_worker(config)
        return SimpleNamespace(controller=controller, passes=passes, motion=motion,
                               positions=positions, saved=saved, accepted=accepted)

    previous_threads = cv2.getNumThreads()
    cv2.setNumThreads(1)
    try:
        yield build
    finally:
        cv2.setNumThreads(previous_threads)


def test_source_stages_learn_from_images_and_reverify_coupled_mirrors(optical_simulation):
    sim = optical_simulation()
    stages = sim.controller._source_alignment_stages
    assert [(s["actual_pct"], s["status"]) for s in stages] == [
        (20., "verified"), (9., "verified"), (9., "verified"), (9., "verified"),
    ], {
        "stages": [(s["target_pct"], s["status"]) for s in stages],
        "passes": [(dm, [round(v["centering_worst_px"], 3) for v in verification])
                   for dm, verification in sim.passes],
        "reason": sim.controller._search_status,
    }
    assert [p for _, role, p in sim.motion if role == DM] == [20., 9., 9., 9.]
    assert [s['stage'] for s in stages] == ['coarse_check','capture','medium','sensitive']
    assert sim.motion[0] == (55., "Shutter1", -1.)
    assert sim.passes[0][1][0]['centering_tolerance_px'] == 10.
    assert all([result["group"] for result in verification] == ["near", "far"]
               for _, verification in sim.passes)
    assert any(record.get("proposal_kind") == "learned_prediction" for record in sim.controller._search_history)
    assert sim.saved[0]["converged"] and sim.accepted


@pytest.mark.parametrize("dark_at, target_steps", [
    (9., [20., 9., 20.]),
    (20., [20.]),
    (40., [20.]),
])
def test_source_stage_dark_frame_stops_before_mirror_probes(optical_simulation, dark_at, target_steps):
    sim = optical_simulation(dark_at=dark_at)
    assert sim.controller._search_progress["phase"] == "stopped_source_beam_unavailable"
    assert [p for _, role, p in sim.motion if role == DM] == target_steps
    assert not any(source <= dark_at and role in (*M1, *M2) for source, role, _ in sim.motion)
    assert not sim.saved and not sim.accepted
    stopped_stage = sim.controller._source_alignment_stages[-1]
    assert stopped_stage["status"] == "beam_unavailable"
    if dark_at == 9.:
        assert stopped_stage["restored_pct"] == sim.positions[DM] == 20.
        assert stopped_stage["recovered"]


def test_coarse20_uses10px_then_requires_fresh_strict_dm9_checks(optical_simulation):
    steps = []
    def prepare(c):
        def optimize(_group, _pair, stage, _cycle, step, *_args):
            steps.append((stage, step))
            return {'bounded_coarse_probe': True}
        c._optimise_group = optimize
        def verify(pairs, _config):
            dm = c._fresh_position_and_state(c._device_for_role(DM))[0]
            c._verified_mirror_pose = c._stationary_alignment_mirrors()
            return [dict(group=group, point=pair[-1], diaphragm=i,
                         centering_passed=(4. if dm==20. else .2)<=_config['centering_tolerance_px'],
                         centering_worst_px=4. if dm==20. else .2, ellipticity_passed=True)
                    for i, (group, pair) in enumerate(pairs, 1)]
        c._verify_search_pairs = verify
    sim = optical_simulation(on_ready=prepare, configuration={'max_cycles': 1, 'step_schedule':[15.,8.,3.]})
    aligned = [s for s in sim.controller._source_alignment_stages if s.get('purpose')=='alignment']
    assert [(s['target_pct'],s['status'])for s in aligned] == [
        (20.,'verified'),(9.,'verified'),(9.,'verified'),(9.,'verified')]
    assert sim.saved[0]['converged'] and sim.accepted
    assert sim.saved[0]['search_config']['step_schedule'] == [15.,8.,3.]
    assert sim.saved[0]['final_effective_config']['step_schedule'] == [3.]
    assert sim.saved[0]['search_config']['centering_tolerance_px'] == .65
    assert steps == [(name, step) for name, step in
                     [('coarse_check',15.),('capture',15.),('medium',8.),('sensitive',3.)]
                     for _ in range(2)]


@pytest.mark.parametrize('mode', ['source_staged', 'capture_staged'])
def test_large_m2_correction_rechecks_d1_before_a_second_m2_correction(optical_simulation, mode):
    trace = []
    def prepare(c):
        if mode == 'capture_staged':
            c.devices[D1].move_axis_abs(100.)
            c.devices[DM].move_axis_abs(9.)
        serial = [0]
        move_pair = c._move_pair
        def move(devices, target, config):
            group = 'near' if devices[0].role == M1[0] else 'far'
            trace.append(('move', group, tuple(target)))
            return move_pair(devices, target, config)
        c._move_pair = move
        def image_pair(pair, config):
            assert config['centre_model'] == 'gaussian_2d'
            x1 = c._fresh_position_and_state(c._device_for_role(M1[0]))[0]
            x2 = c._fresh_position_and_state(c._device_for_role(M2[0]))[0]
            near = pair[-1] in ('point1', 'point2', 'point3')
            residual = [12.-x1+x2 if near else 20.-x2, 0.]
            serial[0] += 1
            trace.append(('pair', 'near' if near else 'far', x1, x2, residual[0]))
            c._last_beam_shape = {
                'residual_px': residual, 'centering_error_px': abs(residual[0]),
                'aperture_geometry_usable': True, 'aperture_pair_checked': True,
                'response_context': c._learned_response_context(pair),
                'measurement_frame_ids': [f'{serial[0]}-{i}' for i in range(6)],
                'ellipticity_error_pct': 0., 'roundness_error_pct': 0.,
            }
        c._measure_aperture_cycle = image_pair
    sim = optical_simulation(on_ready=prepare, configuration={
        'mode': mode, 'fast_alignment': True, 'alignment_objective': 'centering',
        'centering_strategy': 'learned_response', 'centre_model': 'gaussian_2d', 'centering_tolerance_px': 10.,
        'max_cycles': 1, 'step_schedule': [15.,8.,3.], 'response_probe_step': 10.,
    })
    far_move = next(i for i, item in enumerate(trace) if item[:2] == ('move', 'far'))
    peer_read = next(item for item in trace[far_move+1:] if item[:2] == ('pair', 'near'))
    assert peer_read[2:] == (10., 10., 12.)  # M2 moved the previously good D1 outside10px.
    assert [item for item in trace if item[:2] == ('move', 'far')] == [('move', 'far', (10.,0.))]
    rechecks = [check for result in sim.controller._search_progress['results']
                for check in result.get('coupled_rechecks', [])]
    far_result = next(check for check in rechecks if check['after_group'] == 'far')
    assert far_result['yield_to'] == 'near'
    assert not sim.saved[0]['converged'] and not sim.accepted


def test_fast_capture_points_use_one_cap_and_preliminary_clearance_per_stage_at_dm9(optical_simulation):
    steps = []
    def prepare(c):
        c.devices[D1].move_axis_abs(100.)
        c.devices[DM].move_axis_abs(9.)
        def optimize(group, pair, stage, cycle, step, config, origins):
            steps.append((stage, group, pair[-1], step, config['_allow_aperture_clearance']))
            return {'bounded_probe': True}
        c._optimise_group = optimize
        def verify(pairs, config):
            c._verified_mirror_pose = c._stationary_alignment_mirrors()
            return [dict(group=group, point=pair[-1], centering_passed=True,
                         centering_worst_px=.2, ellipticity_passed=True, capture_target_reached=True)
                    for group, pair in pairs]
        c._verify_search_pairs = verify
    sim = optical_simulation(on_ready=prepare, configuration={
        'mode': 'capture_staged', 'fast_alignment': True, 'alignment_objective': 'centering',
        'centering_strategy': 'learned_response', 'centre_model': 'gaussian_2d',
        'max_cycles': 1, 'step_schedule': [3., 1., .5],
    })
    assert steps == [
        ('capture','near','point1',3.,True), ('capture','far','point4',3.,True),
        ('medium','near','point2',1.,True), ('medium','far','point5',1.,True),
        ('sensitive','near','point3',.5,False), ('sensitive','far','point6',.5,False),
    ]
    assert [value for _,role,value in sim.motion if role == DM] == [9.]
    assert sim.saved[0]['converged'] and sim.accepted
    assert sim.saved[0]['search_config']['step_schedule'] == [3.,1.,.5]


def test_symmetry_peer_guard_cannot_ratchet_worse_within_noise(monkeypatch,optical_simulation):
    decisions=[]
    def prepare(c):
        config=c._normalise_search_config(dict(mode='sensitive',alignment_objective='centering',
            centering_strategy='learned_response',shape_metric='elliptical_intensity',adaptive_learning=False))
        c._capture_stage_active=True
        c._coarse_aperture_specs={'point6':dict(role=D2,closed=7.5,open=50.,target_reached=True)}
        c._learned_response_context=lambda _:'fixed-test-context'
        c._assert_learned_context_unchanged=lambda _:None
        values=iter([12.,12.15,12.30])
        c._verify_centering_pair=lambda *_:dict(centering_passed=True,symmetry_valid=True,
            symmetry_error_pct=next(values),symmetry_pulse_scatter_pct=.1)
        def search(_measure,_restore,start,_bounds,_parameters,**kwargs):
            shape=dict(centering_error_px=.1,residual_px=[.1,0.],ellipticity_error_pct=0.,roundness_error_pct=0.,
                       measured_mirror_pose=c._stationary_alignment_mirrors())
            record=dict(measurements=[shape],objective_metric='symmetry_error_pct',proposal_kind='symmetry_probe')
            decisions.extend(kwargs['after_improvement'](record) for _ in range(3))
            return SearchResult(tuple(start),10.,1,'max_evaluations',()),dict(measurements=[shape],measurement_count=1,
                response_model={'usable':False},local_recalibrations=0,symmetry_status='max_evaluations',tested_step_native=1.,
                context_id='fixed-test-context')
        monkeypatch.setitem(DS_LaserPointing._optimise_centering_group.__globals__,'symmetry_refinement_search',search)
        c._optimise_group('near',('point1','point3'),'sensitive',1,1.,config,{})
        c._automatic_search_worker=lambda _:None
    optical_simulation(on_ready=prepare)
    assert decisions==[True,True,False]


def test_optical_return_failure_does_not_trigger_a_controller_restore_retry(monkeypatch,optical_simulation):
    moves=[]
    def prepare(c):
        config=c._normalise_search_config(dict(mode='sensitive',alignment_objective='centering',
            centering_strategy='learned_response',shape_metric='elliptical_intensity',adaptive_learning=False))
        c._learned_response_context=lambda _:'fixed-test-context'
        c._move_pair=lambda *_:moves.append('unexpected restore')
        def failed(*_args,**_kwargs):
            raise OpticalReturnUnconfirmed('counter returned; optical return unconfirmed')
        monkeypatch.setitem(DS_LaserPointing._optimise_centering_group.__globals__,'symmetry_refinement_search',failed)
        with pytest.raises(OpticalReturnUnconfirmed):
            c._optimise_group('near',('point1','point3'),'sensitive',1,1.,config,{})
        c._automatic_search_worker=lambda _:None
    optical_simulation(on_ready=prepare)
    assert moves==[]
