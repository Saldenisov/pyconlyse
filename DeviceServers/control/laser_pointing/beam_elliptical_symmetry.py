"""Measured angular intensity symmetry on fixed Gaussian sampling ellipses.

This module never estimates or adjusts a centre. Gaussian level labels specify
sampling geometry, not observed isophotes or an imposed radial intensity law.
"""

from copy import deepcopy
from functools import lru_cache
from time import perf_counter

import numpy as np
from scipy.ndimage import gaussian_filter, map_coordinates


ELLIPTICAL_SYMMETRY_VERSION = 'gaussian_elliptical_intensity_v1'
_LEVELS = np.linspace(.20, .80, 61)
_ANGLES = np.deg2rad(np.arange(360))


def _empty_result():
    return dict(valid=False, reason='', method='gaussian_elliptical_intensity',
                estimator_version=ELLIPTICAL_SYMMETRY_VERSION, centre=None,
                symmetry_error_pct=None, opposite_asymmetry_pct=None,
                dim_side_xy_pct=None,
                ellipse_axis_ratio_pct=None, per_level=[], diagnostics={}, elapsed_ms=0.,
                settings=dict(level_min=.20, level_max=.80, level_step=.01, level_count=61,
                              angular_samples=360, normal_band_width_px=3,
                              normal_band_offsets_px=[-1., 0., 1.], smoothing_sigma_px=1.,
                              angle_convention='0=positive Gaussian major axis;90=positive minor axis;camera+y downward',
                              centre_source='valid_gaussian_2d',
                              normalization='one border-median background and Gaussian amplitude per frame'))


def elliptical_intensity_symmetry(image, gaussian_fit=None, threshold=20, width=None, height=None):
    """Return JSON-safe angular L1 and opposite-ray asymmetry, in percent.

    Gaussian centre/covariance are fixed. The metric uses 61 measured ellipses
    and 360 angles; a centred 13x72 diagnostic map is exported for display.
    Invalid measurements have None metrics, never a fabricated zero. A supplied
    Gaussian is reused without fitting. elapsed_ms includes fitting otherwise.
    """
    started = perf_counter()
    result = _empty_result()

    def finish(reason='', valid=False):
        if not valid:
            result.update(symmetry_error_pct=None, opposite_asymmetry_pct=None, dim_side_xy_pct=None, per_level=[])
        result.update(valid=bool(valid), reason=reason, elapsed_ms=float(1000*(perf_counter()-started)))
        return result

    try:
        # Lazy imports permit callers in the fit/measurement stack without an
        # eager beam_gaussian <-> beam_metrics dependency cycle.
        from .beam_metrics import _grayscale_camera_image, _visibility_from_gray, cv2
        gray = _grayscale_camera_image(image, width=width, height=height)
        threshold = float(threshold)
        if (cv2 is None or gray.ndim != 2 or min(gray.shape) < 16 or not np.isfinite(gray).all()
                or not np.isfinite(threshold) or threshold < 0):
            return finish('Camera frame or threshold is invalid for elliptical intensity symmetry')
        fit = gaussian_fit
        if fit is None:
            from .beam_gaussian import gaussian_beam_overlay
            fit = gaussian_beam_overlay(gray, threshold)
        if not isinstance(fit, dict) or not fit.get('valid'):
            return finish((fit.get('reason') if isinstance(fit, dict) else '') or 'A valid Gaussian fit is required')
        centre = np.asarray(fit.get('centre'), dtype=float)
        major = float(fit.get('sigma_major_px', 0.))
        minor = float(fit.get('sigma_minor_px', 0.))
        angle = float(fit.get('major_axis_angle_deg', np.nan))
        amplitude = float(fit.get('amplitude', 0.))
        if (centre.shape != (2,) or not np.isfinite(centre).all()
                or not np.isfinite([major, minor, angle, amplitude]).all()
                or minor <= 0 or major < minor or amplitude <= 0):
            return finish('Gaussian centre, covariance or amplitude is invalid')
        result.update(centre=centre.tolist(), ellipse_axis_ratio_pct=100.*minor/major)

        visibility = _visibility_from_gray(gray, threshold)
        result['diagnostics']['visibility_status'] = str(visibility['status'])
        if not visibility['beam_visible'] or visibility['ambient_light_high']:
            return finish(visibility['message'])
        border = np.r_[gray[0], gray[-1], gray[:, 0], gray[:, -1]]
        background = float(np.median(border))
        noise = 1.4826*float(np.median(np.abs(border-background)))
        if amplitude <= max(8., 4*noise):
            return finish('Gaussian amplitude is too weak for elliptical intensity symmetry')
        result['settings'].update(background=background, normalization_amplitude=amplitude)

        # Independently check the visible footprint even for a caller-supplied fit.
        contour_image = cv2.GaussianBlur(gray.astype(np.float32), (3, 3), 0)
        floor = max(threshold, background+max(4., 4*noise))
        contours, _ = cv2.findContours(np.uint8(contour_image >= floor), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        contours = sorted((c for c in contours if cv2.contourArea(c) >= 25), key=cv2.contourArea, reverse=True)
        if not contours:
            return finish('No extended visible beam is available for elliptical intensity symmetry')
        component = contours[0]
        if len(contours) > 1 and cv2.contourArea(contours[1]) >= .25*cv2.contourArea(component):
            return finish('Several comparable beams make elliptical intensity symmetry ambiguous')
        if cv2.pointPolygonTest(component, tuple(centre), False) < 0:
            return finish('Gaussian centre lies outside the visible beam')
        bx, by, bw, bh = cv2.boundingRect(component)
        if bx <= 0 or by <= 0 or bx+bw >= gray.shape[1] or by+bh >= gray.shape[0]:
            return finish('Beam is clipped by the camera ROI')
        mask = np.zeros(gray.shape, dtype=np.uint8)
        cv2.drawContours(mask, [component], -1, 1, cv2.FILLED)
        # Isolated sensor pixels do not constitute an extended saturated core.
        saturated = int(np.count_nonzero((cv2.medianBlur(gray.astype(np.float32), 3) >= 250) & (mask != 0)))
        result['diagnostics']['saturated_grayscale_pixels'] = saturated
        if saturated > 8:
            return finish('Extended beam saturation prevents elliptical intensity symmetry')

        phi = np.deg2rad(angle)
        rho = np.sqrt(-2*np.log(_LEVELS))[:, None]
        cosine, sine = np.cos(_ANGLES)[None, :], np.sin(_ANGLES)[None, :]
        u, v = major*rho*cosine, minor*rho*sine
        nu, nv = cosine/major, sine/minor
        norm = np.hypot(nu, nv)
        nu, nv = nu/norm, nv/norm
        source = gaussian_filter(gray, 1.)
        sampled = []
        margin = np.inf
        for offset in [-1., 0., 1.]:
            uu, vv = u+offset*nu, v+offset*nv
            x = centre[0]+np.cos(phi)*uu-np.sin(phi)*vv
            y = centre[1]+np.sin(phi)*uu+np.cos(phi)*vv
            margin = min(margin, float(x.min()), float(y.min()),
                         float(gray.shape[1]-1-x.max()), float(gray.shape[0]-1-y.max()))
            if margin <= 1.:
                return finish('Sampling ellipses are clipped by the camera ROI')
            sampled.append(map_coordinates(source, [y, x], order=1, mode='nearest'))
        measured = np.mean(sampled, axis=0)-background
        means = measured.mean(axis=1, keepdims=True)
        minimum_mean = float(means.min())
        result['diagnostics'].update(minimum_mean_signal_counts=minimum_mean,
                                     minimum_sampling_margin_px=float(margin), background_noise_counts=noise)
        if minimum_mean <= max(3., 3*noise) or not np.isfinite(measured).all():
            return finish('Sampling ellipses have insufficient measured signal')
        total = float(measured.sum())
        residual = measured-means
        opposite = measured-np.roll(measured, 180, axis=1)
        angular = np.abs(residual).sum(axis=1)/measured.sum(axis=1)
        opposite_by_level = np.abs(opposite).sum(axis=1)/(2*measured.sum(axis=1))
        result['symmetry_error_pct'] = float(100*np.abs(residual).sum()/total)
        result['opposite_asymmetry_pct'] = float(100*np.abs(opposite).sum()/(2*total))
        # First angular harmonic points toward the dim side in camera coordinates.
        # Opposite or multi-lobed defects can cancel even at high asymmetry.
        dim_u = -100. * float(np.sum(residual * cosine)) / total
        dim_v = -100. * float(np.sum(residual * sine)) / total
        result['dim_side_xy_pct'] = [float(dim_u*np.cos(phi) - dim_v*np.sin(phi)),
                                    float(dim_u*np.sin(phi) + dim_v*np.cos(phi))]
        result['per_level'] = [dict(relative_height=float(level), mean_signal_counts=float(mean),
                                    mean_relative_intensity=float(mean/amplitude),
                                    symmetry_error_pct=float(100*error), opposite_asymmetry_pct=float(100*odd))
                               for level, mean, error, odd in zip(_LEVELS, means[:, 0], angular, opposite_by_level)]
        relative = residual/means
        # Five-degree bins are centred on their labelled angle, including wrap.
        display = np.mean([np.roll(relative, shift, axis=1)[:, ::5]
                           for shift in [-2, -1, 0, 1, 2]], axis=0)[::5]
        result['diagnostics'].update(level_axis=_LEVELS[::5].tolist(), angle_deg=np.arange(0, 360, 5).tolist(),
                                     relative_deviation=display.tolist(),
                                     relative_deviation_min=float(relative.min()),
                                     relative_deviation_max=float(relative.max()))
        return finish(valid=True)
    except (ValueError, TypeError, KeyError, IndexError, OverflowError, FloatingPointError) as exc:
        return finish(str(exc))


@lru_cache(maxsize=8)
def _cached_elliptical(pixels, shape, threshold, geometry):
    gray = np.frombuffer(pixels, dtype=np.float64).reshape(shape)
    x, y, major, minor, angle, amplitude = geometry
    fit = dict(valid=True, centre=[x, y], sigma_major_px=major, sigma_minor_px=minor,
               major_axis_angle_deg=angle, amplitude=amplitude)
    return elliptical_intensity_symmetry(gray, fit, threshold)


def cached_elliptical_intensity_symmetry(image, gaussian_fit=None, threshold=20, width=None, height=None):
    """Singleflight identical pixels/geometry; return independently mutable data."""
    try:
        from .beam_metrics import _grayscale_camera_image
        from .fit_cache import singleflight_cached
        gray = np.asarray(_grayscale_camera_image(image, width=width, height=height), dtype=np.float64)
        fit = gaussian_fit
        if fit is None:
            from .beam_gaussian import cached_gaussian_beam_overlay
            fit = cached_gaussian_beam_overlay(gray, threshold)
        if not isinstance(fit, dict) or not fit.get('valid'):
            return elliptical_intensity_symmetry(gray, fit, threshold)
        geometry = tuple(float(value) for value in [*fit['centre'], fit['sigma_major_px'], fit['sigma_minor_px'],
                                                   fit['major_axis_angle_deg'], fit['amplitude']])
        if len(geometry) != 6 or not np.isfinite(geometry).all():
            return elliptical_intensity_symmetry(gray, fit, threshold)
        return deepcopy(singleflight_cached(_cached_elliptical, gray.tobytes(), gray.shape, float(threshold), geometry))
    except (ValueError, TypeError, KeyError, IndexError, OverflowError):
        return elliptical_intensity_symmetry(image, gaussian_fit, threshold, width, height)
