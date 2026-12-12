# PR 9 · Software qualification

**Release blocked.** All 101 frontend suites pass. Python collection recovered 20 test files, with 122 still blocked by missing inputs. The [plan](RELIABILITY_PR9_PLAN_2026-12-12.md) covers offline verification in the isolated reliability checkout. No equipment, operating service, deployment or recorded experiment was involved.

## What changed

| Commit | Observation and change |
| --- | --- |
| `6d410131b` | Restored the 19 saved-event fixture modules and 18 literal-data dependencies used by Web replay. All 37 Git blobs match `c6184e75f`. After resolving the split literals, the payloads and functions match the original modules at `4d31d1a3a`. All 597 replay tests passed. |
| `16a1a7878` | The V0 test doubles discarded the real settings panel's run controls. The tests now select the Acquisition workspace, edit the actual point count and verify preview, approval and dispatch order against fake HTTP. The ROI tests check shared coordinates and intensities across SVG paths. The cooling tests wait for a fresh selection before asserting zero dispatch. |
| `e422afb64` | The Web timing wrapper exposes behavior. The canonical timing module owns the calibration path. Tests distinguish the startup readback from a sweep change that preserves manual A and adjusts E. Uncertain replies, mismatched readbacks and authorization refusal remain explicit failure cases. |
| `4e983eb82` | The read-only collection comparator reports resolved, added, changed and persistent failures by test path. It rejects incomplete reports. Existing collection errors still cause a nonzero exit. |

Three missing JSON inputs match the historical release at `6571d3d0e` and the corresponding local files. The two Recall 9 snapshots have identical instrument identity and 88 keys. Only `DLAY?1`, `DLAY?2` and `DLAY?6` differ. Restoring the verified snapshot supplies the file used by the existing startup readback check. It does not establish a physical waveform. The fixed 550 nm profile restores two camera tests. The default profile remains `vd2_spectral_calibration_hg_20261116.json`.

## Verification

| Check | Result |
| --- | --- |
| Jest, offline, in band | 1,163 passed, 0 failed. PR 8 had 1,144 passed and 18 failed. Separate startup and previously confirmed cases account for one additional test. |
| Named frontend coverage | 96.00% statements, 90.90% branches, 96.72% functions, 97.14% lines over the three modules named in `verify_refactor.py`. |
| Production build | Passed with existing lint, browser-data and size warnings. The SHA-256 of `main.31d7bd41.js` matches PR 8 at `23075525f250e9b61b8c6c311fa4d753178ddca381e3ec7d887090a1929f4ed6`. |
| VD2 timing and adjacent tests | 65 timing tests passed, including 20 exact E delays. The wider 176-test selection passed after restoring the 550 nm input. |
| Combined offline Python run | 1,137 passed in 91.86 s across 45 files. The selection includes the 347 PR 8 cases, 597 replay cases, 176 VD2 and adjacent cases, and 17 comparator cases. Warnings comprised one pytest import-rewrite warning and three `datetime.utcnow()` deprecations. Worker exceptions were treated as errors. |
| Full Python collection | At `0a947866c`, 4,372 items and 142 collection errors. After PR 9, 5,051 items and 122 errors. The 679 additional items comprise 597 replay, 65 timing and 17 comparison cases. |
| `verify_refactor.py --apply --full` | Compilation, Ruff and 46 tooling checks passed. Pytest exited 2 at collection and the wrapper exited 1. Full Python coverage and the subsequent frontend stages did not run inside this command. Jest and the production build ran independently. |

The [per-file comparison](RELIABILITY_PR9_COLLECTION_2026-12-12.tsv) shows 20 resolved failures, no newly failing files, 117 unchanged causes and five more specific causes. The earlier PR 8 candidate log had 4,366 items. Its 142 error paths and causes match the actual PR 9 base. A collected item is not evidence that the test passed.

## Remaining inputs

The 122 failing files comprise 61 under `tests/scripts`, 55 under `tests/unit` and six under `tests/web`. There are 120 missing-module errors and two missing-file errors. The first failing dependency can conceal additional prerequisites.

1. Recover the offline validators and their input data by dependency group. In particular, `validate_acq_modulator_start_event_guards` accounts for ten direct imports and one package import. Check the original source receipts and fixtures before integrating each group. The two explicit missing paths are `tools/record_acq_telemetry_hdf5.py` and `tools/build_acq_telemetry_release.py`.
2. With the fixture directory present, five XP wrappers now identify specific missing test modules under `legacy.xp_acq_agent.tests`. Their dependencies include the absent calibration map, packaging and panel-export tools, launcher and acquisition configuration. Copying the five tests alone would leave the suite incomplete.
3. Verify the source and dependencies of the `Supervision` reconstruction used by five Web suites. Resolve the separate Andor commissioning import and the Chroma and Focales helpers without introducing live drivers into the software lane.

## Reproduction and rollback

Capture one complete, uncoloured pytest session per file using the same interpreter and test selection on both revisions. The comparator accepts UTF-8 and PowerShell UTF-16 output. Exit 1 indicates remaining collection failures. Exit 2 indicates invalid input.

```powershell
$env:PYTEST_ADDOPTS = '-W error::pytest.PytestUnhandledThreadExceptionWarning'
python -m pytest --deny-network --strict-config --collect-only -q --tb=short --color=no *> candidate.log
python scripts/refactor/compare_collection.py reference.log candidate.log
python scripts/refactor/verify_refactor.py --apply --full
```

To reproduce the combined selection, set the same warning policy and run the following in the repository root.

```powershell
$targets = @(
    'tests/unit/test_vd2_coordinator.py', 'tests/unit/test_vd2_coordinator_lifecycle.py',
    'tests/unit/test_acq_unified_tango.py', 'tests/unit/test_acq_control_client.py',
    'tests/unit/test_acq_telemetry_sink.py', 'tests/unit/test_vd2_project_manifest.py',
    'tests/web/test_acq_control_api.py', 'tests/web/test_acq_telemetry_api.py',
    'tests/web/test_acq_video_read_only.py', 'tests/web/test_vd2_paired_h5_integrity.py',
    'tests/web/test_vd2_manifest_treatment.py', 'tests/unit/test_treatment_queue_store.py',
    'tests/web/test_device_snapshot_service.py', 'tests/unit/test_network_isolation.py',
    'tests/unit/test_refactor_tooling.py', 'tests/unit/test_refactor_coverage.py',
    'tests/unit/test_pytest_module_isolation.py', 'tests/unit/test_hamamatsu_native_axes.py',
    'tests/unit/test_vd2_paired_od.py', 'tests/web/test_vd2_auto_treatment.py',
    'tests/unit/test_compare_collection.py'
)
$targets += @(git ls-files 'tests/web/test_elyse_supervision*events.py')
$targets += @(
    'tests/web/test_vd2_dg645_timing.py', 'tests/web/test_pump_probe_vd2_api.py',
    'tests/web/test_vd2_camera_only.py', 'tests/web/test_vd2_paired_acquisition.py',
    'tests/device_servers/instruments/test_dg645_recovery.py'
)
python -m pytest --deny-network --strict-config --strict-markers --tb=short -o addopts= -q @targets
```

Use the [test matrix](TEST_MATRIX.md) and `scripts/refactor/node_offline.cjs` for the independent frontend run. The read-only review identified three comparison edge cases involving external paths, truncated footers and multiline exceptions. All three have regression tests. No thresholds, exclusions, source-selection rules or command permissions changed.

Revert each code commit independently with its tests and inputs. Removing the historical readback reinstates the missing-file failure on that path. No database or data migration is involved.
