import math

import numpy as np
import pytest

from DeviceServers.control.laser_pointing import beam_gaussian as gaussian
from DeviceServers.control.laser_pointing.aperture_geometry import aperture_image_residual


def spot(shape=(160, 180), centre=(83.4, 71.8), sigmas=(18, 11), angle=0.7):
    y, x = np.indices(shape, dtype=float)
    dx, dy = x-centre[0], y-centre[1]
    u, v = np.cos(angle)*dx + np.sin(angle)*dy, -np.sin(angle)*dx + np.cos(angle)*dy
    return 7 + 190*np.exp(-0.5*((u/sigmas[0])**2 + (v/sigmas[1])**2))


def test_robust_rotated_gaussian_peak_ignores_hot_pixels_and_speckle():
    clean = spot()
    image = clean + np.random.default_rng(5).normal(0, 2, clean.shape)
    image[68:71, 80:83] = 255
    image[12, 15] = 255
    result = gaussian.gaussian_beam_overlay(image, 15)
    assert result['valid']
    assert result['centre'] == pytest.approx([83.4, 71.8], abs=0.25)
    assert result['sigma_major_px'] == pytest.approx(18, abs=0.5)
    assert result['sigma_minor_px'] == pytest.approx(11, abs=0.5)
    assert result['relative_rmse'] < 0.03
    assert result['sampled_pixels'] <= 64**2


def test_gaussian_rings_are_levels_of_one_model_and_not_alignment_evidence():
    result = gaussian.gaussian_beam_overlay(spot(), 15)
    assert len(result['contours']) == 9
    for ring in result['contours']:
        assert ring['model'] == 'gaussian_2d'
        assert ring['centre'] == result['centre']
        radius = ring['semi_major_px'] / result['sigma_major_px']
        assert math.exp(-radius**2/2) == pytest.approx(ring['relative_height'])
    assert 'centering_error_px' not in result


def test_gaussian_peak_translates_with_hardware_roi_coordinates():
    image = spot(shape=(350, 400), centre=(223.4, 201.8))
    full = gaussian.gaussian_beam_overlay(image, 15)
    crop = gaussian.gaussian_beam_overlay(image[120:280, 140:320], 15)
    assert np.add(crop['centre'], [140, 120]) == pytest.approx(full['centre'], abs=0.3)


@pytest.mark.parametrize('image', [np.zeros((80, 80)), np.full((80, 80), 120),
                                  spot(shape=(80, 80), centre=(2, 40)), np.full((80, 80), np.nan)])
def test_missing_clipped_or_invalid_spots_do_not_produce_confident_rings(image):
    with pytest.raises(ValueError):
        gaussian.gaussian_beam_overlay(image, 15)


def test_non_gaussian_top_hat_is_flagged_instead_of_displayed_as_a_good_fit():
    y, x = np.indices((180, 180))
    image = 7 + 170 * ((x-90)**2 + (y-90)**2 < 35**2)
    result = gaussian.gaussian_beam_overlay(image, 15)
    assert not result['valid']
    assert result['contours'] == []
    assert result['reason']


def test_diffraction_ripples_do_not_invalidate_a_stable_gaussian_envelope():
    y, x = np.indices((320, 340), dtype=float)
    radius = np.hypot(x-167.3, (y-153.7)*1.15)
    image = 7 + 120*np.exp(-.5*(radius/30)**2)*(1+.6*np.cos(2*np.pi*radius/12))
    fitted = gaussian.gaussian_beam_overlay(image, 15)
    assert fitted['valid']
    assert fitted['centre'] == pytest.approx([167.3,153.7], abs=.3)
    assert fitted['envelope_relative_rmse'] < .2
    assert fitted['relative_rmse'] > fitted['envelope_relative_rmse']
    assert .75 <= fitted['envelope_smoothing_sigma_px'] <= 3.


def test_same_frame_reuses_fit_but_threshold_and_pixels_invalidate_cache(monkeypatch):
    gaussian._cached_overlay.cache_clear()
    original = gaussian.gaussian_beam_overlay
    calls = []
    def tracked(*args, **kwargs):
        calls.append(1)
        return original(*args, **kwargs)
    monkeypatch.setattr(gaussian, 'gaussian_beam_overlay', tracked)
    image = spot()
    first = gaussian.cached_gaussian_beam_overlay(image, 15)
    again = gaussian.cached_gaussian_beam_overlay(image.copy(), 15)
    assert first == again
    assert len(calls) == 1
    gaussian.cached_gaussian_beam_overlay(image, 16)
    gaussian.cached_gaussian_beam_overlay(image + 1, 15)
    assert len(calls) == 3


@pytest.mark.parametrize('offset', [(0, 0), (10, -5), (-8, 6)])
def test_open_closed_gaussian_residual_retains_physical_clipping_direction(offset):
    y, x = np.indices((151, 151), dtype=float)
    opened = 210*np.exp(-((x-75)**2+(y-75)**2)/(2*15**2))
    closed = opened * (((x-75-offset[0])**2+(y-75-offset[1])**2) < 23**2) * .7
    result = aperture_image_residual([opened], [closed], 5, centre_model='gaussian_2d')
    assert result['geometry_usable']
    assert result['method'] == 'same_pose_open_closed_gaussian_peaks'
    assert result['gaussian_fits']['open']['valid'] and result['gaussian_fits']['closed']['valid']
    if offset == (0, 0):
        assert result['residual_norm_px'] < 0.15
    else:
        assert np.dot(result['residual_px'], offset) > 0
        assert result['residual_norm_px'] > 1


def test_gaussian_residual_does_not_treat_pulse_gain_as_a_move():
    opened = spot()
    # Preserve background and vary only the pulse amplitude.
    closed = 7 + (opened-7)*.55
    result = aperture_image_residual([opened], [closed], 15, centre_model='gaussian_2d')
    assert not result['geometry_usable']
    assert result['residual_norm_px'] < 0.15
