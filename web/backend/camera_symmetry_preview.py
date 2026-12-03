"""Bounded symmetry diagnostics for the PNG metadata header."""
import base64

import numpy as np


def compact_symmetry_metadata(measurement):
    result = {key: measurement.get(key) for key in (
        'valid', 'reason', 'symmetry_error_pct', 'opposite_asymmetry_pct',
        'centre', 'ellipse_axis_ratio_pct', 'estimator_version',
    )}
    if not result['valid']:
        result.update(symmetry_error_pct=None, opposite_asymmetry_pct=None)
        return result
    diagnostics = measurement.get('diagnostics') or {}
    levels = np.asarray(diagnostics.get('level_axis', []), dtype=float)
    angles = np.asarray(diagnostics.get('angle_deg', []), dtype=float)
    values = np.asarray(diagnostics.get('relative_deviation', []), dtype=float)
    if (levels.ndim != 1 or angles.ndim != 1 or not len(levels) or not len(angles)
            or len(levels) > 13 or len(angles) > 72
            or values.shape != (len(levels), len(angles))
            or not all(np.isfinite(v).all() for v in (levels, angles, values))):
        result['diagnostic_error'] = 'Symmetry map unavailable'
        return result
    quantized = np.rint((np.clip(values, -.5, .5) + .5) * 255).astype(np.uint8)
    result['diagnostics'] = {
        'level_axis': np.round(levels, 4).tolist(),
        'angle_deg': np.round(angles, 2).tolist(),
        'map_base64': base64.b64encode(quantized.tobytes()).decode('ascii'),
        'map_rows': len(levels), 'map_columns': len(angles),
        'deviation_range': [-.5, .5],
    }
    return result
