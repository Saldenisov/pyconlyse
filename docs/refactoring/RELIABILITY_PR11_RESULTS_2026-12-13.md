# PR 11 · Python setup and execution recovery

Base `bad5da62bb74495a6905297b3bfb3a944b8666a4` on `codex/reliability-20261210`. The [plan](RELIABILITY_PR11_PLAN_2026-12-13.md) uses the [PR 10 reconciliation](RELIABILITY_PR10_RESULTS_2026-12-12.md) as the baseline.

## Scope of verification

The 311 setup errors and 97 failures all became passes. All 6,214 previous passes remained passes. The final clean export collected 6,771 cases in 412 files with zero collection errors in 273.52 s. The per-test reconciliation gives 6,633 passes, 138 skips and no failures or errors. There were no new skips, expected failures or unexpected passes.

| Case origin | Passed | Skipped | Failed | Errors |
| --- | ---: | ---: | ---: | ---: |
| PR 10 passes | 6,214 | 0 | 0 | 0 |
| PR 10 setup errors | 311 | 0 | 0 | 0 |
| PR 10 failures | 97 | 0 | 0 | 0 |
| PR 10 skips | 3 | 138 | 0 | 0 |
| New checks | 8 | 0 | 0 | 0 |

The sorted original node IDs, encoded as UTF-8 with LF after every entry, have SHA-256 `06ab237c765b73384446e44b079920faa83b5a5f9805c566a1ab41092ada154d`. The new cases check three native control mismatches, four receipt-handling failures and one TPG300 package substitution. The [file inventory](RELIABILITY_PR11_RESULTS_2026-12-13.tsv) separates recovered cases from added tests.

These totals combine ten disjoint pytest groups and the focused reruns below. The staged code was exported with `git checkout-index` during review. Revised modules were checked again. Results are counted once per identity. The final 6,771-ID digest is `f02445074f62e733a316dced6f940da958cd236ae6ac1c63b28495bc6763666a`.

- Four diagram groups passed 476 cases. The final parser group passed 119 and the three Supervision groups passed 368.
- The 2,494-case core group initially had 2,459 passes, 34 skips and a failed tooling dry run. The exported directory lacked Git metadata for `git diff`. All 25 tooling cases passed with the isolated worktree's Git directory, a disposable index copy and optional Git locks disabled. The same dry run also passed in the worktree.
- The first Web group had 3,208 passes, 104 skips and two timing failures. The full Web rerun passed 3,210 cases with 104 skips in 755.19 s. All 67 tests in the two affected files passed again on the final export with the lightweight worker helper.
- A 74-case follow-up covered the independently checked approval intent and the ACQ consumers of the revised receipt loader. A separate 33-case check covered measurement protocols, sequence processing and atomic treatment saves. Both passed.

Three previously skipped pressure-evidence checks now passed with the static collector export and the pinned main diagram archive available. The 138 remaining skips retain the same reasons and identities. They comprise 101 cases requiring Python 3.4, 17 requiring the native eight-bank export, 16 requiring native shared-state evidence, two requiring Windows symlink privileges, one requiring `pymcr` and one requiring POSIX directory fsync. No substitute interpreter or synthetic replacement for those prerequisites was used.

Two tests that passed in PR 10 failed in the first Web partition under load. The progress check sampled a transient state with a sleep and the CPU check allowed 15 seconds for both process startup and work. A separate run also exceeded a 30-second startup bound when a PID-only child imported the full treatment module. The revised tests hold a synthetic conversion until the published progress is observed, import a lightweight PID helper, and require a bounded handshake between distinct workers. Production deadlines and worker limits are unchanged.

The incremental verification wrapper passed compilation, scoped lint and 46 tooling checks in the staged run. All 72 changed Python files compiled. All 62 project Python files passed Ruff F checks. A separate scan of the ten unchanged upstream modules reported two unused imports, `io.BytesIO` in `skana/matrix.py` and `typing.Iterable` in `spectrokinetic_transformers.py`. Changing those modules would invalidate the upstream hashes. The 1,543-line solver remains intact. Two existing long treatment test files retain their original module paths for identity comparison.

## What changed

- Supervision validators now distinguish a required checkout receipt from a relocated archive. A missing or altered local receipt fails even when a valid historical copy exists. The loader parses the same bytes whose digest it checked. Regression tests cover an alternate checkout below the old development root, substitution, missing inputs and a change after the read.
- The parser checks the reviewed LVKit commit and the SHA-256 fingerprint of 454 Python and JSON files, including local overlays. Six wheel hashes are in the [offline lock](../../tests/requirements-lvkit-offline.lock). The two rejected converter examples remain inert text. The TRANCON inventory retains the original artifact names when inputs move.
- ACQ evidence checks reuse the tracked archive for the original 17-member diagram census and telemetry inventory. When the XML cache is absent, the native-contract audit reads a temporary copy from that archive. A supplied cache must still match. The TPG300 startup checks use only nine diagram XML members. The original bundle and the diagram-only copy have separate hash checks.
- The native Web control endpoint now shares the exact 19-operation catalog and request validation used by its Tango client and broker. The previous 25-operation catalog caused the native status response to fail validation. Supervision VI retains its own validation. The loopback test selects the Python backend explicitly, uses an in-memory telemetry outbox, checks an independent one-use approval and exercises synthetic devices. Extra or missing capabilities and a different source block dispatch.
- The VD2 snapshot route can list settings without constructing the camera lifecycle. HEAD uses the read path. Saving a new snapshot still requires the existing authorization and iTest readback. The HIS conversion error includes expected and actual frame counts and retains the source. Treatment records map policy and map counts in the DAT manifest. Tests check the selected reference, queue snapshot and saved numerical data.
- NETIO tests use real response semantics with mocked HTTP calls. Registration uses inert Tango data holders. ACQ tests stage the reviewed cold configuration in a temporary directory and account for all 27 stale banks, including the 15 unavailable banks.
- The ten SK-Ana modules match the integration receipt and the source at `ad7bba876715f052869cd9bacc52e21ca43aa5d4` after line-ending normalization. The adapter test also verifies the loaded package path. The original CeCILL-2.1 license and the upstream modules remain unchanged.

## Inputs and boundaries

The [input inventory](RELIABILITY_PR11_SOURCES_2026-12-13.tsv) records the staged Git blob and the SHA-256 of each restored input after checkout. The XML-only TPG300 copy came from `TPG300_startup_XML_20261002.zip` with SHA-256 `AE6CC7EE631BEE764738D09E1E9787916BC1AAC01B843A50DB669C60F5A2CDB1`. Its nine XML entries were copied in sorted path order with fixed ZIP metadata and DEFLATE level 9. The resulting SHA-256 is `882BED7A11E7A92A415965F57339DEE1C4DDE78C38E40DEB63BFE91BD836AA4B`. No native binary members were included.

Reproduction requires the [static evidence trees](../../Supervision/STATIC_EVIDENCE.md), the [parser environment](../../tests/README.md#offline-lvkit-qualification-on-windows) and the existing archived ACQ and TRANCON inputs. These are host prerequisites. The source checkout alone cannot reproduce those checks. Native artifacts are read as bytes. The software runs used fake devices, temporary stores and private loopback endpoints. No equipment, live service, deployment or operating configuration was changed.

## Reproduce the software checks

Run in the Git worktree so the tooling dry run can inspect the index. Use Windows x64, CPython 3.12.14 and pytest 8.4.2 in `pyconlyse312`. Set the environment in the [parser setup](../../tests/README.md#offline-lvkit-qualification-on-windows) before running Python. Keep the extra parser path local to that interpreter. Run the Conda wrapper from a separate shell without those extra packages on the launcher's `PYTHONPATH`.

```powershell
$env:PYTEST_ADDOPTS = '-W error::pytest.PytestUnhandledThreadExceptionWarning'
$env:PYCONLYSE_TANGO_HOST = '127.0.0.1:1'
$env:CONDA_OFFLINE = 'true'
$env:PIP_NO_INDEX = '1'
$env:OPENBLAS_NUM_THREADS = '1'
$env:MKL_NUM_THREADS = '1'
$env:OMP_NUM_THREADS = '1'
python -m pytest --deny-network --strict-config -p no:cacheprovider --collect-only -q --tb=short --color=no
python -m pytest --deny-network --strict-config -p no:cacheprovider --tb=line --color=no -ra --junitxml ../pr11.xml
```

For the partitioned check, group the [file inventory](RELIABILITY_PR11_RESULTS_2026-12-13.tsv) by `group`. Pass each group's sorted paths to the same pytest command and assign separate JUnit files, `PYTEST_DEBUG_TEMPROOT` and `LVKIT_CACHE_DIR` directories. The aggregate uses the complete class name and parameterized test name as the key. Compare it with the original PR 10 JUnit report after applying its recorded 154-case correction run. Count an original failure or setup error as recovered only when the same key passes. Reject duplicate keys across groups, missing tests, changed skip reasons and added skips.

```powershell
git diff --check
git diff --cached --check
python scripts/refactor/verify_refactor.py --apply
```

The Python checks do not qualify a release. The coverage and frontend stages of `--apply --full` were outside this run. Revert the PR 11 commit in the isolated branch to restore the PR 10 tree. No operating data or installations need to be rolled back.
