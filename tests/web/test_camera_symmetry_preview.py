"""Transport limits and explicit invalid state; no hardware access."""
import base64
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'web' / 'backend'))
from camera_symmetry_preview import compact_symmetry_metadata


def test_symmetry_map_is_bounded_lossy_diagnostic_not_raw_pixels():
    values = np.linspace(-1, 1, 13*72).reshape(13, 72)
    result = compact_symmetry_metadata(dict(valid=True, reason='', symmetry_error_pct=6.1,
        opposite_asymmetry_pct=5.2, centre=[20, 30], diagnostics=dict(
            level_axis=np.linspace(.2, .8, 13), angle_deg=np.arange(72)*5,
            relative_deviation=values)))
    assert len(json.dumps(result)) < 3000
    encoded = result['diagnostics']['map_base64']
    decoded = np.frombuffer(base64.b64decode(encoded), dtype=np.uint8).reshape(13, 72)/255-.5
    assert np.max(np.abs(decoded-np.clip(values, -.5, .5))) <= .5/255 + 1e-12
    assert result['symmetry_error_pct'] == 6.1
    assert 'relative_deviation' not in result['diagnostics']


def test_invalid_measurement_never_presents_good_zero():
    result = compact_symmetry_metadata(dict(valid=False, reason='Beam outside ROI', symmetry_error_pct=0))
    assert result['valid'] is False
    assert result['symmetry_error_pct'] is None
    assert result['reason'] == 'Beam outside ROI'
    assert 'diagnostics' not in result


def test_malformed_or_unbounded_diagnostics_do_not_break_scalar_measurement():
    for values in ([[float('nan')]], np.zeros((20, 360))):
        result = compact_symmetry_metadata(dict(valid=True, symmetry_error_pct=5,
            diagnostics=dict(level_axis=[.5], angle_deg=[0], relative_deviation=values)))
        assert result['symmetry_error_pct'] == 5
        assert 'diagnostics' not in result
        assert result['diagnostic_error'] == 'Symmetry map unavailable'
