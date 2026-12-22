"""Durable alignment evidence and advisory predictions; no hardware access."""

from contextlib import closing
from dataclasses import dataclass
from math import isfinite
from pathlib import Path
import hashlib
import json
import sqlite3

import numpy as np

from .learned_response import fit_response


SCHEMA = """
CREATE TABLE IF NOT EXISTS alignment_event (
    id INTEGER PRIMARY KEY,
    recorded_at_utc TEXT NOT NULL,
    session_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    context_id TEXT NOT NULL,
    payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS alignment_history
    ON alignment_event(event_type, context_id, id);
"""


def json_evidence(value):
    """Convert numeric diagnostics to strict JSON (unavailable values are null)."""
    if isinstance(value, (np.ndarray, np.generic)):
        return json_evidence(value.tolist())
    if isinstance(value, dict):
        return {key: json_evidence(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_evidence(item) for item in value]
    if isinstance(value, float) and not isfinite(value):
        return None
    return value


def session_event(event_type, *, session_id, status, timestamp, details):
    event = {"event_type": str(event_type), "source": "automatic", "session_id": session_id,
             "status": status, "recorded_at_utc": timestamp, **details}
    return json.dumps(event, separators=(",", ":"), sort_keys=True)


def accepted_reference(candidate, details, *, timestamp, revision):
    return {**candidate, "source": "manual" if candidate.get("manual_reference") else "automatic",
            "accepted_at_utc": timestamp, "acceptance": dict(details or {}), "revision": revision}


def journal_entry(event_type, *, timestamp, session_id, controller, camera, details):
    source = {"manual_step": "manual", "controller_started": "system"}.get(event_type, "automatic")
    return dict(event_type=event_type, recorded_at_utc=timestamp, session_id=session_id,
                controller=controller, camera=camera, source=source, **details)


def response_context_id(response_context, layout, group, roles, camera, trigger):
    context = {"response_context": response_context, "optics": layout, "group": group,
               "roles": roles, "camera": camera, "trigger": trigger}
    encoded = json.dumps(json_evidence(context), sort_keys=True, allow_nan=False)
    return hashlib.sha256(encoded.encode()).hexdigest()


def manual_image_evidence(readings, excluded_frames):
    """Analyse already collected attributes. No device or acquisition operations."""
    profile = {reading.name.lower(): reading.value for reading in readings}
    image = np.asarray(profile.pop('image'))
    frame_id = hashlib.blake2b(image.tobytes(), digest_size=16).hexdigest()
    if frame_id in excluded_frames:
        return {'valid': False, 'reason': 'camera_frame_unchanged', 'frame_id': frame_id}
    from DeviceServers.control.laser_pointing.beam_gaussian import gaussian_beam_overlay
    from DeviceServers.control.laser_pointing.beam_elliptical_symmetry import elliptical_intensity_symmetry
    width, height = int(profile['width']), int(profile['height'])
    threshold = float(profile['center_gravity_threshold'])
    fit = gaussian_beam_overlay(image, threshold, width=width, height=height)
    shape = elliptical_intensity_symmetry(image, fit, threshold, width, height)
    return dict(frame_id=frame_id, profile=profile, valid=bool(fit.get('valid')),
        reason=fit.get('reason'), centre_px=fit.get('centre'),
        symmetry_error_pct=shape['symmetry_error_pct'],
        opposite_asymmetry_pct=shape['opposite_asymmetry_pct'],
        dim_side_xy_pct=shape['dim_side_xy_pct'], symmetry_reason=shape['reason'])


@dataclass(frozen=True)
class AlignmentJournal:
    path: Path

    def append(self, event):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        encoded = json.dumps(json_evidence(event), allow_nan=False, separators=(',', ':'))
        with closing(sqlite3.connect(self.path, timeout=.05)) as db:
            db.executescript(SCHEMA)
            with db:
                db.execute("INSERT INTO alignment_event VALUES (NULL, ?, ?, ?, ?, ?)", (
                    event['recorded_at_utc'], event['session_id'], event['event_type'],
                    event.get('context_id', ''), encoded,
                ))

    def prior_samples(self, context_id, session_id, limit=128):
        if not self.path.is_file():
            return []
        with closing(sqlite3.connect(self.path.resolve().as_uri() + '?mode=ro', uri=True,
                                     timeout=.05)) as db:
            rows = db.execute("""
                SELECT payload FROM alignment_event WHERE event_type = 'response_sample'
                    AND context_id = ? AND session_id != ? ORDER BY id DESC LIMIT ?
                """, (context_id, session_id, limit)).fetchall()
        return [json.loads(row[0]) for row in rows]


def shadow_prediction(samples, context_id, position, residual_px, bounds, maximum_step, *,
                      observed_sample=None, maximum_condition=50.):
    """Predict a bounded step and score only the actual, already measured move."""
    position = np.asarray(position, dtype=float)
    residual = np.asarray(residual_px, dtype=float)
    limits = np.asarray(bounds, dtype=float)
    if (position.shape != (2,) or residual.shape != (2,) or limits.shape != (2, 2)
            or not np.isfinite([*position, *residual]).all() or not np.isfinite(limits).all()
            or not np.isfinite(maximum_step) or maximum_step <= 0
            or np.any(position < limits[:, 0]) or np.any(position > limits[:, 1])):
        return {'status': 'invalid_prediction_context'}

    local = []
    for event in samples:
        if event.get('context_id') != context_id:
            continue
        sample = event['sample']
        radius = max(np.linalg.norm(np.asarray(sample[key]) - position) for key in ('start', 'end'))
        if radius <= maximum_step:
            local.append(event)
    if len(local) < 4 or len({event['session_id'] for event in local}) < 2:
        return {'status': 'insufficient_history', 'samples': len(local)}
    model = fit_response([event['sample'] for event in local], position, maximum_step, maximum_condition)
    if not model['usable']:
        return {'status': model['reason'], 'samples': model['samples']}
    jacobian = np.asarray(model['jacobian_px_per_motor_unit'])
    delta = -np.linalg.solve(jacobian, residual)
    delta *= min(1., maximum_step / max(np.linalg.norm(delta), 1.e-12))
    target = np.clip(position + delta, limits[:, 0], limits[:, 1])
    delta = target - position
    predicted_gain = np.linalg.norm(residual) - np.linalg.norm(residual + jacobian @ delta)
    uncertainty = model['coefficient_uncertainty_px_per_unit'] * float(np.linalg.norm(delta))
    result = {
        'status': 'forecast' if predicted_gain > 3. * uncertainty else 'gain_below_uncertainty',
        'samples': model['samples'], 'model': model, 'target': target.tolist(),
        'predicted_gain_px': float(predicted_gain),
    }
    if observed_sample is not None:
        observed_delta = np.subtract(observed_sample['end'], observed_sample['start'])
        predicted_change = jacobian @ observed_delta
        actual_change = np.asarray(observed_sample['residual_change_px'])
        error = float(np.linalg.norm(predicted_change - actual_change))
        uncertainty = model['coefficient_uncertainty_px_per_unit'] * float(np.linalg.norm(observed_delta))
        mismatch = error > 3. * max(uncertainty, observed_sample['noise_px'])
        result['executed_move_check'] = {
            'delta_motor_units': observed_delta.tolist(),
            'predicted_change_px': predicted_change.tolist(), 'actual_change_px': actual_change.tolist(),
            'prediction_error_px': error, 'historical_response_mismatch': mismatch,
        }
    return result
