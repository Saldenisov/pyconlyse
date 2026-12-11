"""Actual synthetic HIS → H5 → SAM cleaning → OD DAT, including shared noise."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import time

import h5py
import numpy as np
import pytest

from tests.web.test_treatment_queue_api import queue_client
from tests.unit.test_vd2_project_manifest import measure, two_samples
import treatment_api as api
from vd2_project_manifest import (
    MANIFEST_NAME, fingerprint, inspect_project, load_manifest, record_paired_project_run,
    record_project_treatment,
)

@pytest.mark.parametrize("legacy", [False, True])
def test_folder_set_and_calc_detect_native_pairs_without_external_bruit(queue_client, legacy):
    client, root, headers = queue_client
    sample = root / "sample1"
    source = ((sample / "paired-old" / "Absorption_Base.h5") if legacy else (sample / "sample1.h5"))
    source.parent.mkdir(parents=True)
    base = np.full((4, 6), 110.)
    absorption = base.copy()
    stop = 2 if legacy else 3
    absorption[:, stop:] = 90.
    with h5py.File(source, "w") as handle:
        handle.create_dataset("wavelengths", data=np.arange(510., 514.))
        handle.create_dataset("timedelays", data=np.arange(6.))
        handle.create_dataset("raw_data", data=[base, absorption, base, absorption])
        handle.create_dataset("beam_on", data=[0, 1, 0, 1])
        handle.create_dataset("background", data=np.full((4, 6), 10.))
        metadata = handle.create_group("metadata").attrs
        metadata.update(phase="PAIRED", status="completed", time_scale="us",
            configuration=json.dumps({"band": {"monitor_rows": 2}, "first_map_with_electrons": False}))
        if not legacy:
            metadata["spectral_reference"] = json.dumps({"start": 1, "stop": stop, "column_start": 1, "column_stop": 3})
    raw_hash = fingerprint(source)
    config = client.post("/api/treatment/session/config",
                         json={"exp_type": "ABS+BASE+NOISE", "calc_mode": "matched_spectral_sum"}, headers=headers)
    assert config.status_code == 200
    request = {"folder_paths": [str(sample)], "output_naming": "sample", "exp_type": "ABS+BASE+NOISE"}
    for calculate in (False, True):
        queued = client.post("/api/treatment/queue/folder-set", json={
            **request, "convert": False, "clean": False, "calculate": calculate,
        }, headers=headers)
        assert queued.status_code == 200, queued.json
        deadline = time.monotonic() + 15
        while api.treatment_queue_store.snapshot("queue-contract")["running"] and time.monotonic() < deadline:
            time.sleep(.02)
        job = api.treatment_queue_store.snapshot("queue-contract")["jobs"][-1]
        assert job["status"] == "completed", job
        assert job["preparation"]["folder_set"]["experiment"] == "VD2 paired · 10 Hz"
        state = api.session_store.snapshot("queue-contract")
        assert state["exp_type"] == "HIS+NOISE"
        assert state["spectral_reference"]["stop"] == stop
        if not legacy:
            assert state["spectral_reference"]["start"] == 1
            assert state["spectral_reference"]["column_start"] == 1
            assert state["spectral_reference"]["column_stop"] == 3
        assert state["first_map_with_electrons"] is False
        assert list(state["paths"]) == ["ABS+BASE"]
    values = np.loadtxt(root / "sample1.dat", delimiter="\t")[1:, 1:]
    np.testing.assert_allclose(values[:, :stop], 0, atol=5e-5)
    np.testing.assert_allclose(values[:, stop:], -np.log10(.8), atol=5e-5)
    assert fingerprint(source) == raw_hash


def test_manifest_previews_and_queues_native_paired_runs(queue_client):
    client, root, headers = queue_client
    background, _ = measure(root, 'Dark', 'BRUIT', 10)
    background_id = background['artifact_id']
    manifest = root / MANIFEST_NAME
    noise_path = root / 'Dark' / 'BRUIT.h5'
    wavelengths = np.arange(510., 514.)
    delays = np.arange(6.)
    with h5py.File(noise_path, 'w') as handle:
        handle.create_dataset('wavelengths', data=wavelengths)
        handle.create_dataset('timedelays', data=delays)
        handle.create_dataset('raw_data', data=np.full((4, 4, 6), 10.))
        handle.create_group('metadata').attrs.update(phase='NOISE', time_scale='ns')
    metadata = json.loads(manifest.read_text(encoding='utf-8'))
    metadata['artifacts'][background_id]['h5'].update(fingerprint(noise_path))
    manifest.write_text(json.dumps(metadata), encoding='utf-8')

    for prefix in ('a', 'b'):
        run_id = prefix * 32
        path = root / 'Water' / f'paired-{run_id}' / 'Absorption_Base.h5'
        path.parent.mkdir(parents=True)
        base = np.full((4, 6), 110.)
        absorption = base.copy()
        absorption[:, 2:] = 90.
        with h5py.File(path, 'w') as handle:
            handle.create_dataset('wavelengths', data=wavelengths)
            handle.create_dataset('timedelays', data=delays)
            handle.create_dataset('raw_data', data=[base, absorption, base, absorption])
            handle.create_dataset('beam_on', data=[0, 1, 0, 1])
            handle.create_group('metadata').attrs.update(phase='PAIRED', time_scale='ns',
                configuration=json.dumps({'band': {'monitor_rows': 2}}))
        record_paired_project_run(root, 'Water', path, {
            'job_id': run_id, 'status': 'completed', 'pairs_recorded': 2, 'frames_recorded': 4,
            'stop_reason': 'target', 'completed_at': '2026-11-26T00:00:00Z',
            'bruit_artifact_id': background_id, 'first_map_with_electrons': False, 'mode': 'fixed',
        })

    payload = {'manifest_path': str(manifest)}
    result = client.post('/api/treatment/manifest/vd2', json=payload, headers=headers)
    assert result.status_code == 200, result.json
    rows = [row for row in result.json['manifest']['samples'] if row.get('paired')]
    assert len(rows) == 2
    for row in rows:
        assert row['ready'] and row['bruit_reference'] == background_id
        assert row['recorded_reference']['stop'] == 2
        preview = client.post('/api/treatment/manifest/vd2/abs-preview',
                              json={**payload, 'sample': row['selection_id']}, headers=headers)
        assert preview.status_code == 200, preview.json
        assert preview.json['selection']['map_index'] == 1
        assert preview.json['selection']['spectral_reference_source'] == row['inputs']['ABS+BASE']

    request = {**payload, 'samples': [row['selection_id'] for row in rows],
               'mode': 'new', 'calc_mode': 'matched_spectral_sum'}
    queued = client.post('/api/treatment/manifest/vd2/queue', json=request, headers=headers)
    assert queued.status_code == 200, queued.json
    deadline = time.monotonic() + 15
    while api.treatment_queue_store.snapshot('queue-contract')['running'] and time.monotonic() < deadline:
        time.sleep(.02)
    jobs = api.treatment_queue_store.snapshot('queue-contract')['jobs']
    assert [job['status'] for job in jobs] == ['completed', 'completed'], jobs
    outputs = [job['saved']['save_path'] for job in jobs]
    assert len(set(outputs)) == 2
    for output in outputs:
        values = np.loadtxt(output, delimiter='\t')[1:, 1:]
        np.testing.assert_allclose(values[:, :2], 0, atol=5e-5)
        np.testing.assert_allclose(values[:, 2:], -np.log10(.8), atol=5e-5)
    same_mode = client.post('/api/treatment/manifest/vd2/queue', json=request, headers=headers)
    assert same_mode.json['skipped_samples'] == request['samples']

def test_manifest_blocks_a_false_completion_with_an_incomplete_pair(queue_client):
    from tests.web.test_vd2_paired_h5_integrity import write_capture

    client, root, headers = queue_client
    dark, _ = measure(root, "Dark", "BRUIT", 10)
    source = root / "Water" / "Water.h5"
    source.parent.mkdir()
    write_capture(source, marker=4, roles=[0, 1, 0])
    with h5py.File(source, "r+") as handle:
        handle["metadata"].attrs.update(status="completed", pair_count=2)
    run_id = "a" * 32
    record_paired_project_run(root, "Water", source, {
        "job_id": run_id, "status": "completed", "pairs_recorded": 2, "frames_recorded": 4,
        "stop_reason": "pair_count_reached", "completed_at": "2026-12-03T00:00:00Z",
        "bruit_artifact_id": dark["artifact_id"], "first_map_with_electrons": False, "mode": "fixed",
    })
    payload = {"manifest_path": str(root / MANIFEST_NAME)}
    result = client.post("/api/treatment/manifest/vd2", json=payload, headers=headers)
    row = next(item for item in result.json["manifest"]["samples"] if item.get("run_id") == run_id)
    assert row["ready"] is False and "incomplete frame tail" in row["error"]
    for action, inputs in [("abs-preview", {"sample": row["selection_id"]}),
                           ("queue", {"samples": [row["selection_id"]]})]:
        response = client.post(f"/api/treatment/manifest/vd2/{action}", json={**payload, **inputs}, headers=headers)
        assert response.status_code == 400, response.json
    assert api.treatment_queue_store.snapshot("queue-contract")["jobs"] == []


def test_folder_recipe_recognizes_separate_phases_after_selecting_a_paired_folder(queue_client):
    _, root, _ = queue_client
    two_samples(root)
    sample = root / "sample 1"
    recipe = api._queue_standard_folder_recipe("queue-contract", {
        "folder_path": str(sample), "output_naming": "sample", "exp_type": "HIS+NOISE",
        "convert": False, "clean": False, "calculate": False,
    })
    assert recipe["session_config"]["exp_type"] == "ABS+BASE+NOISE"


def test_manifest_runs_two_private_cleaned_recipes_and_preserves_sources(queue_client, monkeypatch):
    client, root, headers = queue_client
    two_samples(root)
    monkeypatch.setattr(api, "_cpu_executor", lambda count: ThreadPoolExecutor(max_workers=count))
    sources = {str(path): fingerprint(path) for path in root.rglob('*') if path.suffix in {'.his', '.h5'}}
    before = api.session_store.snapshot("queue-contract")
    payload = {"manifest_path": str(root / MANIFEST_NAME)}
    response = client.post('/api/treatment/manifest/vd2', json=payload, headers=headers)
    assert response.status_code == 200, response.get_json()
    assert all(row['ready'] for row in response.get_json()['manifest']['samples'])
    response = client.post('/api/treatment/manifest/vd2/queue', json={
        **payload, 'samples': ['sample 1', 'sample 2'], 'calc_mode': 'averaged',
    }, headers=headers)
    assert response.status_code == 200, response.get_json()
    deadline = time.monotonic() + 15
    while api.treatment_queue_store.snapshot('queue-contract')['running'] and time.monotonic() < deadline:
        time.sleep(.02)
    jobs = api.treatment_queue_store.snapshot('queue-contract')['jobs']
    assert len(jobs) == 2
    assert [job['status'] for job in jobs] == ['completed', 'completed'], jobs
    for name, job in zip(('sample 1', 'sample 2'), jobs):
        assert job['recipe']['cleaning']['state'] == 'pending'
        assert set(job['preparation']['cleaned']) == {'NOISE', 'BASE', 'ABS'}
        values = np.loadtxt(root / name / f'{name}.dat', delimiter='\t')[1:, 1:]
        # Existing DAT format rounds OD to four decimal places.
        np.testing.assert_allclose(values, -np.log10(.8), atol=5e-5)
    assert jobs[1]['recipe']['provenance']['vd2_project']['bruit_reused'] is True
    assert api.session_store.snapshot('queue-contract') == before
    assert all(fingerprint(path) == before for path, before in sources.items())
    project = load_manifest(root / MANIFEST_NAME)
    for name in ('sample 1', 'sample 2'):
        receipt = project['samples'][name]['treatments'][0]
        assert receipt['dat']['sha256'] == fingerprint(root / name / f'{name}.dat')['sha256']
        assert receipt['artifact_ids']['NOISE'] == project['samples'][name]['bruit_reference']


def test_manifest_modified_input_blocks_entire_selected_batch(queue_client):
    client, root, headers = queue_client
    two_samples(root)
    (root / 'sample 2/ABS.h5').write_bytes(b'changed')
    response = client.post('/api/treatment/manifest/vd2/queue', json={
        'manifest_path': str(root / MANIFEST_NAME), 'samples': ['sample 1', 'sample 2']}, headers=headers)
    assert response.status_code == 400
    assert api.treatment_queue_store.snapshot('queue-contract')['jobs'] == []
    assert not list(root.rglob('*.dat'))


def test_manifest_new_only_checks_dat_provenance_and_saves_in_project(queue_client):
    client, root, headers = queue_client
    two_samples(root)
    path = root / MANIFEST_NAME
    plan = inspect_project(path)
    first = root / 'sample 1.dat'
    first.write_text('Existing verified result', encoding='utf-8')
    record_project_treatment({
        'manifest_path': str(path), 'project_id': plan['project_id'], 'sample': 'sample 1',
        'artifact_ids': plan['samples'][0]['artifact_ids'],
    }, {'save_path': str(first)}, {})
    payload = {'manifest_path': str(path), 'samples': ['sample 1', 'sample 2'], 'mode': 'new',
               'clean': False, 'calc_mode': 'averaged'}
    response = client.post('/api/treatment/manifest/vd2/queue', json=payload, headers=headers)
    assert response.status_code == 200, response.json
    assert response.json['skipped_samples'] == ['sample 1']
    assert len(response.json['queue_jobs']) == 1
    deadline = time.monotonic() + 15
    while api.treatment_queue_store.snapshot('queue-contract')['running'] and time.monotonic() < deadline:
        time.sleep(.02)
    jobs = api.treatment_queue_store.snapshot('queue-contract')['jobs']
    assert [job['status'] for job in jobs] == ['completed'], jobs
    assert (root / 'sample 2.dat').is_file()
    assert first.read_text(encoding='utf-8') == 'Existing verified result'
    current = client.post('/api/treatment/manifest/vd2/queue', json=payload, headers=headers)
    assert current.json['skipped_samples'] == ['sample 1', 'sample 2']
    assert current.json['queue_jobs'] == []
    first.write_text('Replaced result', encoding='utf-8')
    refreshed = client.post('/api/treatment/manifest/vd2', json=payload, headers=headers)
    assert refreshed.json['manifest']['samples'][0]['result_path'] is None


def test_tree_batch_saves_each_folder_under_its_own_name(queue_client):
    client, root, headers = queue_client
    two_samples(root)
    config = client.post('/api/treatment/session/config',
                         json={'exp_type': 'ABS+BASE+NOISE', 'calc_mode': 'averaged'}, headers=headers)
    assert config.status_code == 200, config.json
    noise = (root / 'sample 1/BRUIT.h5').read_bytes()
    (root / 'sample 2/BRUIT.h5').write_bytes(noise)
    response = client.post('/api/treatment/queue/folder-set', json={
        'folder_paths': [str(root / 'sample 1'), str(root / 'sample 2')],
        'output_naming': 'sample', 'exp_type': 'ABS+BASE+NOISE',
        'convert': False, 'clean': False, 'calculate': True,
    }, headers=headers)
    assert response.status_code == 200, response.json
    deadline = time.monotonic() + 15
    while api.treatment_queue_store.snapshot('queue-contract')['running'] and time.monotonic() < deadline:
        time.sleep(.02)
    jobs = api.treatment_queue_store.snapshot('queue-contract')['jobs']
    assert [job['status'] for job in jobs] == ['completed', 'completed'], jobs
    for name, job in zip(('sample 1', 'sample 2'), jobs):
        assert job['saved']['save_path'] == str(root / f'{name}.dat')
        assert (root / f'{name}.dat').is_file()
        assert job['preparation']['folder_set']['map_policy'] == 'selected_maps'


def test_tree_clean_then_calculate_preserves_manifest_inputs(queue_client, monkeypatch):
    client, root, headers = queue_client
    two_samples(root)
    config = client.post('/api/treatment/session/config',
                         json={'exp_type': 'ABS+BASE+NOISE', 'calc_mode': 'averaged'}, headers=headers)
    assert config.status_code == 200, config.json
    monkeypatch.setattr(api, "_cpu_executor", lambda count: ThreadPoolExecutor(max_workers=count))
    sample = root / 'sample 1'
    originals = {path: fingerprint(path) for path in sample.glob('*.h5')}
    request = {'folder_paths': [str(sample)], 'output_naming': 'sample'}

    def run_action(**flags):
        response = client.post('/api/treatment/queue/folder-set', json={**request, **flags}, headers=headers)
        assert response.status_code == 200, response.json
        deadline = time.monotonic() + 15
        while api.treatment_queue_store.snapshot('queue-contract')['running'] and time.monotonic() < deadline:
            time.sleep(.02)
        job = api.treatment_queue_store.snapshot('queue-contract')['jobs'][-1]
        assert job['status'] == 'completed', job
        return job['preparation']['folder_set']

    clean = run_action(convert=True, clean=True, calculate=False)
    assert all(fingerprint(path) == before for path, before in originals.items())
    assert all(row['ready'] for row in inspect_project(root / MANIFEST_NAME)['samples'])
    calculated = run_action(convert=False, clean=False, calculate=True)
    for role, output in clean['cleaned'].items():
        assert Path(output['output_path']) not in originals
        assert calculated['cached_files'][role]['source_path'] == output['output_path']
    assert (root / 'sample 1.dat').is_file()


def test_batch_output_reservation_is_atomic(queue_client):
    _, root, _ = queue_client
    store = api.treatment_queue_store
    source = lambda name: {'output': {'path': str(root / name)}}
    store.enqueue('other-user', source('second.dat'))
    import pytest
    with pytest.raises(ValueError, match='reserved'):
        store.enqueue_batch('queue-contract', [source('first.dat'), source('second.dat')])
    assert store.snapshot('queue-contract')['jobs'] == []
    # The first output was not reserved by a partially enqueued batch.
    assert store.enqueue('third-user', source('first.dat'))['status'] == 'queued'


def test_copy_as_path_quotes_load_manifest_and_return_project_folder_without_changing_global_root(queue_client):
    client, root, headers = queue_client
    two_samples(root)
    allowed_before = api.get_allowed_root()
    response = client.post('/api/treatment/manifest/vd2', headers=headers,
                           json={'manifest_path': f'  "{root / MANIFEST_NAME}"  '})
    assert response.status_code == 200, response.json
    assert response.json['manifest']['project_folder'] == str(root)
    assert response.json['manifest']['manifest_path'] == str(root / MANIFEST_NAME)
    assert api.get_allowed_root() == allowed_before
    assert api.treatment_queue_store.snapshot('queue-contract')['jobs'] == []


def test_quotes_do_not_bypass_the_existing_treatment_root_boundary(queue_client):
    client, root, headers = queue_client
    response = client.post('/api/treatment/manifest/vd2', headers=headers,
                           json={'manifest_path': f'"{root.parent / MANIFEST_NAME}"'})
    assert response.status_code == 400
    assert 'outside the allowed treatment root' in response.json['error']
