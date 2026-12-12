# PR 10 · Restore Python test collection

Base `a18f8513d` on `codex/reliability-20261210`. Work only in `D:/dev/pyconlyse-reliability-20261210`.

## What must be demonstrated

[PR 9](RELIABILITY_PR9_RESULTS_2026-12-12.md) collected 5,051 distinct tests from 289 files. Another 122 files failed during collection, 120 on missing modules and two on missing files. The [PR 9 inventory](RELIABILITY_PR9_COLLECTION_2026-12-12.tsv) contains 117 `persisting` and five `changed` rows for this baseline. The 20 `resolved` rows already contribute to the 5,051 tests.

Require zero collection errors, preservation of every baseline test and at least one collected test from each of the 122 paths. A missing file can disappear from the error list if discovery stops selecting it. Compare test identities as well as errors. Measure execution separately, since many validators open original evidence only during setup or execution.

## Source recovery

All 122 test files match the Git blobs at `c6184e75f0871814fc457b5a11e2fbc754c278f6`. Use that revision for the corresponding missing source. Inspect imports, dynamic loads, file reads and subprocess entry points before running each group. Restore only the files those checks require. Keep existing implementation files intact. Record paths and Git blob identities for restored files and review any adaptations separately.

| Group | Blocked files | Responsibility and checks |
| --- | ---: | --- |
| A · Tools | 108 | All 61 script tests and 47 unit files. Their first errors identify 94 distinct files under `tools/` at the pinned revision after normalizing package and direct imports. Recover validators, qualification helpers, decoders, trace and export tools and their dependencies. Include the two path loads of `record_acq_telemetry_hdf5.py` and `build_acq_telemetry_release.py`. Check shared imports first, particularly `validate_acq_modulator_start_event_guards.py` used by 11 files. Retain the original source hashes and mutation checks. |
| B · XP acquisition | 5 | Restore the five modules imported by `tests/unit/test_xp_acquisition_*.py` under `legacy/xp_acq_agent/tests/`. Trace dependencies on calibration and timing tables, the stage catalog, launcher and `tools/package_acquisition_runtime.py`. A supplies `tools/export_sup_control_panels.py`. Verify fake-driver callbacks, cold package profiles and manifest hashes. Keep keys, local operating configuration and package outputs outside the change. |
| C · Web | 6 | Five suites require the domain models loaded by `web/backend/elyse_supervision_service.py` from `Supervision/python_reconstruction/`. Follow dynamic model names and check the coverage metadata used by the snapshot. The sixth requires `tools/analysis/commission_v0_andor.py`. Preserve replay-only status and synthetic packet checks without starting an agent or loading a camera SDK. |
| D · Chroma and Focales | 3 | Review `tools/chroma_readonly_server.py`, `legacy/xp_acq_control/focales_moxa_status.py` and `legacy/xp_acq_control/focales_test_server.py` individually. These paths are untracked in `C:/dev/pyconlyse` and absent from the pinned tree. Record source SHA-256 values before copying and verify the resulting bytes. Review import side effects and any changes separately. Exercise only the existing simulated supplies, serial transcripts and fake VISA library. |

The operating checkout is a read-only source for review. Do not import from it or add it to the test search path. Exclude credentials, operating settings, binaries, logs and experiment data. An ignored `config.acquisition.json` is not a tracked XP package input. If an authentic input is unavailable, identify the affected execution checks and preserve the failure. Do not synthesize source receipts, bypass a hash check or replace a missing implementation with a stub.

## Verification

Run from the isolated checkout in `pyconlyse312`. The reference used Python 3.12.14 and pytest 8.4.2. Preserve `pytest.ini`, the network guard, module isolation and the thread warning policy. No external network, hardware, live services, restarts or deployment. Review child processes separately because an in-process socket guard alone cannot constrain a child.

```powershell
$env:PYTEST_ADDOPTS = '-W error::pytest.PytestUnhandledThreadExceptionWarning'
$reference = 'D:/dev/pyconlyse-pr9-final-after-collect-20261212.log'
$candidate = 'D:/dev/pyconlyse-pr10-collect-20261212.log'
python -m pytest --deny-network --strict-config --collect-only -q --tb=short --color=no *> $candidate
$collectionExit = $LASTEXITCODE
python scripts/refactor/compare_collection.py $reference $candidate
$comparisonExit = $LASTEXITCODE
```

1. Require both exits to be zero. Require 122 resolved paths matching the inventory, zero added, changed or persisting errors and complete session summaries. Keep the per-file comparison. Repeat collection from a fresh process to detect reliance on import order or local state.
2. Compare the collection trees by checkout-relative path, class and full test name including parameter IDs. The reference contains 4,388 `Function` and 663 `TestCaseFunction` entries. Reconcile parsed counts with both pytest summaries, report removals and duplicates, and tabulate new items per recovered path. The lower bounds are 411 files and 5,173 items. Counts alone cannot exclude substitutions.
3. Execute focused groups with `--deny-network --strict-config -ra`, then the unchanged full software selection. Record exit status, duration, passed, failed, setup or teardown errors, skips with reasons, expected failures and unexpected passes. Reconcile incomplete runs with the collected inventory. Distinguish missing archives, projections or native evidence from assertion failures. The existing process fixture skips when `tools/xp_python34_extracted/python.exe` is absent. Report that limitation without substituting a modern interpreter.
4. Run `python scripts/refactor/verify_refactor.py --apply --full` under the [offline verification settings](TEST_MATRIX.md) with local dependencies only. Record the first failed stage and all stages left unexecuted. Check changed Python explicitly, including restored paths outside the wrapper's lint roots. Run `git diff --check` and `git diff --cached --check`. Review the integrated changes for altered authority, test selection, skips, assertions and coverage thresholds.

Collection recovery alone cannot qualify a release. Keep release blocked until the unchanged software gate, coverage floors, frontend checks and independent review pass. Roll back each source group with its dependent inputs, removing shared helpers only after their consumers. No operating configuration or data migration is required.
