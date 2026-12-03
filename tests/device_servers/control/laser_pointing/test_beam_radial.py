import json

import numpy as np
import pytest

from DeviceServers.control.laser_pointing import beam_gaussian as gaussian
from DeviceServers.control.laser_pointing import beam_radial as radial


def rings(centre=(99.3, 86.8), scale=1., asymmetry=0., gain=1., shape=None):
    if shape is None:
        shape = (int(190*scale), int(210*scale))
    y, x = np.indices(shape, dtype=float)
    radius = np.hypot(x-centre[0], y-centre[1])
    sigma = 25*scale
    return (7 + gain*120*np.exp(-.5*(radius/sigma)**2)
            * (1+.38*np.cos(2*np.pi*radius/(10*scale)))
            * (1+asymmetry*(x-centre[0])/sigma))


def smooth_spot(centre=(83.4, 71.8), sigmas=(18., 11.), angle=.7):
    y, x = np.indices((160, 180), dtype=float)
    dx, dy = x-centre[0], y-centre[1]
    u = np.cos(angle)*dx+np.sin(angle)*dy
    v = -np.sin(angle)*dx+np.cos(angle)*dy
    return 7+190*np.exp(-.5*((u/sigmas[0])**2+(v/sigmas[1])**2))


@pytest.mark.parametrize('centre', [(99.3, 86.8), (118.6, 101.2), (78.7, 72.3)])
def test_translated_rings_measure_a_shared_centre_and_observed_extrema(centre):
    result = radial.radial_beam_centre(rings(centre), 15)
    assert result['valid'], result['reason']
    assert result['method'] == 'radial_profile'
    assert result['profile_kind'] == 'oscillatory'
    assert result['centre'] == pytest.approx(centre, abs=.2)
    assert len(result['dark_radii_px']) >= 2
    assert len(result['bright_radii_px']) >= 2
    assert result['dark_radii_px'][:2] == pytest.approx([5, 15], abs=.6)
    assert len(result['quality']['dark_ring_checks']) >= 2
    assert result['evaluations'] <= 97
    assert len(result['profile_radii_px']) <= 128
    assert len(result['profile_radii_px']) == len(result['profile_intensity'])
    json.dumps(result, allow_nan=False)


@pytest.mark.parametrize('sigmas,angle', [((18., 18.), 0.), ((18., 11.), .7), ((25., 8.), 1.1)])
def test_smooth_elliptical_beams_use_the_same_profile_pipeline(sigmas, angle):
    result = radial.radial_beam_centre(smooth_spot(sigmas=sigmas, angle=angle), 15)
    assert result['valid'], result['reason']
    assert result['method'] == 'radial_profile'
    assert result['profile_kind'] == 'smooth'
    assert result['centre'] == pytest.approx([83.4, 71.8], abs=.2)
    assert result['dark_radii_px'] == []
    assert result['bright_radii_px'] == []
    assert len(result['profile_intensity']) >= 40
    assert result['evaluations'] == 0
    assert result['seed_used']
    assert result['quality']['centre_basis'] == 'gaussian_envelope'


@pytest.mark.parametrize('scale', [.65, 1., 1.5])
def test_size_illumination_gradient_and_hot_pixels_do_not_set_ring_centre(scale):
    centre = np.array([99.3, 86.8])*scale
    image = rings(centre, scale, asymmetry=.2)
    image[12, 14] = 255
    image[int(centre[1])+2, int(centre[0])-2] = 255
    result = radial.radial_beam_centre(image, 15)
    assert result['valid'], result['reason']
    assert result['centre'] == pytest.approx(centre, abs=.55*scale)
    assert result['dark_radii_px'][1] == pytest.approx(15*scale, abs=.8*scale)


@pytest.mark.parametrize('kind', ['smooth', 'rings'])
def test_pulse_gain_does_not_change_profile_centre(kind):
    image = smooth_spot() if kind == 'smooth' else rings()
    reference = radial.radial_beam_centre(image, 15)
    assert reference['valid'], reference['reason']
    for gain in [.55, 1.2]:
        result = radial.radial_beam_centre(7+(image-7)*gain, 7+8*gain)
        assert result['valid'], result['reason']
        assert result['method'] == reference['method']
        assert result['profile_kind'] == reference['profile_kind']
        assert result['centre'] == pytest.approx(reference['centre'], abs=.12)


def test_gaussian_model_mismatch_does_not_veto_independent_ring_measurement():
    image = rings()
    seed = gaussian.gaussian_beam_overlay(image, 15)
    seed.update(valid=False, reason='Gaussian model does not describe this spot reliably')
    result = radial.radial_beam_centre(image, 15, gaussian_fit=seed)
    assert result['valid'], result['reason']
    assert not result['quality']['gaussian_seed_valid']
    seed['reason'] = 'Gaussian fit did not converge'
    assert not radial.radial_beam_centre(image, 15, gaussian_fit=seed)['valid']


@pytest.mark.parametrize('centre', [(99.3, 86.8), (115.7, 99.2)])
def test_single_dark_ring_is_accepted_with_independent_circle_and_sector_checks(centre):
    y, x = np.indices((190, 210), dtype=float)
    radius = np.hypot(x-centre[0], y-centre[1])
    image = 7+150*np.exp(-.5*(radius/28)**2)*(1-.55*np.exp(-.5*((radius-14)/2)**2))
    result = radial.radial_beam_centre(image, 15)
    assert result['valid'], result['reason']
    assert result['profile_kind'] == 'oscillatory'
    assert len(result['dark_radii_px']) == 1
    assert result['quality']['ring_evidence'] == 'single_dark_minimum'
    assert result['quality']['weak_ring_evidence']
    assert result['centre'] == pytest.approx(centre, abs=.25)
    assert len(result['quality']['dark_ring_checks']) == 1
    assert result['quality']['dark_ring_checks'][0]['angular_coverage'] >= .8
    assert result['angular_scatter']['sector_max_shift_px'] < 1


def test_broad_elliptical_bright_hump_without_dark_minimum_is_a_valid_envelope():
    y, x = np.indices((320, 340), dtype=float)
    dx, dy = x-167.3, y-153.7
    u = np.cos(.65)*dx+np.sin(.65)*dy
    v = -np.sin(.65)*dx+np.cos(.65)*dy
    radius = np.hypot(u, 1.18*v)
    image = 7+150*np.exp(-.5*(radius/60)**2)-65*np.exp(-.5*(radius/23)**2)
    result = radial.radial_beam_centre(image, 20)
    assert result['valid'], result['reason']
    assert result['profile_kind'] == 'smooth'
    assert len(result['bright_radii_px']) == 1
    assert result['dark_radii_px'] == []
    assert result['quality']['ring_evidence'] == 'broad_peak_without_dark_minimum'
    assert result['quality']['dark_ring_checks'] == []
    assert result['centre'] == pytest.approx([167.3, 153.7], abs=.3)


def test_smooth_envelope_uses_its_valid_centre_after_profile_validation():
    image = smooth_spot(sigmas=(25, 8), angle=1.1)
    seed = gaussian.gaussian_beam_overlay(image, 15)
    result = radial.radial_beam_centre(image, 15, gaussian_fit=seed)
    assert result['valid'], result['reason']
    assert result['centre'] == seed['centre']
    assert result['seed_used']
    assert result['quality']['centre_basis'] == 'gaussian_envelope'
    assert len(result['profile_intensity']) >= 40
    seed.update(valid=False, reason='Gaussian model does not describe this spot reliably')
    rejected = radial.radial_beam_centre(image, 15, gaussian_fit=seed)
    assert not rejected['valid']
    assert 'reliable Gaussian envelope' in rejected['reason']


def test_resolved_rings_refine_a_centre_biased_by_displaced_illumination_envelope():
    y, x = np.indices((220, 240), dtype=float)
    centre = np.array([113.3, 103.7])
    ring_radius = np.hypot(x-centre[0], y-centre[1])
    envelope_radius = np.hypot(x-centre[0]-6, y-centre[1]-3)
    image = 7+120*np.exp(-.5*(envelope_radius/35)**2)*(1+.2*np.cos(2*np.pi*ring_radius/20))
    result = radial.radial_beam_centre(image, 15)
    assert result['valid'], result['reason']
    assert result['centre'] == pytest.approx(centre, abs=.3)
    assert np.linalg.norm(np.subtract(result['quality']['initial_profile_centre'], centre)) > 1
    assert result['quality']['ring_refinement_shift_px'] > 1
    assert result['quality']['ring_trace_profile'] == 'bandpassed_dark_minima'
    assert all(check['angular_coverage'] >= .8 for check in result['quality']['dark_ring_checks'])


def test_illumination_seed_offset_beyond_point_three_sigma_is_recoverable():
    y, x = np.indices((220, 240), dtype=float)
    centre = np.array([113.3, 103.7])
    radius = np.hypot(x-centre[0], y-centre[1])
    image = (7+100*np.exp(-.5*(radius/30)**2+.45*(x-centre[0])/30)
             *(1+.5*np.cos(2*np.pi*radius/12)))
    seed = gaussian.gaussian_beam_overlay(image, 15)
    assert np.linalg.norm(np.subtract(seed['centre'], centre)) > .3*seed['sigma_minor_px']
    result = radial.radial_beam_centre(image, 15, gaussian_fit=seed)
    assert result['valid'], result['reason']
    assert result['centre'] == pytest.approx(centre, abs=.2)
    diagnostic = result['quality']['optimizer']
    assert diagnostic['success']
    assert diagnostic['offset_px'] > .3*seed['sigma_minor_px']
    assert diagnostic['offset_px'] < diagnostic['bound_px']
    assert diagnostic['bound_px'] <= .5*diagnostic['visible_margin_px']


def test_optimizer_failure_retains_convergence_and_search_diagnostics(monkeypatch):
    from types import SimpleNamespace
    image = rings()
    seed = gaussian.gaussian_beam_overlay(image, 15)
    failed = SimpleNamespace(x=np.asarray(seed['centre']), success=False, status=1,
                             message='Maximum number of function evaluations exceeded.', nfev=80, fun=1.)
    monkeypatch.setattr(radial, 'minimize', lambda *args, **kwargs: failed)
    result = radial.radial_beam_centre(image, 15, gaussian_fit=seed)
    assert not result['valid']
    diagnostic = result['quality']['optimizer']
    assert not diagnostic['success']
    assert diagnostic['message'] == failed.message
    assert diagnostic['nfev'] == 80
    assert diagnostic['offset_px'] == 0
    assert diagnostic['bound_px'] > 0


def test_partial_ring_pattern_is_invalid_instead_of_using_the_gaussian_seed():
    image = rings()
    y, x = np.indices(image.shape)
    angle = np.arctan2(y-86.8, x-99.3)
    image[np.abs(angle) < .6] = 7
    result = radial.radial_beam_centre(image, 15)
    assert not result['valid']
    assert result['method'] == 'radial_profile'
    assert result['reason']


def test_discordant_dark_rings_are_not_forced_to_share_a_centre():
    y, x = np.indices((190, 210), dtype=float)
    r1 = np.hypot(x-99.3, y-86.8)
    r2 = np.hypot(x-105.3, y-86.8)
    image = 7+150*np.exp(-.5*(r1/28)**2)*(1-.65*np.exp(-.5*((r1-8)/1.5)**2)
                                              -.65*np.exp(-.5*((r2-25)/1.5)**2))
    result = radial.radial_beam_centre(image, 15)
    assert not result['valid']
    assert result['reason']


@pytest.mark.parametrize('image', [np.zeros((80, 80)), np.full((80, 80), 120),
                                  np.full((80, 80), np.nan), rings((2, 86.8))])
def test_missing_dark_invalid_or_roi_clipped_images_are_rejected(image):
    result = radial.radial_beam_centre(image, 15)
    assert not result['valid']
    assert result['reason']
    json.dumps(result, allow_nan=False)


def test_saturation_and_several_comparable_beams_are_rejected_with_supplied_seed():
    original = smooth_spot()
    seed = gaussian.gaussian_beam_overlay(original, 15)
    saturated = original.copy()
    saturated[65:79, 77:91] = 255
    result = radial.radial_beam_centre(saturated, 15, gaussian_fit=seed)
    assert not result['valid']
    assert 'saturat' in result['reason']
    y, x = np.indices((180, 220), dtype=float)
    image = 7+170*np.exp(-((x-60)**2+(y-90)**2)/(2*12**2))
    image += 150*np.exp(-((x-160)**2+(y-90)**2)/(2*12**2))
    result = radial.radial_beam_centre(image, 15)
    assert not result['valid']
    assert 'ambiguous' in result['reason']


def test_visible_guard_cannot_be_bypassed_by_a_supplied_valid_gaussian():
    image = smooth_spot()
    seed = gaussian.gaussian_beam_overlay(image, 15)
    clipped = image[:, 80:]
    forged = dict(seed, centre=[seed['centre'][0]-80, seed['centre'][1]])
    result = radial.radial_beam_centre(clipped, 15, gaussian_fit=forged)
    assert not result['valid']
    assert 'ROI' in result['reason']


@pytest.mark.parametrize('offset', [(0, 0), (10, -5), (-8, 6)])
def test_smooth_iris_clipping_produces_signed_feedback_without_requiring_rings(offset):
    y, x = np.indices((151, 151), dtype=float)
    opened = 210*np.exp(-((x-75)**2+(y-75)**2)/(2*15**2))
    closed = opened*(((x-75-offset[0])**2+(y-75-offset[1])**2) < 23**2)*.7
    opened_fit = radial.radial_beam_centre(opened, 5)
    closed_fit = radial.radial_beam_centre(closed, 5)
    assert opened_fit['valid'], opened_fit['reason']
    assert closed_fit['valid'], closed_fit['reason']
    assert opened_fit['profile_kind'] == closed_fit['profile_kind'] == 'smooth'
    assert opened_fit['method'] == closed_fit['method'] == 'radial_profile'
    residual = np.subtract(closed_fit['centre'], opened_fit['centre'])
    if offset == (0, 0):
        assert np.linalg.norm(residual) < .15
    else:
        assert np.dot(residual, offset) > 0
        assert np.linalg.norm(residual) > 1


@pytest.mark.parametrize('sigma', [6.6, 5.72])
def test_small_resolved_offcentre_iris_retains_smooth_profile_feedback(sigma):
    y, x = np.indices((97, 97), dtype=float)
    dx, dy = x-48, y-48
    opened = 2+205*np.exp(-.5*((dx/sigma)**2+(dy/(.88*sigma))**2))
    aperture = np.clip(7.4-np.hypot(dx+8, dy-5)+.5, 0, 1)
    closed = 2+(opened-2)*aperture
    # The controller measures a 3x3-blurred median image.
    opened = radial.cv2.GaussianBlur(opened.astype(np.float32), (3, 3), 0)
    closed = radial.cv2.GaussianBlur(closed.astype(np.float32), (3, 3), 0)
    open_fit = radial.radial_beam_centre(opened, 8)
    closed_fit = radial.radial_beam_centre(closed, 8)
    assert open_fit['valid'], open_fit['reason']
    assert closed_fit['valid'], closed_fit['reason']
    assert closed_fit['profile_kind'] == 'smooth'
    assert closed_fit['quality']['radius_range_px'][1] >= 4*closed_fit['quality']['smoothing_sigma_px']
    residual = np.subtract(closed_fit['centre'], open_fit['centre'])
    assert np.dot(residual, [-8, 5]) > 0
    assert np.linalg.norm(residual) > 1


@pytest.mark.parametrize('layout', ['rgb', 'packed_flat', 'packed_rows', 'float32', 'uint16'])
def test_camera_dtype_and_packed_rgb_layouts_share_the_same_pixels(layout):
    image = np.rint(rings()).astype(np.uint8)
    rgb = np.repeat(image[:, :, None], 3, axis=2)
    height, width = image.shape
    if layout == 'rgb':
        camera = rgb
    elif layout == 'packed_flat':
        camera = rgb.transpose(2, 0, 1).reshape(-1)
    elif layout == 'packed_rows':
        camera = rgb.transpose(2, 0, 1).reshape(height*3, width)
    else:
        camera = image.astype(layout)
    result = radial.radial_beam_centre(camera, 15, width=width, height=height)
    assert result['valid'], result['reason']
    assert result['centre'] == pytest.approx([99.3, 86.8], abs=.25)


def test_cache_reuses_gaussian_seed_and_returns_independent_results(monkeypatch):
    radial._cached_radial.cache_clear()
    gaussian._cached_overlay.cache_clear()
    original = gaussian.gaussian_beam_overlay
    calls = []
    def tracked(*args, **kwargs):
        calls.append(1)
        return original(*args, **kwargs)
    monkeypatch.setattr(gaussian, 'gaussian_beam_overlay', tracked)
    image = rings()
    gaussian.cached_gaussian_beam_overlay(image, 15)
    result = radial.cached_radial_beam_centre(image, 15)
    assert result['valid'], result['reason']
    assert len(calls) == 1
    result['centre'][0] = -123
    result['profile_intensity'].clear()
    again = radial.cached_radial_beam_centre(image.copy(), 15)
    assert len(calls) == 1
    assert again['centre'][0] > 0
    assert again['profile_intensity']
    radial.cached_radial_beam_centre(image, 16)
    assert len(calls) == 2
