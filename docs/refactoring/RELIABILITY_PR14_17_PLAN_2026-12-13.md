# PR 14–17 · Software coverage and release qualification

Base `6ffc9ebf91dcb4024d8a7c1db93d6def4377fa5b` on `codex/reliability-20261210`. Use the [PR 12 offline environment](RELIABILITY_PR12_RESULTS_2026-12-13.md#reproduction), `CI=true`, temporary stores, static inputs and test-owned fakes. Deny external connections. No live services, native device calls, equipment, restarts or deployment. Record commands, identities, durations, failures, corrections and remaining limitations for each PR.

## PR 14 · Frontend test quality

[PR 13](RELIABILITY_PR13_RESULTS_2026-12-13.md) left 168 errors and 12 warnings in 33 test files. Replace container traversal with scoped accessible queries where possible. Make assertions unconditional, await one observable transition at a time and remove redundant act wrappers, unused bindings and eval. Preserve failure paths, event ordering, call counts and cleanup. Keep the existing rules, timeouts and assertions.

Run `node web/frontend/node_modules/eslint/bin/eslint.js web/frontend/src --ext .js,.jsx --max-warnings=0` from the root. Require zero diagnostics across application and tests. Extend staged checks to the cleaned sources and verify rejection of a failing staged test in a disposable repository. Compare Jest identities by suite and full name with multiplicity. Retain all 1,187 cases in 102 suites and report additions separately.

## PR 15 · Python contract coverage

The [34-module inventory](RELIABILITY_PR12_COVERAGE_2026-12-13.tsv) records 5,954/7,683 covered statements. The 90% aggregate requires at least 6,915 hits at this denominator, a gain of 961. Count distinct statements across the same modules. Preserve each module floor and exclude no paths to improve the score.

| Priority | Missing statements | Observable contracts |
| --- | ---: | --- |
| Basler and Avantes | 424 | Script fake SDK replies, partial initialization, frame conversion, errors and handle release. |
| General, motor, camera and OWIS | 446 | Check state transitions, limits, timeout, failure recovery and teardown with fake clocks and transports. |
| Hardware authorization and treatment network paths | 303 | Check refusal before dispatch, expiry, replay, path validation, inaccessible shares and cleanup with inert adapters. |
| Remaining Web and data I/O | 556 | Exercise request errors, disconnects, startup cleanup, malformed inputs and numerical results on synthetic files. |

Mock external boundaries and assert returned values, state and side effects. Keep production validation and deadlines intact. Raise the aggregate in the wrapper and JSON checker together, with tests for a rounded near miss, an exact pass and an individual regression hidden by a high total.

For short iterations compare executed line sets against PR 12 only for unchanged source bytes and identical statement sets. This estimate cannot qualify a release. PR 12 took 6,127.34 s for pytest and 7,074.05 s for the full gate. Its JUnit case times include 3,622 s in scripts and 1,216 s in unit tests. Run focused suites during development and reserve one fresh full run for the frozen candidate. If partitioning diagnostics, use the [PR 11 groups](RELIABILITY_PR11_RESULTS_2026-12-13.tsv), separate caches, temporary directories, JUnit and coverage files. Reconcile all collected IDs and keep diagnostic data out of release coverage.

## PR 16 · Frontend coverage

Close the three named modules' remaining 9 statements, 14 branches, 2 functions and 6 lines. Exercise absent browser globals, empty cookies, header removal, concurrent approval rejection, request defaults, timeout and cancellation through public APIs. Review unreachable private defaults or guards separately. Document any justified simplification and denominator change. Avoid test-only exports and coverage exclusions.

Keep a distinct gate for these modules. Collect all application JS/JSX under `web/frontend/src`, including never-imported files. Exclude only tests, test support and mocks, with an explicit inventory checked against tracked sources (173 application files at PR 13). Report covered and total statements, branches, functions and lines per file and in aggregate. Prioritize untested acquisition, treatment and authorization behavior. Record broader coverage separately so the named gate remains independently verifiable.

## PR 17 · Release evidence

1. Freeze the candidate and record revision, lockfile hashes and environment. Run `python scripts/refactor/verify_refactor.py --apply --full` with fresh coverage and output paths. Retain all 6,776 [PR 12 Python identities](RELIABILITY_PR12_RESULTS_2026-12-13.md), including 138 skips with unchanged reasons. Check added cases separately. Require no failures, errors, new skips, unexpected outcomes or unhandled thread exceptions. Verify both coverage scopes, all-source lint, offline Jest and production build. Record diagnostics and bundle hashes.
2. Repeat the [PR 8 workload and log audit](RELIABILITY_PR8_QUALIFICATION_2026-12-12.md#reproduction) on isolated reference and candidate sources for 1,800 s each. Reconcile 18,000 offered frames, queue bounds, freshness transitions, expired-token rejection, two deduplicated and reconciled receipts, visible write failure and zero retained workers. Record observed timings and drops. Keep soak logs and scratch state separate from pytest.
3. Run `tests/web/rollback_reliability.py` against clean local copies of `0ff373bd1fb4bb0c56c197d75997a7d588e51a12` and the candidate. The seed must predate the unresolved-receipt index. Verify journal integrity, receipt continuity, absence of duplicate dispatch, a fresh insert, manifest and H5 hashes, paired OD and candidate reread.
4. Report any incomplete gate as open. Distinguish software qualification from lab commissioning or production approval. To undo the series, revert dependent changes in reverse order without modifying operational data.
