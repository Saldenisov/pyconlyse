"""Bounded, current-frame radial beam centre; no optical propagation law.

The Gaussian supplies an envelope centre and length scale. A measured free
radial profile validates a smooth envelope. Resolved dark oscillations add
shared-centre constraints, checked by independently traced minima and sectors.
"""

from copy import deepcopy
from functools import lru_cache
from time import perf_counter

import numpy as np
from scipy.ndimage import gaussian_filter1d
from scipy.optimize import minimize
from scipy.signal import find_peaks

from .beam_gaussian import gaussian_beam_overlay, cached_gaussian_beam_overlay
from .beam_metrics import _grayscale_camera_image, cv2
from .fit_cache import singleflight_cached

RADIAL_CENTRE_VERSION = 'radial_profile_v5'


@lru_cache(maxsize=8)
def _cached_radial(pixels, shape, threshold):
    gray = np.frombuffer(pixels, dtype=np.float32).reshape(shape)
    seed = cached_gaussian_beam_overlay(gray, threshold)
    return radial_beam_centre(gray, threshold, gaussian_fit=seed)


def cached_radial_beam_centre(image, threshold, width=None, height=None):
    """Cache identical pixels; callers receive independent mutable results."""
    try:
        gray = _grayscale_camera_image(image, width=width, height=height).astype(np.float32)
        return deepcopy(singleflight_cached(_cached_radial, gray.tobytes(), gray.shape, float(threshold)))
    except (ValueError, TypeError, OverflowError) as exc:
        return dict(valid=False, reason=str(exc), centre=None, method='radial_profile',
                    estimator_version=RADIAL_CENTRE_VERSION, profile_kind=None, seed_used=False,
                    gaussian_centre=None, bright_radii_px=[], dark_radii_px=[],
                    profile_radii_px=[], profile_intensity=[], angular_scatter={},
                    quality={}, evaluations=0, elapsed_ms=0.)


def _circle(points, initial, radius):
    """Small robust geometric circle fit, with a free centre and radius."""
    p = np.r_[initial, radius].astype(float)
    for _ in range(7):
        dx = points[:, 0]-p[0]
        dy = points[:, 1]-p[1]
        distance = np.maximum(np.hypot(dx, dy), 1.e-6)
        residual = distance-p[2]
        scale = max(.35, 1.4826*float(np.median(np.abs(residual-np.median(residual)))))
        weight = 1/np.sqrt(np.maximum(1., np.abs(residual)/(1.5*scale)))
        jac = np.column_stack((-dx/distance, -dy/distance, -np.ones(len(points))))
        change = np.linalg.lstsq(jac*weight[:, None], -residual*weight, rcond=None)[0]
        p += change
        if np.linalg.norm(change) < .002:
            break
    residual = np.hypot(points[:, 0]-p[0], points[:, 1]-p[1])-p[2]
    scatter = 1.4826*float(np.median(np.abs(residual-np.median(residual))))
    return p, scatter


def _shared_circle_centre(point_sets, initial, radii):
    """Fit measured extrema with one centre and independently free radii."""
    points = np.vstack(point_sets)
    ids = np.concatenate([np.full(len(pts), i, dtype=int) for i, pts in enumerate(point_sets)])
    counts = np.bincount(ids)
    p = np.r_[initial, radii].astype(float)
    for _ in range(9):
        dx, dy = points[:, 0]-p[0], points[:, 1]-p[1]
        distance = np.maximum(np.hypot(dx, dy), 1.e-6)
        residual = distance-p[2:][ids]
        scale = max(.35, 1.4826*float(np.median(np.abs(residual-np.median(residual)))))
        weight = 1/np.sqrt(counts[ids]*np.maximum(1., np.abs(residual)/(1.5*scale)))
        jac = np.zeros((len(points), len(p)))
        jac[:, 0], jac[:, 1] = -dx/distance, -dy/distance
        jac[np.arange(len(points)), 2+ids] = -1
        change = np.linalg.lstsq(jac*weight[:, None], -residual*weight, rcond=None)[0]
        p += change
        if np.linalg.norm(change) < .002:
            break
    return p[:2]


def radial_beam_centre(image, threshold, width=None, height=None, *, gaussian_fit=None):
    """Return JSON-safe radial-centre diagnostics in 0-based camera pixels.

    Every beam uses a Gaussian envelope and measured free radial profile.
    A smooth profile validates the Gaussian envelope centre; measured dark
    oscillations add independent ring constraints. Incomplete or discordant
    rings are invalid. Smooth non-Gaussian envelopes are not forced to a seed.
    Gaussian model mismatch alone does not reject an independently valid ring
    centre. elapsed_ms excludes a supplied Gaussian fit; it is not a deadline.
    """
    started = perf_counter()
    output = dict(valid=False, reason='', centre=None, method='radial_profile',
                  estimator_version=RADIAL_CENTRE_VERSION, profile_kind=None, seed_used=False,
                  gaussian_centre=None, bright_radii_px=[], dark_radii_px=[],
                  profile_radii_px=[], profile_intensity=[], angular_scatter={},
                  quality={}, evaluations=0, elapsed_ms=0.)

    def finish(reason='', valid=False, method='radial_profile'):
        output.update(valid=bool(valid), reason=reason, method=method,
                      elapsed_ms=float(1000*(perf_counter()-started)))
        return output

    try:
        threshold = float(threshold)
        gray = _grayscale_camera_image(image, width=width, height=height).astype(np.float32)
        if (cv2 is None or gray.ndim != 2 or min(gray.shape) < 16
                or not np.isfinite(gray).all() or not np.isfinite(threshold) or threshold < 0):
            return finish('Camera frame or threshold is invalid for radial fitting')
        gaussian = gaussian_fit if gaussian_fit is not None else gaussian_beam_overlay(gray, threshold)
        seed = np.asarray(gaussian.get('centre'), dtype=float)
        sigma = float(gaussian.get('sigma_minor_px', 0))
        major = float(gaussian.get('sigma_major_px', 0))
        seed_usable = (bool(gaussian.get('valid')) or
                       gaussian.get('reason') == 'Gaussian model does not describe this spot reliably')
        if (not seed_usable or seed.shape != (2,) or not np.isfinite(seed).all()
                or not np.isfinite([sigma, major]).all() or sigma < 2 or major < sigma
                or not (0 < seed[0] < gray.shape[1]-1 and 0 < seed[1] < gray.shape[0]-1)):
            return finish(gaussian.get('reason') or 'Gaussian search seed is unavailable')
        output['gaussian_centre'] = seed.tolist()

        # Median filtering removes isolated sensor pixels before visibility and
        # saturation checks. It is not used to conceal an extended saturated core.
        clean = cv2.medianBlur(gray, 3)
        small_sigma = float(np.clip(sigma*.034, .65, 2.5))
        smooth = cv2.GaussianBlur(clean, (0, 0), small_sigma)
        border = np.concatenate((smooth[0], smooth[-1], smooth[:, 0], smooth[:, -1]))
        background = float(np.median(border))
        noise = max(1., 1.4826*float(np.median(np.abs(border-background))))
        floor = max(threshold, background+4*noise)
        contours, _ = cv2.findContours(np.uint8(smooth >= floor), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        contours = sorted((c for c in contours if cv2.contourArea(c) >= 25),
                          key=cv2.contourArea, reverse=True)
        if not contours:
            return finish('No extended visible beam is available for radial fitting')
        component = contours[0]
        if len(contours) > 1 and cv2.contourArea(contours[1]) >= .25*cv2.contourArea(component):
            return finish('Several comparable beams make the radial centre ambiguous')
        bx, by, bw, bh = cv2.boundingRect(component)
        if bx <= 0 or by <= 0 or bx+bw >= gray.shape[1] or by+bh >= gray.shape[0]:
            return finish('Beam is clipped by the camera ROI')
        mask = np.zeros(gray.shape, dtype=np.uint8)
        cv2.drawContours(mask, [component], -1, 1, cv2.FILLED)
        if cv2.pointPolygonTest(component, tuple(seed), False) < 0:
            return finish('Gaussian search seed lies outside the visible beam')
        if np.count_nonzero((clean >= 250) & (mask != 0)) > 8:
            return finish('Extended beam saturation prevents radial fitting')
        amplitude = float(np.percentile(smooth[mask != 0], 99))-background
        if amplitude <= max(8., 4*noise):
            return finish('Beam contrast is too low for radial fitting')

        # Camera edges and the independently observed footprint bound sampling;
        # no frame-specific centre, ring radius or pixel-size ROI is assumed.
        distance = cv2.distanceTransform(mask, cv2.DIST_L2, cv2.DIST_MASK_PRECISE)
        margin = float(distance[int(round(seed[1])), int(round(seed[0]))])
        outer = min(1.8*sigma, .94*margin)
        # Resolve the footprint relative to the smoothing PSF, rather than an
        # absolute eight-pixel radius that excluded small but well-resolved irises.
        if outer < max(3., 4*small_sigma):
            return finish('Visible beam has insufficient radial sampling margin')
        radii = np.linspace(0, outer, min(128, max(40, int(np.ceil(outer/.5))+1))).astype(np.float32)
        step = float(radii[1]-radii[0])
        angles = np.linspace(0, 2*np.pi, 96, endpoint=False).astype(np.float32)
        ux, uy = np.cos(angles)[:, None], np.sin(angles)[:, None]
        dx, dy = ux*radii, uy*radii

        def polar(im, at):
            return cv2.remap(im, dx+np.float32(at[0]), dy+np.float32(at[1]), cv2.INTER_LINEAR,
                             borderMode=cv2.BORDER_CONSTANT)

        prominence = max(2.5*noise, .018*amplitude)
        separation = max(2, int(np.ceil(2*small_sigma/step)))

        def extrema(z):
            profile = gaussian_filter1d(np.median(z, axis=0), max(.45, .5*small_sigma/step))
            bright, _ = find_peaks(profile, prominence=prominence, distance=separation)
            dark, properties = find_peaks(-profile, prominence=prominence, distance=separation)
            return profile, bright, dark, properties

        initial_polar = polar(smooth, seed)
        profile, bright, dark, _ = extrema(initial_polar)
        output.update(profile_radii_px=radii.astype(float).tolist(), profile_intensity=profile.astype(float).tolist(),
                      bright_radii_px=radii[bright].astype(float).tolist(), dark_radii_px=radii[dark].astype(float).tolist())
        output['quality'].update(radius_range_px=[float(radii[0]), float(outer)], angular_samples=96,
                                 radial_samples=len(radii), smoothing_sigma_px=small_sigma,
                                 visible_pixels=int(mask.sum()))

        # A single broad bright maximum can be a hollow/elliptical envelope;
        # resolved interior dark minima supply the diffraction constraints.
        oscillatory = bool(len(dark))
        output['profile_kind'] = 'oscillatory' if oscillatory else 'smooth'
        if not oscillatory:
            # With no resolved interior minima, circular-profile variance can
            # drift on an elliptical or asymmetric envelope. The composed
            # estimator is explicitly the valid envelope centre, constrained
            # by the measured opposite-sector profile. This decision precedes
            # radial optimisation, rather than rescuing a failed optimum.
            output.update(centre=seed.tolist(), seed_used=True)
            opposite = initial_polar[:48]-initial_polar[48:]
            opposite_rmse = float(np.sqrt(np.mean(opposite**2)))
            output['angular_scatter'] = dict(opposite_rmse_counts=opposite_rmse,
                                             opposite_relative_rmse=opposite_rmse/amplitude)
            coverage = float(np.mean(polar(mask.astype(np.float32), seed) >= .99))
            output['quality'].update(centre_basis='gaussian_envelope', visible_sample_fraction=coverage,
                                     gaussian_seed_valid=bool(gaussian.get('valid')),
                                     ring_evidence='broad_peak_without_dark_minimum' if len(bright) else 'smooth_profile',
                                     ring_checks=[], dark_ring_checks=[])
            if not gaussian.get('valid'):
                return finish('Smooth measured profile requires a reliable Gaussian envelope')
            if outer < .5*sigma:
                return finish('Visible radial profile samples too little of the Gaussian envelope')
            if coverage < .85 or opposite_rmse > .25*amplitude:
                return finish('Opposite angular sectors do not support a common smooth-profile centre')
            return finish(valid=True)
        large_sigma = max(4*small_sigma, .23*sigma)
        band = smooth-cv2.GaussianBlur(clean, (0, 0), large_sigma)
        usable_r = radii >= max(1.5, .1*sigma)
        scale = max(2*noise, .05*amplitude)
        # Illumination can displace the envelope seed by more than 0.3 sigma.
        # Limit search by both beam scale and measured distance to the ROI edge;
        # independent ring geometry/coverage, rather than seed proximity, decides.
        bound = min(max(2., .6*sigma), max(2., .5*margin))

        def objective(at):
            output['evaluations'] += 1
            offset = np.linalg.norm(at-seed)
            if offset >= bound:
                return 1000.+float(offset)
            z = polar(band, at)[:, usable_r]
            residual = (z-np.median(z, axis=0))/scale
            return float(np.mean(np.sqrt(1+residual*residual)-1))

        simplex_step = max(.5, min(1.2, .03*sigma))
        # Two scale-derived grids cover both small seed errors and illumination
        # displacements, without skipping the basin of a fine ring pattern.
        starts = [seed]
        for coarse_step in sorted({.18*sigma, .55*bound}):
            starts.extend(seed+[ix*coarse_step, iy*coarse_step]
                          for ix in [-1, 0, 1] for iy in [-1, 0, 1]
                          if (ix or iy) and np.hypot(ix*coarse_step, iy*coarse_step) < .95*bound)
        initial = starts[int(np.argmin([objective(at) for at in starts]))]
        fitted = minimize(objective, initial, method='Nelder-Mead',
                          options={'initial_simplex':np.array([initial, initial+[simplex_step, 0], initial+[0, simplex_step]]),
                                   'maxfev':80, 'xatol':.04, 'fatol':5.e-5})
        centre = np.asarray(fitted.x)
        output['centre'] = centre.tolist()
        output['seed_used'] = bool(np.linalg.norm(centre-seed) < .05)
        output['quality']['optimizer'] = dict(success=bool(fitted.success), message=str(fitted.message),
                                              status=int(fitted.status), offset_px=float(np.linalg.norm(centre-seed)),
                                              bound_px=float(bound), nfev=int(fitted.nfev),
                                              evaluations=int(output['evaluations']), coarse_evaluations=len(starts),
                                              visible_margin_px=margin)
        if not fitted.success or np.linalg.norm(centre-seed) >= .95*bound:
            return finish('Bounded diffraction-profile fit did not converge within its search region')
        output['quality'].update(initial_profile_centre=seed.tolist(), ring_profile_objective=float(fitted.fun),
                                 ring_refinement_shift_px=float(np.linalg.norm(centre-seed)),
                                 ring_refinement_evaluations=int(fitted.nfev))
        z = polar(smooth, centre)
        profile, bright, dark, properties = extrema(z)
        oscillatory = bool(len(dark))
        output.update(profile_intensity=profile.astype(float).tolist(),
                      bright_radii_px=radii[bright].astype(float).tolist(), dark_radii_px=radii[dark].astype(float).tolist(),
                      profile_kind='oscillatory' if oscillatory else 'smooth')
        coverage = float(np.mean(polar(mask.astype(np.float32), centre)[:, usable_r] >= .99))
        if coverage < .98:
            return finish('Diffraction pattern is incomplete in the visible beam ROI')
        if not oscillatory:
            return finish('Detected dark minima were not retained at the diffraction centre')

        ring_checks = []
        ring_points = []
        max_sector_shift = 0.
        # Prefer dark minima; a single independently measured extremum is still
        # useful evidence. Its angular coverage and centre consistency decide
        # acceptance, rather than an arbitrary requirement for two rings.
        trace_z = polar(band, centre)
        _, trace_bright, trace_dark, _ = extrema(trace_z)
        if not len(trace_dark):
            return finish('Measured dark minima are not resolved in diffraction contrast')
        selected = dark[np.argsort(properties['prominences'])[-4:]]
        chosen = []
        for index in selected:
            matched = trace_dark[int(np.argmin(np.abs(radii[trace_dark]-radii[index])))]
            if abs(float(radii[matched]-radii[index])) > max(3*small_sigma, 2*step):
                return finish('Raw dark minima disagree with measured diffraction contrast')
            chosen.append(matched)
        features = np.unique(chosen)
        if len(features) != len(chosen):
            return finish('Dark diffraction minima cannot be independently resolved')
        chosen = features
        sign = 1
        output['quality']['ring_trace_profile'] = 'bandpassed_dark_minima'
        evidence = ('multiple_dark_minima' if len(dark) >= 2 else
                    'single_dark_minimum' if len(dark) else 'bright_maxima_only')
        output['quality'].update(ring_evidence=evidence, weak_ring_evidence=bool(len(dark) < 2))
        for index in sorted(chosen):
            others = np.abs(radii[features]-radii[index])
            if np.any(others > 0):
                spacing = float(np.min(others[others > 0]))
            else:
                neighbours = np.abs(radii[np.r_[trace_bright, features]]-radii[index])
                neighbours = neighbours[neighbours > 0]
                spacing = (2*float(np.min(neighbours)) if len(neighbours) else
                           2*min(float(radii[index]), float(outer-radii[index])))
            half_width = max(2*step, min(.23*spacing, .45*float(radii[index])))
            ids = np.flatnonzero(np.abs(radii-radii[index]) <= half_width)
            if len(ids) < 5:
                return finish('Dark minima are not spatially resolved')
            local = gaussian_filter1d(trace_z[:, ids], .55, axis=1)
            at = np.argmin(sign*local, axis=1)
            rows = np.arange(len(angles))
            depth = np.minimum(sign*local[:, 0], sign*local[:, -1])-sign*local[rows, at]
            good = (at > 0) & (at < len(ids)-1) & (depth > max(.35*noise, .08*prominence))
            fraction = float(np.mean(good))
            if fraction < .8:
                return finish('Diffraction extrema do not cover sufficient angular sectors')
            rows = rows[good]
            at = at[good]
            a, b, c = local[rows, at-1], local[rows, at], local[rows, at+1]
            correction = np.clip(.5*(a-c)/(a-2*b+c+1.e-8), -.5, .5)
            observed_r = radii[ids[at]]+correction*step
            pts = centre+np.column_stack((np.cos(angles[good]), np.sin(angles[good])))*observed_r[:, None]
            circle, scatter = _circle(pts, centre, float(radii[index]))
            centre_shift = float(np.linalg.norm(circle[:2]-centre))
            for sector in range(4):
                keep = ((rows//24) != sector)
                if np.count_nonzero(keep) < 40:
                    return finish('Insufficient sectors for independent dark-ring checks')
                omitted, _ = _circle(pts[keep], circle[:2], circle[2])
                max_sector_shift = max(max_sector_shift, float(np.linalg.norm(omitted[:2]-circle[:2])))
            check = dict(centre=circle[:2].tolist(), radius_px=float(circle[2]), angular_coverage=fraction,
                         radial_mad_px=scatter, centre_shift_px=centre_shift,
                         feature='dark_minimum' if sign > 0 else 'bright_maximum')
            ring_checks.append(check)
            ring_points.append(pts)
            if scatter > max(.8, .08*circle[2]):
                output['quality']['ring_checks'] = ring_checks
                output['quality']['dark_ring_checks'] = ring_checks if len(dark) else []
                return finish('Independently traced rings disagree with a shared radial centre')

        # Contrast symmetry initialises the geometry; measured extrema supply
        # the final common centre. Retain independently fitted centres and apply
        # the same disagreement limit, so genuinely discordant rings still fail.
        contrast_centre = centre.copy()
        centre = _shared_circle_centre(ring_points, centre, [check['radius_px'] for check in ring_checks])
        output.update(centre=centre.tolist(), seed_used=bool(np.linalg.norm(centre-seed) < .05))
        output['quality'].update(band_profile_centre=contrast_centre.tolist(),
                                 joint_circle_shift_px=float(np.linalg.norm(centre-contrast_centre)),
                                 joint_circle_seed_offset_px=float(np.linalg.norm(centre-seed)))
        if not np.isfinite(centre).all() or np.linalg.norm(centre-seed) >= .95*bound:
            return finish('Shared diffraction-circle centre lies outside its search region')
        for check in ring_checks:
            check['centre_shift_px'] = float(np.linalg.norm(np.asarray(check['centre'])-centre))
        if any(check['centre_shift_px'] > max(.9, .04*sigma) for check in ring_checks):
            output['quality'].update(ring_checks=ring_checks, dark_ring_checks=ring_checks)
            return finish('Independently traced rings disagree with a shared radial centre')
        profile, bright, dark, _ = extrema(polar(smooth, centre))
        output.update(profile_intensity=profile.astype(float).tolist(),
                      bright_radii_px=radii[bright].astype(float).tolist(), dark_radii_px=radii[dark].astype(float).tolist())
        coverage = float(np.mean(polar(mask.astype(np.float32), centre)[:, usable_r] >= .99))
        if not len(dark) or coverage < .98:
            return finish('Measured dark rings are incomplete at their shared centre')
        angular = polar(band, centre)[:, usable_r]
        radial = np.median(angular, axis=0)
        residual = angular-radial
        coherence = float(np.mean(radial**2)/(np.mean(angular**2)+1.e-8))
        angular_rmse = float(np.sqrt(np.mean(residual**2)))
        output['angular_scatter'] = dict(rmse_counts=angular_rmse, radial_coherence=coherence,
                                         sector_max_shift_px=max_sector_shift)
        output['quality'].update(ring_checks=ring_checks, dark_ring_checks=ring_checks if len(dark) else [], visible_sample_fraction=coverage,
                                 centre_basis='diffraction_profile',
                                 radial_objective=float(np.mean(np.sqrt(1+(residual/scale)**2)-1)),
                                 gaussian_seed_valid=bool(gaussian.get('valid')))
        if max_sector_shift > max(1.2, .05*sigma) or coherence < .45:
            return finish('Diffraction sectors do not support a stable common radial centre')
        return finish(valid=True)
    except (ValueError, TypeError, KeyError, IndexError, FloatingPointError, np.linalg.LinAlgError) as exc:
        return finish(str(exc))
