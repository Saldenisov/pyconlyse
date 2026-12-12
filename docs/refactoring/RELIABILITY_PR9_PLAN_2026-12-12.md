# PR 9 · Restore executable software contracts

Base `0a947866c` on `codex/reliability-20261210`. See [measured outcomes and open dependencies](RELIABILITY_PR9_RESULTS_2026-12-12.md).

## Scope

[PR 8 qualification](RELIABILITY_PR8_QUALIFICATION_2026-12-12.md) reported 1,144 passing Jest tests and 18 failures. All 18 recurred on the reference with the tracked frontend assets supplied. The candidate Python run stopped at 142 collection errors. Its log contains 139 missing-module errors, two missing-file errors and one import of a symbol missing from the Web timing wrapper. Errors are counted by collecting test file. Multiple files can depend on one missing input.

Repair the four frontend suites and the locally resolvable timing import. Distinguish stale assertions from product defects by checking the rendered interface and current configuration before editing either. Preserve the existing test cases and their behavioral assertions. Require a focused failing example before changing production behavior.

## Parallel work

Each workstream owns its listed tests and any new helper specific to that contract. Keep shared gate tooling with the integrator.

| Owner | Boundary | Required evidence |
| --- | --- | --- |
| V0 | `PumpProbeV0.trancon.test.js`, `PumpProbeV0.display-owner.test.js` and their shared rendering or navigation helper | Exercise Start and Continue through the visible acquisition workspace. Preserve explicit preview and approval, serialized configuration acknowledgements, rejection and retry, resume without folder creation, and protection against late file, treatment and state replies. Cover all 14 failures. |
| VD2 plots | `RoiProfiles.test.js` and the ROI plot boundary in `PumpProbeVD2.API_BASE.js` | Check numerical geometry of rendered SVG paths against the known pixel fixture. Distinguish intensity from horizontal position on common axes. Check mixed ROI routing, legend and keyboard selection, and read-only traces without a selection callback. Cover both failures. |
| Cooling | `AcquisitionCommands.water.test.js` and circulation confirmation in `AcquisitionCommands.js` | Observe a completed fresh control-state update before asserting absence of the action. Exercise startup, previously confirmed and malformed candidates with zero dispatch. Keep explicit observation, exact displayed incident IDs, stale-dialog invalidation and no automatic retry after a lost reply. Cover both failures. |
| VD2 timing | `tests/web/test_vd2_dg645_timing.py` and the compatibility boundary in `web/backend/vd2_dg645_timing.py` | Resolve calibration from the canonical timing module. Exercise all 20 exact E delays, equivalent units, invalid ranges, readback mismatch and uncertain writes with fakes. Preserve manual A during sweep changes, unchanged gates, no save or replay, and denial before dispatch. Distinguish startup recall from operating adjustments. |

The tracked `vd2_streak_dg645_recall9.json` references `vd2_dg645_memory9_before_20261009.json` and `vd2_dg645_memory9_verified_20261009.json`. Both were absent at the base revision. Restore the exact historical blobs from `6571d3d0e` and compare the recorded instrument identity, fields and changed keys. These readbacks cannot establish a physical waveform. Two adjacent camera tests also require the fixed `vd2_spectral_calibration_550nm.json` from that revision. Verify its identity and retain the current Hg calibration as the default.

The local Git history also contains the saved-event inputs for 19 Web replay suites. Recover only the 19 fixture modules and their 18 literal-data dependencies from `c6184e75f` after verifying their equivalence to the original payloads in `4d31d1a3a`. Require the existing suites to pass with no external providers. Keep this recovery in a separate commit. Importing an entire legacy tool tree would require an independent review of its dependencies and side effects.

## Integration and acceptance

1. Add a read-only comparison of pytest collection logs, separate from the release gate. Compare checkout-relative test paths and normalized causes, preserving missing module or file names. Report resolved, persisting, added and changed failures. Test differing checkout roots, repeated causes in different files, an equal-count cause substitution and incomplete input. An unreadable or truncated log must never count as a clean run.
2. Run focused Jest suites, adjacent V0, VD2 and acquisition tests, then full Jest with [the existing coverage options](TEST_MATRIX.md) and `npm run build` from `web/frontend`. Use the offline Node preload and local dependencies. Require zero failures and no lost cases from the 1,162-test baseline. Record named coverage and build warnings.
3. In `pyconlyse312`, run `python -m pytest --strict-config --deny-network -W error::pytest.PytestUnhandledThreadExceptionWarning tests/web/test_vd2_dg645_timing.py`, adjacent software-only checks and tooling tests. Capture full collection and compare with `D:/dev/pyconlyse-pr8-pytest-candidate-20261212.log`. Require removal of the timing import error and investigate every new cause. Count downstream test failures separately from collection errors.
4. Run `python scripts/refactor/verify_refactor.py --apply --full` under the same offline and thread-warning restrictions. Record the actual exit status, first failing stage and unexecuted stages. Check changed Python with Ruff, then `git diff --check` and `git diff --cached --check`. Review the integrated diff for altered control authority, calibration, test exclusions or reduced assertions.
5. Keep release blocked until the unchanged full gate, coverage floors, frontend checks and required review all pass. A reduction in collection failures alone cannot qualify a release. Retain the exact remaining file and dependency inventory for source recovery.

## Limits and rollback

No live services, network, equipment, restarts or deployment. No recreated legacy modules, surrogate historical evidence, additional skips, collection filters or lower thresholds. Preserve unrelated V0 changes. No change to HTTP or Tango contracts, operating calibration, stored data or production configuration. Roll back each isolated workstream by reverting its reviewed changes together with its helper and tests. The diagnostic can be removed independently.
