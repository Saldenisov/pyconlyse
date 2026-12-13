# PR 12 · Python coverage and frontend qualification

Base `b82747756f0a924b1bdeacebf194bf588d5dd58e` on `codex/reliability-20261210` in `D:/dev/pyconlyse-reliability-20261210`.

[PR 11](RELIABILITY_PR11_RESULTS_2026-12-13.md) recovered all 408 outstanding Python cases. Its partitioned runs left coverage and frontend verification open. [PR 9](RELIABILITY_PR9_RESULTS_2026-12-12.md) last verified the frontend independently. Qualify the current checkout against the [committed software gate](TEST_MATRIX.md#full-verification-gate).

## Python execution and coverage

1. Use `pyconlyse312`, the [offline parser setup](../../tests/README.md#offline-lvkit-qualification-on-windows) and [PR 11 environment](RELIABILITY_PR11_RESULTS_2026-12-13.md#reproduce-the-software-checks). Keep parser dependencies off the Conda launcher's import path. Retain strict configuration, network denial, worker warnings as errors and default discovery. Use fake devices, static evidence, temporary stores and test-owned loopback only. Exclude live services, native operations, equipment, restarts and deployment.
2. Collect the full selection. Preserve 6,771 distinct node IDs in 412 files. The SHA-256 of sorted UTF-8 IDs with LF after each is `f02445074f62e733a316dced6f940da958cd236ae6ac1c63b28495bc6763666a`. Report added tests separately. Reconcile all 6,633 passes and 138 skips by identity and skip reason. Reject duplicates, omissions, new skips, expected failures, unexpected passes, failures and errors.
3. For partitioned measurement, use the ten groups in the [PR 11 inventory](RELIABILITY_PR11_RESULTS_2026-12-13.tsv). Run from the same Git worktree with separate JUnit reports, temporary roots, parser caches and coverage files. Limit concurrent CPU-heavy groups. Preserve each failed attempt for diagnosis. After a fix, repeat affected groups and retain one successful result per identity on the final sources.
4. Use `coverage run --rcfile=.coveragerc -m pytest --strict-config --deny-network`. Combine only fresh statement data from the accepted partitions in an isolated directory. Exclude pre-existing data, partial runs and diagnostic reruns. Check the combined report and the unrounded counts for all 34 [module floors](../../scripts/refactor/verify_coverage.py) and the 60% total.

```powershell
python -m coverage report --rcfile=.coveragerc --fail-under=60
python -m coverage json --rcfile=.coveragerc -o .coverage-refactor.json
python scripts/refactor/verify_coverage.py --json .coverage-refactor.json
```

## Frontend and acceptance

From `web/frontend`, set `npm_config_offline=true` and preload [node_offline.cjs](../../scripts/refactor/node_offline.cjs) through `NODE_OPTIONS`. Run `npm ci --legacy-peer-deps`, full Jest with `--watchAll=false` and [FRONTEND_COVERAGE_ARGS](../../scripts/refactor/verify_refactor.py), then `npm run build`. Preserve the 101 suites and 1,163 cases. Require at least 90% statements, functions and lines and 75% branches across `csrfRequest.js`, `treatmentClient.js` and `deviceFamily.js`. Record warnings and the production bundle digest.

Investigate failing assertions and uncovered paths with focused regression tests. Preserve public contracts, authorization, deadlines, selection and thresholds. Run compilation, scoped Ruff, tooling tests, `git diff --check` and `git diff --cached --check`. Record commands, exits, durations and unresolved prerequisites. Report the status of `python scripts/refactor/verify_refactor.py --apply --full` separately. Partitioned runs cannot establish single-process test order or a passing wrapper. Keep release blocked pending the full gate and independent review. Roll back the PR 12 changes together without touching operational data.
