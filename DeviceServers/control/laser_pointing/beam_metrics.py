"""Concentric-contour symmetry measurements for laser-beam alignment."""

import base64

import numpy as np

from DeviceServers.control.laser_pointing.alignment_quality import contour_centering

try:
    import cv2
except ImportError:  # Keep the controller available for manual operation.
    cv2 = None


# Search fingerprints need the estimator identity without loading SciPy.
RADIAL_CENTRE_VERSION = 'radial_profile_v5'

CONTOUR_RELATIVE_HEIGHTS = (
    0.10, 0.16, 0.23, 0.31, 0.40, 0.50, 0.61, 0.72, 0.82
)

# Cam2 has a substantially narrower intensity footprint than Cam1.  Reusing
# Cam1's centroid threshold (50) made all useful iso-intensity rings collapse
# into the bright core.  Its roundness profile therefore starts lower and
# allocates more levels to the weak outer shoulder.  The camera's independent
# centre-of-gravity threshold is deliberately left unchanged.
CAM2_CONTOUR_RELATIVE_HEIGHTS = (
    0.03, 0.05, 0.08, 0.13, 0.20, 0.30, 0.42, 0.57, 0.75
)
CAM2_CONTOUR_FLOOR_THRESHOLD = 20.0


def camera_contour_profile(camera_name, configured_threshold):
    """Return the roundness threshold profile for one pointing camera."""

    name = str(camera_name or "").strip().lower()
    if "cam2" in name:
        return {
            "threshold": CAM2_CONTOUR_FLOOR_THRESHOLD,
            "relative_heights": CAM2_CONTOUR_RELATIVE_HEIGHTS,
        }
    return {
        "threshold": float(configured_threshold),
        "relative_heights": CONTOUR_RELATIVE_HEIGHTS,
    }


def _contour_relative_heights(relative_heights=None):
    values = tuple(
        float(value)
        for value in (
            CONTOUR_RELATIVE_HEIGHTS
            if relative_heights is None
            else relative_heights
        )
    )
    if len(values) < 3:
        raise ValueError("at least three contour heights are required")
    if any(value <= 0 or value >= 1 for value in values):
        raise ValueError("contour heights must be between zero and one")
    if any(later <= earlier for earlier, later in zip(values, values[1:])):
        raise ValueError("contour heights must be strictly increasing")
    return values


def _grayscale_camera_image(image, width=None, height=None):
    """Return a 2-D image from Basler's vertically stacked RGB transfer."""

    array = np.asarray(image)
    if array.size == 0:
        raise ValueError("camera image is empty")
    expected_width = int(width) if width is not None else None
    expected_height = int(height) if height is not None else None
    if array.ndim == 1:
        if not expected_width or not expected_height:
            raise ValueError("flat camera image requires width and height")
        if array.size == expected_width * expected_height * 3:
            array = array.reshape(3, expected_height, expected_width).transpose(1, 2, 0)
        elif array.size == expected_width * expected_height:
            array = array.reshape(expected_height, expected_width)
        else:
            raise ValueError("camera image size does not match width and height")
    elif (array.ndim == 2 and expected_width and expected_height
          and array.shape == (expected_height * 3, expected_width)):
        array = array.reshape(3, expected_height, expected_width).transpose(1, 2, 0)
    if array.ndim == 2:
        return array.astype(float, copy=False)
    if array.ndim != 3:
        raise ValueError(f"unsupported camera image shape {array.shape}")
    if array.shape[-1] in (3, 4):
        return array[..., :3].astype(float, copy=False).mean(axis=2)
    if array.shape[0] in (3, 4):
        return array[:3].astype(float, copy=False).mean(axis=0)
    raise ValueError(f"unsupported colour camera image shape {array.shape}")


def _median_grayscale(frames):
    """Grayscale conversion already returns float64. One frame is its own median."""
    return frames[0] if len(frames) == 1 else np.median(np.stack(frames), axis=0)


def _fitted_contour(contour):
    """Fit a subpixel circle and ellipse to one iso-intensity border."""

    points = contour.reshape(-1, 2).astype(float)
    if len(points) < 12:
        return None
    x, y = points.T
    matrix = np.column_stack((2.0 * x, 2.0 * y, np.ones(len(points))))
    centre_x, centre_y, _constant = np.linalg.lstsq(
        matrix, x * x + y * y, rcond=None
    )[0]
    radii = np.hypot(x - centre_x, y - centre_y)
    radius = float(np.mean(radii))
    if radius < 3.0:
        return None
    ellipse = cv2.fitEllipse(contour)
    minor_axis, major_axis = sorted(float(axis) for axis in ellipse[1])
    if major_axis <= 0:
        return None
    axis_ratio = minor_axis / major_axis
    return {
        "centre": [float(centre_x), float(centre_y)],
        "ellipse_centre": [float(ellipse[0][0]), float(ellipse[0][1])],
        "radius_px": radius,
        "axis_roundness_pct": 100.0 * axis_ratio,
        "ellipticity_error_pct": 100.0 * (1.0 - axis_ratio),
        "radial_error_pct": 100.0 * float(np.std(radii)) / radius,
        "major_axis_angle_deg": float(ellipse[2]),
    }


def _visibility_from_gray(gray, threshold):
    """Measure whether one frame contains a separable beam or room light.

    The configured threshold remains the lower bound for beam segmentation.
    A broad bright field is deliberately not accepted as a laser spot: that is
    the failure mode produced when the room light is switched on.
    """

    if cv2 is None:
        raise ValueError("OpenCV is required for beam visibility analysis")
    gray = np.asarray(gray, dtype=float)
    if gray.ndim != 2 or min(gray.shape) < 12:
        raise ValueError("camera image is too small for beam visibility analysis")
    if not np.isfinite(gray).all():
        raise ValueError("camera frame contains non-finite intensities")

    smoothed = cv2.GaussianBlur(gray.astype(np.float32), (3, 3), 0)
    return _visibility_from_smoothed(gray, smoothed, threshold)


def _visibility_from_smoothed(gray, smoothed, threshold):
    height, width = smoothed.shape
    border_width = max(2, min(height, width) // 12)
    border_mask = np.zeros(smoothed.shape, dtype=bool)
    border_mask[:border_width, :] = True
    border_mask[-border_width:, :] = True
    border_mask[:, :border_width] = True
    border_mask[:, -border_width:] = True
    border = smoothed[border_mask]
    background = float(np.median(border))
    noise = float(np.median(np.abs(border - background))) * 1.4826
    peak = float(np.max(smoothed))
    configured_threshold = float(threshold)
    foreground_fraction = float(np.mean(smoothed >= configured_threshold))
    saturation_fraction = float(np.mean(gray >= 250.0))
    edge_medians = [
        float(np.median(smoothed[0, :])),
        float(np.median(smoothed[-1, :])),
        float(np.median(smoothed[:, 0])),
        float(np.median(smoothed[:, -1])),
    ]
    background_gradient = max(edge_medians) - min(edge_medians)

    # A real point-1 beam is deliberately framed with about 20% dark margin,
    # so it cannot occupy nearly the whole image.  When most pixels are above
    # threshold and the border itself is bright, the camera is seeing room
    # illumination rather than an isolated laser spot.
    ambient_light_high = bool(
        foreground_fraction >= 0.65
        and background >= configured_threshold + 10.0
    )
    effective_threshold = max(
        configured_threshold,
        background + max(4.0, 4.0 * noise),
    )

    centroid = None
    area = 0.0
    clipped = False
    if not ambient_light_high and peak > effective_threshold:
        binary = np.uint8(smoothed >= effective_threshold) * 255
        contours, _hierarchy = cv2.findContours(
            binary, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
        )
        if contours:
            contour = max(contours, key=cv2.contourArea)
            area = float(cv2.contourArea(contour))
            x, y, contour_width, contour_height = cv2.boundingRect(contour)
            clipped = bool(
                x <= 0
                or y <= 0
                or x + contour_width >= width
                or y + contour_height >= height
            )
            moments = cv2.moments(contour)
            if area >= 9.0 and moments["m00"] and not clipped:
                centroid = [
                    float(moments["m10"] / moments["m00"]),
                    float(moments["m01"] / moments["m00"]),
                ]

    if ambient_light_high:
        status = "ambient_light_high"
        message = (
            "Room/background light is too high for reliable beam detection "
            f"(background {background:.0f}/255, {foreground_fraction:.0%} of "
            f"pixels above threshold {configured_threshold:.0f}). Switch off "
            "or reduce the room light."
        )
    elif clipped:
        status = "beam_clipped"
        message = "The detected beam touches the camera edge; adjust the camera ROI."
    elif centroid is None:
        status = "beam_not_visible"
        message = (
            "No separable laser beam is visible "
            f"(peak {peak:.0f}/255, threshold {effective_threshold:.0f})."
        )
    else:
        status = "beam_visible"
        message = "A distinct laser beam is visible."

    return {
        "status": status,
        "message": message,
        "beam_visible": centroid is not None,
        "ambient_light_high": ambient_light_high,
        "centroid": centroid,
        "area": area,
        "background_level": background,
        "background_noise": noise,
        "background_gradient": float(background_gradient),
        "peak_intensity": peak,
        "contrast": peak - background,
        "configured_threshold": configured_threshold,
        "effective_threshold": float(effective_threshold),
        "foreground_fraction": foreground_fraction,
        "saturation_fraction": saturation_fraction,
    }


def beam_visibility(image, threshold, width=None, height=None):
    """Return an operator-facing visibility diagnosis for one camera frame."""

    gray = _grayscale_camera_image(image, width=width, height=height)
    return _visibility_from_gray(gray, threshold)


def _main_component_peak(smoothed, floor):
    """Select the extended beam, not a brighter detached glint/hot pixel."""
    contours, _ = cv2.findContours(
        np.uint8(smoothed >= floor), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE
    )
    candidates = [contour for contour in contours if cv2.contourArea(contour) >= 25.0]
    if not candidates:
        return None
    contour = max(candidates, key=cv2.contourArea)
    mask = np.zeros(smoothed.shape, dtype=np.uint8)
    cv2.drawContours(mask, [contour], -1, 1, cv2.FILLED)
    selected = np.where(mask, smoothed, -np.inf)
    y, x = np.unravel_index(int(np.argmax(selected)), selected.shape)
    return float(smoothed[y, x]), int(y), int(x)


def beam_threshold_contours(
    image, threshold, width=None, height=None, relative_heights=None
):
    """Return current-frame fitted circles used by the beam score.

    This display helper deliberately performs no temporal averaging.  A GUI
    caller can therefore replace its overlay after every acquired image and
    never show contours calculated from an older frame.  The displayed paths
    are smooth least-squares circles, not the pixel staircase returned by
    ``cv2.findContours``.  Their fit diagnostics are calculated from that raw
    iso-intensity border in exactly the same way as the alignment objective.
    """

    if cv2 is None:
        raise ValueError("OpenCV is required for beam-contour display")
    gray = _grayscale_camera_image(image, width=width, height=height)
    if not np.isfinite(gray).all() or min(gray.shape) < 12:
        raise ValueError("camera image is invalid for contour display")

    smoothed = cv2.GaussianBlur(gray.astype(np.float32), (3, 3), 0)
    border = np.concatenate(
        (smoothed[0], smoothed[-1], smoothed[:, 0], smoothed[:, -1])
    )
    background = float(np.median(border))
    noise = float(np.median(np.abs(border - background))) * 1.4826
    floor = max(float(threshold), background + max(3.0, 4.0 * noise))
    selected_peak = _main_component_peak(smoothed, floor)
    if selected_peak is None:
        return []
    peak, peak_y, peak_x = selected_peak
    paths = []
    fractions = _contour_relative_heights(relative_heights)
    for fraction in fractions:
        level = floor + fraction * (peak - floor)
        binary = np.uint8(smoothed >= level)
        contours, _hierarchy = cv2.findContours(
            binary, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE
        )
        selected = [
            contour for contour in contours
            if cv2.pointPolygonTest(
                contour, (float(peak_x), float(peak_y)), False
            ) >= 0
        ]
        if not selected:
            continue
        contour = max(selected, key=cv2.contourArea)
        x, y, contour_width, contour_height = cv2.boundingRect(contour)
        if (
            x <= 0
            or y <= 0
            or x + contour_width >= gray.shape[1]
            or y + contour_height >= gray.shape[0]
            or cv2.contourArea(contour) < 25.0
        ):
            continue
        fit = _fitted_contour(contour)
        if fit is None:
            continue
        centre_x, centre_y = fit["centre"]
        radius = fit["radius_px"]
        angle = np.linspace(0.0, 2.0 * np.pi, 181)
        points = np.column_stack((
            centre_x + radius * np.cos(angle),
            centre_y + radius * np.sin(angle),
        ))
        paths.append({
            "threshold": float(level),
            "relative_height": float(fraction),
            "points": points,
            "centre": list(fit["centre"]),
            "radius_px": float(radius),
            "radial_error_pct": float(fit["radial_error_pct"]),
            "ellipticity_error_pct": float(fit["ellipticity_error_pct"]),
        })
    return paths


def _profile_preview(gray, threshold):
    """Encode the measured median frame and its threshold centroid for the UI."""

    display = np.clip(gray, 0, 255).astype(np.uint8)
    encoded, png = cv2.imencode(".png", display)
    if not encoded:
        raise ValueError("could not encode the measured beam-profile frame")

    _ret, binary = cv2.threshold(
        display, float(threshold), 255, cv2.THRESH_BINARY
    )
    contours, _hierarchy = cv2.findContours(
        binary, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE
    )
    centroid = None
    if contours:
        tracked = max(contours, key=cv2.contourArea)
        moments = cv2.moments(tracked)
        if moments["m00"]:
            centroid = [
                float(moments["m10"] / moments["m00"]),
                float(moments["m01"] / moments["m00"]),
            ]

    return {
        "preview_data_url": (
            "data:image/png;base64,"
            + base64.b64encode(png.tobytes()).decode("ascii")
        ),
        "preview_centroid": centroid,
        "preview_width": int(display.shape[1]),
        "preview_height": int(display.shape[0]),
    }


def beam_contour_symmetry(
    images,
    threshold,
    width=None,
    height=None,
    include_preview=False,
    relative_heights=None,
):
    """Score a few frames by sweeping beam contours from outer ring to core.

    No term uses the absolute location of the beam in the camera frame.
    """

    if cv2 is None:
        raise ValueError("OpenCV is required for beam-contour alignment")
    frames = [_grayscale_camera_image(frame, width=width, height=height)
              for frame in images]
    if not frames or any(frame.shape != frames[0].shape for frame in frames):
        raise ValueError("camera frames are missing or have inconsistent sizes")
    gray = _median_grayscale(frames)
    if not np.isfinite(gray).all():
        raise ValueError("camera frame contains non-finite intensities")
    if min(gray.shape) < 12:
        raise ValueError("camera image is too small for contour analysis")

    smoothed = cv2.GaussianBlur(gray.astype(np.float32), (3, 3), 0)
    visibility = _visibility_from_smoothed(gray, smoothed, threshold)
    if visibility["ambient_light_high"]:
        raise ValueError(visibility["message"])

    border = np.concatenate(
        (smoothed[0], smoothed[-1], smoothed[:, 0], smoothed[:, -1])
    )
    background = float(np.median(border))
    noise = float(np.median(np.abs(border - background))) * 1.4826
    floor = max(float(threshold), background + max(3.0, 4.0 * noise))
    selected_peak = _main_component_peak(smoothed, floor)
    if selected_peak is None:
        raise ValueError("beam is below the contour threshold")
    peak, peak_y, peak_x = selected_peak
    if peak <= floor + 8.0:
        raise ValueError("beam is below the contour threshold")

    levels = []
    clipped_contours = False
    fractions = _contour_relative_heights(relative_heights)
    for fraction in fractions:
        level = floor + fraction * (peak - floor)
        binary = np.uint8(smoothed >= level)
        contours, _hierarchy = cv2.findContours(
            binary, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE
        )
        selected = [contour for contour in contours
                    if cv2.pointPolygonTest(
                        contour, (float(peak_x), float(peak_y)), False
                    ) >= 0]
        if not selected:
            continue
        contour = max(selected, key=cv2.contourArea)
        x, y, contour_width, contour_height = cv2.boundingRect(contour)
        if (x <= 0 or y <= 0 or x + contour_width >= gray.shape[1]
                or y + contour_height >= gray.shape[0]):
            clipped_contours = True
            continue
        if cv2.contourArea(contour) < 25.0:
            continue
        fit = _fitted_contour(contour)
        if fit is None:
            continue
        fit["threshold"] = float(level)
        fit["relative_height"] = fraction
        levels.append(fit)

    if clipped_contours:
        raise ValueError("beam contours are clipped by the camera frame")
    if len(levels) < 3:
        raise ValueError("too few complete beam contours for symmetry analysis")
    centres = np.array([level["centre"] for level in levels])
    common_centre = np.median(centres, axis=0)
    outer_radius = max(level["radius_px"] for level in levels)
    centre_drift_px = float(np.sqrt(np.mean(np.sum(
        (centres - common_centre) ** 2, axis=1
    ))))
    centre_drift_pct = 100.0 * centre_drift_px / outer_radius
    ellipticity = float(np.mean([
        level["ellipticity_error_pct"] for level in levels
    ]))
    radial_error = float(np.mean([
        level["radial_error_pct"] for level in levels
    ]))
    error = min(100.0, 0.55 * ellipticity + 0.25 * radial_error
                + 0.20 * centre_drift_pct)
    axis_roundness = float(np.mean([
        level["axis_roundness_pct"] for level in levels
    ]))
    result = {
        "roundness_pct": 100.0 - error,
        "roundness_error_pct": error,
        "axis_roundness_pct": axis_roundness,
        "ellipticity_error_pct": ellipticity,
        "radial_error_pct": radial_error,
        "asymmetry": centre_drift_px / outer_radius,
        "asymmetry_error_pct": centre_drift_pct,
        "contour_centre_drift_px": centre_drift_px,
        "contour_centre_drift_pct": centre_drift_pct,
        "shape_centroid": [float(common_centre[0]), float(common_centre[1])],
        "sigma_minor_px": float(min(level["radius_px"] for level in levels)),
        "sigma_major_px": outer_radius,
        "major_axis_angle_deg": float(levels[0]["major_axis_angle_deg"]),
        "illuminated_pixels": int(np.count_nonzero(smoothed >= floor)),
        "contour_count": len(levels),
        "contour_floor_threshold": float(floor),
        "contour_relative_heights": list(fractions),
        "contours": levels,
        "sample_count": len(frames),
        "visibility": visibility,
        **contour_centering(levels),
    }
    if include_preview:
        result.update(_profile_preview(gray, visibility["effective_threshold"]))
    return result


def beam_roundness(image, threshold, width=None, height=None):
    """Single-frame compatibility entry point."""

    return beam_contour_symmetry(
        [image], threshold=threshold, width=width, height=height
    )
