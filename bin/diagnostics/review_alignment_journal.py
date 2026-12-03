"""Review alignment sessions offline, training forecasts on earlier days only."""

import argparse
from collections import defaultdict, deque
from contextlib import closing
from datetime import datetime
import json
from pathlib import Path
import sqlite3
from statistics import median
import sys
from zoneinfo import ZoneInfo


sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from DeviceServers.control.laser_pointing.alignment_journal import shadow_prediction


def journal_events(path):
    with closing(sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)) as db:
        for (payload,) in db.execute('SELECT payload FROM alignment_event ORDER BY recorded_at_utc, id'):
            yield json.loads(payload)


def review(events, timezone):
    days = defaultdict(lambda: dict(manual_moves=0, failed_manual_moves=0, search_steps=0,
        accepted_candidates=0, failed_measurements=0, peer_rechecks=0, sessions=[],
        forecast_errors=[], forecasts_within_noise=0, measurements_with_forecast_input=0))
    history = defaultdict(lambda: deque(maxlen=128))
    current_day = None
    earlier_history = {}
    for event in sorted(events, key=lambda row: row['recorded_at_utc']):
        day = datetime.fromisoformat(event['recorded_at_utc']).astimezone(timezone).date().isoformat()
        if day != current_day:
            current_day = day
            earlier_history = {key: list(samples) for key, samples in history.items()}
        daily = days[(day, event['camera'])]
        kind = event['event_type']
        if kind == 'manual_step':
            daily['manual_moves'] += 1
            daily['failed_manual_moves'] += event['outcome'] == 'failed'
        elif kind == 'search_finished':
            daily['sessions'].append({key: event[key] for key in (
                'session_id', 'outcome', 'duration_s', 'observations', 'verification')})
        elif kind == 'search_measurement_failed':
            daily['failed_measurements'] += 1
        elif kind == 'peer_rechecked':
            daily['peer_rechecks'] += 1
        elif kind in ('search_step', 'response_sample'):
            daily['search_steps'] += 1
            observation = event['observation']
            if observation.get('proposal_kind') in ('calibration_probe', 'learned_prediction', 'symmetry_probe'):
                daily['accepted_candidates'] += bool(observation['confirmed'])
            inputs = event.get('prediction_input')
            context_id = event.get('context_id')
            context = (event['controller'], context_id)
            if inputs and inputs.get('observed_sample'):
                daily['measurements_with_forecast_input'] += 1
                forecast = shadow_prediction(earlier_history.get(context, ()), context_id, **inputs)
                measured = forecast.get('executed_move_check')
                if measured:
                    error = measured['prediction_error_px']
                    daily['forecast_errors'].append(error)
                    daily['forecasts_within_noise'] += error <= inputs['observed_sample']['noise_px']
            if kind == 'response_sample':
                history[context].append(event)

    results = []
    for (day, camera), metrics in sorted(days.items()):
        errors = metrics.pop('forecast_errors')
        results.append(dict(day=day, camera=camera, **metrics,
            evaluated_forecasts=len(errors), median_forecast_error_px=median(errors) if errors else None))
    return results


def review_legacy(path):
    """Legacy snapshots have no validated open/closed secants for training."""
    ranges = defaultdict(list)
    with path.open(encoding='utf-8') as source:
        snapshots = [json.loads(row) for row in source if row.strip()]
    for row in snapshots:
        summary = row.get('summary') or {}
        if 'angular_pct' in summary and row.get('positions') and row.get('point'):
            pose = tuple(sorted(row['positions'].items()))
            ranges[(row['point'], pose)].append(summary['angular_pct'])
    repeats = [{'point': point, 'count': len(values), 'range_pct': [min(values), max(values)]}
               for (point, _pose), values in ranges.items() if len(values) > 1]
    return {'snapshots': len(snapshots), 'repeated_counter_poses': repeats,
            'imported_response_samples': 0}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('journal', type=Path, nargs='*', help='One or more controller SQLite journals')
    parser.add_argument('--legacy', type=Path, action='append', default=[], help='Old console JSONL journal')
    parser.add_argument('--timezone', default='Europe/Paris')
    args = parser.parse_args()
    if not args.journal and not args.legacy:
        parser.error('provide a controller journal or --legacy JSONL')
    events = (event for path in args.journal for event in journal_events(path))
    print(json.dumps({'days': review(events, ZoneInfo(args.timezone)),
        'legacy': {str(path): review_legacy(path) for path in args.legacy}}, indent=2, allow_nan=False))


if __name__ == '__main__':
    main()
