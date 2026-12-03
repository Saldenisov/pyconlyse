"""Fake-device integration of optional learned alignment; never opens Tango."""
import importlib
from threading import Event, Lock
from types import SimpleNamespace

import numpy as np
import pytest

from DeviceServers.control.laser_pointing.aperture_geometry import aperture_image_residual
from DeviceServers.control.laser_pointing.beam_metrics import beam_contour_symmetry
from DeviceServers.control.laser_pointing.DS_LaserPointing import DS_LaserPointing
from DeviceServers.control.laser_pointing.learned_response import ApertureResidualUnidentified, InvalidBeamMeasurement


def settings(**values):
    return DS_LaserPointing._normalise_search_config({
        "alignment_objective": "centering", "centering_strategy": "learned_response",
        "mode": "capture_staged", "adaptive_learning": False,
        "aperture_sweep_enabled": False, "samples": 3, "step_schedule": [10.],
        "centering_tolerance_px": .15, "centering_minimum_improvement_px": .01,
        **values,
    })


@pytest.mark.parametrize('number, d1, d2', [
    (1, 10., 100.), (2, 6.5, 100.), (3, 5., 100.),
    (4, 100., 15.), (5, 100., 10.), (6, 100., 7.5),
])
def test_manual_numbered_point_honours_registered_dm_and_irises_after_source_search(number, d1, d2):
    c = object.__new__(DS_LaserPointing)
    point = f'point{number}'
    rule = {'MainLaserDiaphragm1': 9., 'CrimpingDiaphragm1': d1, 'CrimpingDiaphragm2': d2}
    c.controller_rules = {point: dict(rule)}
    c.ds_dict = {role: role for role in rule}
    c._active_point, c._search_progress = '', {}
    c._raise_if_cancelled = lambda: None
    c._command_route_flippers = lambda *_args, **_kwargs: None
    c._device_for_role = lambda role: role
    c._fresh_point_optics_lifecycle = lambda _device: {'ready': True}
    moves = []
    c._move_single_axis = lambda role, target, _config: moves.append((role, target))
    c.error = lambda message: pytest.fail(message)
    config = {'mode': 'source_staged', 'position_tolerance': .05}
    c._point_application_worker(point, config)
    assert dict(moves) == rule
    assert c._active_point == point and c._search_progress['phase'] == 'manual_point_complete'
    assert c.controller_rules[point] == rule and '_manual_point_application' not in config


def test_manual_dm_target_comes_from_registered_rule_and_automatic_source_still_preserves_dm():
    c = object.__new__(DS_LaserPointing)
    c.controller_rules = {'point1': {'MainLaserDiaphragm1': 17., 'CrimpingDiaphragm1': 10.,
                                   'CrimpingDiaphragm2': 100.}}
    c.ds_dict = {role: role for role in c.controller_rules['point1']}
    c._active_point, c._search_progress = '', {}
    c._raise_if_cancelled = lambda: None
    c._command_route_flippers = lambda *_args, **_kwargs: None
    c._device_for_role = lambda role: role
    c._fresh_point_optics_lifecycle = lambda _device: {'ready': True}
    moves = []
    c._move_single_axis = lambda role, target, _config: moves.append((role, target))
    c.error = lambda message: pytest.fail(message)
    config = {'mode': 'source_staged', 'position_tolerance': .05}
    c._point_application_worker('point1', config)
    assert ('MainLaserDiaphragm1', 17.) in moves
    moves.clear()
    c._apply_point('point1', config)
    assert moves == [('CrimpingDiaphragm1', 100.), ('CrimpingDiaphragm2', 100.)]


def test_source_feedback_forces_gaussian_even_with_stale_radial_configuration():
    config = DS_LaserPointing._normalise_search_config({'mode': 'source_staged', 'centre_model': 'gaussian_radial'})
    assert config['centre_model'] == 'gaussian_2d'


@pytest.mark.parametrize('devices', [
    {'Camera':'ordinary-camera','TranslationStage1':'fake-delay'},
    {'Camera':'manip/camera/cam2_v0'},
])
def test_cam2_symmetry_capability_and_explicit_opt_in_reject_before_worker_or_motion(devices):
    c=object.__new__(DS_LaserPointing)
    c.ds_dict=devices
    assert c.elliptical_symmetry_alignment_supported() is False
    c._search_config=settings()
    original=c._search_config
    c._search_is_running=lambda:False
    c._point_application_is_running=lambda:False
    c._alignment_pending_reference={}
    c._search_lock=Lock()
    c._search_thread=None
    c.cgc=False
    errors=[]
    c.error=errors.append
    with pytest.raises(ValueError,match='unsupported for Cam2/translation'):
        c.write_automatic_search_config({**original,'shape_metric':'elliptical_intensity'})
    assert c._search_config is original
    assert c.start_automatic_search('{"shape_metric":"elliptical_intensity"}') == -1
    assert 'unsupported for Cam2/translation' in errors[-1]
    assert c._search_thread is None and c.cgc is False


@pytest.mark.parametrize('values', [
    {'centering_strategy': 'unknown'},
    {'alignment_objective': 'roundness'},
    {'mode': 'not-a-sequence'},
    {'response_probe_step': 0},
    {'response_probe_step': True},
    {'response_maximum_condition': float('nan')},
])
def test_learned_strategy_is_explicit_and_rejects_unidentified_configuration(values):
    with pytest.raises(ValueError):
        settings(**values)
    assert DS_LaserPointing._normalise_search_config({})['centering_strategy'] == 'pattern'


def test_only_diagnostic_100_percent_move_uses_existing_full_open_tolerance():
    c = object.__new__(DS_LaserPointing)
    c._raise_if_cancelled = lambda: None
    axis = SimpleNamespace(position=99.742)
    axis.move_axis_abs = lambda _target: 0
    c._fresh_position_and_state = lambda _axis: (axis.position, 'ON')
    cfg = settings()
    c._move_diagnostic_aperture(axis, 100., cfg)
    assert cfg['position_tolerance'] == .05
    with pytest.raises(RuntimeError, match='motor stopped'):
        c._move_single_axis(axis, 100., cfg)  # A mirror never gets that iris-only allowance.
    axis.position = 49.742
    with pytest.raises(RuntimeError, match='motor stopped'):
        c._move_diagnostic_aperture(axis, 50., cfg)


@pytest.mark.parametrize('fast, packed_symmetry', [(False,False),(True,False),(True,True)])
def test_every_cycle_has_a_fresh_open_reference_and_signed_raw_image_residual(fast,packed_symmetry):
    c = object.__new__(DS_LaserPointing)
    c.controller_rules = {'point1': {'CrimpingDiaphragm1': 10.}, 'point3': {'CrimpingDiaphragm1': 5.}}
    c.ds_dict = {'Camera': 'fake-camera', 'CrimpingDiaphragm1': 'fake-iris'}
    c._active_point, c._search_context_id = 'point3', 'fixed-camera-source'
    c._capture_stage_active = fast
    c._coarse_aperture_specs = {'point3': dict(role='CrimpingDiaphragm1', closed=5., open=50.)} if fast else {}
    c._search_stop, c._search_progress = Event(), {}
    c._raise_if_cancelled = lambda: None
    c._device_for_role = lambda role: role
    iris, serial, moves = [5.], [0], []
    def move(role, value, _cfg):
        moves.append((role, value))
        iris[0] = value
    c._move_single_axis = move
    yy, xx = np.indices((151, 151))
    opened = 210. * np.exp(-((xx-75.)**2 + (yy-75.)**2)/(2.*15.**2))
    closed = opened * (((xx-87.)**2 + (yy-70.)**2) < 23.**2)
    if packed_symmetry:
        closed = 210.*np.exp(-((xx-78.5)**2+(yy-72.5)**2)/(2.*15.**2))
    def measure(_point, _cfg):
        serial[0] += 1
        frame = opened if iris[0] >= 50 else closed
        if packed_symmetry:
            raw = [np.vstack([frame*gain]*3).astype(np.float32) for gain in (.997,1.,1.003)]
            c._last_profile_frames = raw
            c._last_profile_image = np.median(np.stack(raw),axis=0)
        else:
            c._last_profile_image = frame.copy()
        c._last_profile_frame_ids = [f'{serial[0]}-{i}' for i in range(3)]
        c._last_beam_shape = beam_contour_symmetry([c._last_profile_image], 5., include_preview=True,
                                                  width=151,height=151)
        return c._last_beam_shape['shape_centroid']
    c._measure_point = measure
    c._measure_aperture_cycle(('point1', 'point3'), settings(aperture_sweep_enabled=True, fast_alignment=fast,
        shape_metric='elliptical_intensity' if packed_symmetry else 'none'))
    shape = c._last_beam_shape
    assert ('CrimpingDiaphragm1', 50. if fast else 100.) in moves
    assert all(value != 10 for _role, value in moves)
    assert shape['aperture_geometry_usable']
    assert shape['centering_method'] == 'same_pose_open_closed_gaussian_peaks'
    assert shape['residual_px'][0] > 2 and shape['residual_px'][1] < -1
    assert len(set(shape['measurement_frame_ids'])) == (6 if fast else 9)
    assert [value for _role, value in moves] == [50. if fast else 100., 5.]
    assert shape['centering_error_px'] == pytest.approx(np.linalg.norm(shape['residual_px']))
    assert shape['response_context'] == c._learned_response_context(('point1', 'point3'))
    assert iris[0] == 5.
    if packed_symmetry:
        assert c._last_profile_image.shape==(453,151)
        assert shape['intensity_symmetry']['valid']
        assert np.isfinite(shape['symmetry_error_pct']) and shape['symmetry_noise_measurements']==3
        assert shape['intensity_symmetry']['centre']==shape['gaussian_closed_centre_px']
        assert 'diagnostics' not in shape['intensity_symmetry'] # Full image matrices are not native history.


def test_search_bounds_fall_back_to_position_attribute_when_important_parameters_fail():
    class Motor:
        @property
        def important_parameters(self):
            raise RuntimeError('preset_positions is None')
        def get_attribute_config(self, name):
            assert name == 'position'
            return SimpleNamespace(min_value='-300', max_value='300')
    assert DS_LaserPointing._search_bounds([Motor()], [298.375], 10) == [(288.375, 300.)]
    with pytest.raises(ValueError, match='outside its limits'):
        DS_LaserPointing._search_bounds([Motor()], [301.], 10)


def test_search_bounds_never_ignore_unknown_or_nonfinite_motor_limits():
    motor = SimpleNamespace(important_parameters=[float('nan'), 300])
    with pytest.raises(ValueError, match='limits are unavailable'):
        DS_LaserPointing._search_bounds([motor], [298.375], 10)


def test_controller_predicts_from_image_geometry_while_preserving_existing_limits_and_reference_rules():
    c = object.__new__(DS_LaserPointing)
    c.pid_groups = {'near': ('point1', 'point3')}
    c.groups = {'Actuators 1': ('x', 'y')}
    c.ds_dict = {'Camera': 'fake'}
    c._active_point, c._search_started_at = 'point3', None
    c._search_stop, c._search_progress, c._search_history = Event(), {}, []
    c._search_stage_bests = {('sensitive', 'near'): {'position': (99.,99.), 'score': 0.}}
    c._raise_if_cancelled = lambda: None
    c._device_for_role = lambda role: role
    position = np.zeros(2)
    c._fresh_position_and_state = lambda role: (float(position[0 if role == 'x' else 1]), 'ON')
    c._search_bounds = lambda *_: [(-12., 12.), (-12., 12.)]
    moves, serial = [], [0]
    def move(_devices, target, _cfg):
        assert all(-12 <= value <= 12 for value in target)
        position[:] = target
        moves.append(tuple(target))
    c._move_pair = move
    c._learned_response_context = lambda _pair: 'image-calibration-context'
    c._assert_learned_context_unchanged = lambda _:None
    yy, xx = np.indices((161, 161))
    matrix, target = np.array([[1.6,.4],[-.3,1.8]]), np.array([5.,-4.])
    def measure(_pair, _cfg):
        serial[0] += 1
        centre = np.array([80.,80.]) + matrix @ (position-target)
        opened = 210.*np.exp(-((xx-centre[0])**2+(yy-centre[1])**2)/(2.*14.**2))
        closed = opened * (((xx-80.)**2+(yy-80.)**2) < 21.**2)
        geometry = aperture_image_residual([opened],[closed],5., centre_model='gaussian_2d')
        c._last_beam_shape = {
            'residual_px':geometry['residual_px'], 'aperture_geometry_usable':geometry['geometry_usable'],
            'response_context':'image-calibration-context', 'centering_error_px':geometry['residual_norm_px'],
            'measurement_frame_ids':[f'{serial[0]}-{i}' for i in range(3)],
            'aperture_pair_checked':True, 'ellipticity_error_pct':25., 'roundness_error_pct':25.,
        }
    c._measure_aperture_cycle = measure
    c._read_beam_shape = lambda: c._last_beam_shape
    result = c._optimise_group('near',('point1','point3'),'sensitive',1,10.,settings(max_evaluations=20),{})
    assert result['strategy'] == 'learned_response'
    assert result['quality']['centering_passed']
    assert not result['quality']['ellipticity_passed']
    assert result['best_position'] == pytest.approx(target, abs=.2)
    assert any(item.get('proposal_kind') == 'learned_prediction' for item in c._search_history)
    assert all(item['delta_px'] == item['residual_px'] and len(item['delta_px']) == 2
               for item in c._search_history)
    assert c._search_history[0]['delta_px'] != c._search_history[0]['actuator_position']
    assert max(np.linalg.norm(np.subtract(a,b)) for a,b in zip(moves,moves[1:])) <= 10.000001
    assert not any(99. in move for move in moves)


@pytest.mark.parametrize('mode, stages, shape_metric', [
    ('medium', [('medium', ('point2','point5'), 5., True)], 'none'),
    ('sensitive', [('sensitive', ('point3','point6'), 2., False)], 'none'),
    ('staged', [('medium', ('point2','point5'), 5., True), ('sensitive', ('point3','point6'), 2., False)], 'none'),
    ('capture_staged', [('capture', ('point1','point4'), 10., True),
                        ('medium', ('point2','point5'), 5., True), ('sensitive', ('point3','point6'), 2., False)], 'none'),
    ('sensitive', [('sensitive', ('point3','point6'), 2., False)], 'elliptical_intensity'),
])
def test_public_start_inherited_learned_config_runs_only_selected_gaussian_point_stages(monkeypatch, mode, stages, shape_metric):
    class InlineThread:
        def __init__(self, target, args, **kwargs):
            self.target, self.args = target, args
        def start(self):
            self.target(*self.args)
        def is_alive(self):
            return False
    monkeypatch.setitem(DS_LaserPointing.start_automatic_search.__globals__, 'Thread', InlineThread)
    c = object.__new__(DS_LaserPointing)
    roles = ('ActuatorX1','ActuatorY1','ActuatorX2','ActuatorY2')
    c.pid_groups = {'near': ('point1','point3'), 'far': ('point4','point6')}
    c.groups = {'Actuators 1': roles[:2], 'Actuators 2': roles[2:]}
    c.controller_rules = {f'point{i}': {'MainLaserDiaphragm1':9., 'CrimpingDiaphragm1':d1,
                                      'CrimpingDiaphragm2':d2, 'Shutter1':-1.}
                          for i,(d1,d2) in enumerate([(10,100),(6.5,100),(5,100),
                                                     (100,15),(100,10),(100,7.5)],1)}
    c.ds_dict = {role:role for role in ('Camera','MainLaserDiaphragm1','CrimpingDiaphragm1',
                                      'CrimpingDiaphragm2','Shutter1',*roles)}
    c.devices = {role:SimpleNamespace(role=role) for role in c.ds_dict}
    c.devices['Camera'] = SimpleNamespace(width=97,height=97,offsetX=0,offsetY=0,
        exposure_time=1000.,gain=0.,center_gravity_threshold=8.,isgrabbing=True)
    c._fresh_position_and_state = lambda device: (9. if device.role=='MainLaserDiaphragm1' else 0., 'ON')
    c._search_config = settings(fast_alignment=True, step_schedule=[10.,5.,2.], shape_metric=shape_metric)
    c._search_lock, c._search_stop, c._search_pause = Lock(), Event(), Event()
    c._alignment_pending_reference, c._alignment_reference_history = {}, []
    c._active_point = ''
    monkeypatch.setattr(DS_LaserPointing, 'device_name', property(lambda _self:'offline-point-sequences'))
    c._search_is_running = lambda: False
    c._point_application_is_running = lambda: False
    c._prepare_search_axes = lambda _:None
    c._prepare_source_aperture = lambda _:None
    c._raise_if_cancelled = lambda:None
    c._record_alignment_event = lambda *_args,**_kwargs:None
    c.error = lambda message:pytest.fail(message)
    c.warn = lambda *_:None
    c._capture_alignment_state = lambda:{'actuators':{r:{'position':0.,'state':'ON'} for r in roles},'optics':{}}
    c._apply_point = lambda point,_config:setattr(c,'_active_point',point)
    def prepare(group, pair, config, stage):
        point = pair[-1]
        role = 'CrimpingDiaphragm1' if group=='near' else 'CrimpingDiaphragm2'
        target = c.controller_rules[point][role]
        c._coarse_aperture_specs[point] = dict(role=role,closed=target,open=50.,nominal=target,target_reached=True)
    c._prepare_capture_interval = prepare
    observed = []
    def optimize(group, pair, stage, cycle, step, config, origins):
        assert c._capture_stage_active and c._learned_context_baseline['source_position']==9.
        assert c._learned_response_context(pair)
        c._assert_learned_context_unchanged(config)
        assert config['fast_alignment'] and config['centre_model']=='gaussian_2d'
        observed.append((stage,pair[-1],step,config['_allow_aperture_clearance']))
        return {'selected_point':pair[-1], 'score_metric':'symmetry_error_pct' if shape_metric!='none' else 'centering_error_px'}
    c._optimise_group = optimize
    def verify(pairs, config):
        c._verified_mirror_pose = c._stationary_alignment_mirrors()
        return [dict(group=group,point=pair[-1],centering_passed=True,centering_worst_px=.1,
                     ellipticity_passed=True,capture_target_reached=True) for group,pair in pairs]
    c._verify_search_pairs = verify
    saved, accepted = [], []
    c._store_pending_reference = saved.append
    c._accept_pending_alignment_reference = lambda value:accepted.append(value) or 1
    assert c.start_automatic_search('{"mode":"'+mode+'"}') == 0
    assert observed == [(stage,point,cap,clearance) for stage,points,cap,clearance in stages for point in points]
    assert saved[0]['search_config']['mode']==mode
    if shape_metric!='none':
        assert not saved[0]['converged'] and not accepted
        assert saved[0]['centering_verified'] and saved[0]['symmetry_result_requires_review']
    else:
        assert saved[0]['converged'] and accepted
    assert tuple(item['point'] for item in saved[0]['verification']) == stages[-1][1]


def test_worker_reports_visible_but_unidentified_clipping_separately_from_lost_beam():
    c = object.__new__(DS_LaserPointing)
    c.ds_dict = {'Camera':'camera', 'MainLaserDiaphragm1':'source'}
    c.devices = {'camera':SimpleNamespace(isgrabbing=True)}
    c.controller_rules = {'point1':{},'point3':{}}
    c._search_stop, c._search_pause = Event(), Event()
    c._search_progress, c._search_history, c._search_initial_state = {}, [], {}
    c._search_session_id = 'software-only-visible-beam'
    c._prepare_search_axes = lambda _:None
    c._validate_camera_verified_roles = lambda *_:None
    c._capture_alignment_state = lambda:{'actuators':{},'optics':{}}
    c._prepare_source_aperture = lambda _:None
    c._fresh_camera_values = lambda *_:{'width':151,'height':151}
    c._fresh_position_and_state = lambda _:(15.,'ON')
    c._device_for_role = lambda _:'source'
    c._point_stages = lambda _:[('capture',[('near',('point1','point1'))])]
    c._apply_point = lambda *_:None
    c._prepare_capture_interval = lambda *_:None
    c._raise_if_cancelled = lambda:None
    def unidentified(*_):
        raise ApertureResidualUnidentified('beam is visible; the wide iris does not clip it')
    c._optimise_group = unidentified
    c._record_alignment_event = lambda *_args,**_kw:None
    c.warn = lambda *_:None
    c.error = lambda error:pytest.fail(error)
    c._automatic_search_worker(settings())
    assert c._search_progress['phase'] == 'geometry_not_identifiable'
    assert c._search_progress['beam_visible'] is True
    assert 'laser not visible' not in c._search_status
    assert 'disconnected' not in c._search_status


@pytest.mark.parametrize('change', ['width','gain','source','waveplate'])
def test_actual_environment_changes_invalidate_learning_before_another_probe(change):
    c = object.__new__(DS_LaserPointing)
    c.ds_dict = {'Camera':'fake-camera','MainLaserDiaphragm1':'source','HalfWavePlate1':'plate'}
    c.devices = {'fake-camera':object()}
    profile = {'width':256,'height':256,'offsetX':272,'offsetY':384,
               'exposure_time':80000.,'gain':0.,'center_gravity_threshold':10}
    positions = {'source':15.,'plate':100.}
    c._fresh_camera_values = lambda *_:dict(profile)
    c._device_for_role = lambda role:c.ds_dict[role]
    c._fresh_position_and_state = lambda device:(positions[device],'ON')
    cfg = settings()
    c._learned_context_baseline = c._current_response_environment(cfg)
    c._assert_learned_context_unchanged(cfg)
    if change in ('width','gain'):
        profile[change] += 1
    elif change == 'source':
        positions['source'] = 20.
    else:
        positions['plate'] = 80.
    with pytest.raises(InvalidBeamMeasurement, match='changed'):
        c._assert_learned_context_unchanged(cfg)


def test_old_point3_roundness_step_does_not_limit_the_learned_strategy_but_hard_caps_do():
    c = object.__new__(DS_LaserPointing)
    c.ds_dict = {'Camera':'manip/V0/Cam1_V0'}
    old_key = c._adaptive_model_key('near','point3')
    c._adaptive_search_model = {old_key:{'safe_step':.125}}
    c._search_context_id = 'verified-source-roi-learned-residual'
    c._capture_stage_active = True
    c._coarse_aperture_specs = {'point3':{'closed':5.}}
    cfg = settings(adaptive_learning=True)
    assert c._adaptive_model_key('near','point3') != old_key
    assert c._adaptive_step_limit('near','point3',10.,cfg) == 10.
    cfg['point_step_limits'] = {'point3':.25}
    assert c._adaptive_step_limit('near','point3',10.,cfg) == .25
    assert c._adaptive_search_model[old_key] == {'safe_step':.125}
