"""Noise-checked local image-response learning for two mirror coordinates.

All motion and acquisition are callbacks. The model learns pixels per native
motor unit from measured secants. An inverse model never grants motion outside
caller bounds or the caller's current maximum displacement.
"""
from dataclasses import dataclass, replace
from math import isfinite

import numpy as np

from .alignment_quality import confirm_improvement, score_summary
from .automatic_search import SearchObservation, SearchResult


class InvalidBeamMeasurement(ValueError):
    """A frame transfer did not identify a usable, independent aperture image."""


class ApertureResidualUnidentified(InvalidBeamMeasurement):
    """A beam is visible, but its aperture-centering vector is not identifiable."""


class LearnedSearchCancelled(RuntimeError):
    pass


class OpticalReturnUnconfirmed(RuntimeError):
    """Native coordinates returned, but the previously measured image did not."""


def verified_gaussian_clearance(value, tolerance_px):
    """Check only the preliminary optical clearance criterion, without mutation.

    Callers must separately verify fresh frames, camera/source context and native
    motion. Clearance does not identify a clipping residual for calibration.
    """
    if not isinstance(value, dict) or value.get('aperture_geometry_usable'):
        return False
    geometry = value.get('aperture_image_geometry')
    if not isinstance(geometry, dict):
        return False
    centre_model = geometry.get('centre_model')
    if centre_model not in ('gaussian_2d', 'gaussian_radial'):
        return False
    fits = geometry.get('profile_fits' if centre_model == 'gaussian_radial' else 'gaussian_fits')
    if not isinstance(fits, dict):
        return False
    if not all(isinstance(fits.get(name), dict) and fits[name].get('valid') is True
               for name in ('open', 'closed')):
        return False
    if centre_model == 'gaussian_radial':
        version = fits['open'].get('estimator_version')
        if (not isinstance(version, str) or not version.strip()
                or any(fit.get('method') != 'radial_profile' or fit.get('estimator_version') != version
                       for fit in (fits['open'], fits['closed']))):
            return False
    try:
        vector = np.asarray(value.get('residual_px'), dtype=float)
        tolerance = float(tolerance_px)
        transmission = float(geometry.get('normalized_transmission', float('nan')))
    except (TypeError, ValueError, OverflowError):
        return False
    return bool(isfinite(tolerance) and tolerance >= 0
                and vector.shape == (2,) and np.isfinite(vector).all()
                and geometry.get('reason') == 'insufficient_clipping'
                and isfinite(transmission) and transmission >= .15
                and np.linalg.norm(vector) <= tolerance)


@dataclass(frozen=True)
class ResponseParameters:
    probe_step: float = 1.
    minimum_probe_step: float = .125
    maximum_step: float = 10.
    tolerance_px: float = 1.
    minimum_improvement_px: float = .1
    noise_multiplier: float = 2.
    repetitions: int = 3
    max_evaluations: int = 16
    maximum_condition: float = 50.
    position_tolerance: float = .05
    fast_mode: bool = False
    measurement_noise_px: float = .03
    allow_clearance: bool = False

    def validate(self):
        for key in ('probe_step', 'minimum_probe_step', 'maximum_step', 'maximum_condition', 'position_tolerance',
                    'measurement_noise_px'):
            value = float(getattr(self, key))
            if not isfinite(value) or value <= 0:
                raise ValueError(f'{key} must be positive and finite')
        for key in ('tolerance_px', 'minimum_improvement_px', 'noise_multiplier'):
            value = float(getattr(self, key))
            if not isfinite(value) or value < 0:
                raise ValueError(f'{key} must be finite and non-negative')
        if self.minimum_probe_step > self.maximum_step:
            raise ValueError('minimum probe step exceeds maximum step')
        if isinstance(self.repetitions, bool) or not 3 <= self.repetitions <= 5:
            raise ValueError('three to five independent measurements are required')
        if int(self.repetitions) != self.repetitions:
            raise ValueError('measurement repetitions must be an integer')
        if isinstance(self.max_evaluations, bool) or int(self.max_evaluations) != self.max_evaluations or self.max_evaluations < 1:
            raise ValueError('max_evaluations must be a positive integer')
        if not isinstance(self.fast_mode, bool):
            raise ValueError('fast_mode must be a boolean')
        if not isinstance(self.allow_clearance, bool):
            raise ValueError('allow_clearance must be a boolean')


def fit_response(observations, centre, radius, maximum_condition=50.):
    """Fit a local 2×2 Jacobian with rank and measurement-noise checks."""
    centre = np.asarray(centre, dtype=float)
    rows = [row for row in observations
            if max(np.linalg.norm(np.asarray(row[key]) - centre) for key in ('start', 'end')) <= radius]
    if len(rows) < 2:
        return {'usable': False, 'reason': 'two_independent_motor_directions_required', 'samples': len(rows)}
    x = np.asarray([np.subtract(r['end'], r['start']) for r in rows], dtype=float)
    y = np.asarray([r['residual_change_px'] for r in rows], dtype=float)
    noise = np.asarray([max(.03, float(r['noise_px'])) for r in rows], dtype=float)
    a = x / noise[:, None]
    b = y / noise[:, None]
    if np.linalg.matrix_rank(a) < 2:
        return {'usable': False, 'reason': 'motor_probes_are_rank_deficient', 'samples': len(rows)}
    if np.linalg.cond(a) > maximum_condition:
        return {'usable': False, 'reason': 'motor_probes_are_ill_conditioned', 'samples': len(rows)}
    coefficients = np.linalg.lstsq(a, b, rcond=None)[0]
    jacobian = coefficients.T
    singular = np.linalg.svd(jacobian, compute_uv=False)
    inverse_information = np.linalg.inv(a.T @ a)
    fit_noise = float(np.sqrt(np.mean((a @ coefficients - b) ** 2)))
    covariance = inverse_information * max(1., fit_noise ** 2)
    coefficient_uncertainty = float(np.sqrt(np.max(np.diag(covariance))))
    condition = float(singular[0] / singular[-1]) if singular[-1] > 0 else float('inf')
    usable = bool(isfinite(condition) and condition <= maximum_condition
                  and singular[-1] > 3. * coefficient_uncertainty)
    return {
        'usable': usable,
        'reason': ('identified_local_response' if usable else
                   'response_is_ill_conditioned' if condition > maximum_condition else 'response_below_calibration_noise'),
        'samples': len(rows), 'jacobian_px_per_motor_unit': jacobian.tolist(),
        'condition': condition, 'coefficient_uncertainty_px_per_unit': coefficient_uncertainty,
        'parameter_covariance': covariance.tolist(),
    }


def learned_response_search(measure_at, restore, start, bounds, parameters=None, *,
                            context_id, cancelled=lambda: False,
                            on_observation=lambda record: None, step_limit=None, after_improvement=None):
    """Learn bounded corrections, then remeasure every proposed improvement.

    Each calibration is bracketed A→B→A. Accepted predictions additionally
    revisit B. Drift, duplicate frames, low-rank response and lost beam cannot
    supply a trusted model. ``restore`` must support one bounded return even
    when cancellation is set; it must propagate failed/uncertain motion.
    Explicit fast mode instead uses one fresh pair per pose and delegates final
    verification to the caller; it cannot bracket temporal drift.
    """
    p = parameters or ResponseParameters()
    p.validate()
    position = np.asarray(start, dtype=float)
    limits = np.asarray(bounds, dtype=float)
    if position.shape != (2,) or limits.shape != (2, 2) or not np.isfinite(position).all() or not np.isfinite(limits).all():
        raise ValueError('two finite motor positions and two finite bounds are required')
    if np.any(limits[:, 0] > limits[:, 1]) or np.any(position < limits[:, 0]) or np.any(position > limits[:, 1]):
        raise ValueError('initial motor position must be inside supplied bounds')
    if not isinstance(context_id, str) or not context_id:
        raise ValueError('an explicit camera/source/aperture context is required')
    if p.fast_mode:
        return _fast_response_search(measure_at, restore, position, limits, p, context_id,
                                     cancelled, on_observation, step_limit, after_improvement)

    best_position = position.copy()
    best = None
    seen_frames = set()
    measurements_count = evaluations = 0
    observations, decisions, history = [], [], []
    model = {'usable': False, 'reason': 'not_calibrated'}
    probe = min(p.probe_step, p.maximum_step)
    trust = p.maximum_step
    calibration_axis = 0
    calibration_sign = 1.
    weak_calibration_axes = set()
    calibration_failures = drift_failures = recalibrations = 0
    reason = 'max_evaluations'

    def checkpoint():
        if cancelled():
            raise LearnedSearchCancelled('learned-response search cancelled')

    def allowed_step():
        value = p.maximum_step if step_limit is None else min(p.maximum_step, float(step_limit()))
        if not isfinite(value) or value <= 0:
            raise ValueError('step limit must remain positive and finite')
        return value

    def repeated(at):
        nonlocal measurements_count
        values, vectors, positions = [], [], []
        for _ in range(p.repetitions):
            checkpoint()
            value = dict(measure_at(tuple(float(v) for v in at)))
            measurements_count += 1
            residual = np.asarray(value.get('residual_px'), dtype=float)
            if residual.shape != (2,) or not np.isfinite(residual).all():
                raise InvalidBeamMeasurement('signed aperture geometry is unavailable')
            if not value.get('aperture_geometry_usable'):
                detail = value.get('aperture_image_geometry', {}).get('reason', 'unidentified_clipping')
                raise ApertureResidualUnidentified(f'beam is visible, but aperture geometry is not identifiable: {detail}')
            if value.get('response_context') != context_id:
                raise InvalidBeamMeasurement('camera/source/aperture context changed')
            achieved = np.asarray(value.get('motor_position_native_units'), dtype=float)
            if achieved.shape != (2,) or not np.isfinite(achieved).all():
                raise InvalidBeamMeasurement('actual motor readback is required for response calibration')
            if np.any(achieved < limits[:, 0]) or np.any(achieved > limits[:, 1]):
                raise InvalidBeamMeasurement('actual motor position is outside supplied bounds')
            if np.max(np.abs(achieved - at)) > p.position_tolerance:
                raise InvalidBeamMeasurement('motor readback has not reached the requested bounded position')
            frame_ids = value.get('measurement_frame_ids')
            if not isinstance(frame_ids, list) or len(frame_ids) < 3 or any(not isinstance(v, str) or not v for v in frame_ids):
                raise InvalidBeamMeasurement('independent camera frame identities are required')
            if len(set(frame_ids)) != len(frame_ids) or seen_frames.intersection(frame_ids):
                raise InvalidBeamMeasurement('duplicate camera frames cannot calibrate or confirm a correction')
            seen_frames.update(frame_ids)
            value['centering_error_px'] = float(np.linalg.norm(residual))
            vectors.append(residual)
            positions.append(achieved)
            values.append(value)
        vectors = np.asarray(vectors)
        median = np.median(vectors, axis=0)
        noise = 1.4826 * float(np.median(np.linalg.norm(vectors - median, axis=1)))
        if np.max(np.ptp(positions, axis=0)) > p.position_tolerance:
            raise InvalidBeamMeasurement('motor readback changed during repeated image measurements')
        return {'measurements': values, 'vector': median, 'noise': noise,
                'position': np.median(positions, axis=0),
                'scores': [v['centering_error_px'] for v in values]}

    def announce(at, pack, **decision):
        record = {'position': tuple(float(v) for v in at),
                  'quality': score_summary(pack['scores']), 'measurements': pack['measurements'], **decision}
        decisions.append({k: v for k, v in record.items() if k != 'measurements'})
        on_observation(record)

    def candidate(at, kind, prediction=None):
        nonlocal best_position, best, evaluations, drift_failures
        evaluations += 1
        reference_position = best_position.copy()
        reference = repeated(reference_position)
        try:
            trial = repeated(at)
        except ApertureResidualUnidentified as error:
            restore(tuple(reference_position))
            best = reference
            announce(at, reference, confirmed=False, candidate_visible=True,
                     reason=str(error), proposal_kind=kind, prediction=prediction)
            return False, None, 'geometry_unidentified'
        except InvalidBeamMeasurement as error:
            restore(tuple(reference_position))
            best = reference
            announce(at, reference, confirmed=False, candidate_visible=False,
                     reason=str(error), proposal_kind=kind, prediction=prediction)
            return False, None, 'lost_beam'
        fresh_reference = repeated(reference_position)
        noise = max(.03, reference['noise'], trial['noise'], fresh_reference['noise'])
        drift = float(np.linalg.norm(fresh_reference['vector'] - reference['vector']))
        drift_limit = max(.15, 3. * (reference['noise'] + fresh_reference['noise']))
        best = fresh_reference
        if drift > drift_limit:
            observations.clear()
            drift_failures += 1
            announce(at, trial, confirmed=False, candidate_visible=True, reason='reference_drift',
                     reference_drift_px=drift, drift_limit_px=drift_limit, proposal_kind=kind)
            return False, None, 'reference_drift'
        difference = trial['vector'] - .5 * (reference['vector'] + fresh_reference['vector'])
        trial_frame_ids = [frame_id for value in trial['measurements']
                           for frame_id in value['measurement_frame_ids']]
        achieved_displacement = trial['position'] - .5 * (reference['position'] + fresh_reference['position'])
        secant = {'start': (.5 * (reference['position'] + fresh_reference['position'])).tolist(),
                  'end': trial['position'].tolist(),
                  'residual_change_px': difference.tolist(), 'noise_px': noise}
        informative = bool(np.linalg.norm(achieved_displacement) >= p.minimum_probe_step * .1
                           and float(np.linalg.norm(difference)) >= 3. * noise)
        if informative:
            observations.append(secant)
            del observations[:-32]
        screening = confirm_improvement(reference['scores'], trial['scores'],
                                        p.minimum_improvement_px, p.noise_multiplier)
        confirmed = False
        detail = {'screening': screening}
        if screening['accepted']:
            try:
                revisited = repeated(at)
            except ApertureResidualUnidentified as error:
                restore(tuple(reference_position))
                if informative:
                    observations.remove(secant)
                announce(at, trial, confirmed=False, candidate_visible=True,
                         reason=str(error), proposal_kind=kind)
                return False, None, 'geometry_unidentified'
            except InvalidBeamMeasurement:
                restore(tuple(reference_position))
                if informative:
                    observations.remove(secant)
                announce(at, trial, confirmed=False, candidate_visible=False,
                         reason='candidate_return_unusable', proposal_kind=kind)
                return False, None, 'lost_beam'
            fresh = confirm_improvement(fresh_reference['scores'], revisited['scores'],
                                        p.minimum_improvement_px, p.noise_multiplier)
            retained = confirm_improvement(reference['scores'], revisited['scores'],
                                           p.minimum_improvement_px, p.noise_multiplier)
            detail.update(fresh_confirmation=fresh, retained_confirmation=retained)
            confirmed = fresh['accepted'] and retained['accepted']
            if confirmed:
                best_position, best = revisited['position'].copy(), revisited
                trial = revisited
            else:
                restore(tuple(reference_position))
        else:
            restore(tuple(reference_position))
        if kind == 'learned_prediction' and informative and not confirmed:
            # A failed large prediction bounds the trust region. Its nonlinear
            # secant must not contaminate the next local inverse model.
            observations.remove(secant)
        actual_gain = float(np.linalg.norm(reference['vector']) - np.linalg.norm(trial['vector']))
        announce(trial['position'], trial, confirmed=bool(confirmed), candidate_visible=True, proposal_kind=kind,
                 informative_response=informative, prediction=prediction, actual_gain_px=actual_gain,
                 proposed_position=at.tolist(), achieved_displacement=achieved_displacement.tolist(),
                 response_comparison=secant if informative else None,
                 calibration_sample=secant if informative and (confirmed or kind == 'calibration_probe') else None,
                 reference_residual_px=(.5 * (reference['vector'] + fresh_reference['vector'])).tolist(),
                 reference_frame_ids=[frame_id for pack in (reference, fresh_reference)
                                      for value in pack['measurements'] for frame_id in value['measurement_frame_ids']],
                 comparison_frame_ids=trial_frame_ids,
                 response_model=model, **detail)
        history.append(SearchObservation(tuple(float(v) for v in at), max(trial['scores'])))
        return bool(confirmed), actual_gain, 'measured' if informative else 'calibration_low_signal'

    try:
        best = repeated(best_position)
        best_position = best['position'].copy()
        evaluations = 1
        history.append(SearchObservation(tuple(best_position), max(best['scores'])))
        announce(best_position, best, confirmed=True, baseline=True, proposal_kind='baseline')
        while evaluations < p.max_evaluations:
            checkpoint()
            if max(best['scores']) <= p.tolerance_px:
                reason = 'tolerance'
                break
            maximum = allowed_step()
            trust = min(trust, maximum)
            model = fit_response(observations, best_position, trust, p.maximum_condition)
            if (model.get('reason') == 'response_below_calibration_noise'
                    and model.get('samples', 0) >= 3 and recalibrations < 3):
                # Deterministic curvature can invalidate a formerly useful
                # linear fit. Relearn locally after shrinking, rather than
                # mislabeling that mismatch as a safe global response.
                observations.clear()
                recalibrations += 1
                trust = max(p.minimum_probe_step, trust * .5)
                probe = max(p.minimum_probe_step, min(probe, trust * .5))
                model = {'usable': False, 'reason': 'local_recalibration', 'samples': 0}
            at, prediction = None, None
            if model.get('usable'):
                jacobian = np.asarray(model['jacobian_px_per_motor_unit'])
                # Small damping prevents exact inversion of a noisy local fit.
                damping = max(1.e-9, .01 * np.linalg.norm(jacobian, 2)) ** 2
                delta = np.linalg.solve(jacobian.T @ jacobian + damping * np.eye(2),
                                        -jacobian.T @ best['vector'])
                length = float(np.linalg.norm(delta))
                if length > trust:
                    delta *= trust / length
                at = np.clip(best_position + delta, limits[:, 0], limits[:, 1])
                delta = at - best_position
                predicted_gain = float(np.linalg.norm(best['vector']) - np.linalg.norm(best['vector'] + jacobian @ delta))
                uncertainty = float(np.sqrt(max(0., delta @ np.asarray(model['parameter_covariance']) @ delta))
                                    + best['noise'])
                prediction = {'delta_motor_units': delta.tolist(), 'gain_px': predicted_gain,
                              'uncertainty_px': uncertainty, 'trust_radius_motor_units': trust,
                              'jacobian_px_per_motor_unit': model['jacobian_px_per_motor_unit']}
                if np.linalg.norm(delta) < p.minimum_probe_step * .1:
                    reason = 'bounds_or_zero_prediction'
                    break
                if predicted_gain <= max(p.minimum_improvement_px, 3. * uncertainty):
                    reason = 'prediction_below_model_uncertainty'
                    break
                kind = 'learned_prediction'
            else:
                if model['reason'] in ('response_is_ill_conditioned', 'response_below_calibration_noise',
                                       'motor_probes_are_ill_conditioned'):
                    reason = model['reason']
                    break
                at = best_position.copy()
                delta = min(probe, maximum)
                target = np.clip(at[calibration_axis] + calibration_sign * delta, *limits[calibration_axis])
                if abs(target - at[calibration_axis]) < p.minimum_probe_step * .1:
                    calibration_sign *= -1
                    target = np.clip(at[calibration_axis] + calibration_sign * delta, *limits[calibration_axis])
                at[calibration_axis] = np.clip(target, *limits[calibration_axis])
                if np.linalg.norm(at - best_position) < p.minimum_probe_step * .1:
                    reason = 'calibration_axis_is_bound_limited'
                    break
                kind = 'calibration_probe'
            confirmed, actual_gain, status = candidate(at, kind, prediction)
            if confirmed or status == 'reference_drift':
                # A weak response belongs to the measured reference pose;
                # confirmed movement or drift invalidates that conclusion.
                weak_calibration_axes.clear()
            if drift_failures >= 2:
                reason = 'reference_drift'
                break
            if kind == 'learned_prediction':
                ratio = actual_gain / prediction['gain_px'] if actual_gain is not None else float('-inf')
                if not confirmed or ratio < .25:
                    trust *= .5
                elif ratio > .75:
                    trust = min(maximum, trust * 1.5)
                if trust < p.minimum_probe_step:
                    reason = 'trust_region_exhausted'
                    break
            elif status in ('lost_beam', 'reference_drift', 'geometry_unidentified'):
                calibration_failures += 1
                calibration_sign *= -1
                if calibration_failures % 2 == 0:
                    probe *= .5
                if probe < p.minimum_probe_step or calibration_failures >= 4:
                    reason = 'calibration_unavailable'
                    break
            elif status == 'calibration_low_signal':
                if probe >= maximum:
                    weak_calibration_axes.add(calibration_axis)
                    other_axis = 1 - calibration_axis
                    if other_axis in weak_calibration_axes:
                        reason = 'calibration_below_measurement_noise'
                        break
                    calibration_axis = other_axis
                    calibration_sign = 1.
                    probe = min(p.probe_step, maximum)
                    continue
                grown_probe = min(maximum, probe * 2.)
                origin = best_position[calibration_axis]
                target = np.clip(origin + calibration_sign * grown_probe, *limits[calibration_axis])
                if abs(target - origin) + 1.e-12 < grown_probe:
                    opposite = np.clip(origin - calibration_sign * grown_probe, *limits[calibration_axis])
                    if abs(opposite - origin) + 1.e-12 < grown_probe:
                        reason = 'calibration_growth_is_bound_limited'
                        break
                    # A larger nominal probe must provide a larger actual
                    # displacement, rather than repeatedly hitting one limit.
                    calibration_sign *= -1
                probe = grown_probe
            else:
                other_axis = 1 - calibration_axis
                if other_axis in weak_calibration_axes:
                    reason = 'calibration_axis_unidentified'
                    break
                calibration_axis = other_axis
                calibration_sign = 1.
        restore(tuple(best_position))
        final = repeated(best_position)
        final_score = max(final['scores'])
        if final_score <= p.tolerance_px:
            reason = 'tolerance'
        elif reason == 'tolerance':
            reason = 'verification_failed'
        result = SearchResult(tuple(float(v) for v in best_position), final_score,
                              evaluations, reason, tuple(history))
        return result, {'measurements': final['measurements'], 'measurement_count': measurements_count,
                        'confirmed_position': best_position.tolist(), 'decisions': decisions,
                        'response_model': model, 'context_id': context_id,
                        'local_recalibrations': recalibrations,
                        'learning_scope': 'within_group_run', 'future_runs_require_fresh_calibration': True,
                        'calibration_observations': observations}
    except Exception:
        restore(tuple(float(v) for v in best_position))
        raise


def _fast_response_search(measure_at, restore, start, limits, p, context_id,
                          cancelled, on_observation, step_limit, after_improvement):
    """One fresh image pair per candidate; final verification belongs to caller.

    A cached reference cannot distinguish temporal drift from motor response.
    Gains exceed a configured noise floor, not a repeated-measurement confidence
    test. Invalid/uncertain acquisition or motion aborts without a larger retry.
    after_improvement may return False to yield immediately to the peer plane.
    """
    best_position, best = start.copy(), None
    seen_frames, weak_axes = set(), set()
    observations, decisions, history = [], [], []
    count = 0
    axis, sign = 0, 1.
    probe = min(p.probe_step, p.maximum_step)
    trust = p.maximum_step
    model = {'usable': False, 'reason': 'not_calibrated', 'samples': 0}
    reason = 'max_evaluations'

    def checkpoint():
        if cancelled():
            raise LearnedSearchCancelled('learned-response search cancelled')

    def maximum_step():
        value = p.maximum_step if step_limit is None else min(p.maximum_step, float(step_limit()))
        if not isfinite(value) or value <= 0:
            raise ValueError('step limit must remain positive and finite')
        return value

    def measure(at):
        nonlocal count
        checkpoint()
        value = dict(measure_at(tuple(float(v) for v in at)))
        count += 1
        checkpoint()
        vector = np.asarray(value.get('residual_px'), dtype=float)
        if vector.shape != (2,) or not np.isfinite(vector).all():
            raise InvalidBeamMeasurement('signed aperture geometry is unavailable')
        identified = bool(value.get('aperture_geometry_usable'))
        geometry = value.get('aperture_image_geometry') or {}
        clearance = p.allow_clearance and verified_gaussian_clearance(value, p.tolerance_px)
        if not identified and not clearance:
            detail = geometry.get('reason', 'unidentified_clipping')
            raise ApertureResidualUnidentified(f'beam is visible, but aperture geometry is not identifiable: {detail}')
        if value.get('response_context') != context_id:
            raise InvalidBeamMeasurement('camera/source/aperture context changed')
        achieved = np.asarray(value.get('motor_position_native_units'), dtype=float)
        if achieved.shape != (2,) or not np.isfinite(achieved).all():
            raise InvalidBeamMeasurement('actual motor readback is required for response calibration')
        if np.any(achieved < limits[:, 0]) or np.any(achieved > limits[:, 1]):
            raise InvalidBeamMeasurement('actual motor position is outside supplied bounds')
        if np.max(np.abs(achieved - at)) > p.position_tolerance:
            raise InvalidBeamMeasurement('motor readback has not reached the requested bounded position')
        ids = value.get('measurement_frame_ids')
        if not isinstance(ids, list) or len(ids) < 3 or any(not isinstance(v, str) or not v for v in ids):
            raise InvalidBeamMeasurement('independent camera frame identities are required')
        if len(set(ids)) != len(ids) or seen_frames.intersection(ids):
            raise InvalidBeamMeasurement('duplicate camera frames cannot calibrate or confirm a correction')
        seen_frames.update(ids)
        noise = float(value.get('measurement_noise_px', p.measurement_noise_px))
        if not isfinite(noise) or noise < 0:
            raise InvalidBeamMeasurement('measurement noise must be finite and non-negative')
        score = float(np.linalg.norm(vector))
        value['centering_error_px'] = score
        value['aperture_clearance_passed'] = clearance
        clearance_model = 'radial_profile' if geometry.get('centre_model') == 'gaussian_radial' else 'gaussian'
        value['aperture_clearance_criterion'] = (
            f'valid_{clearance_model}_within_tolerance_without_identified_clipping' if clearance else None)
        return {'value': value, 'position': achieved, 'vector': vector, 'score': score,
                'noise': max(p.measurement_noise_px, noise), 'identified': identified, 'clearance': clearance}

    def announce(pack, **decision):
        quality = score_summary([pack['score']])
        quality['scatter'] = None  # One pose measurement cannot estimate repeat scatter.
        record = {'position': tuple(float(v) for v in pack['position']),
                  'measurements': [pack['value']], 'quality': quality,
                  'confirmation_mode': 'single_fresh_pair', 'confirmation_samples': 1,
                  'aperture_clearance_passed': pack['clearance'],
                  'aperture_clearance_criterion': pack['value']['aperture_clearance_criterion'],
                  'measurement_noise_floor_px': pack['noise'], **decision}
        decisions.append({k: v for k, v in record.items() if k != 'measurements'})
        history.append(SearchObservation(record['position'], pack['score']))
        on_observation(record)
        return record

    try:
        best = measure(best_position)
        best_position = best['position'].copy()
        announce(best, confirmed=True, baseline=True, proposal_kind='baseline')
        while count < p.max_evaluations:
            checkpoint()
            if best['score'] <= p.tolerance_px:
                reason = 'tolerance'
                break
            maximum = maximum_step()
            trust = min(trust, maximum)
            model = fit_response(observations, best_position, trust, p.maximum_condition)
            prediction = None
            if model.get('usable'):
                jacobian = np.asarray(model['jacobian_px_per_motor_unit'])
                damping = max(1.e-9, .01 * np.linalg.norm(jacobian, 2)) ** 2
                delta = np.linalg.solve(jacobian.T @ jacobian + damping * np.eye(2),
                                        -jacobian.T @ best['vector'])
                length = float(np.linalg.norm(delta))
                if length > trust:
                    delta *= trust / length
                at = np.clip(best_position + delta, limits[:, 0], limits[:, 1])
                delta = at - best_position
                if np.linalg.norm(delta) < p.minimum_probe_step * .1:
                    reason = 'bounds_or_zero_prediction'
                    break
                gain = float(best['score'] - np.linalg.norm(best['vector'] + jacobian @ delta))
                uncertainty = float(np.sqrt(max(0., delta @ np.asarray(model['parameter_covariance']) @ delta))
                                    + best['noise'])
                if gain <= max(p.minimum_improvement_px, p.noise_multiplier * uncertainty):
                    reason = 'prediction_below_model_uncertainty'
                    break
                prediction = {'delta_motor_units': delta.tolist(), 'gain_px': gain,
                              'uncertainty_px': uncertainty, 'trust_radius_motor_units': trust,
                              'jacobian_px_per_motor_unit': model['jacobian_px_per_motor_unit']}
                kind = 'learned_prediction'
            else:
                if model['reason'] in ('response_is_ill_conditioned', 'response_below_calibration_noise',
                                       'motor_probes_are_ill_conditioned'):
                    reason = model['reason']
                    break
                at = best_position.copy()
                amount = min(probe, maximum)
                target = np.clip(at[axis] + sign * amount, *limits[axis])
                if abs(target - at[axis]) < p.minimum_probe_step * .1:
                    sign *= -1
                    target = np.clip(at[axis] + sign * amount, *limits[axis])
                at[axis] = target
                if np.linalg.norm(at - best_position) < p.minimum_probe_step * .1:
                    weak_axes.add(axis)
                    if 1 - axis in weak_axes:
                        reason = 'calibration_axis_is_bound_limited'
                        break
                    axis, sign = 1 - axis, 1.
                    probe = min(p.probe_step, maximum)
                    continue
                kind = 'calibration_probe'
            reference = best
            trial = measure(at)
            displacement = trial['position'] - reference['position']
            difference = trial['vector'] - reference['vector']
            noise = max(reference['noise'], trial['noise'])
            informative = bool(reference['identified'] and trial['identified']
                               and np.linalg.norm(displacement) >= p.minimum_probe_step * .1
                               and np.linalg.norm(difference) >= 3. * noise)
            secant = {'start': reference['position'].tolist(), 'end': trial['position'].tolist(),
                      'residual_change_px': difference.tolist(), 'noise_px': noise}
            if informative:
                observations.append(secant)
                del observations[:-32]
            gain = reference['score'] - trial['score']
            required = max(p.minimum_improvement_px, p.noise_multiplier * noise)
            improved = trial['clearance'] or gain > required
            if improved:
                best, best_position = trial, trial['position'].copy()
                weak_axes.clear()
            else:
                restore(tuple(float(v) for v in best_position))
                if kind == 'learned_prediction' and informative:
                    observations.remove(secant)
            record = announce(trial, confirmed=bool(improved), candidate_visible=True, proposal_kind=kind,
                              informative_response=informative, actual_gain_px=float(gain),
                              required_improvement_px=float(required), prediction=prediction,
                              proposed_position=at.tolist(), achieved_displacement=displacement.tolist(),
                              response_comparison=secant if informative else None,
                              calibration_sample=secant if informative and (improved or kind == 'calibration_probe') else None,
                              reference_residual_px=reference['vector'].tolist(),
                              reference_frame_ids=reference['value']['measurement_frame_ids'],
                              comparison_frame_ids=trial['value']['measurement_frame_ids'],
                              response_model=model)
            if improved and after_improvement is not None and after_improvement(record) is False:
                reason = 'peer_requires_correction'
                break
            if trial['clearance']:
                reason = 'tolerance'
                break
            if kind == 'learned_prediction':
                trust = min(maximum, trust * 1.5) if improved else trust * .5
                if trust < p.minimum_probe_step:
                    reason = 'trust_region_exhausted'
                    break
            elif not informative:
                grown = min(maximum, probe * 1.5)
                origin = best_position[axis]
                room = abs(np.clip(origin + sign * grown, *limits[axis]) - origin)
                opposite = abs(np.clip(origin - sign * grown, *limits[axis]) - origin)
                if grown > probe and (room + 1.e-12 >= grown or opposite + 1.e-12 >= grown):
                    if room + 1.e-12 < grown:
                        sign *= -1
                    probe = grown
                else:
                    weak_axes.add(axis)
                    if 1 - axis in weak_axes:
                        reason = 'calibration_below_measurement_noise'
                        break
                    axis, sign = 1 - axis, 1.
                    probe = min(p.probe_step, maximum)
            else:
                other = 1 - axis
                if other in weak_axes:
                    if sign < 0:
                        reason = 'calibration_axis_unidentified'
                        break
                    sign = -1.
                else:
                    axis, sign = other, 1.
                    probe = min(p.probe_step, maximum)
        checkpoint()
        if best['score'] <= p.tolerance_px and reason != 'peer_requires_correction':
            reason = 'tolerance'
        result = SearchResult(tuple(float(v) for v in best_position), best['score'], count, reason, tuple(history))
        return result, {'measurements': [best['value']], 'measurement_count': count,
                        'confirmed_position': best_position.tolist(), 'decisions': decisions,
                        'response_model': model, 'context_id': context_id,
                        'local_recalibrations': 0, 'learning_scope': 'within_group_run',
                        'future_runs_require_fresh_calibration': True, 'calibration_observations': observations,
                        'fast_mode': True, 'confirmation_mode': 'single_fresh_pair',
                        'yielded_to_peer': reason == 'peer_requires_correction',
                        'aperture_clearance_passed': best['clearance'],
                        'aperture_clearance_criterion': best['value']['aperture_clearance_criterion'],
                        'temporal_drift_checked': False, 'final_verification_required': True}
    except Exception:
        restore(tuple(float(v) for v in best_position))
        raise


def symmetry_refinement_search(measure_at, restore, start, bounds, parameters=None, *, context_id,
                               minimum_improvement_pct=0., cancelled=lambda: False,
                               on_observation=lambda record: None, step_limit=None, after_improvement=None):
    """Bounded local intensity refinement with Gaussian and optical-return guards.

    Every read reuses the existing single-pair validation. Native counter return
    is followed by one fresh optical read, never assumed to restore the image.
    A plateau describes only the tested native step, not universal alignment.
    """
    p = parameters or ResponseParameters(fast_mode=True)
    p.validate()
    minimum = float(minimum_improvement_pct)
    if not isfinite(minimum) or minimum < 0:
        raise ValueError('symmetry minimum improvement must be finite and non-negative')
    single = replace(p, fast_mode=True, max_evaluations=1)
    limits, position = np.asarray(bounds, dtype=float), np.asarray(start, dtype=float)
    count, seen = 0, set()
    history, decisions = [], []
    reason, no_response, direction = 'max_evaluations', 0, 0
    directions = ((1.,0.),(-1.,0.),(0.,1.),(0.,-1.))
    step = min(p.probe_step, p.maximum_step)

    def read(at):
        nonlocal count
        result, evidence = learned_response_search(measure_at, lambda _at: None, at, limits, single,
            context_id=context_id, cancelled=cancelled)
        count += 1
        value = evidence['measurements'][0]
        ids = value['measurement_frame_ids']
        if seen.intersection(ids):
            raise InvalidBeamMeasurement('duplicate camera frames cannot verify intensity symmetry')
        seen.update(ids)
        metric = value.get('intensity_symmetry') or {}
        if not metric.get('valid'):
            raise ApertureResidualUnidentified('Elliptical intensity symmetry unavailable: '+str(metric.get('reason','missing metric')))
        score = float(metric.get('symmetry_error_pct', float('nan')))
        noise = float(value.get('symmetry_pulse_scatter_pct', float('nan')))
        fits = (value.get('aperture_image_geometry') or {}).get('gaussian_fits') or {}
        centres = np.asarray([fits.get(name,{}).get('centre') for name in ('open','closed')], dtype=float)
        if (not isfinite(score) or score < 0 or not isfinite(noise) or noise < 0
                or value.get('symmetry_noise_measurements',0) < 3
                or centres.shape != (2,2) or not np.isfinite(centres).all()
                or not np.allclose(metric.get('centre'), centres[1], rtol=0, atol=1.e-6)):
            raise ApertureResidualUnidentified('Elliptical symmetry lacks finite same-frame Gaussian/noise diagnostics')
        return dict(value=value, position=np.asarray(result.best_position), score=score, noise=noise,
                    centre_error=float(value['centering_error_px']), centres=centres)

    def record(pack, confirmed, kind, decision_reason):
        quality = score_summary([pack['centre_error']]); quality['scatter'] = None
        entry = dict(position=tuple(pack['position']), measurements=[pack['value']], quality=quality,
                     confirmed=bool(confirmed), proposal_kind=kind, objective_metric='symmetry_error_pct',
                     symmetry_error_pct=pack['score'], symmetry_pulse_scatter_pct=pack['noise'],
                     decision_reason=decision_reason, confirmation_mode='single_fresh_pair')
        return entry

    def announce(entry):
        decisions.append({k:v for k,v in entry.items() if k!='measurements'})
        history.append(SearchObservation(entry['position'],entry['symmetry_error_pct']))
        on_observation(entry)

    def centre_ok(pack):
        allowance = max(p.minimum_improvement_px,p.noise_multiplier*p.measurement_noise_px)
        return (pack['centre_error'] <= p.tolerance_px
                and pack['centre_error'] <= baseline['centre_error']+allowance)

    def returned(reference):
        restore(tuple(reference['position']))
        fresh = read(reference['position'])
        allowance = max(p.minimum_improvement_px,p.noise_multiplier*p.measurement_noise_px)
        shape_allowance = max(minimum,p.noise_multiplier*max(reference['noise'],fresh['noise']),1.e-9)
        if (np.max(np.linalg.norm(fresh['centres']-reference['centres'],axis=1)) > allowance
                or abs(fresh['score']-reference['score']) > shape_allowance or not centre_ok(fresh)):
            announce(record(fresh,False,'optical_return','optical_return_unconfirmed'))
            raise OpticalReturnUnconfirmed('Counter returned but Gaussian centres/intensity did not; no automatic retry')
        announce(record(fresh,True,'optical_return','optical_return_verified'))
        return fresh

    best = baseline = read(position)
    announce(record(best,centre_ok(best),'symmetry_baseline','baseline' if centre_ok(best) else 'centre_guard_unmet'))
    if not centre_ok(best):
        reason = 'centre_guard_unmet'
        decisions[-1]['decision_reason'] = reason
    elif after_improvement is not None and after_improvement(record(best,False,'symmetry_baseline','peer_baseline')) is False:
        reason = 'peer_requires_correction'
    else:
        while count+2 <= p.max_evaluations:
            if cancelled():
                raise LearnedSearchCancelled('symmetry refinement cancelled')
            maximum = p.maximum_step if step_limit is None else min(p.maximum_step,float(step_limit()))
            if not isfinite(maximum) or maximum <= 0:
                raise ValueError('step limit must remain positive and finite')
            step = min(step,maximum)
            target = np.clip(best['position']+np.asarray(directions[direction])*step,limits[:,0],limits[:,1])
            if np.linalg.norm(target-best['position']) < p.minimum_probe_step*.1:
                direction += 1
                if direction == 4:
                    reason = 'bounds_exhausted'; break
                continue
            trial = read(target)
            required = max(minimum,p.noise_multiplier*max(best['noise'],trial['noise']),1.e-9)
            centre_allowance = max(p.minimum_improvement_px,p.noise_multiplier*p.measurement_noise_px)
            response = (np.max(np.linalg.norm(trial['centres']-best['centres'],axis=1)) > centre_allowance
                        or abs(best['score']-trial['score']) > required)
            improves = centre_ok(trial) and best['score']-trial['score'] > required
            decision = record(trial,False,'symmetry_probe','centre_guard_rejected' if not centre_ok(trial) else 'no_local_improvement')
            peer_ok = True
            if improves and after_improvement is not None:
                peer_ok = after_improvement(decision) is not False
            if improves and peer_ok:
                decision.update(confirmed=True,decision_reason='local_symmetry_improvement')
                best = trial; direction = 0; no_response = 0
                announce(decision)
                continue
            if not peer_ok:
                decision['decision_reason'] = 'peer_guard_rejected'
            announce(decision)
            best = returned(best)
            if not peer_ok:
                reason = 'peer_requires_correction'; break
            no_response = 0 if response else no_response+1
            if no_response >= 2:
                reason = 'no_optical_response'; break
            direction += 1
            if direction == 4:
                reason = 'local_symmetry_plateau'; break
    result = SearchResult(tuple(best['position']),best['score'],count,reason,tuple(history))
    return result, dict(measurements=[best['value']],measurement_count=count,decisions=decisions,
        response_model={'usable':False,'reason':'local_scalar_refinement'},local_recalibrations=0,
        symmetry_status=reason, tested_step_native=step, final_verification_required=True,
        temporal_drift_checked=False, context_id=context_id)
