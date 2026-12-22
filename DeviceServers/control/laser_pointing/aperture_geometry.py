"""Image-derived signed aperture residuals; no device or network access.

The residual compares open and clipped images at one unchanged mirror pose.
It is not an absolute camera-centering target and has pixel units only.
"""
from math import isfinite

import numpy as np

from .beam_metrics import _grayscale_camera_image, _median_grayscale, cv2


class ApertureGeometryUnavailable(ValueError):
    """The images cannot identify a reliable aperture-centering residual."""


def aperture_image_residual(open_images, closed_images, threshold, *,
                            width=None, height=None, minimum_clipped_fraction=0.05,
                            centre_model='intensity_centroid'):
    """Compare a freshly open iris with its closed image at the same pose.

    Pulse amplitude is estimated from retained bright pixels before calculating
    missing light. Thus a uniformly dimmer pulse is not interpreted as clipping.
    A signed centroid difference supplies the feedback vector; missing-light
    fraction and retained-pixel agreement establish whether it is identifiable.
    """
    if cv2 is None:
        raise ApertureGeometryUnavailable("OpenCV is required for aperture geometry")
    threshold = float(threshold)
    if not isfinite(threshold) or threshold < 0:
        raise ValueError("aperture threshold must be finite and non-negative")
    if not 0 < float(minimum_clipped_fraction) < 1:
        raise ValueError("minimum clipped fraction must be between zero and one")
    if centre_model not in ('intensity_centroid', 'gaussian_2d', 'gaussian_radial'):
        raise ValueError('unknown aperture centre model')

    def median_image(images):
        frames = [_grayscale_camera_image(f, width=width, height=height) for f in images]
        if not frames or any(f.shape != frames[0].shape for f in frames):
            raise ApertureGeometryUnavailable("missing or mismatched aperture images")
        image = _median_grayscale(frames).astype(np.float32)
        if not np.isfinite(image).all() or min(image.shape) < 12:
            raise ApertureGeometryUnavailable("invalid aperture image")
        return cv2.GaussianBlur(image, (3, 3), 0)

    opened, closed = median_image(open_images), median_image(closed_images)
    if opened.shape != closed.shape:
        raise ApertureGeometryUnavailable("open and closed images have different camera geometry")

    def signal(image):
        border = np.concatenate((image[0], image[-1], image[:, 0], image[:, -1]))
        background = float(np.median(border))
        noise = 1.4826 * float(np.median(np.abs(border - background)))
        floor = max(threshold - background, 3., 4. * noise)
        return np.maximum(image - background, 0.), floor, noise

    open_signal, open_floor, open_noise = signal(opened)
    closed_signal, closed_floor, closed_noise = signal(closed)
    count, labels, stats, _centres = cv2.connectedComponentsWithStats(
        np.uint8(open_signal >= open_floor), 8,
    )
    components = []
    for label in range(1, count):
        if stats[label, cv2.CC_STAT_AREA] >= 25:
            mask = labels == label
            components.append((float(open_signal[mask].sum()), label))
    if not components:
        raise ApertureGeometryUnavailable("no usable open beam")
    components.sort(reverse=True)
    if len(components) > 1 and components[1][0] > 0.25 * components[0][0]:
        raise ApertureGeometryUnavailable("multiple comparable open beams are ambiguous")
    mask = labels == components[0][1]
    ys, xs = np.nonzero(mask)
    if xs.min() == 0 or ys.min() == 0 or xs.max() == opened.shape[1] - 1 or ys.max() == opened.shape[0] - 1:
        raise ApertureGeometryUnavailable("open beam is clipped by the camera boundary")
    if np.mean(opened[mask] >= 254.) > 0.01:
        raise ApertureGeometryUnavailable("open beam is saturated")

    retained = mask & (closed_signal >= closed_floor)
    if np.count_nonzero(retained) < 25:
        raise ApertureGeometryUnavailable("no usable transmitted beam")
    ratios = closed_signal[retained] / open_signal[retained]
    # An aperture removes light; its retained interior follows a pulse gain.
    # The upper-middle ratios avoid both removed edges and isolated hot pixels.
    low, high = np.quantile(ratios, [.55, .90])
    selected = ratios[(ratios >= low) & (ratios <= high)]
    gain = float(np.median(selected)) if len(selected) else float(np.median(ratios))
    if not isfinite(gain) or gain <= 0:
        raise ApertureGeometryUnavailable("pulse gain could not be estimated")
    normalized = closed_signal / gain
    ratio_field = normalized[retained] / open_signal[retained]
    interior = ratio_field[ratio_field >= .7]
    mismatch = float(np.median(np.abs(interior - 1.))) if len(interior) else float('inf')
    if mismatch > .25:
        raise ApertureGeometryUnavailable("Photometric model mismatch: open and closed beams have no stable retained interior")

    open_weights = np.where(mask, open_signal, 0.)
    closed_weights = np.where(mask, normalized, 0.)
    # Broadcast the two coordinate vectors without allocating two full images.
    yy, xx = np.indices(opened.shape, dtype=float, sparse=True)

    def centroid(weights, mass):
        total = float(mass)
        if total <= 0:
            raise ApertureGeometryUnavailable("aperture image has no positive beam mass")
        return np.array([np.sum(weights * xx) / total, np.sum(weights * yy) / total])

    open_mass, closed_mass = open_weights.sum(), closed_weights.sum()
    open_centre = centroid(open_weights, open_mass)
    closed_centre = centroid(closed_weights, closed_mass)
    intensity_centres = dict(open=open_centre.tolist(), closed=closed_centre.tolist())
    gaussian_fits = None
    profile_fits = None
    estimator_version = None
    if centre_model in ('gaussian_2d', 'gaussian_radial'):
        from .beam_gaussian import gaussian_beam_overlay
        try:
            open_fit = gaussian_beam_overlay(opened, threshold)
            closed_fit = gaussian_beam_overlay(closed, threshold)
        except ValueError as error:
            raise ApertureGeometryUnavailable(str(error)) from error
        if centre_model == 'gaussian_2d' and (not open_fit['valid'] or not closed_fit['valid']):
            reason = open_fit['reason'] or closed_fit['reason']
            raise ApertureGeometryUnavailable('Aperture Gaussian fit is unreliable: ' + reason)
        open_centre, closed_centre = np.asarray(open_fit['centre']), np.asarray(closed_fit['centre'])
        gaussian_fits = {name: {key: value for key, value in fit.items() if key != 'contours'}
                         for name, fit in [('open', open_fit), ('closed', closed_fit)]}
        if centre_model == 'gaussian_radial':
            from .beam_radial import radial_beam_centre, RADIAL_CENTRE_VERSION
            fits = {name: radial_beam_centre(image, threshold, gaussian_fit=seed)
                    for name, image, seed in [('open', opened, open_fit), ('closed', closed, closed_fit)]}
            for name, fit in fits.items():
                if not fit['valid']:
                    raise ApertureGeometryUnavailable(f"{name.capitalize()} radial centre unavailable: {fit['reason']}")
            open_centre, closed_centre = (np.asarray(fits[name]['centre']) for name in ('open', 'closed'))
            # Keep one compact diagnostic per pose; full measured profiles are
            # available with the same estimator in the binary Web preview.
            profile_fits = {name: {key: value for key, value in fit.items()
                                  if key not in ('profile_radii_px', 'profile_intensity')}
                            for name, fit in fits.items()}
            estimator_version = RADIAL_CENTRE_VERSION
    missing = np.maximum(open_weights - closed_weights, 0.)
    clipped_fraction = float(missing.sum() / open_mass)
    transmission = float(closed_mass / open_mass)
    residual = closed_centre - open_centre
    identifiable = bool(clipped_fraction >= minimum_clipped_fraction and transmission >= .15)
    return {
        "residual_px": residual.tolist(),
        "residual_norm_px": float(np.linalg.norm(residual)),
        "open_centroid_px": open_centre.tolist(),
        "closed_centroid_px": closed_centre.tolist(),
        "clipped_fraction": clipped_fraction,
        "normalized_transmission": transmission,
        "pulse_gain": gain,
        "retained_shape_mismatch": mismatch,
        "open_noise": open_noise,
        "closed_noise": closed_noise,
        "geometry_usable": identifiable,
        "reason": ("identified_aperture_clipping" if identifiable else
                   "insufficient_clipping" if clipped_fraction < minimum_clipped_fraction else
                   "insufficient_transmission"),
        "method": ('same_pose_radial_profile_centres' if profile_fits else
                   'same_pose_open_closed_gaussian_peaks' if gaussian_fits else 'same_pose_open_closed_image_centroids'),
        "centre_model": centre_model,
        "estimator_version": estimator_version,
        "intensity_centroids_px": intensity_centres,
        "gaussian_fits": gaussian_fits,
        "profile_fits": profile_fits,
    }
