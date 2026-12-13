# PR 13 · Frontend lifecycle and staged checks

Base `2f228960d29a90ea92d9d6b426fbfca60c7bb4a7` on `codex/reliability-20261210`. The [plan](RELIABILITY_PR13_PLAN_2026-12-13.md) uses the [PR 12 production build](RELIABILITY_PR12_RESULTS_2026-12-13.md) as the warning baseline. Astra 6.3 xhigh planned the work. Sol 6.2 xhigh agents implemented the changes and performed a separate review.

The offline `--apply --frontend` gate passed with `CI=true` in 550.23 s (exit 0). The production build reported `Compiled successfully.` with zero ESLint diagnostics. No dependency or rule changes were required.

## Behavior under test

- V0 keeps one 250 ms polling interval. The test completes the first poll, unmounts during the second and verifies that the active signal aborts and no further poll starts.
- VD2 applies the existing 10 s review deadline through the response body. Tests resolve a pending request after unmount or timeout, verify timer cleanup and check that no late `/protocol/start` is sent. A native fetch abort can still display the browser's abort message.
- Data Treatment restores the session, selects the linked folder and applies the preset once per eligible session. Rerenders cause no extra initialization writes. Canceled initialization cannot issue follow-up writes or replace a newer folder listing. Review also exposed a local backup race during an in-place session switch. The backup now requires a matching server `session_id`. Distinct recoverable snapshots exercise the switch.
- Acquisition command validation keeps the same Boolean grouping. Ten cases exercise persisted ordinary and VI values, including nonfinite numbers and the 512/513-character boundary. The V0 quality output remains discoverable by its implicit status role.
- Review identified a late slot read in the standalone iTest component. Changing devices or leaving the page cancels initial and retry reads and pending 500 ms input edits. Mocked sockets and requests check that a previous device cannot replace the current display through these reads.

## Local commit checks

[The configuration](../../.pre-commit-config.yaml) uses local tools. Git checks staged whitespace, Ruff checks Pyflakes rules in the refactoring scope, and ESLint enforces zero warnings on staged application JavaScript and JSX. The [setup instructions](../../README.md#code-quality) document the filters and offline prerequisites.

Tests in a disposable Git repository rejected staged whitespace, Ruff F821, an unused JavaScript variable and missing local ESLint dependencies. Clean staged edits with failing unstaged changes passed, including paths with spaces. Staged entries and file contents were preserved. Git refreshed index metadata during partial staging. Review aligned the JavaScript filters with Jest discovery and corrected the older [workflow instructions](../../scripts/README.md).

## Verification

| Check | Result |
| --- | --- |
| [PR 12 production warnings](RELIABILITY_PR12_RESULTS_2026-12-13.md) | 54 → 0 across eight files. Fixed 47 React Hook findings, six mixed operators and one redundant ARIA role |
| Direct ESLint scan excluding `*.test.js` | 174 files including test setup, 57 → 0 warnings, zero errors, exit 0. The three additional warnings were in `FolderSelectionModal.js` and `components/DSItestPSUClient.js` |
| All `src` files, including Jest tests | 275 → 276 files, 69 → 12 warnings, 168 → 168 errors, exit 1. All remaining diagnostics were already present in tests. No new rule violations or suppressions |
| Git, compilation, scoped Ruff F, tooling | Passed. 51 tooling tests passed with one warning |
| Related Python API tests | 203 passed with one warning in 37.02 s, exit 0 |
| Offline dependency install | 1,362 packages from the local npm cache |
| Jest with coverage | 102 suites, 1,187 passed, zero skipped or failed. All 1,166 PR 12 cases retained |
| Coverage of `csrfRequest.js`, `treatmentClient.js`, `deviceFamily.js` | 216/225 statements, 140/154 branches, 59/61 functions, 204/210 lines. All four thresholds passed with the same counts as PR 12 |
| Pre-commit | Configuration validation, staged whitespace and application ESLint passed. No Python files were staged. An explicit Ruff hook run passed on `verify_refactor.py` and `test_refactor_tooling.py` |

The 21 additions cover acquisition commands (10), iTest (5), Data Treatment (3), VD2 (2) and V0 (1). The first Jest run passed in 91.599 s but emitted seven warnings because timer spies made Testing Library detect a fake clock. Enabling Jest's fake timers before creating the spies fixed the mismatch. The final rerun included the strengthened session backup check and passed in 91.446 s. It emitted only the eight existing React Router future-flag warnings. There were no console errors, worker shutdown warnings, or traced HTTP API or TCP attempts.

The production bundle `main.b883dba2.js` has SHA-256 `86d0498a49cdcdeb214ced53005d4bb31d86883ff0de7d97856132b0a0dfa721`. The main JavaScript and CSS files measured 1.74 MB and 53.93 kB after gzip. The size advisory, ten-month-old Browserslist data, Node `DEP0176` and npm dependency deprecations remain.

## Reproduction

Use the [PR 12 offline PowerShell environment](RELIABILITY_PR12_RESULTS_2026-12-13.md#reproduction) with Conda on PATH, a fresh output directory and a populated npm cache. Replace the final `--apply --full` invocation with the following commands at the worktree root. Run the pre-commit checks with the intended changes staged.

```powershell
conda activate pyconlyse312
$env:CI = 'true'
python scripts/refactor/verify_refactor.py --apply --frontend
python -m pytest --strict-config --deny-network tests/web/test_acq_control_api.py tests/web/test_pump_probe_v0_api.py tests/web/test_v0_reference_quality.py tests/web/test_vd2_alignment.py tests/web/test_treatment_api.py tests/web/test_treatment_queue_api.py tests/web/test_treatment_state_persistence.py
node web/frontend/node_modules/eslint/bin/eslint.js web/frontend/src --ext .js,.jsx --ignore-pattern "**/*.test.js" --max-warnings=0
pre-commit validate-config .pre-commit-config.yaml
pre-commit run --verbose --show-diff-on-failure
```

The checks used Node 24.10.0, npm 11.6.1, ESLint 8.57.1, pre-commit 4.3.0 and Ruff 0.13.1. For the separate all-source inventory, run the ESLint command without `--ignore-pattern "**/*.test.js"` and add `--format json --output-file "$run/eslint.json"`. Compare by file, severity, rule and message, preserving duplicate counts and ignoring line movement. For the Jest comparison, repeat the gate's printed npm test command in `web/frontend` with `--json --outputFile="$run/candidate-jest.json"`. Compare each suite path and full test name with multiplicity.

The Python full-suite coverage run belongs to PR 12. This change used the frontend gate and targeted Python tests. No equipment, live services, restarts, deployment or shared hook installation were involved. Revert the PR 13 commit as a unit to undo these changes.
