# PR 13 · Frontend warnings and local commit checks

Base `2f228960d29a90ea92d9d6b426fbfca60c7bb4a7` on `codex/reliability-20261210` in `D:/dev/pyconlyse-reliability-20261210`.

The [PR 12 production build](RELIABILITY_PR12_RESULTS_2026-12-13.md) passed with 54 ESLint warnings in eight files. Remove all 54 while preserving request counts, cancellation, command validation and accessibility. Run the existing rules without suppression or dependency upgrades.

## Changes and regression checks

| Source group | Warnings | Behavior to preserve |
| --- | ---: | --- |
| `PumpProbeV0.useV0Configuration.js`, `PumpProbeV0.useV0PlotState.js` | 14 + 2 | Keep one 250 ms polling interval, the in-flight guard, queued configuration and plot state across unrelated renders. After two polls, unmount with the second request pending and verify cancellation. |
| `PumpProbeVD2.useVd2AcquisitionActions.js`, `PumpProbeVD2.useVd2AcquisitionState.js` | 15 + 1 | Unmount during a pending phase plan. Verify abort, timer cleanup and no late start or state update. Retain the single-start and lifecycle guards. |
| `TabsControl.useTreatmentAnalysisAndTree.js`, `TabsControl.useTreatmentQueueAndRefresh.js` | 3 + 12 | Count mocked restore, folder and preset writes across rerenders and session changes. Reject duplicate writes, refresh loops and stale responses. Exercise the latest queue and tree state. |
| `AcquisitionCommands.js` | 6 | Parenthesize existing Boolean groups. Test ordinary and VI intents, finite numbers, booleans and strings at 512 and 513 characters. |
| `pump-probe-v0/ReferenceQuality.js` | 1 | Remove the redundant explicit role. Verify the output remains discoverable by its implicit status role. |

Use individual stable setters and ref objects as dependencies. Trace callback consumers before changing effect dependencies, especially treatment refresh callbacks that can trigger `POST /api/treatment/session/restore`. Read the active controller through a helper at cleanup. V0 replaces `refreshRequestRef.current` on each poll and VD2 initializes `phasePlanAbort.current` to null. Capturing either value at setup can leave a later request running.

## Local checks

Commit `1ed008805` removed the previous configuration. Add opt-in, check-only `repo: local` hooks for `git diff --cached --check`, scoped `ruff check --select F` and ESLint on staged frontend sources. Resolve tools from the locked Python and frontend environments. Document offline setup and explicit file filters. Do not fetch tools, rewrite files, stage changes or install hooks into shared Git metadata. Exercise clean and failing inputs in a disposable repository, including partial staging, paths with spaces and missing dependencies. Verify unchanged index and working files.

## Acceptance

1. Run targeted regressions, lint the eight production files with `--max-warnings=0` and verify zero ESLint diagnostics in the production build. Report the full `src` scan separately. Its baseline includes three more warnings in `FolderSelectionModal.js` and `components/DSItestPSUClient.js` plus 168 errors and 12 warnings in test files. Report any changes to these counts.
2. Repeat the [offline frontend gate](RELIABILITY_PR12_RESULTS_2026-12-13.md#reproduction) with `python scripts/refactor/verify_refactor.py --apply --frontend`. Retain all 101 suites and 1,166 cases, report additions separately and preserve the three-module coverage floors. Check for unexpected requests, timers and console errors. Keep equipment, native operations, live services, restarts and deployment outside scope.
3. Record commands, exits, coverage, bundle digest, residual warnings and independent review. Run both Git whitespace checks. Report full-gate status separately. Roll back by reverting the PR 13 changes together.
