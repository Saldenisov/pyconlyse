"""Deterministic software plants, camera geometry and failure-path replay."""
from threading import Event

import numpy as np
import pytest

from DeviceServers.control.laser_pointing.aperture_geometry import (
    aperture_image_residual, ApertureGeometryUnavailable,
)
from DeviceServers.control.laser_pointing.learned_response import (
    InvalidBeamMeasurement, LearnedSearchCancelled, ResponseParameters,
    ApertureResidualUnidentified,
    fit_response, learned_response_search, verified_gaussian_clearance,
    symmetry_refinement_search, OpticalReturnUnconfirmed,
)


class Plant:
    def __init__(self, response, *, noise=0., visible=lambda at: True):
        self.response, self.noise, self.visible = response, noise, visible
        self.position = (0., 0.)
        self.reads = 0
        self.moves, self.restores = [], []

    def measure(self, at):
        at = tuple(at)
        self.position = at
        self.moves.append(at)
        self.reads += 1
        if not self.visible(at):
            raise InvalidBeamMeasurement('beam left the field of view')
        residual = np.asarray(self.response(np.asarray(at)), dtype=float)
        if self.noise:
            residual += self.noise * ((self.reads - 1) % 3 - 1)
        return {'residual_px': residual.tolist(), 'aperture_geometry_usable': True,
                'motor_position_native_units': list(at),
                'response_context': 'same-source-roi-and-aperture',
                'measurement_frame_ids': [f'{self.reads}-{i}' for i in range(3)],
                'centering_error_px': float(np.linalg.norm(residual)),
                'ellipticity_error_pct': 25.}

    def restore(self, at):
        self.position = tuple(at)
        self.restores.append(tuple(at))

    def run(self, **settings):
        bounds = settings.pop('bounds', [(-20., 20.), (-20., 20.)])
        return learned_response_search(self.measure, self.restore, (0., 0.), bounds,
            ResponseParameters(**settings), context_id='same-source-roi-and-aperture')


def test_cross_coupled_response_predicts_a_large_native_unit_correction_from_pixel_errors():
    jacobian = np.array([[2., .3], [.4, 3.]])
    target = np.array([8., -6.])
    plant = Plant(lambda at: jacobian @ (at - target), noise=.005)
    result, evidence = plant.run(tolerance_px=.05)
    assert result.converged
    assert result.best_position == pytest.approx(target, abs=.03)
    predicted = [d for d in evidence['decisions'] if d.get('proposal_kind') == 'learned_prediction']
    assert predicted and any(np.linalg.norm(d['prediction']['delta_motor_units']) > 5 for d in predicted)
    np.testing.assert_allclose(evidence['response_model']['jacobian_px_per_motor_unit'], jacobian, atol=.03)
    assert result.evaluations <= 6
    assert plant.position == result.best_position


def test_low_rank_response_cannot_authorize_an_inverse_model_move():
    matrix = np.array([[2., 4.], [1., 2.]])
    plant = Plant(lambda at: matrix @ (at - np.array([5., 5.])))
    result, evidence = plant.run()
    assert result.reason == 'response_is_ill_conditioned'
    assert not result.converged
    assert not any(d.get('proposal_kind') == 'learned_prediction' for d in evidence['decisions'])
    assert plant.position == result.best_position


def test_noise_larger_than_calibration_response_prevents_a_predicted_move():
    plant = Plant(lambda at: .05 * (at - np.array([20., 20.])), noise=1.)
    result, evidence = plant.run(maximum_step=4., tolerance_px=.01)
    assert result.reason == 'calibration_below_measurement_noise'
    assert not result.converged
    assert result.best_position == (0., 0.)
    assert not any(d.get('proposal_kind') == 'learned_prediction' for d in evidence['decisions'])


@pytest.mark.parametrize('unresponsive_residual', [0., 8.])
def test_weak_first_axis_does_not_block_confirmed_second_axis_improvement(unresponsive_residual):
    plant = Plant(lambda at: np.array([unresponsive_residual, 2. - at[1]]))
    result, evidence = plant.run(maximum_step=2., tolerance_px=.01, minimum_improvement_px=.001)
    probes = [d for d in evidence['decisions'] if d.get('proposal_kind') == 'calibration_probe']
    assert [d['position'] for d in probes[:3]] == [(1., 0.), (2., 0.), (0., 1.)]
    assert any(d['confirmed'] and d['position'] == (0., 1.) for d in probes)
    assert result.best_position == pytest.approx((0., 2.))
    assert plant.position == result.best_position
    assert result.best_score == pytest.approx(unresponsive_residual)
    assert result.converged == (unresponsive_residual == 0.)
    assert not evidence['response_model'].get('usable')
    assert not any(d.get('proposal_kind') == 'learned_prediction' for d in evidence['decisions'])
    if unresponsive_residual:
        assert result.reason == 'calibration_axis_unidentified'
        assert result.evaluations < 16
        assert (1., 1.) in [d['position'] for d in probes]  # Weakness was rechecked after confirmed movement.


def test_both_flat_axes_are_tested_with_fresh_initial_probes_then_stop():
    plant = Plant(lambda at: np.array([10., 5.]))
    result, evidence = plant.run(probe_step=2., maximum_step=4., tolerance_px=.01)
    probes = [d for d in evidence['decisions'] if d.get('proposal_kind') == 'calibration_probe']
    assert [d['position'] for d in probes] == [(2., 0.), (4., 0.), (0., 2.), (0., 4.)]
    assert result.reason == 'calibration_below_measurement_noise'
    assert result.evaluations == 5
    assert not result.converged
    assert not evidence['calibration_observations']
    assert plant.position == result.best_position == (0., 0.)


def test_nonlinear_overshoot_is_rejected_then_backtracked_and_relearned():
    plant = Plant(lambda at: [at[0] + .15 * at[0]**3 - 8., at[1] - 2.])
    result, evidence = plant.run(maximum_step=8., max_evaluations=28, tolerance_px=.08, minimum_improvement_px=.005)
    predictions = [d for d in evidence['decisions'] if d.get('proposal_kind') == 'learned_prediction']
    assert any(not d['confirmed'] and d.get('actual_gain_px', 0.) < 0 for d in predictions)
    assert any(d['confirmed'] for d in predictions)
    assert result.converged
    assert abs(plant.response(np.asarray(result.best_position))[0]) <= .08
    assert plant.position == result.best_position


def test_lost_beam_is_never_scored_as_an_improvement_and_returns_to_confirmed_pose():
    plant = Plant(lambda at: at - [8., 0.], visible=lambda at: abs(at[0]) <= 4.)
    result, evidence = plant.run(max_evaluations=14)
    assert not result.converged
    rejected = [d for d in evidence['decisions'] if d.get('candidate_visible') is False]
    assert rejected and all(not d['confirmed'] for d in rejected)
    assert abs(result.best_position[0]) <= 4
    assert plant.position == result.best_position
    assert plant.restores


def test_hardware_bounds_and_dynamic_step_limit_apply_to_every_model_move():
    plant = Plant(lambda at: np.array([[2., 1.], [-.5, 3.]]) @ (at - [7., -8.]))
    result, evidence = learned_response_search(
        plant.measure, plant.restore, (0., 0.), [(-2., 2.), (-2., 2.)],
        ResponseParameters(maximum_step=10., tolerance_px=.01),
        context_id='same-source-roi-and-aperture', step_limit=lambda: .5,
    )
    assert all(-2 <= x <= 2 and -2 <= y <= 2 for x, y in plant.moves + plant.restores)
    assert all(np.linalg.norm(d['prediction']['delta_motor_units']) <= .500001
               for d in evidence['decisions'] if d.get('prediction'))
    assert not result.converged


def test_duplicate_frame_transfers_cannot_calibrate_even_with_different_scores():
    plant = Plant(lambda at: at - [4., 5.])
    def stale(at):
        value = plant.measure(at)
        value['measurement_frame_ids'] = ['cached-a', 'cached-b', 'cached-c']
        return value
    with pytest.raises(InvalidBeamMeasurement, match='duplicate'):
        learned_response_search(stale, plant.restore, (0., 0.), [(-20., 20.)]*2,
                                context_id='same-source-roi-and-aperture')
    assert plant.position == (0., 0.)
    assert not any(at != (0., 0.) for at in plant.moves)


def test_cancellation_returns_to_confirmed_pose_without_starting_more_probes():
    plant = Plant(lambda at: at - [4., 5.])
    stop = Event()
    def measure(at):
        value = plant.measure(at)
        if plant.reads == 8:
            stop.set()
        return value
    with pytest.raises(LearnedSearchCancelled):
        learned_response_search(measure, plant.restore, (0., 0.), [(-20., 20.)]*2,
            context_id='same-source-roi-and-aperture', cancelled=stop.is_set)
    assert plant.position == (0., 0.)
    assert stop.is_set()


def test_reference_drift_does_not_become_a_learned_motor_slope():
    plant = Plant(lambda at: at - [5., 5.])
    returns = [0]
    previous = [None]
    def measure(at):
        if at == (0., 0.) and previous[0] not in (None, (0., 0.)):
            returns[0] += 1
        previous[0] = at
        value = plant.measure(at)
        value['residual_px'][0] += returns[0] * 2.
        return value
    result, evidence = learned_response_search(measure, plant.restore, (0., 0.), [(-20., 20.)]*2,
        context_id='same-source-roi-and-aperture')
    assert result.reason == 'reference_drift'
    assert not result.converged
    assert not evidence['calibration_observations']
    assert result.best_position == (0., 0.)


def gaussian_pair(offset=(12., -5.), radius=23., energy=.75):
    y, x = np.indices((151, 151))
    opened = 210. * np.exp(-((x - 75.)**2 + (y - 75.)**2) / (2.*15.**2))
    iris = ((x - 75. - offset[0])**2 + (y - 75. - offset[1])**2) <= radius**2
    return opened, opened * iris * energy


def test_cv_clipping_vector_has_a_sign_and_ignores_absolute_camera_translation():
    opened, closed = gaussian_pair()
    measured = aperture_image_residual([opened], [closed], 5.)
    assert measured['geometry_usable']
    assert measured['residual_px'][0] > 2 and measured['residual_px'][1] < -1
    shifted = aperture_image_residual([np.roll(opened, (9, -11), (0, 1))],
                                     [np.roll(closed, (9, -11), (0, 1))], 5.)
    np.testing.assert_allclose(shifted['residual_px'], measured['residual_px'], atol=.02)
    assert shifted['pulse_gain'] == pytest.approx(measured['pulse_gain'], rel=.01)


def test_uniform_pulse_energy_change_is_not_aperture_clipping_or_a_direction():
    opened, _ = gaussian_pair()
    measured = aperture_image_residual([opened], [opened * .6], 5.)
    assert not measured['geometry_usable']
    assert measured['reason'] == 'insufficient_clipping'
    assert measured['clipped_fraction'] < .01
    assert measured['pulse_gain'] == pytest.approx(.6, abs=.01)
    assert measured['residual_norm_px'] < .01


def test_symmetric_clipping_can_verify_zero_residual_without_penalizing_shape():
    opened, closed = gaussian_pair(offset=(0., 0.), radius=19.)
    result = aperture_image_residual([opened], [closed], 5.)
    assert result['geometry_usable']
    assert result['residual_norm_px'] < .01
    assert result['clipped_fraction'] > .1


def test_ambiguous_dark_saturated_and_camera_edge_images_are_rejected():
    opened, closed = gaussian_pair()
    with pytest.raises(ApertureGeometryUnavailable, match='transmitted'):
        aperture_image_residual([opened], [np.zeros_like(closed)], 5.)
    with pytest.raises(ApertureGeometryUnavailable, match='saturated'):
        aperture_image_residual([np.minimum(255., opened * 5)], [closed], 5.)
    edge = np.zeros_like(opened)
    edge[:, 55:] = opened[:, :-55]
    with pytest.raises(ApertureGeometryUnavailable, match='camera boundary'):
        aperture_image_residual([edge], [closed], 5.)


def test_response_fit_requires_two_independent_native_motor_directions():
    rows = [{'start': [0, 0], 'end': [x, 0], 'residual_change_px': [2*x, x], 'noise_px': .01}
            for x in [1, 2, 3]]
    result = fit_response(rows, [0, 0], 10)
    assert not result['usable'] and result['reason'] == 'motor_probes_are_rank_deficient'


def test_near_upper_limit_calibration_uses_achieved_1p625_not_requested_10_native_units():
    plant = Plant(lambda at: np.array([[2., .2], [0., 3.]]) @ (at - [299.75, 0.]))
    result, evidence = learned_response_search(plant.measure, plant.restore, (298.375, 0.),
        [(-300., 300.), (-20., 20.)], ResponseParameters(probe_step=10., tolerance_px=.01),
        context_id='same-source-roi-and-aperture')
    assert result.converged
    assert result.best_position == pytest.approx((299.75,0.),abs=.01)
    assert all(at[0] <= 300 for at in plant.moves)
    first = evidence['calibration_observations'][0]
    assert first['end'][0] - first['start'][0] == 1.625
    np.testing.assert_allclose(evidence['response_model']['jacobian_px_per_motor_unit'], [[2.,.2],[0.,3.]], atol=.001)


def test_low_signal_probe_growth_uses_full_opposite_displacement_near_upper_limit():
    plant = Plant(lambda at: np.array([10., 5.]))
    start = (298.375, -9.316)
    bounds = [(-300., 300.), (-300., 300.)]
    result, evidence = learned_response_search(plant.measure, plant.restore, start, bounds,
        ResponseParameters(maximum_step=2., tolerance_px=.01),
        context_id='same-source-roi-and-aperture')
    probes = [d for d in evidence['decisions'] if d.get('proposal_kind') == 'calibration_probe']
    np.testing.assert_allclose([d['position'] for d in probes], [
        (299.375, -9.316), (296.375, -9.316), (298.375, -8.316), (298.375, -7.316),
    ], rtol=0., atol=1.e-12)
    assert probes[1]['achieved_displacement'] == pytest.approx([-2., 0.])
    assert all(-300 <= x <= 300 and -300 <= y <= 300 for x, y in plant.moves + plant.restores)
    assert result.reason == 'calibration_below_measurement_noise'
    assert not evidence['calibration_observations']
    assert plant.position == start


def test_low_signal_probe_growth_stops_if_neither_direction_has_room():
    plant = Plant(lambda at: np.array([10., 5.]))
    result, evidence = plant.run(bounds=[(-1.5, 1.5), (-20., 20.)], tolerance_px=.01)
    probes = [d for d in evidence['decisions'] if d.get('proposal_kind') == 'calibration_probe']
    assert [d['position'] for d in probes] == [(1., 0.)]
    assert result.reason == 'calibration_growth_is_bound_limited'
    assert result.evaluations == 2
    assert set(plant.moves) == {(0., 0.), (1., 0.)}
    assert not evidence['calibration_observations']
    assert plant.position == result.best_position == (0., 0.)


def test_quantized_motor_readback_supplies_the_calibration_displacement():
    plant = Plant(lambda at: np.array([[2.,.5],[.3,3.]]) @ (at - [1.,-.5]))
    def quantized(at):
        achieved = np.round(np.asarray(at)*8.)/8.
        return plant.measure(tuple(achieved))
    result, evidence = learned_response_search(quantized, plant.restore, (0.,0.), [(-2.,2.)]*2,
        ResponseParameters(probe_step=.15, maximum_step=2., tolerance_px=.05, minimum_improvement_px=.005),
        context_id='same-source-roi-and-aperture')
    assert result.converged
    assert result.best_position == pytest.approx((1.,-.5),abs=.001)
    assert evidence['calibration_observations'][0]['end'][0] == .125
    np.testing.assert_allclose(evidence['response_model']['jacobian_px_per_motor_unit'],[[2.,.5],[.3,3.]],atol=.001)


def test_zero_available_axis_does_not_pretend_full_rank_calibration():
    plant = Plant(lambda at: at - [0.,5.])
    result, evidence = plant.run(bounds=[(0.,0.),(-10.,10.)])
    assert not result.converged
    assert result.reason == 'calibration_axis_is_bound_limited'
    assert not evidence['calibration_observations']
    assert not any(d.get('proposal_kind') == 'learned_prediction' for d in evidence['decisions'])


def test_a_visible_beam_without_clipping_is_unidentified_geometry_not_a_lost_beam():
    plant = Plant(lambda at: at - [4., 5.])
    def wide_iris(at):
        value = plant.measure(at)
        value['aperture_geometry_usable'] = False
        value['aperture_image_geometry'] = {'reason': 'insufficient_clipping'}
        return value
    with pytest.raises(ApertureResidualUnidentified, match='beam is visible.*insufficient_clipping'):
        learned_response_search(wide_iris, plant.restore, (0.,0.), [(-20.,20.)]*2,
                                context_id='same-source-roi-and-aperture')
    assert not any(at != (0.,0.) for at in plant.moves)
    assert plant.position == (0.,0.)


def test_changed_camera_source_or_aperture_context_cannot_supply_calibration():
    plant = Plant(lambda at: at - [4.,5.])
    def changed_context(at):
        value = plant.measure(at)
        if plant.reads > 3:
            value['response_context'] = 'different-roi-or-source'
        return value
    with pytest.raises(InvalidBeamMeasurement, match='context changed'):
        learned_response_search(changed_context, plant.restore, (0.,0.), [(-20.,20.)]*2,
                                context_id='same-source-roi-and-aperture')
    assert not any(at != (0.,0.) for at in plant.moves)


def test_nearly_parallel_motor_probes_do_not_authorize_an_unstable_inverse():
    rows = [
        {'start':[0,0], 'end':[1,1], 'residual_change_px':[2,3], 'noise_px':.03},
        {'start':[0,0], 'end':[1,1.00001], 'residual_change_px':[2,3.00001], 'noise_px':.03},
    ]
    model = fit_response(rows,[0,0],10.)
    assert not model['usable']
    assert model['reason'] == 'motor_probes_are_ill_conditioned'


def test_unachievable_fractional_prediction_is_a_motion_error_not_a_lost_beam():
    plant = Plant(lambda at: 2.*(at-[.13,.13]))
    requested = []
    def fractional_target(at):
        requested.append(at)
        achieved = np.round(np.asarray(at)/.2)*.2
        if np.max(np.abs(achieved-at)) > .05:
            plant.position = tuple(achieved)
            raise RuntimeError(f'motor stopped at {tuple(achieved)}, expected {at}; unachievable target')
        return plant.measure(tuple(achieved))
    with pytest.raises(RuntimeError, match='motor stopped.*expected.*unachievable target'):
        learned_response_search(fractional_target,plant.restore,(0.,0.),[(-20.,20.)]*2,
            ResponseParameters(tolerance_px=.01,minimum_improvement_px=.001),
            context_id='same-source-roi-and-aperture')
    assert any(0 < abs(at[0]) < .2 for at in requested)
    assert plant.position == (0.,0.)


def test_fast_mode_uses_one_fresh_pair_per_pose_and_a_bounded_damped_prediction():
    matrix = np.array([[2., .3], [.4, 3.]])
    plant = Plant(lambda at: matrix @ (at - [8., -6.]))
    result, evidence = plant.run(fast_mode=True, tolerance_px=.05)
    assert result.converged
    assert result.best_position == pytest.approx((8., -6.), abs=.03)
    assert plant.reads == result.evaluations == evidence['measurement_count'] <= 6
    assert len(set(plant.moves)) == plant.reads  # Restoring a rejected probe does not remeasure A.
    assert plant.moves.count((0., 0.)) == 1
    assert any(d['proposal_kind'] == 'learned_prediction' for d in evidence['decisions'])
    assert all(d['quality']['count'] == d['confirmation_samples'] == 1 for d in evidence['decisions'])
    assert all(d['quality']['scatter'] is None for d in evidence['decisions'])
    assert len(evidence['measurements']) == 1
    assert evidence['final_verification_required']
    assert not evidence['temporal_drift_checked']
    assert plant.position == result.best_position


def test_fast_flat_response_grows_10_to_15_then_checks_other_axis_without_aba():
    plant = Plant(lambda at: np.array([10., 5.]))
    result, evidence = plant.run(fast_mode=True, probe_step=10., maximum_step=15.,
                                 measurement_noise_px=.5, tolerance_px=.01)
    assert plant.moves == [(0., 0.), (10., 0.), (15., 0.), (0., 10.), (0., 15.)]
    assert plant.reads == result.evaluations == 5
    assert result.reason == 'calibration_below_measurement_noise'
    assert not evidence['calibration_observations']
    assert plant.position == result.best_position == (0., 0.)


@pytest.mark.parametrize('target', [10., 20.])
def test_fast_accepted_large_probe_yields_before_another_correction_when_peer_requires_it(target):
    plant = Plant(lambda at: np.array([target-at[0], 0.]))
    checks = []
    def peer_check(record):
        checks.append((record['proposal_kind'], tuple(plant.position), plant.reads))
        return False
    result, evidence = learned_response_search(plant.measure, plant.restore, (0., 0.), [(-30., 30.)]*2,
        ResponseParameters(fast_mode=True, probe_step=10., maximum_step=15.),
        context_id='same-source-roi-and-aperture', after_improvement=peer_check)
    assert plant.moves == [(0., 0.), (10., 0.)]
    assert checks == [('calibration_probe', (10., 0.), 2)]
    assert result.reason == 'peer_requires_correction' and evidence['yielded_to_peer']
    assert not result.converged  # Even a zero current-plane residual cannot hide a bad peer.
    assert result.best_position == plant.position == (10., 0.)


def test_fast_good_peer_keeps_the_current_response_model_and_allows_a_learned_prediction():
    plant = Plant(lambda at: np.array([[2., .3], [.4, 3.]]) @ (at-[8., -6.]))
    checks = []
    def peer_check(record):
        checks.append(record['proposal_kind'])
        return True
    result, evidence = learned_response_search(plant.measure, plant.restore, (0., 0.), [(-30., 30.)]*2,
        ResponseParameters(fast_mode=True, tolerance_px=.05),
        context_id='same-source-roi-and-aperture', after_improvement=peer_check)
    assert result.converged and plant.reads <= 6
    assert 'learned_prediction' in checks
    assert evidence['response_model']['usable'] and not evidence['yielded_to_peer']


def test_fast_growth_uses_opposite_room_and_respects_native_and_dynamic_step_limits():
    plant = Plant(lambda at: np.array([10., 5.]))
    result, evidence = learned_response_search(plant.measure, plant.restore, (298.375, -9.316),
        [(-300., 300.), (-300., 300.)],
        ResponseParameters(fast_mode=True, probe_step=10., maximum_step=15.),
        context_id='same-source-roi-and-aperture', step_limit=lambda: 12.)
    assert plant.moves[:3] == [(298.375, -9.316), (300., -9.316), (286.375, -9.316)]
    assert all(-300 <= x <= 300 and -300 <= y <= 300 for x, y in plant.moves + plant.restores)
    assert all(np.linalg.norm(d['achieved_displacement']) <= 12.000001
               for d in evidence['decisions'] if 'achieved_displacement' in d)
    assert result.reason == 'calibration_below_measurement_noise'
    assert plant.position == (298.375, -9.316)


@pytest.mark.parametrize('failure, error, message', [
    ('lost', InvalidBeamMeasurement, 'beam left'),
    ('uncertain', RuntimeError, 'native outcome UNKNOWN'),
    ('readback', InvalidBeamMeasurement, 'has not reached'),
    ('context', InvalidBeamMeasurement, 'context changed'),
    ('duplicate', InvalidBeamMeasurement, 'duplicate'),
])
def test_fast_invalid_or_uncertain_outcome_aborts_without_a_larger_retry(failure, error, message):
    plant = Plant(lambda at: at - [8., 6.])
    original_ids = []
    def measure(at):
        value = plant.measure(at)
        if plant.reads == 1:
            original_ids[:] = value['measurement_frame_ids']
            return value
        if failure == 'lost':
            raise InvalidBeamMeasurement('beam left the field of view')
        if failure == 'uncertain':
            raise RuntimeError('native outcome UNKNOWN')
        if failure == 'readback':
            value['motor_position_native_units'][0] += 1.
        if failure == 'context':
            value['response_context'] = 'different-camera'
        if failure == 'duplicate':
            value['measurement_frame_ids'] = list(original_ids)
        return value
    with pytest.raises(error, match=message):
        learned_response_search(measure, plant.restore, (0., 0.), [(-20., 20.)]*2,
            ResponseParameters(fast_mode=True, probe_step=10., maximum_step=15.),
            context_id='same-source-roi-and-aperture')
    assert plant.reads == 2
    assert plant.moves == [(0., 0.), (10., 0.)]
    assert plant.position == (0., 0.)


def test_fast_common_temporal_drift_cannot_identify_a_full_model_and_requires_caller_verification():
    plant = Plant(lambda at: np.array([10., 5.]))
    def drift(at):
        value = plant.measure(at)
        value['residual_px'][0] -= 1.5 * plant.reads
        return value
    result, evidence = learned_response_search(drift, plant.restore, (0., 0.), [(-20., 20.)]*2,
        ResponseParameters(fast_mode=True, tolerance_px=.01), context_id='same-source-roi-and-aperture')
    assert not result.converged
    assert result.reason == 'response_is_ill_conditioned'
    assert not evidence['response_model']['usable']
    assert not any(d['proposal_kind'] == 'learned_prediction' for d in evidence['decisions'])
    assert evidence['final_verification_required'] and not evidence['temporal_drift_checked']
    assert plant.reads == 3  # No hidden reference remeasurement is claimed as a drift check.


def test_fast_cancellation_restores_last_measured_best_without_further_measurements():
    plant = Plant(lambda at: at - [8., 6.])
    stop = Event()
    def measure(at):
        value = plant.measure(at)
        if plant.reads == 2:
            stop.set()
        return value
    with pytest.raises(LearnedSearchCancelled):
        learned_response_search(measure, plant.restore, (0., 0.), [(-20., 20.)]*2,
            ResponseParameters(fast_mode=True), context_id='same-source-roi-and-aperture', cancelled=stop.is_set)
    assert plant.reads == 2
    assert plant.position == (0., 0.)


@pytest.mark.parametrize('options', [{'fast_mode': 1}, {'allow_clearance': 1}, {'measurement_noise_px': 0.},
                                      {'measurement_noise_px': float('nan')}])
def test_fast_extra_configuration_is_explicit_and_finite(options):
    with pytest.raises(ValueError):
        ResponseParameters(**options).validate()
    assert not ResponseParameters().fast_mode
    assert not ResponseParameters().allow_clearance


def unidentified_gaussian(value, reason='insufficient_clipping', valid=True):
    value['aperture_geometry_usable'] = False
    value['aperture_image_geometry'] = {
        'reason': reason, 'centre_model': 'gaussian_2d',
        'normalized_transmission': 1.,
        'gaussian_fits': {'open': {'valid': valid}, 'closed': {'valid': valid}},
    }
    return value


def test_opted_fast_clear_aperture_passes_without_probes_or_a_calibration_claim():
    plant = Plant(lambda at: np.array([.2, .1]))
    def measure(at):
        return unidentified_gaussian(plant.measure(at))
    result, evidence = learned_response_search(measure, plant.restore, (0., 0.), [(-20., 20.)]*2,
        ResponseParameters(fast_mode=True, allow_clearance=True), context_id='same-source-roi-and-aperture')
    assert result.converged and result.evaluations == plant.reads == 1
    assert plant.moves == [(0., 0.)]
    assert evidence['aperture_clearance_passed']
    assert evidence['aperture_clearance_criterion'] == 'valid_gaussian_within_tolerance_without_identified_clipping'
    assert evidence['decisions'][0]['aperture_clearance_passed']
    assert not evidence['measurements'][0]['aperture_geometry_usable']
    assert not evidence['response_model']['usable'] and not evidence['calibration_observations']
    assert evidence['final_verification_required']


@pytest.mark.parametrize('fast_mode, allow_clearance', [(True, False), (False, True)])
def test_clearance_never_bypasses_strict_default_or_slow_geometry_checks(fast_mode, allow_clearance):
    plant = Plant(lambda at: np.array([.2, .1]))
    with pytest.raises(ApertureResidualUnidentified, match='insufficient_clipping'):
        learned_response_search(lambda at: unidentified_gaussian(plant.measure(at)), plant.restore,
            (0., 0.), [(-20., 20.)]*2,
            ResponseParameters(fast_mode=fast_mode, allow_clearance=allow_clearance),
            context_id='same-source-roi-and-aperture')
    assert plant.reads == 1 and plant.position == (0., 0.)


@pytest.mark.parametrize('vector, reason, valid', [
    ([2., 0.], 'insufficient_clipping', True),
    ([.2, .1], 'insufficient_transmission', True),
    ([.2, .1], 'insufficient_clipping', False),
])
def test_clearance_rejects_large_residual_low_transmission_or_invalid_gaussian(vector, reason, valid):
    plant = Plant(lambda at: np.array(vector))
    with pytest.raises(ApertureResidualUnidentified):
        learned_response_search(lambda at: unidentified_gaussian(plant.measure(at), reason, valid), plant.restore,
            (0., 0.), [(-20., 20.)]*2, ResponseParameters(fast_mode=True, allow_clearance=True),
            context_id='same-source-roi-and-aperture')
    assert plant.reads == 1 and plant.position == (0., 0.)


@pytest.mark.parametrize('transmission', [.1, None, float('nan')])
def test_clearance_does_not_hide_low_or_unknown_transmission_behind_insufficient_clipping(transmission):
    plant = Plant(lambda at: np.array([.2, .1]))
    def measure(at):
        value = unidentified_gaussian(plant.measure(at))
        value['aperture_image_geometry']['normalized_transmission'] = transmission
        return value
    with pytest.raises(ApertureResidualUnidentified):
        learned_response_search(measure, plant.restore, (0., 0.), [(-20., 20.)]*2,
            ResponseParameters(fast_mode=True, allow_clearance=True), context_id='same-source-roi-and-aperture')
    assert plant.reads == 1 and plant.position == (0., 0.)


@pytest.mark.parametrize('failure', ['context', 'readback', 'duplicate', 'nonfinite'])
def test_clearance_preserves_context_native_position_and_frame_guards(failure):
    plant = Plant(lambda at: np.array([.2, .1]))
    def measure(at):
        value = unidentified_gaussian(plant.measure(at))
        if failure == 'context':
            value['response_context'] = 'different-camera'
        elif failure == 'readback':
            value['motor_position_native_units'][0] = 2.
        elif failure == 'duplicate':
            value['measurement_frame_ids'] = ['same']*3
        else:
            value['residual_px'][0] = float('nan')
        return value
    with pytest.raises(InvalidBeamMeasurement):
        learned_response_search(measure, plant.restore, (0., 0.), [(-20., 20.)]*2,
            ResponseParameters(fast_mode=True, allow_clearance=True), context_id='same-source-roi-and-aperture')
    assert plant.reads == 1 and plant.position == (0., 0.)


@pytest.mark.parametrize('baseline', [1.2, 10.])
def test_clearance_trial_can_pass_without_entering_a_jacobian_secant(baseline):
    plant = Plant(lambda at: np.array([baseline if at[0] == 0 else .9, 0.]))
    def measure(at):
        value = plant.measure(at)
        return unidentified_gaussian(value) if plant.reads > 1 else value
    result, evidence = learned_response_search(measure, plant.restore, (0., 0.), [(-20., 20.)]*2,
        ResponseParameters(fast_mode=True, allow_clearance=True, measurement_noise_px=.5),
        context_id='same-source-roi-and-aperture')
    assert result.converged and plant.reads == 2
    assert result.best_position == plant.position == (1., 0.)
    assert evidence['aperture_clearance_passed'] and evidence['final_verification_required']
    assert not evidence['calibration_observations']
    assert not evidence['decisions'][-1]['informative_response']


def test_public_clearance_predicate_checks_exact_tolerance_boundary_without_mutation():
    value = unidentified_gaussian({'residual_px': [.6, .8]})
    before = repr(value)
    assert verified_gaussian_clearance(value, 1.)
    assert not verified_gaussian_clearance(value, .999)
    assert repr(value) == before


def test_public_clearance_predicate_rejects_nonfinite_or_incomplete_inputs():
    value = unidentified_gaussian({'residual_px': [.2, .1]})
    assert not verified_gaussian_clearance(value, float('nan'))
    assert not verified_gaussian_clearance(value, -1.)
    assert not verified_gaussian_clearance(None, 1.)
    assert not verified_gaussian_clearance({'residual_px': [.2, .1]}, 1.)
    value['residual_px'][0] = float('nan')
    assert not verified_gaussian_clearance(value, 1.)


def unidentified_universal_profile(value, open_kind='smooth', closed_kind='smooth'):
    value = unidentified_gaussian(value)
    value['aperture_image_geometry'].update(
        centre_model='gaussian_radial',
        profile_fits={name: {'valid': True, 'method': 'radial_profile', 'estimator_version': 'radial-v1',
                             'profile_kind': kind}
                      for name, kind in (('open', open_kind), ('closed', closed_kind))})
    return value


@pytest.mark.parametrize('open_kind, closed_kind', [
    ('smooth', 'smooth'), ('smooth', 'oscillatory'), ('oscillatory', 'smooth'),
])
def test_universal_profile_clearance_accepts_smooth_and_oscillatory_profiles_without_probes(open_kind, closed_kind):
    plant = Plant(lambda at: np.array([.2, .1]))
    def measure(at):
        return unidentified_universal_profile(plant.measure(at), open_kind, closed_kind)
    result, evidence = learned_response_search(measure, plant.restore, (0., 0.), [(-20., 20.)]*2,
        ResponseParameters(fast_mode=True, allow_clearance=True), context_id='same-source-roi-and-aperture')
    assert result.converged and plant.reads == 1 and plant.moves == [(0., 0.)]
    assert evidence['aperture_clearance_passed'] and evidence['final_verification_required']
    assert evidence['aperture_clearance_criterion'] == 'valid_radial_profile_within_tolerance_without_identified_clipping'
    assert not evidence['measurements'][0]['aperture_geometry_usable']
    assert not evidence['calibration_observations'] and not evidence['response_model']['usable']


@pytest.mark.parametrize('version', [None, '', ' ', 'radial-v2'])
def test_universal_clearance_requires_the_same_nonempty_estimator_version(version):
    value = unidentified_universal_profile({'residual_px': [.2, .1]})
    value['aperture_image_geometry']['profile_fits']['closed']['estimator_version'] = version
    assert not verified_gaussian_clearance(value, 1.)


@pytest.mark.parametrize('failure', ['invalid_profile', 'wrong_method', 'missing_profiles', 'low_transmission'])
def test_universal_clearance_never_uses_gaussian_seed_instead_of_valid_profile_fits(failure):
    value = unidentified_universal_profile({'residual_px': [.2, .1]})
    geometry = value['aperture_image_geometry']
    if failure == 'invalid_profile':
        geometry['profile_fits']['closed']['valid'] = False
    elif failure == 'wrong_method':
        geometry['profile_fits']['closed']['method'] = 'gaussian_2d'
    elif failure == 'missing_profiles':
        del geometry['profile_fits']
    else:
        geometry['normalized_transmission'] = .1
    assert all(fit['valid'] for fit in geometry['gaussian_fits'].values())
    assert not verified_gaussian_clearance(value, 1.)


class SymmetryPlant(Plant):
    def measure(self, at):
        value = super().measure(at)
        centre = (100.+2.*np.asarray(at)).tolist()
        value['aperture_image_geometry'] = {'gaussian_fits': {
            name:{'valid':True,'centre':list(centre)} for name in ('open','closed')}}
        value.update(intensity_symmetry={'valid':True,'centre':list(centre),
            'symmetry_error_pct':float((at[0]-5.)**2+at[1]**2), 'opposite_asymmetry_pct':2.},
            symmetry_pulse_scatter_pct=.01,symmetry_noise_measurements=3)
        return value


def symmetry_run(plant, **kwargs):
    return symmetry_refinement_search(plant.measure,plant.restore,(0.,0.),[(-15.,15.)]*2,
        ResponseParameters(fast_mode=True,probe_step=5.,maximum_step=5.,max_evaluations=6,tolerance_px=3.),
        context_id='same-source-roi-and-aperture',**kwargs)


def test_symmetry_improvement_retains_gaussian_guard_and_never_claims_universal_convergence():
    plant = SymmetryPlant(lambda at:np.array([.1,.1]))
    result,evidence = symmetry_run(plant)
    assert result.best_position == (5.,0.) and result.best_score == 0.
    assert not result.converged and evidence['final_verification_required']
    assert evidence['measurement_count'] <= 6 and plant.position == result.best_position
    assert any(d['decision_reason']=='local_symmetry_improvement' for d in evidence['decisions'])


def test_shape_improvement_cannot_mask_bad_gaussian_centre_and_reports_both_metrics():
    plant = SymmetryPlant(lambda at:np.array([10.,0.]))
    observed = []
    result,evidence = symmetry_run(plant,on_observation=observed.append)
    assert result.reason == 'centre_guard_unmet'
    assert plant.moves == [(0.,0.)] and plant.restores == []
    assert observed[0]['decision_reason']=='centre_guard_unmet'
    assert observed[0]['measurements'][0]['residual_px'] == [10.,0.]
    assert observed[0]['symmetry_error_pct']==25.


def test_shape_candidate_with_worse_invalid_centre_is_rejected_despite_better_intensity():
    plant = SymmetryPlant(lambda at:np.array([.1 if at[0]==0 else 10.,0.]))
    result,evidence = symmetry_run(plant)
    assert result.best_position == (0.,0.)
    assert any(d['decision_reason']=='centre_guard_rejected' for d in evidence['decisions'])
    assert not any(d['confirmed'] and d['proposal_kind']=='symmetry_probe' for d in evidence['decisions'])


def test_shape_peer_veto_returns_optically_verified_baseline_without_accepting_lower_scalar():
    plant = SymmetryPlant(lambda at:np.array([.1,.1]))
    def peer(record):
        return record['proposal_kind']=='symmetry_baseline'
    result,evidence = symmetry_run(plant,after_improvement=peer)
    assert result.reason=='peer_requires_correction' and result.best_position==(0.,0.)
    assert plant.restores==[(0.,0.)] and plant.reads==3
    assert any(d['decision_reason']=='peer_guard_rejected' and not d['confirmed'] for d in evidence['decisions'])


def test_counter_return_without_optical_return_stops_after_one_attempt():
    plant = SymmetryPlant(lambda at:np.array([.1,.1]))
    original = plant.measure
    def measure(at):
        value = original(at)
        value['intensity_symmetry']['symmetry_error_pct']=25. # Reject firstprobe.
        if plant.reads>1 and tuple(at)==(0.,0.):
            for fit in value['aperture_image_geometry']['gaussian_fits'].values():
                fit['centre'][0]+=10.
            value['intensity_symmetry']['centre'][0]+=10.
        return value
    with pytest.raises(OpticalReturnUnconfirmed,match='Counter returned'):
        symmetry_refinement_search(measure,plant.restore,(0.,0.),[(-15.,15.)]*2,
            ResponseParameters(fast_mode=True,probe_step=5.,maximum_step=5.,max_evaluations=6,tolerance_px=3.),
            context_id='same-source-roi-and-aperture')
    assert plant.restores==[(0.,0.)] and plant.reads==3
    assert plant.moves==[(0.,0.),(5.,0.),(0.,0.)]


def test_zero_optical_response_is_not_reported_as_a_symmetry_minimum():
    plant = SymmetryPlant(lambda at:np.array([.1,.1]))
    original = plant.measure
    def frozen(at):
        value=original(at)
        for fit in value['aperture_image_geometry']['gaussian_fits'].values():
            fit['centre']=[100.,100.]
        value['intensity_symmetry'].update(centre=[100.,100.],symmetry_error_pct=25.)
        return value
    result,evidence=symmetry_refinement_search(frozen,plant.restore,(0.,0.),[(-15.,15.)]*2,
        ResponseParameters(fast_mode=True,probe_step=5.,maximum_step=5.,max_evaluations=6,tolerance_px=3.),
        context_id='same-source-roi-and-aperture')
    assert result.reason=='no_optical_response' and not result.converged
    assert evidence['measurement_count']==5 and len(plant.restores)==2
