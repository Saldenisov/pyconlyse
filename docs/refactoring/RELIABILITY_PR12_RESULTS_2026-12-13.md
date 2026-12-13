# PR 12 · Coverage and frontend qualification

Base `b82747756f0a924b1bdeacebf194bf588d5dd58e` on `codex/reliability-20261210`. The [plan](RELIABILITY_PR12_PLAN_2026-12-13.md) defines the software-only scope. The [coverage table](RELIABILITY_PR12_COVERAGE_2026-12-13.tsv) gives unrounded counts and thresholds for each module.

## Result

The full software gate passed in a single invocation of `python scripts/refactor/verify_refactor.py --apply --full` (exit 0, 7,074.05 s). The subsequent changes affected only frontend test fixtures and synchronization. The follow-up `--apply --frontend` command passed in 321.95 s. After the last three test fixtures were isolated, all 101 suites ran again with the same coverage arguments and diagnostic tracing. The final Jest run passed in 46.291 s.

| Check | Result |
| --- | --- |
| Compilation, scoped Ruff F and Git whitespace checks | Passed |
| Tooling checks | 51 passed, 1 warning |
| Full Python run under coverage.py | 6,638 passed, 138 skipped, 121 warnings, zero errors and failures in 6,127.34 s |
| Focused Python statement coverage | 5,954 / 7,683 (77.5%). All 34 module floors and the combined 60% floor passed |
| Clean offline dependency install | 1,362 packages installed from the local npm cache |
| Full Jest run | 101 suites and 1,166 tests passed, zero skips or failures in 56.919 s during the full gate |
| Jest coverage across three named modules | 96.00% statements, 90.90% branches, 96.72% functions, 97.14% lines |
| Production build | Passed with warnings. The main JavaScript bundle is byte-identical to PR 9 |

All 6,771 PR 11 test identities retained the same outcome, including each skip reason. The five additional Python cases passed. The SHA-256 of all 6,776 sorted node IDs, encoded as UTF-8 with one LF after each ID, is `3fbd34d1620572f344a9b467a7043e08de984d029a584e568ce36bb2820ef796`. The comparison used the [PR 11 inventory](RELIABILITY_PR11_RESULTS_2026-12-13.tsv) and the original per-test JUnit reports including the recorded reruns.

## Failures and corrections

The coverage checker previously interpreted a required module with zero reported statements as fully covered. A report could also pass with inconsistent or nonfinite totals. It now checks integer counts, requires a positive denominator for each named module, and reconciles the complete report with its file summaries. Only the 34 named modules contribute to the combined floor. A regression test constructs a report where unrelated lines raise 57.8% to 62.4%. The focused gate rejects it. A complementary test verifies that unrelated uncovered lines cannot lower the focused score. The thresholds and measured program modules are unchanged.

The first isolated frontend run timed out during a five-second test that combined several operator workflows. An outstanding request then affected the next case. Four tests now cover the workflows independently. Each render has its own mock, cleanup runs after every case, and the tests wait for controls to be enabled before using them. All 40 tests in the revised suite passed. No application behavior or timeout changed.

The initial diagnostic export omitted six tracked HTML files outside `web/frontend`. This caused one additional failure. All seven transport checks passed after the files were restored in that export. The Git worktree already contained them. The integrated run passed all 101 suites together.

The offline guard blocked background TCP attempts during the first passing run. The Supervision tests supplied the main client but left video discovery, synchronization or diagnostics to their default clients. The home-page test also allowed a status request. The revised tests provide local fixtures, and the home-page test asserts exactly one mocked GET to `/api/status`. The installed Create React App Jest setup loads `react-app-polyfill/jsdom`, which supplies `fetch`. The home-page test also passed with diagnostic tracing removed. The treatment test now waits for the cleaning preview to finish.

The final run retained all 1,163 existing Jest cases and added three. The TCP trace recorded no connection attempts, the ELYSE HTTP trace recorded no requests, and Jest printed no console errors. Eight React Router future-flag warnings remain. The three-module coverage counts matched both earlier reports.

The production build emitted 54 ESLint warnings, including 47 hook dependency warnings, six mixed-operator warnings and one redundant ARIA role. npm reported deprecated dependencies, and the build reported stale browser data and a large bundle. There were no dependency upgrades or application changes. The gzip sizes were 1.74 MB for the main JavaScript file and 53.93 kB for CSS. The main JavaScript SHA-256 was `23075525f250e9b61b8c6c311fa4d753178ddca381e3ec7d887090a1929f4ed6`.

Astra 6.3 xhigh prepared the plan. Separate Sol 6.2 xhigh agents implemented and reviewed the changes. Review identified the mixed-report denominator issue and the need to wait for each optical control to be enabled before acting. Both corrections are covered by the final tests.

## Reproduction

Use the [PR 11 parser prerequisites](../../tests/README.md#offline-lvkit-qualification-on-windows) and [external static evidence](../../Supervision/STATIC_EVIDENCE.md) on Windows. The run used CPython 3.12.14, pytest 8.4.2, coverage.py 7.10.7, Node 24.10.0 and npm 11.6.1. Start a fresh PowerShell in the isolated Git worktree with Conda on PATH. The parser packages are on pytest's import path so they do not affect the Conda launcher.

```powershell
$run = Join-Path (Split-Path -Parent $PWD.Path) ('pr12-' + [guid]::NewGuid().ToString('N'))
$env:PYTEST_DEBUG_TEMPROOT = Join-Path $run 'tmp'
New-Item -ItemType Directory -Path $env:PYTEST_DEBUG_TEMPROOT -Force | Out-Null
$env:TMP = $env:PYTEST_DEBUG_TEMPROOT
$env:TEMP = $env:TMP
$env:COVERAGE_FILE = Join-Path $run 'python.coverage'
$env:COVERAGE_CORE = 'sysmon'
$env:BUILD_PATH = Join-Path $run 'build'
$env:LVKIT_CACHE_DIR = Join-Path $run 'lvkit'
$env:PYCONLYSE_SUP_EVIDENCE_ROOT = 'C:/dev'
$env:PYCONLYSE_DENY_NETWORK = '1'
$env:TANGO_HOST = '127.0.0.1:1'
$env:PYCONLYSE_TANGO_HOST = $env:TANGO_HOST
$env:QT_QPA_PLATFORM = 'offscreen'
$env:PYTHONNOUSERSITE = '1'
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:PYTHONUTF8 = '1'
$env:CONDA_OFFLINE = 'true'
$env:PIP_NO_INDEX = '1'
$env:OPENBLAS_NUM_THREADS = '1'
$env:MKL_NUM_THREADS = '1'
$env:OMP_NUM_THREADS = '1'
$env:npm_config_offline = 'true'
$env:npm_config_audit = 'false'
$env:npm_config_fund = 'false'
$env:NODE_OPTIONS = '--require="' + (Resolve-Path scripts/refactor/node_offline.cjs).Path + '"'
$env:PYTEST_ADDOPTS = '-W error::pytest.PytestUnhandledThreadExceptionWarning -o "pythonpath=.tmp/pr11-parser-deps tools" --tb=line -ra --color=no'
& 'C:\Users\elyse\miniconda3\envs\pyconlyse312\python.exe' -u scripts/refactor/verify_refactor.py --apply --full
```

The measured full run used absolute pytest paths, a fresh external output directory, JUnit XML and a passive pytest observer for the node-ID comparison. No earlier coverage data was combined. The software tests used fake devices, static inputs and test-owned loopback endpoints. No equipment, live service, restart or deployment was involved. Revert the PR 12 commit to restore the prior gate and test suite.
