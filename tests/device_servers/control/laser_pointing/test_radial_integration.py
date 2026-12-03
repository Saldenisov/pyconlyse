"""One estimator for both aperture poses; no device or network access."""
import numpy as np
import pytest

from DeviceServers.control.laser_pointing.aperture_geometry import aperture_image_residual, ApertureGeometryUnavailable
from DeviceServers.control.laser_pointing.beam_radial import RADIAL_CENTRE_VERSION
from DeviceServers.control.laser_pointing.DS_LaserPointing import DS_LaserPointing


@pytest.mark.parametrize('offset', [(0, 0), (10, -5), (-8, 6)])
def test_universal_profile_keeps_the_signed_aperture_response(offset):
    y, x = np.indices((151, 151), dtype=float)
    opened = 210*np.exp(-((x-75)**2+(y-75)**2)/(2*15**2))
    closed = opened * (((x-75-offset[0])**2+(y-75-offset[1])**2) < 23**2) * .7
    result = aperture_image_residual([opened], [closed], 5, centre_model='gaussian_radial')
    assert result['geometry_usable']
    assert result['method'] == 'same_pose_radial_profile_centres'
    assert result['estimator_version'] == RADIAL_CENTRE_VERSION
    for fit in result['profile_fits'].values():
        assert fit['valid'] and fit['method'] == 'radial_profile'
        assert fit['estimator_version'] == RADIAL_CENTRE_VERSION
        assert fit['profile_kind'] == 'smooth'
        assert 'profile_intensity' not in fit
    if offset == (0, 0):
        assert result['residual_norm_px'] < .15
    else:
        assert np.dot(result['residual_px'], offset) > 0
        assert result['residual_norm_px'] > 1


@pytest.mark.parametrize('oscillations', [False, True])
def test_identical_and_gain_scaled_profiles_have_zero_displacement(oscillations):
    y, x = np.indices((190, 210), dtype=float)
    r = np.hypot(x-99.3, y-86.8)
    image = 120*np.exp(-.5*(r/25)**2)
    if oscillations:
        image *= 1+.38*np.cos(2*np.pi*r/10)
    for gain in (1., .55):
        result = aperture_image_residual([7+image], [7+gain*image], 15, centre_model='gaussian_radial')
        assert result['residual_norm_px'] < .15
        assert not result['geometry_usable']
        assert all(fit['valid'] for fit in result['profile_fits'].values())


def test_source_protocol_uses_gaussian_centre_and_experimental_profile_has_another_context():
    c = object.__new__(DS_LaserPointing)
    c.controller_rules = {'point1': {}}
    c._current_response_environment = lambda cfg: {'camera': 'fixed-camera'}
    legacy = c._normalise_search_config({})
    source = c._normalise_search_config({'mode': 'source_staged'})
    assert legacy['centre_model'] == 'gaussian_2d'
    assert source['centre_model'] == 'gaussian_2d'
    c._capture_search_context({**source, 'centre_model': 'gaussian_radial'})
    previous = c._search_context_id
    c._capture_search_context(source)
    assert previous != c._search_context_id


def test_dark_profile_does_not_fall_back_to_intensity_centroid():
    y, x = np.indices((151, 151), dtype=float)
    opened = 210*np.exp(-((x-75)**2+(y-75)**2)/(2*15**2))
    with pytest.raises(ApertureGeometryUnavailable, match='transmitted beam'):
        aperture_image_residual([opened], [np.zeros_like(opened)], 5, centre_model='gaussian_radial')
