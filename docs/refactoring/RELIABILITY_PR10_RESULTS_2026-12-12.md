# PR 10 · Python collection recovery

**All 122 collection errors resolved. Release remains blocked at test execution.**

The baseline was `a18f8513d` on `codex/reliability-20261210`. The [plan](RELIABILITY_PR10_PLAN_2026-12-12.md) required each blocked file to contribute tests without losing any existing test. The [file inventory](RELIABILITY_PR10_COLLECTION_2026-12-12.tsv) separates collection from execution. The [source inventory](RELIABILITY_PR10_SOURCES_2026-12-12.tsv) gives the Git blob of each implementation, test and input in this change.

## Discovery

| Selection | Files | Tests |
| --- | ---: | ---: |
| Previously collected | 289 | 5,051 |
| Recovered under `tests/scripts` | 61 | 583 |
| Recovered under `tests/unit` | 55 | 760 |
| Recovered under `tests/web` | 6 | 369 |
| Final | 411 | 6,763 |

The reference reproduced 120 missing-module and two missing-file errors. All 122 paths matched the unresolved entries in the [PR 9 inventory](RELIABILITY_PR9_COLLECTION_2026-12-12.tsv). The comparison returned 122 resolved, zero added, zero changed and zero persisting. The 1,712 additional tests came exclusively from those 122 files. Each of the original 5,051 test identities remained present. No duplicate identity occurred.

A separate Python process collected an export of the Git index made with `git checkout-index` in a temporary directory. The working checkout and the export produced identical identities. Each identity consists of checkout-relative module path, any class names and full test name with parameter IDs joined by `::`. The SHA-256 of sorted identities in UTF-8, each followed by LF, changed from `c780fb4159592039ef473a665aa06456e1007b59be558f752ad0861fc6560e02` to `06ab237c765b73384446e44b079920faa83b5a5f9805c566a1ab41092ada154d`.

## Inputs and boundaries

- All 122 blocked test files originally matched revision `c6184e75f0871814fc457b5a11e2fbc754c278f6`. That revision supplied 201 exact Git blobs and three adapted files. The adaptations make four public exports explicit, preserve CRLF during stage catalog regeneration and remove a trailing blank line from one JSON report. The parsed report is unchanged.
- Three historical XP example and simulation inputs came from `c0ec853f1`, the uncommissioned V0 profile from `e1b5cdf56` and the 27-bank telemetry schema from `b5d55a43c`. XP packaging tests stage allowlisted files and the loopback example under pytest temporary directories. The two wrappers retain their assertions and check the cold profile, unverified permissions and absence of keys.
- Three Chroma and Focales modules and four static census and facet documents came from the local source checkout. Their original SHA-256 values are recorded separately from Git's line-ending normalization. The census contains 533 distinct diagram identities across 17 members. The facet list matches those identities and preserves the unreviewed status.
- Seven archived XML/JSON source exports matched SHA-256 constants in the historical validators. ZIP paths, member types, CRCs and credential indicators were reviewed without executing the contents. The vendor startup archive contains native code resources and was left outside the change. Host-specific Supervision receipts point into absolute source trees and cannot make a self-contained checkout. No original VI, SDK, private key or operating configuration was imported.
- Git checks out both copies of the stage catalog as CRLF to match the existing loader digest `a9d821e7519ea50f6b35593e58c78129ec7d8a7bfedcc06098e247bef011a0b0`. A temporary serialization check reproduced this hash. The hashed LVKit unified diff uses LF and preserves the required single-space prefix of empty context lines. The Git whitespace attribute is limited to this one patch.
- The independent review found a missing Python 3.4 simulation launcher and platform-dependent catalog regeneration. Both were corrected. The original Python 3.4 interpreter is still unavailable. No substitute interpreter ran that integration lane.

## Execution

| Run | Passed | Failed | Errors | Skipped | Time |
| --- | ---: | ---: | ---: | ---: | ---: |
| Baseline, 289 originally collectable files | 4,413 | 591 | 43 | 4 | 488.08 s |
| Initial full wrapper, before all inputs were recovered | 5,718 | 108 | 796 | 141 | 955.96 s |
| Full pytest run with the seven archives | 6,208 | 103 | 311 | 141 | 2,620.21 s |
| Original 5,051 cases in that full run | 5,002 | 45 | 0 | 4 | — |
| Newly collected 1,712 cases in that full run | 1,206 | 58 | 311 | 137 | — |

The baseline execution used an export of `a18f8513d` with the original 289 file paths in discovery order. Both full runs used the unchanged default software selection. Each full run reported 121 warnings, no expected failures and no unexpected passes. For the 5,051 original cases, 546 failures and 43 errors became passes. All 4,413 previous passes remained passes. The four original skips remained skips. The 45 remaining failures also failed at the baseline. This comparison covers two observed runs, with no inference about reproducibility on other hosts.

The full verification wrapper passed its compilation, lint and 46 tooling checks. It exited 1 when the Python test command failed, before the coverage report, coverage floors, npm installation, frontend tests and build. The separate default pytest run also exited 1. Collection succeeded in both. The incremental wrapper passed again after staging. No threshold, hardware guard, test selection rule or skip condition was changed.

### Focused corrections and remaining work

The full run exposed five failures from missing trace exports and one V0 CLI failure. The trace helper now explicitly exports the original cooling and trip functions. The V0 test previously timestamped its synthetic snapshot at module import. By the time the CLI read it in a long suite, the 900 s freshness window had expired. The fixture now dates evidence at setup. The real age limit and the rejection tests are unchanged.

A separate clean-export check caught floating-point cancellation in an age assertion (`0.29999999998835847` versus `0.3`). The signed loopback test now uses controlled clocks for the outbox and sink. It checks exactly 0.55 s after two 0.125 s intervals added to 0.3 s of source age. This test corrects timing variability without changing production timestamp calculations.

The final clean export collected all 6,763 tests in 52.62 s. Its 154 execution checks passed in 43.75 s, including the complete 13-case trace suite and 45-case V0 commissioning suite. A simulated 43-minute delay reproduced the CLI failure before correction. The delayed CLI case and the +901 s and −6 s rejection cases passed afterward. All 191 changed Python sources compiled and passed Ruff F checks. The longest Python file contains 891 lines including comments. The larger JSON files are original data.

Six full-run failures therefore passed in the final focused rerun. The reconciled outstanding count is 97 failures and 311 setup errors. The 6,763-test suite was not repeated after those final corrections. The larger run had already collected the earlier age test before its clock change. The clean export exercised the final version.

The [inventory](RELIABILITY_PR10_COLLECTION_2026-12-12.tsv) preserves the full-run counts. The last columns distinguish cases that recovered or regressed on that run and failures subsequently verified by a focused rerun. The following counts are first observed blockers among the newly collected cases. Resolving one dependency can reveal another.

| Missing dependency | Failures | Setup errors |
| --- | ---: | ---: |
| Supervision parser receipt `00.json` | 22 | 213 |
| `pylabview` | 2 | 40 |
| `networkx` | 19 | 3 |
| Vendor startup archive with embedded native code | 0 | 16 |
| Other source receipts, XML, legacy parser and image fixtures | 9 | 39 |
| Total outstanding among recovered tests | 52 | 311 |

The 141 skips comprised 101 requiring Python 3.4, 36 requiring native evidence, two requiring Windows symlink privileges, one POSIX durability case and one missing `pymcr` dependency. The next qualification step is to supply a portable, hash-verified source evidence bundle and pinned offline parser dependencies. Investigate the 45 original failures separately, including NETIO, Data Treatment and VD2. Rerun the full gate before release.

## Reproduction

Use the repository's `pyconlyse312` environment with the network guard, strict configuration and worker warnings as errors. Keep the two collection logs outside the checkout. The first log comes from `a18f8513d` and intentionally exits 2. Repeat the same collection command with the candidate before comparing. The [test matrix](TEST_MATRIX.md) describes the offline environment.

```powershell
$env:PYCONLYSE_DENY_NETWORK = '1'
$env:PYTEST_ADDOPTS = '-W error::pytest.PytestUnhandledThreadExceptionWarning'
$env:CONDA_OFFLINE = 'true'
$env:npm_config_offline = 'true'
$env:NODE_OPTIONS = "--require=$((Resolve-Path scripts/refactor/node_offline.cjs).Path)"
python -m pytest --deny-network --strict-config --collect-only -q --tb=short --color=no *> ../candidate.log
python scripts/refactor/compare_collection.py ../reference.log ../candidate.log
python scripts/refactor/verify_refactor.py --apply
python -m pytest --deny-network --strict-config --color=no --tb=line -ra --junitxml ../pr10.xml
python scripts/refactor/verify_refactor.py --apply --full
```

The Python checks used fake devices, static sources, temporary files and test-owned loopback endpoints. No equipment, operating service, native runtime or deployment was exercised. The source change is reversible as one commit. Reverting it restores the prior discovery failures. No operating data or database migration is involved.
