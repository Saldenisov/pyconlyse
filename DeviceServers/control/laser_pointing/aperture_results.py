"""Reduce recorded aperture images to centering, contour and symmetry diagnostics."""

import numpy as np

from .alignment_quality import centering_verification, finite_nonnegative


def aperture_shape(records, role, closed_value, open_value, config, *, centering_mode, learned_mode):
    """Combine the contour error with RMS drift relative to the median spot radius."""
    centres = np.asarray(
        [record["centroid"] for record in records], dtype=float
    )
    common_centre = np.median(centres, axis=0)
    centre_drift_px = float(np.sqrt(np.mean(np.sum(
        (centres - common_centre) ** 2, axis=1
    ))))
    contour_errors = [
        float(record["shape"]["roundness_error_pct"])
        for record in records
    ]
    contour_error = float(np.median(contour_errors))
    radii = [
        float(record["shape"].get("sigma_major_px", 0.0))
        for record in records
        if float(record["shape"].get("sigma_major_px", 0.0)) > 0
    ]
    reference_radius = float(np.median(radii)) if radii else 1.0
    centre_drift_pct = 100.0 * centre_drift_px / reference_radius
    combined_error = min(
        100.0,
        contour_error
        + float(config.get("aperture_drift_weight", 0.5))
        * centre_drift_pct,
    )
    final_shape = dict(records[-1]["shape"])
    final_shape.update({
        "roundness_error_pct": combined_error,
        "roundness_pct": 100.0 - combined_error,
        "shape_centroid": [
            float(common_centre[0]), float(common_centre[1])
        ],
        "contour_roundness_error_pct": contour_error,
        "aperture_centre_drift_px": centre_drift_px,
        "aperture_centre_drift_pct": centre_drift_pct,
        "aperture_role": role,
        "aperture_closed_position": closed_value,
        "aperture_open_position": open_value,
        "aperture_measurement_count": len(records),
        "aperture_trace": [
            {
                "phase": record["phase"],
                "cycle": record["cycle"],
                "position": record["aperture_position"],
                "centroid": record["centroid"],
                "roundness_error_pct": float(
                    record["shape"]["roundness_error_pct"]
                ),
            }
            for record in records
        ],
    })
    if centering_mode:
        internal = max(finite_nonnegative(r["shape"]["centering_error_px"], "internal centering error") for r in records)
        if not np.isfinite(centres).all():
            raise ValueError("aperture centers must be finite")
        closed_centres = np.asarray([r["centroid"] for r in records
                                    if r["aperture_position"] == closed_value], dtype=float)
        closed_centre = np.median(closed_centres, axis=0)
        aperture_offset = float(np.max(np.linalg.norm(centres - closed_centre, axis=1)))
        final_shape.update({
            "centering_internal_error_px": internal,
            "centering_aperture_error_px": aperture_offset,
            "centering_error_px": max(internal, aperture_offset),
            "alignment_centroid": closed_centre.tolist(),
            "aperture_pair_checked": True,
            "centering_method": "ellipse_centres_and_aperture_endpoints",
        })
        if not learned_mode and open_value > closed_value:
            open_centres = [r["centroid"] for r in records if r["aperture_position"] == open_value]
            if open_centres:
                final_shape["delta_px"] = (closed_centre - np.median(open_centres, axis=0)).tolist()
    return final_shape


def intensity_symmetry(closed, geometry, final_shape):
    """Use one fixed Gaussian seed across individual pulses and the median image."""
    from .beam_elliptical_symmetry import elliptical_intensity_symmetry

    gaussian = geometry["gaussian_fits"]["closed"]
    arguments = dict(gaussian_fit=gaussian, threshold=float(final_shape.get("contour_floor_threshold", 0.)),
                     width=final_shape.get("preview_width"), height=final_shape.get("preview_height"))
    image = np.median(np.stack([r["image"] for r in closed]), axis=0)
    metric = elliptical_intensity_symmetry(image, **arguments)
    pulses = [elliptical_intensity_symmetry(frame, **arguments)
              for record in closed for frame in record.get("raw_frames", [])]
    values = [m["symmetry_error_pct"] for m in pulses if m.get("valid")]
    noise = None
    if len(values) >= 3 and len(values) == len(pulses):
        noise = 1.4826 * float(np.median(np.abs(np.asarray(values) - np.median(values))))
    summary = {key: metric.get(key) for key in ("valid", "reason", "method", "centre", "symmetry_error_pct",
                                                "opposite_asymmetry_pct", "ellipse_axis_ratio_pct", "dim_side_xy_pct")}
    if noise is None:
        summary.update(valid=False, reason="Three valid independent pulse symmetry measurements are required")
    return dict(intensity_symmetry=summary, symmetry_error_pct=metric.get("symmetry_error_pct"),
                opposite_asymmetry_pct=metric.get("opposite_asymmetry_pct"),
                symmetry_pulse_scatter_pct=noise, symmetry_noise_measurements=len(values),
                symmetry_noise_scope="fixed_median_gaussian_seed",
                gaussian_open_centre_px=geometry["gaussian_fits"]["open"]["centre"],
                gaussian_closed_centre_px=gaussian["centre"])


def verification_quality(measurements, config):
    """A single fast pair provides no repeatability estimate."""
    fast_mode = config.get("fast_alignment", False)
    quality = centering_verification(measurements, config["centering_tolerance_px"],
                                     config["ellipticity_tolerance_pct"],
                                     minimum_repetitions=1 if fast_mode else 3)
    quality["verification_mode"] = "single_open_closed_pair" if fast_mode else "repeated_pairs"
    if fast_mode:
        quality['centering_repeatability']['scatter'] = None
        quality['aperture_clearance_passed'] = any(m.get('aperture_clearance_passed') for m in measurements)
    quality["roundness_error_pct"] = float(np.median([m["roundness_error_pct"] for m in measurements]))
    if config.get("centering_strategy") == "learned_response":
        vectors = np.asarray([m["residual_px"] for m in measurements], dtype=float)
        median = np.median(vectors, axis=0)
        quality.update(residual_px=median.tolist(),
                       residual_noise_px=(None if fast_mode else
                           1.4826 * float(np.median(np.linalg.norm(vectors-median, axis=1)))),
                       measurement_noise_floor_px=config['response_measurement_noise_px'],
                       aperture_geometry=measurements[-1].get("aperture_image_geometry"))
    if config.get('shape_metric') == 'elliptical_intensity':
        last = measurements[-1]
        quality.update(symmetry_valid=bool((last.get('intensity_symmetry') or {}).get('valid')),
            symmetry_error_pct=last.get('symmetry_error_pct'), opposite_asymmetry_pct=last.get('opposite_asymmetry_pct'),
            symmetry_pulse_scatter_pct=last.get('symmetry_pulse_scatter_pct'))
    return quality
