# PR 17 · Offline release qualification

The [PR 14–17 plan](RELIABILITY_PR14_17_PLAN_2026-12-13.md) starts at `6ffc9ebf91dcb4024d8a7c1db93d6def4377fa5b` on `codex/reliability-20261210`. Astra 6.3 xhigh planned the work. Sol 6.2 xhigh agents implemented tests and reviewed the changes. The only application change is the lifetime of the vacuum chart listener. Python application code, device commands, authorization and dependency locks are unchanged.

| Revision | Scope |
| --- | --- |
| `1721cebc81762800d0debe98558e2c36c89de413` | PR 14 · Test lint and staged checks |
| `303176fe2b620f3f6f3f98850bfa57154f3e11fd` | PR 15 · Python coverage and exact aggregate guard |
| `3d579e4eb1e2244c872cd78c3d9807c9ac1a47e1` | PR 16 · All frontend sources, coverage gates and vacuum chart fix |

## Result

The full offline command `python scripts/refactor/verify_refactor.py --apply --full` passed on the PR 16 commit in 4,357.06 s. PR 17 then strengthened two existing motor tests. The device-server suite and `--apply` checks, including all 53 tooling tests, passed again. The application sources and verification commands are identical to the ones exercised by the full run.

| Check | Result |
| --- | --- |
| Git whitespace, compilation and scoped Ruff F | Passed |
| Tooling checks | 53 passed, 1 warning |
| Integrated pytest | 7,204 passed, 138 skipped, 121 warnings, zero errors and failures in 3,895.35 s |
| Focused Python coverage | 7,614 / 7,683 (99.10%) across 34 modules |
| Jest | 1,400 passed, 127 suites, no skips or failures in 67.815 s |
| Application coverage | 173 / 173 sources measured, 172 with executable statements |
| Production build | Compiled successfully with CI enabled |
| Synthetic endurance and rollback | Both 30-minute runs and all four rollback stages passed |

## Checks and fixes

### Staged files and lint

All 168 errors and 12 warnings in 33 test files were resolved without changing ESLint rules or adding suppressions. The 501 existing cases in those suites passed. Review restored explicit visibility checks and class-token matching in five suites. Pre-commit now checks staged tests alongside the application. In a disposable repository a staged `jest/no-conditional-expect` violation failed. With valid staged content and an invalid unstaged edit, the check passed and preserved both versions.

The final ESLint run with `--max-warnings=0` reported zero errors and zero warnings across 173 application files, 127 test files and Jest setup. The shared post-commit hook still reports `Removed .cmd files still mentioned in WARP.md`. This series changes no command files.

### Python

[Coverage by module](RELIABILITY_PR17_PYTHON_2026-12-13.tsv) includes the thresholds and every missed line. The aggregate gate now checks 90% on exact statement counts. All 34 module floors are unchanged. Tests distinguish a rounded near miss from an exact pass and detect a module regression despite a high aggregate.

The [group inventory](RELIABILITY_PR17_PYTHON_GROUPS_2026-12-13.tsv) lists files in invocation order. Eleven isolated pytest groups exercised all 431 test files. Each had its own temporary directory, pytest cache, JUnit output and coverage file. One WebSocket file passed in two groups. Its 17 duplicate cases count once. A separate complete collection found exactly the same 7,342 unique node IDs. The 6,776 original cases were retained, including 138 skips with identical reasons. All 566 additions passed. No failure, error, unexpected outcome or unhandled thread exception remained.

The integrated run reproduced every group verdict and skip reason. Its fresh coverage file is the release measurement. Coverage increased from 5,954 to 7,614 of the same 7,683 statements (77.50% to 99.10%). Twenty-three modules reached 100%. The 69 misses consist of 56 empty base method bodies, four server entry points, eight defensive or import paths and one timing-dependent wait. No paths or statements were excluded to improve coverage.

The separate grouped run measured 7,615 hits. Only `DeviceServers/base/motor.py:216` differed. The old tests checked that the move thread was alive, which could occur before it entered the stop wait. Both tests now observe the wait directly, hold the mock stop until that point, release the test barriers in a finally block and propagate worker exceptions to pytest. Both waits at lines 216 and 769 were observed. The two cases passed ten consecutive runs. All 59 tests in the file passed. The entire device-server group ran again in 79.06 s with 1,519 passes, one unchanged skip and seven warnings. The additional hit is kept separate from the integrated coverage table.

| Pytest group | Files | Cases including skips | Skips | Elapsed s |
| --- | ---: | ---: | ---: | ---: |
| scripts0 | 14 | 136 | 0 | 1297.64 |
| scripts1 | 16 | 199 | 0 | 1627.12 |
| scripts2 | 16 | 140 | 0 | 1464.84 |
| scripts3 | 17 | 120 | 0 | 1441.15 |
| unit0 | 56 | 740 | 16 | 1460.08 |
| unit1 | 58 | 712 | 17 | 1762.96 |
| devices0 | 102 | 1343 | 1 | 300.70 |
| web0 | 127 | 3314 | 104 | 1021.11 |
| gui-final | 2 | 21 | 0 | 22.81 |
| added-final | 20 | 581 | 0 | 62.29 |
| tooling-verified | 4 | 53 | 0 | 10.05 |

A cold SK-Ana import took 8.39 s, exceeding the GUI test's 8 s worker allowance before the calculation completed. The test now loads the real analysis dependencies before timing and verifies that SVD executes off the GUI thread. The deadline and solver are unchanged. The 21 GUI cases passed. The new Flask WebSocket fixtures isolate module imports, intercept the audit boundary and bound their fake polling loop.

The SHA-256 of sorted UTF-8 pytest node IDs, one per line with a final LF, was `3fbd34d1620572f344a9b467a7043e08de984d029a584e568ce36bb2820ef796` for the previous set and `1bf123c75f3a66205336033e13ee46818f8559d2f6b2a5e97aecea346d99df9e` for the candidate.

### Frontend

[Per-file counts](RELIABILITY_PR17_FRONTEND_2026-12-13.tsv) cover exactly the 173 tracked JS and JSX application files. The 14 previously unexecuted modules now have hits. The only zero-statement file, `src/pump-probe-v0/components.js`, re-exports components. The all-source measurement before PR 16 used the same file set.

| Measurement | Before | Candidate | Rate |
| --- | ---: | ---: | ---: |
| Statements | 11770 / 16682 | 13764 / 16683 | 82.50% |
| Branches | 11443 / 17114 | 12940 / 17118 | 75.59% |
| Functions | 2760 / 4124 | 3278 / 4124 | 79.49% |
| Lines | 9806 / 13785 | 11643 / 13786 | 84.46% |

Percentages are rounded from exact counts. Jest truncates its displayed percentages to two decimals. The 170 files outside the original three exceeded the new 75% statement and line floors and 70% branch and function floors. The [matrix](TEST_MATRIX.md) sets separate per-file checks for the original clients.

| Named module | Statements | Branches | Functions | Lines |
| --- | ---: | ---: | ---: | ---: |
| `api/csrfRequest.js` | 115 / 115 | 68 / 69 | 27 / 27 | 114 / 114 |
| `api/treatmentClient.js` | 80 / 80 | 37 / 39 | 30 / 30 | 67 / 67 |
| `utils/deviceFamily.js` | 30 / 30 | 46 / 46 | 4 / 4 | 29 / 29 |
| Combined | 225 / 225 | 151 / 154 | 61 / 61 | 210 / 210 |

The unhit approval path at `csrfRequest.js:183` guards against clearing a different dispatch during a microtask. Concurrent public calls join the same dispatch. The two private options defaults at `treatmentClient.js:35` and `:200` have no public caller that omits the argument. Tests leave these boundaries intact. The remaining application misses include controls, acquisition actions and optional UI states. Coverage of a module does not imply all its behaviors were tested.

The vacuum chart is conditional on a device selection. A mount-only effect saw a null ref, leaving no relayout listener to preserve the operator's zoom across refreshes. The new test failed on the original code. Both chart rendering and listener registration now follow plot visibility, with cleanup on unmount. All eight vacuum tests passed. This added one executable line, one statement and four branch alternatives.

Three new treatment tests initially assumed an obsolete export panel. They now verify the actual redirect and workspace state. Repeat runs exposed incidental timer and render coverage. Tests now advance the clock through URL revocation and telemetry expiry, check replay and session changes, wait for the Delay Lines tab after a mocked transition, and verify that recording blocks automatic spectral reference setup. No real device requests are used.

The offline `--apply --frontend` run took 481.41 s and passed 1,388 cases with an optimized build. After the timing checks, the four-worker JSON run passed 1,400 cases in 127 suites in 64.661 s. The suite path, full test name, result and multiplicity comparison retained all 1,187 PR 13 cases and added 213. The table uses the integrated run. The separate JSON run recorded one additional statement, line and branch at `TabsControl.useTreatmentQueueAndRefresh.js:171–172` when a file summary was already cached. The reports were not combined. The frontend HTTP and TCP traces showed zero attempts and Jest logged no console errors. Eight React Router future-flag warnings remain. npm and the build reported dependency deprecations, old browser data and a large bundle.

## Synthetic endurance and rollback

Both checkouts ran the [PR 8 workload](RELIABILITY_PR8_QUALIFICATION_2026-12-12.md#reproduction) for 1,800 s and passed its independent log audit. The reference was `0ff373bd1fb4bb0c56c197d75997a7d588e51a12`. The candidate soak ran while tests were being added. The exercised backend and soak code remained unchanged through PR 16. The UI chart is outside that workload.

| Metric | Reference | Candidate |
| --- | ---: | ---: |
| Elapsed time including subprocess turnover, s | 1817.20 | 1826.38 |
| Synthetic frames offered / processed | 18000 / 18000 | 18000 / 18000 |
| Dropped / pending | 0 / 0 | 0 / 0 |
| Peak camera queue, limit 8 | 6 | 4 |
| Peak telemetry queue / treatment queue / threads | 1 / 1 / 5 | 1 / 1 / 5 |
| Telemetry publications / available video reads | 5989 / 9000 | 5989 / 9000 |
| Fresh / stale / waiting reads | 8992 / 2 / 6 | 8992 / 2 / 6 |
| Maximum bank age, s | 2.30 | 2.30 |
| Fake dispatches / deduplicated / reconciled | 361 / 2 / 2 | 361 / 2 / 2 |
| Slowest pair of browser reads, ms | 84.57 | 66.20 |
| Slowest command, s | 4.809 | 3.887 |
| Remaining treatment jobs / retained workers | 0 / 0 | 0 / 0 |

Each run included a synthetic receiver interruption and lost command replies. The harness rejected an expired token, preserved both indeterminate outcomes for reconciliation and surfaced a simulated write refusal. The queue checks passed. Concurrent test activity and one run per checkout preclude a performance comparison. The multi-second command maxima warrant a separate unloaded latency measurement before drawing conclusions about interactive use.

The four-stage [rollback test](../../tests/web/rollback_reliability.py) passed on clean checkouts and disposable copies. The reference seeded six H5 files and a pre-index journal. The candidate added the unresolved-receipt index and a seventh H5 file. The reference reopened the upgraded copy, rejected a duplicate file and accepted a fresh command. The candidate then verified both indeterminate receipts and one queued receipt. Fake dispatch counts were 1, 1, 1 and 0. SQLite integrity, project hashes, Bruit reuse and paired OD equal to `log10(100 / 80)` passed. Original data remained unchanged.

## Reproduction and limits

Use the [PR 12 offline setup](RELIABILITY_PR12_RESULTS_2026-12-13.md#reproduction), the local parser dependencies and the static Supervision evidence. Versions were CPython 3.12.14, pytest 8.4.2, coverage.py 7.10.7, Node 24.10.0 and npm 11.6.1. The checks used temporary stores, the network guard, offline npm installation, mocked I/O and synthetic or static inputs. Only the test harnesses used local loopback endpoints. No equipment, live service, restart, deployment or remote Git update was involved.

From the isolated checkout, with a separate empty output directory per run, use these commands.

```powershell
python scripts/refactor/verify_refactor.py --apply --full
node web/frontend/node_modules/eslint/bin/eslint.js web/frontend/src --ext .js,.jsx --max-warnings=0
python -m pytest --strict-config --deny-network tests/device_servers
```

For the grouping cross-check, select each group in the inventory in order and pass its paths as `@files` to `python -m coverage run --rcfile .coveragerc -m pytest --strict-config --deny-network @files`. Use a fresh `COVERAGE_FILE`, temporary root, pytest cache and JUnit path for each group. A passive observer recorded collected names and per-case outcomes. Compare the union with the complete collection, count matching duplicates once and keep the integrated run separate. Some groups import no focused modules and can emit a no-data warning.

Run the soak and its log check separately in each clean checkout with its own log, then run rollback from the candidate. `$reference` and `$candidate` must point to separate checkouts at the revisions above.

```powershell
python tests/web/soak_reliability.py --seconds 1800 > $log
python tests/web/soak_reliability.py --seconds 1800 --check-log $log
python tests/web/rollback_reliability.py $reference $candidate
```

The two production builds produced byte-identical copies of the manifest, main JavaScript and CSS below.

| File | SHA-256 |
| --- | --- |
| `poetry.lock` | `7c7434970f6a91ef33a36840f70e00d4bba3a0e98f01852796d60943bc9a2838` |
| `tests/requirements-lvkit-offline.lock` | `810671f68fff70091b705b5b8c9771376c44202b7b57840121b3f24416703d92` |
| `web/frontend/package-lock.json` | `e7d7bba1b694cd0a396ce5a16689cac76eef5f50c76096b5b185b2ca7eb0a03d` |
| `asset-manifest.json` | `ded593553dad513f5a32beac02fde4e307ea9b32a6db7032f24023e0a2fb884a` |
| `static/js/main.a06c6aa0.js` | `e8a9cc8b81e0859e2cf403184be023d188eba9bdbff3244be17caa583a6734cc` |
| `static/css/main.511e54a0.css` | `16a6e1065049b0954f3b8eab44a35db2783566420ab2d8f6643c5be3cecc21bf` |

This qualification covers software behavior under the stated fixtures. It does not establish hardware readiness or authorize deployment. To undo the series, revert the local commits in reverse order, PR 17 through PR 14. Operational data requires no migration.
