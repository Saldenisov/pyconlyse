"""Robust current-frame Gaussian overlay; not an aperture-alignment score."""

import math
from functools import lru_cache

import numpy as np

from .beam_metrics import _grayscale_camera_image, _contour_relative_heights, cv2
from .fit_cache import singleflight_cached


@lru_cache(maxsize=8)
def _cached_overlay(pixels, shape, threshold, relative_heights):
    gray = np.frombuffer(pixels, dtype=np.float32).reshape(shape)
    return gaussian_beam_overlay(gray, threshold, relative_heights=relative_heights)


def cached_gaussian_beam_overlay(image, threshold, width=None, height=None, relative_heights=None):
    """Reuse fits of identical pixels across browser polling."""
    gray = _grayscale_camera_image(image, width=width, height=height).astype(np.float32)
    return singleflight_cached(_cached_overlay, gray.tobytes(), gray.shape, float(threshold), _contour_relative_heights(relative_heights))


def gaussian_beam_overlay(image, threshold, width=None, height=None, relative_heights=None, *, sample_bins=64):
    """Fit an elliptical 2-D Gaussian to the extended spot, not its brightest pixel.

    All displayed levels share this model's peak and covariance. They cannot
    measure aperture alignment: concentricity is imposed by the Gaussian.
    The fit is spatially bounded and subsampled; no camera settings are changed.
    """
    from scipy.optimize import least_squares

    gray = _grayscale_camera_image(image, width=width, height=height)
    if cv2 is None or gray.ndim != 2 or min(gray.shape) < 16 or not np.isfinite(gray).all():
        raise ValueError('Camera frame is invalid for Gaussian fitting')
    smooth = cv2.GaussianBlur(gray.astype(np.float32), (3, 3), 0)
    border = np.concatenate((smooth[0], smooth[-1], smooth[:, 0], smooth[:, -1]))
    background = float(np.median(border))
    noise = max(1.0, 1.4826 * float(np.median(np.abs(border - background))))
    floor = max(float(threshold), background + 4 * noise)
    contours, _ = cv2.findContours(np.uint8(smooth >= floor), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    contours = [c for c in contours if cv2.contourArea(c) >= 25]
    if not contours:
        raise ValueError('No extended beam is available for Gaussian fitting')
    component = max(contours, key=cv2.contourArea)
    bx, by, bw, bh = cv2.boundingRect(component)
    if bx <= 0 or by <= 0 or bx + bw >= gray.shape[1] or by + bh >= gray.shape[0]:
        raise ValueError('Beam is clipped by the camera ROI; Gaussian fit is unavailable')
    mask = np.zeros(gray.shape, dtype=np.uint8)
    cv2.drawContours(mask, [component], -1, 1, cv2.FILLED)
    padding = max(8, int(max(bw, bh) * 0.15))
    x1, x2 = max(0, bx - padding), min(gray.shape[1], bx + bw + padding)
    y1, y2 = max(0, by - padding), min(gray.shape[0], by + bh + padding)
    crop_height, crop_width = y2-y1, x2-x1
    columns, rows = min(int(sample_bins), crop_width), min(int(sample_bins), crop_height)
    if min(columns, rows) < 2:
        raise ValueError('Gaussian fitting requires at least two sampling bins')
    # Average all source pixels into area cells. Point decimation made the fit
    # jump several pixels when a noisy threshold moved the crop by one pixel.
    # Fit the envelope rather than individual diffraction oscillations. This
    # small spatial average preserves the peak location and leaves the original
    # image/mask/ROI clipping checks intact. Report raw mismatch separately.
    smoothing_sigma = min(3.0, max(.75, max(bw, bh)*.02))
    envelope = cv2.GaussianBlur(gray.astype(np.float32), (0, 0), smoothing_sigma)
    values = cv2.resize(envelope[y1:y2, x1:x2], (columns, rows), interpolation=cv2.INTER_AREA)
    raw_values = cv2.resize(gray[y1:y2, x1:x2], (columns, rows), interpolation=cv2.INTER_AREA)
    coverage = cv2.resize(mask[y1:y2, x1:x2].astype(np.float32), (columns, rows), interpolation=cv2.INTER_AREA)
    xx, yy = np.meshgrid(x1+(np.arange(columns)+.5)*crop_width/columns-.5,
                         y1+(np.arange(rows)+.5)*crop_height/rows-.5)
    # Ignore isolated saturated sensor pixels and other detached components.
    usable = (values < 250) & ((coverage >= .5) | (values <= floor))
    xx, yy, values, raw_values = xx[usable], yy[usable], values[usable], raw_values[usable]
    if len(values) < 40:
        raise ValueError('Too few unsaturated beam pixels for Gaussian fitting')
    amplitude = float(np.percentile(smooth[mask != 0], 99)) - background
    if amplitude <= max(8, 4 * noise):
        raise ValueError('Beam contrast is too low for Gaussian fitting')
    weights = np.maximum(values - background, 0)
    weight = float(weights.sum())
    if weight <= 0:
        raise ValueError('No beam signal is available for Gaussian fitting')
    cx, cy = float(np.dot(weights, xx) / weight), float(np.dot(weights, yy) / weight)
    covariance = np.array([[np.dot(weights, (xx - cx) ** 2), np.dot(weights, (xx - cx) * (yy - cy))],
                           [np.dot(weights, (xx - cx) * (yy - cy)), np.dot(weights, (yy - cy) ** 2)]]) / weight
    # Normalised coordinates keep all seven fitted variables near unit scale.
    scale = float(max(bw, bh))
    x, y = (xx - cx) / scale, (yy - cy) / scale
    target = (values - background) / amplitude
    # Cholesky precision is unique even for a circular beam. Fitting an angle
    # directly gives the optimiser an unidentifiable variable near circularity.
    precision = np.linalg.inv(covariance + np.eye(2) * 1.e-6) * scale**2
    root = np.linalg.cholesky(precision).T

    def model_and_jacobian(p):
        baseline, peak, x0, y0, log_a, log_c, shear = p
        a, c = np.exp(log_a), np.exp(log_c)
        dx, dy = x - x0, y - y0
        u, v = a * dx + shear * dy, c * dy
        exponential = np.exp(-0.5 * (u**2 + v**2))
        signal = peak * exponential
        jac = np.column_stack((np.ones(len(x)), exponential,
                               signal * a * u, signal * (shear*u + c*v),
                               -signal * u * dx * a, -signal * v**2, -signal * u * dy))
        return baseline + signal, jac

    initial = [0, 1, 0, 0, np.log(root[0, 0]), np.log(root[1, 1]), root[0, 1]]
    result = least_squares(lambda p: model_and_jacobian(p)[0] - target, initial,
                           jac=lambda p: model_and_jacobian(p)[1],
                           bounds=([max(-0.1, -background/amplitude), 0.05, (bx-cx)/scale, (by-cy)/scale, np.log(1/1.5), np.log(1/1.5), -scale/2],
                                   [0.2, 4, (bx+bw-cx)/scale, (by+bh-cy)/scale, np.log(scale/2), np.log(scale/2), scale/2]),
                           loss='soft_l1', f_scale=max(0.025, noise/amplitude), tr_solver='lsmr', max_nfev=35,
                           ftol=1e-5, xtol=1e-5, gtol=1e-5)
    p = result.x
    centre = [float(cx + p[2] * scale), float(cy + p[3] * scale)]
    a, c = np.exp(p[4:6])
    precision = np.array([[a*a, a*p[6]], [a*p[6], p[6]**2+c*c]])
    eigenvalues, eigenvectors = np.linalg.eigh(np.linalg.inv(precision) * scale**2)
    sy, sx = np.sqrt(eigenvalues)
    angle = math.atan2(eigenvectors[1, 1], eigenvectors[0, 1])
    prediction = model_and_jacobian(p)[0]
    active = target > max(0.05, (floor - background) / amplitude)
    envelope_rmse = float(np.sqrt(np.mean((prediction[active] - target[active]) ** 2)) / p[1])
    raw_target = (raw_values-background)/amplitude
    relative_rmse = float(np.sqrt(np.mean((prediction[active]-raw_target[active])**2))/p[1])
    valid = bool(result.success and envelope_rmse <= 0.20)
    reason = '' if valid else ('Gaussian model does not describe this spot reliably' if result.success else 'Gaussian fit did not converge')
    rings = []
    if valid:
        for fraction in _contour_relative_heights(relative_heights):
            factor = math.sqrt(-2 * math.log(fraction))
            major, minor = float(sx * factor), float(sy * factor)
            rings.append(dict(relative_height=fraction, centre=centre, radius_px=math.sqrt(major*minor),
                              semi_major_px=major, semi_minor_px=minor, axis_roundness_pct=100*float(sy/sx),
                              major_axis_angle_deg=math.degrees(angle), model='gaussian_2d'))
    return dict(model='gaussian_2d', valid=valid, reason=reason, centre=centre,
                sigma_major_px=float(sx), sigma_minor_px=float(sy), major_axis_angle_deg=math.degrees(angle),
                background=background+float(p[0])*amplitude, amplitude=float(p[1])*amplitude,
                relative_rmse=relative_rmse, envelope_relative_rmse=envelope_rmse,
                envelope_smoothing_sigma_px=smoothing_sigma,
                sampled_pixels=len(values), evaluations=int(result.nfev), contours=rings)
