import json

import numpy as np
import pytest

from DeviceServers.control.laser_pointing import beam_elliptical_symmetry as symmetry


def ellipse(centre=(100., 100.), major=25., minor=18., angle=30., amplitude=100., background=7.):
    y, x = np.indices((201, 201), dtype=float)
    phi = np.deg2rad(angle)
    u = np.cos(phi)*(x-centre[0])+np.sin(phi)*(y-centre[1])
    v = -np.sin(phi)*(x-centre[0])+np.cos(phi)*(y-centre[1])
    rho = np.hypot(u/major, v/minor)
    fit = dict(valid=True, centre=list(centre), sigma_major_px=major, sigma_minor_px=minor,
               major_axis_angle_deg=angle, amplitude=amplitude)
    return background+amplitude*np.exp(-rho**2/2), fit, rho, u, v


@pytest.mark.parametrize('major,minor,angle', [(25., 18., 30.), (30., 10., 72.), (20., 20., 0.)])
def test_centred_ellipses_are_intensity_symmetric_independently_of_aspect_ratio(major, minor, angle):
    image, fit, *_ = ellipse(major=major, minor=minor, angle=angle)
    result = symmetry.elliptical_intensity_symmetry(image, fit)
    assert result['valid'], result['reason']
    assert result['centre'] == fit['centre']
    assert result['symmetry_error_pct'] < 1.
    assert result['opposite_asymmetry_pct'] < .01
    assert np.linalg.norm(result['dim_side_xy_pct']) < .01
    assert result['ellipse_axis_ratio_pct'] == pytest.approx(100*minor/major)
    assert len(result['per_level']) == 61
    assert np.shape(result['diagnostics']['relative_deviation']) == (13, 72)
    assert result['diagnostics']['angle_deg'] == list(range(0, 360, 5))
    json.dumps(result, allow_nan=False)


def test_symmetric_radial_rings_do_not_imply_angular_asymmetry():
    image, fit, rho, *_ = ellipse()
    image = 7+(image-7)*(1+.25*np.cos(8*rho))
    result = symmetry.elliptical_intensity_symmetry(image, fit)
    assert result['valid'], result['reason']
    assert result['symmetry_error_pct'] < 1.
    assert result['opposite_asymmetry_pct'] < .01


def test_a_one_sided_bite_changes_intensities_without_moving_the_supplied_centre():
    image, fit, _, u, v = ellipse()
    damaged = 7+(image-7)*(1-.65*((u>5)&(v>0)))
    clean = symmetry.elliptical_intensity_symmetry(image, fit)
    result = symmetry.elliptical_intensity_symmetry(damaged, fit)
    assert result['valid'], result['reason']
    assert result['centre'] == clean['centre'] == fit['centre']
    assert result['symmetry_error_pct'] > 10.
    assert result['opposite_asymmetry_pct'] > 5.
    phi = np.deg2rad(fit['major_axis_angle_deg'])
    assert np.dot(result['dim_side_xy_pct'], [np.cos(phi), np.sin(phi)]) > 2.
    assert result['ellipse_axis_ratio_pct'] == clean['ellipse_axis_ratio_pct']
    assert result['diagnostics']['relative_deviation_min'] < -.3


def test_uniform_dimming_does_not_change_angular_metric_or_renormalize_halves():
    image, fit, _, u, v = ellipse()
    image = 7+(image-7)*(1-.4*((u>5)&(v>0)))
    original = symmetry.elliptical_intensity_symmetry(image, fit)
    dimmed = symmetry.elliptical_intensity_symmetry(7+(image-7)*.6, dict(fit, amplitude=60.))
    assert original['valid'] and dimmed['valid']
    assert dimmed['symmetry_error_pct'] == pytest.approx(original['symmetry_error_pct'], abs=1.e-5)
    assert dimmed['opposite_asymmetry_pct'] == pytest.approx(original['opposite_asymmetry_pct'], abs=1.e-5)


def test_translated_valid_gaussian_geometry_stays_fixed_and_translation_equivariant():
    image, fit, *_ = ellipse()
    moved, moved_fit, *_ = ellipse(centre=(108., 94.))
    before = symmetry.elliptical_intensity_symmetry(image, fit)
    after = symmetry.elliptical_intensity_symmetry(moved, moved_fit)
    assert after['valid'], after['reason']
    assert after['centre'] == [108., 94.]
    assert after['symmetry_error_pct'] == pytest.approx(before['symmetry_error_pct'], abs=1.e-6)
    # A deliberately displaced supplied centre is measured, never optimised back.
    displaced_fit = dict(fit, centre=[103., 100.])
    displaced = symmetry.elliptical_intensity_symmetry(image, displaced_fit)
    assert displaced['valid'], displaced['reason']
    assert displaced['centre'] == [103., 100.]
    assert displaced['symmetry_error_pct'] > before['symmetry_error_pct']+5


@pytest.mark.parametrize('kind', ['dark', 'nan', 'invalid_fit', 'roi_clipped', 'saturated', 'weak_ellipses'])
def test_unavailable_measurements_do_not_fabricate_a_good_zero(kind):
    image, fit, *_ = ellipse()
    if kind == 'dark': image[:] = 0
    elif kind == 'nan': image[70, 70] = np.nan
    elif kind == 'invalid_fit': fit.update(valid=False, reason='Gaussian fit did not converge')
    elif kind == 'roi_clipped': image, fit, *_ = ellipse(centre=(12., 100.))
    elif kind == 'saturated': image[94:108, 94:108] = 255
    elif kind == 'weak_ellipses':
        fit['sigma_major_px'] = 50.
        fit['sigma_minor_px'] = 40.
    result = symmetry.elliptical_intensity_symmetry(image, fit)
    assert not result['valid']
    assert result['reason']
    assert result['symmetry_error_pct'] is None
    assert result['opposite_asymmetry_pct'] is None
    assert result['dim_side_xy_pct'] is None
    if kind == 'weak_ellipses':
        assert 'insufficient measured signal' in result['reason']
    json.dumps(result, allow_nan=False)


def test_packed_rgb_and_automatic_gaussian_fit_share_the_same_measurement():
    image, fit, *_ = ellipse()
    packed = np.repeat(image[None, :, :], 3, axis=0).reshape(603, 201).astype(np.float32)
    expected = symmetry.elliptical_intensity_symmetry(image, fit)
    actual = symmetry.elliptical_intensity_symmetry(packed, fit, width=201, height=201)
    automatic = symmetry.elliptical_intensity_symmetry(packed, width=201, height=201)
    assert actual['valid'] and automatic['valid']
    assert actual['symmetry_error_pct'] == pytest.approx(expected['symmetry_error_pct'], abs=1.e-5)
    assert automatic['centre'] == pytest.approx([100., 100.], abs=.1)
    assert automatic['symmetry_error_pct'] < 1


def test_cache_keys_pixels_and_geometry_and_returns_independent_diagnostics(monkeypatch):
    symmetry._cached_elliptical.cache_clear()
    image, fit, *_ = ellipse()
    real = symmetry.elliptical_intensity_symmetry
    calls = []
    def tracked(*args, **kwargs):
        calls.append(1)
        return real(*args, **kwargs)
    monkeypatch.setattr(symmetry, 'elliptical_intensity_symmetry', tracked)
    first = symmetry.cached_elliptical_intensity_symmetry(image, fit)
    assert first['valid']
    first['diagnostics']['relative_deviation'][0][0] = 999
    second = symmetry.cached_elliptical_intensity_symmetry(image.copy(), dict(fit))
    assert len(calls) == 1
    assert second['diagnostics']['relative_deviation'][0][0] != 999
    symmetry.cached_elliptical_intensity_symmetry(image, dict(fit, centre=[101., 100.]))
    symmetry.cached_elliptical_intensity_symmetry(image+1, fit)
    assert len(calls) == 3
