from datetime import timezone
import importlib.util
from pathlib import Path
import sys
from types import SimpleNamespace

import numpy as np
import pytest

from DeviceServers.control.laser_pointing.alignment_journal import AlignmentJournal, shadow_prediction
from DeviceServers.control.laser_pointing.DS_LaserPointing import DS_LaserPointing


SCRIPT = Path(__file__).resolve().parents[4] / 'bin/diagnostics/review_alignment_journal.py'
spec = importlib.util.spec_from_file_location('review_alignment_journal', SCRIPT)
review_module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(review_module)

JACOBIAN = np.array([[2., .5], [-.4, 1.5]])


def event(day, session, end, context='cam1-p5'):
    sample = dict(start=[0., 0.], end=end, residual_change_px=(JACOBIAN @ end).tolist(), noise_px=.03)
    return dict(event_type='response_sample', recorded_at_utc=f'2026-11-{day}T10:00:00+00:00',
        session_id=session, controller='LP1', camera='Cam1', context_id=context, sample=sample,
        observation=dict(proposal_kind='calibration_probe', confirmed=False),
        prediction_input=dict(position=[0., 0.], residual_px=[2., 2.], bounds=[[-2., 2.], [-2., 2.]],
            maximum_step=2., observed_sample=sample))


def test_durable_forecast_uses_local_independent_samples_and_checks_executed_move(tmp_path):
    path = tmp_path / 'history.sqlite3'
    journal = AlignmentJournal(path)
    for session, end in [('a', [1., 0.]), ('a', [0., 1.]), ('b', [-1., 0.]), ('b', [0., -1.])]:
        journal.append(event(21, session, end))
    journal.append(event(22, 'current', [1., 0.]))
    journal.append(event(21, 'other', [1., 0.], 'cam2-far'))

    samples = AlignmentJournal(path).prior_samples('cam1-p5', 'current')
    assert {row['session_id'] for row in samples} == {'a', 'b'}
    new = event(22, 'current', [1., 0.])
    forecast = shadow_prediction(samples, new['context_id'], **new['prediction_input'])
    assert forecast['status'] == 'forecast'
    assert forecast['model']['jacobian_px_per_motor_unit'] == pytest.approx(JACOBIAN)
    assert np.linalg.norm(forecast['target']) <= 2. + 1.e-12
    assert forecast['executed_move_check']['prediction_error_px'] < 1.e-12
    assert not forecast['executed_move_check']['historical_response_mismatch']
    inputs = {**new['prediction_input'], 'observed_sample': {
        **new['sample'], 'residual_change_px': [-2., .4]}}
    assert shadow_prediction(samples, 'cam1-p5', **inputs)['executed_move_check']['historical_response_mismatch']
    assert shadow_prediction(samples, 'cam2-far', **new['prediction_input'])['status'] == 'insufficient_history'


def test_replay_never_trains_on_more_data_from_the_test_day():
    history = [event(21, session, end) for session, end in (
        ('a', [1., 0.]), ('a', [0., 1.]), ('b', [-1., 0.]), ('b', [0., -1.]))]
    same_day = review_module.review([*history, event(21, 'c', [.4, .2])], timezone.utc)
    assert same_day[0]['evaluated_forecasts'] == 0
    next_day = review_module.review([*history, event(22, 'c', [.4, .2])], timezone.utc)
    assert next_day[1]['evaluated_forecasts'] == 1
    assert next_day[1]['median_forecast_error_px'] < 1.e-12


@pytest.mark.parametrize('failure', [False, True])
def test_failed_and_successful_manual_moves_are_recorded_once(tmp_path, monkeypatch, failure):
    controller = object.__new__(DS_LaserPointing)
    controller._alignment_journal = AlignmentJournal(tmp_path / 'history.sqlite3')
    controller._alignment_journal_error = ''
    controller._active_point = 'point5'
    controller.ds_dict = {'Camera': 'Cam1'}
    controller.get_name = lambda: 'LP1'
    controller._capture_alignment_state = lambda: {'optics': {'D2': {'position': 10.}}}
    camera = SimpleNamespace(set_source=lambda _: None, set_timeout_millis=lambda _: None)
    tango = sys.modules['tango']
    monkeypatch.setattr(tango, 'DeviceProxy', lambda _: camera)
    monkeypatch.setattr(tango, 'DevSource', SimpleNamespace(DEV='DEV'), raising=False)
    frames = iter(('before', 'fence', 'after'))

    def capture(_camera, excluded_frames=()):
        frame_id = next(frames)
        if frame_id == 'after':
            assert excluded_frames == ('before', 'fence')
        return {'valid': True, 'frame_id': frame_id}

    controller._manual_image_evidence = capture
    controller._interruptible_sleep = lambda _: None
    move_calls = []
    controller._fresh_position_and_state = lambda _: (4. if move_calls and not failure else 1., 'ON')

    def move(device, target, _config):
        move_calls.append((device, target))
        if failure:
            raise RuntimeError('axis stopped before target')

    controller._move_single_axis = move
    config = {'camera_frame_wait_s': .25}
    if failure:
        with pytest.raises(RuntimeError, match='stopped before target'):
            controller._move_and_record_manual_axis('X2', 'ActuatorX2', 4., config)
    else:
        controller._move_and_record_manual_axis('X2', 'ActuatorX2', 4., config)
    assert move_calls == [('X2', 4.)]
    row, = review_module.journal_events(controller._alignment_journal.path)
    assert row['initial_readback'] == [1., 'ON']
    assert row['final_readback'] == ([1., 'ON'] if failure else [4., 'ON'])
    assert row['outcome'] == ('failed' if failure else 'completed')
    if not failure:
        assert row['after']['image']['frame_id'] == 'after'
