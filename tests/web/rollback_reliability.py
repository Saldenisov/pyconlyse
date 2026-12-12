"""Exercise code rollback using independent processes and copied synthetic data."""

import argparse
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
from shutil import copytree
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory

import pytest


OLD_ID, NEW_ID, ROLLBACK_ID = 'b' * 32, 'c' * 32, 'd' * 32
OLD_SESSION, NEW_SESSION, ROLLBACK_SESSION = 'a' * 32, 'e' * 32, 'f' * 32


def hashes(root):
    return {path.relative_to(root).as_posix(): sha256(path.read_bytes()).hexdigest()
            for path in sorted(root.rglob('*')) if path.is_file()}


def project_run(root, name):
    import numpy as np
    from vd2_paired_analysis import PairedAnalysis
    from vd2_paired_storage import DarkReference, PairedRecording
    from vd2_project_manifest import MANIFEST_NAME, load_manifest, record_paired_project_run

    manifest = load_manifest(root / MANIFEST_NAME)
    identity = manifest['samples']['sample 2']['bruit_reference']
    dark = DarkReference(identity, manifest['artifacts'][identity], np.full((2, 3), 10.), (),
                         np.arange(600, 602), np.arange(3), 'ns', '')
    path = root / 'sample 2' / f'{name}.h5'
    recording = PairedRecording(path, dark, {'first_map_with_electrons': False}, {})
    base = np.full((2, 3), 110, dtype=np.uint16)
    absorption = np.full_like(base, 90)
    recording.append(base, 1, 0., 0)
    recording.append(absorption, 2, 100., 1)
    analysis = PairedAnalysis(dark.image, None)
    analysis.add(absorption, base)
    result = dict(status='completed', pairs_recorded=1, frames_recorded=2, stop_reason='target_reached',
                  completed_at='2026-12-12T12:00:00+00:00', bruit_artifact_id=identity,
                  first_map_with_electrons=False, mode='count', job_id={'old': '1', 'candidate': '2'}[name] * 32)
    recording.finish(analysis, result)
    assert result['status'] == 'completed'
    record_paired_project_run(root, 'sample 2', path, result)


def read_project(root, expected_pairs):
    import numpy as np
    from utilities.dataio.vd2_spectral_od import read_paired_od
    from vd2_project_manifest import MANIFEST_NAME, inspect_project

    before = hashes(root)
    samples = inspect_project(root / MANIFEST_NAME, include_paired=True)['samples']
    paired = [row for row in samples if row.get('paired')]
    assert len(samples) == 2 + expected_pairs and len(paired) == expected_pairs
    assert all(row['ready'] for row in samples), samples
    assert all(row['bruit_sample'] == 'sample 1' for row in samples)
    for row in paired:
        od, _ = read_paired_od(Path(row['inputs']['ABS+BASE']), 'averaged')
        np.testing.assert_allclose(od, np.log10(100 / 80), atol=1e-12)
    assert hashes(root) == before


def stage(name, scratch):
    sys.path.insert(0, str(Path.cwd()))
    from scripts.refactor.pytest_network_guard import install_network_guard

    with pytest.MonkeyPatch.context() as patch:
        install_network_guard(patch)
        from tests.unit.test_vd2_project_manifest import two_samples
        from tests.web import test_acq_control_api as control

        setup = control.setup_api.__wrapped__(patch, scratch)
        _, _, _, view, _, proxy = setup
        root = scratch / 'project'

        def submit(command_id, session_id):
            view['runtime']['session_id'] = session_id
            return control.post(setup, control.request_command(command_id=command_id, session_id=session_id))

        def duplicate(command_id, session_id, outcome):
            response = submit(command_id, session_id)
            assert response.status_code == 200 and response.json['duplicate'] is True, response.json
            assert response.json['receipt']['outcome'] == outcome, response.json

        def unresolved(command_id, session_id):
            proxy.fail = True
            response = submit(command_id, session_id)
            proxy.fail = False
            assert response.status_code == 200 and response.json['receipt']['outcome'] == 'INDETERMINATE'

        if name == 'seed':
            root.mkdir()
            two_samples(root)
            project_run(root, 'old')
            read_project(root, 1)
            unresolved(OLD_ID, OLD_SESSION)
        else:
            duplicate(OLD_ID, OLD_SESSION, 'INDETERMINATE')
            assert submit('1' * 32, OLD_SESSION).status_code == 409
            assert not control.writes(setup)
            if name == 'upgrade':
                read_project(root, 1)
                old_frames = {path: digest for path, digest in hashes(root).items() if path.endswith('.h5')}
                project_run(root, 'candidate')
                assert all(hashes(root)[path] == digest for path, digest in old_frames.items())
                unresolved(NEW_ID, NEW_SESSION)
            else:
                duplicate(NEW_ID, NEW_SESSION, 'INDETERMINATE')
                assert submit('2' * 32, NEW_SESSION).status_code == 409
                assert not control.writes(setup)
                if name == 'rollback':
                    with pytest.raises(FileExistsError):
                        project_run(root, 'candidate')
                    result = submit(ROLLBACK_ID, ROLLBACK_SESSION)
                    assert result.status_code == 200 and result.json['receipt']['outcome'] == 'QUEUED'
                else:
                    duplicate(ROLLBACK_ID, ROLLBACK_SESSION, 'QUEUED')
            read_project(root, 2)

        dispatches = len(control.writes(setup))
        assert dispatches == (0 if name == 'verify' else 1)
        with closing(sqlite3.connect(scratch / 'commands.sqlite3')) as db:
            assert db.execute('PRAGMA integrity_check').fetchone() == ('ok',)
            assert db.execute("SELECT count(*) FROM pragma_table_info('commands')").fetchone() == (3,)
            indexes = {row[1] for row in db.execute("PRAGMA index_list('commands')")}
            assert ('commands_unresolved_session' in indexes) == (name != 'seed')
            statuses = sorted((key, json.loads(receipt)['outcome']) for key, receipt in
                              db.execute('SELECT id, receipt FROM commands'))
            expected = [(OLD_ID, 'INDETERMINATE'), (NEW_ID, 'INDETERMINATE'), (ROLLBACK_ID, 'QUEUED')]
            assert statuses == expected[:{'seed': 1, 'upgrade': 2, 'rollback': 3, 'verify': 3}[name]]
        print(json.dumps(dict(stage=name, fake_dispatches=dispatches, receipts=statuses,
                              h5_files=sum(path.suffix == '.h5' for path in root.rglob('*.h5')))), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('baseline', type=Path, nargs='?')
    parser.add_argument('candidate', type=Path, nargs='?')
    parser.add_argument('--stage', nargs=2, metavar=('STAGE', 'SCRATCH'))
    args = parser.parse_args()
    if args.stage:
        name, scratch = args.stage
        stage(name, Path(scratch))
        return
    if args.baseline is None or args.candidate is None:
        parser.error('Supply the clean baseline and candidate checkouts')

    def run(checkout, name, scratch):
        subprocess.run([sys.executable, str(Path(__file__).resolve()), '--stage', name, str(scratch)],
                       cwd=checkout, check=True, timeout=60)

    with TemporaryDirectory(prefix='pyconlyse-pr8-rollback-') as scratch:
        root = Path(scratch)
        seed, upgraded, rolled_back = (root / name for name in ('original', 'upgraded', 'rollback'))
        seed.mkdir()
        run(args.baseline, 'seed', seed)
        original = hashes(seed)
        copytree(seed, upgraded)
        run(args.candidate, 'upgrade', upgraded)
        migrated = hashes(upgraded)
        copytree(upgraded, rolled_back)
        run(args.baseline, 'rollback', rolled_back)
        assert hashes(rolled_back / 'project') == hashes(upgraded / 'project')
        run(args.candidate, 'verify', rolled_back)
        assert hashes(seed) == original and hashes(upgraded) == migrated


if __name__ == '__main__':
    main()
