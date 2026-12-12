# PR 8 release qualification

**Release gate blocked.** The clean checkout has missing imports and fixtures in the full Python suite and 18 failing frontend assertions that reproduce on the reference. This qualification used synthetic data and fake service owners on one Windows host. Lab commissioning and production activation are separate from these results.

## Build and compatibility manifest

| Input | Identity |
| --- | --- |
| Pre-refactor reference | `0ff373bd1fb4bb0c56c197d75997a7d588e51a12` |
| Integrated PR 1–7 source | `a708b3f7efe26db72d9b2d4c9e77f2ef192a90e6` |
| PR 8 source | Commit containing this report, on `codex/reliability-20261210` |
| Build environment | Windows, Python 3.12.14 (`pyconlyse312`), pytest 8.4.2, Node 24.10.0, npm 11.6.1 |
| `poetry.lock` SHA-256 | `7c7434970f6a91ef33a36840f70e00d4bba3a0e98f01852796d60943bc9a2838` |
| `web/frontend/package-lock.json` SHA-256 | `e7d7bba1b694cd0a396ce5a16689cac76eef5f50c76096b5b185b2ca7eb0a03d` |
| `asset-manifest.json` SHA-256 | `0028b4c99d56738b57eaa6be18b739fa21f26cd4e14acfa4c4a3375f32fa0f2e` |
| `static/js/main.31d7bd41.js` SHA-256 | `23075525f250e9b61b8c6c311fa4d753178ddca381e3ec7d887090a1929f4ed6` |

Running service checkouts, production data and configuration, and equipment were outside the test boundary. The release evidence uses fresh detached checkouts of the reference and PR 7, with the PR 8 changes copied into the candidate for qualification. The comparison soak imports the broker, sink, queue and Web routes from the two source revisions. It uses no native Tango workers or client-side rendering. Browser behavior is exercised separately in Jest.

## Software tests

| Gate | Result |
| --- | --- |
| Combined Python selection | 347 distinct tests passed, with unhandled thread exceptions treated as test errors. |
| Refactor tooling | 46 passed. This includes inherited empty environment values in child processes. Retaining those values restores the dry-run test on Windows. |
| Focused Python | 285 passed under `--deny-network`, with unhandled thread exceptions treated as test errors. |
| Scientific I/O | 77 passed. Measured statements and committed floors were 87.6% / 85% for HIS calibration, 91.2% / 90% for paired integrity, 89.5% / 85% for paired OD, and 78.7% / 75% for spectral OD. |
| Full Python tooling command | Compilation, Ruff on changed Python, and tooling passed. Full pytest stopped at 142 candidate collection errors, compared with 143 on the reference. Missing inputs include `validate_acq_modulator_start_event_guards`, `legacy.xp_acq_agent.tests`, `Supervision`, and saved-event fixtures. Full-suite coverage is unavailable. The clean reference command also reports 120 Ruff violations in its default changed-file selection. |
| Full candidate Jest | 1,144 passed and 18 failed across four suites. Named coverage was 96.00% statements, 90.90% branches, 96.72% functions and 97.14% lines. |
| Frontend reference comparison | The raw checkout had 17 failed suites and 84 passed. The reference production build stops at missing `elyseAcqPinout.json`. Supplying the candidate's tracked JSON assets for a separate diagnostic comparison reproduces all 18 remaining failures in `PumpProbeV0.trancon`, `PumpProbeV0.display-owner`, `RoiProfiles` and `AcquisitionCommands.water`. |
| Production frontend build | Passed with React hook, accessibility and bundle-size warnings. An additional `CI=true` check escalated warnings to errors. |

Lifecycle tests inject a metadata-reader startup failure after listener creation, retain ownership during a late reader return, and reject that return after stop. VD2 tests inject timing-database refusal and a DCAM close timeout. They verify that the retained owner blocks replacement, passive reads make no starts with transport or power unavailable, and two subsequent initialize–stop cycles release the fake workers and handles.

When EventSource setup fails, video remains in `WAITING` while the first fallback request is pending. Failure of that request changes the state to `UNAVAILABLE`. The video and Supervision Monitor suites cover the transition.

## Synthetic soak

Each source revision runs the same 18,000 ticks with 10 synthetic camera frames/s, 27-bank telemetry every 300 ms, two concurrent Flask read clients every 400 ms, one fake command every 5 s, and one treatment job every 15 s. Each treatment reads a small synthetic H5 and writes to a new temporary DAT path. The sender clock steps while monotonic freshness remains independent of that clock.

| Elapsed | Synthetic event |
| --- | --- |
| 5 min | Reconstruct the receiver around a 3.2 s publication blackout |
| 7.5 and 10 min | Apply source time offsets of +1 h and −1 h |
| 12 min | Lose a command reply, request the same intent again, and reconcile its original receipt |
| 15 min | Check HTTP 401 and zero dispatch with an expired test token, then renew it |
| 18 min | Raise a write refusal for one treatment job |
| 24 min | Simulate a lost reply across two Web child processes sharing the scratch SQLite state |

The initial runs ended after the fake client's 15-minute token expired. The fixture now refreshes its token during the run and separately checks that presenting an expired token prevents dispatch. Both measurements repeat from zero. Broker frame counts measure offered and processed arrivals, coalescing drops and pending work. They exclude delivery and rendering loss downstream of the broker. Browser timing covers a telemetry GET and a video GET together in the Flask test client.

Both real-time runs completed and passed the log audit. The write refusal remained visible in the queue, and both Web boots ended with zero retained workers.

| Metric | Reference | Candidate |
| --- | ---: | ---: |
| Wall time including process turnover | 1,803.75 s | 1,803.72 s |
| Camera frames offered / processed / dropped / pending | 18,000 / 18,000 / 0 / 0 | 18,000 / 18,000 / 0 / 0 |
| Telemetry snapshots published | 5,989 | 5,989 |
| Browser surrogate reads `FRESH` / `STALE` / `WAITING` | 8,992 / 2 / 6 | 8,992 / 2 / 6 |
| Maximum observed bank age | 2.30 s | 2.30 s |
| Peak telemetry queue entries / bytes | 1 / 4,106 | 1 / 4,106 |
| Peak camera queue / treatment queue / process threads | 1 / 1 / 5 | 1 / 1 / 5 |
| Fake dispatches / suppressed duplicates / reconciled receipts | 361 / 2 / 2 | 361 / 2 / 2 |
| Slowest browser read pair | 51.42 ms | 41.67 ms |
| Slowest command request | 64.70 ms | 39.68 ms |

## Rollback

The reference created a SQLite journal and a two-sample project with reusable Bruit, separate Base and Absorption H5 files, and one completed paired H5. The candidate opened a copy, added the compatible unresolved-receipt index, preserved the three command columns, and appended a second completed paired H5. The reference then opened a second copy, read all seven H5 files through the manifest, and recovered the original and new `INDETERMINATE` receipts with zero duplicate dispatches. A new synthetic intent in a fresh session produced exactly one fake dispatch, demonstrating that the reference could still insert after migration.

Both code versions obtained `log10(100/80)` from the completed paired recordings. The old writer refused the existing candidate recording path. The manifest and all H5 files remained byte-identical across rollback, and all journal stages returned `PRAGMA integrity_check = ok`. A final candidate process reread the three receipts and the project with zero dispatches.

## Reproduction

Use the same pinned Python environment for all commands. Run the soak from each checkout using the script in the PR 8 checkout. `--check-log` validates a completed log and prints the combined metrics. One run takes 30 minutes at the default rate.

```powershell
python /path/to/pr8/tests/web/soak_reliability.py --seconds 1800 | Out-File -Encoding utf8 soak.jsonl
python /path/to/pr8/tests/web/soak_reliability.py --check-log soak.jsonl
python tests/web/rollback_reliability.py /path/to/reference /path/to/candidate
$env:PYTEST_ADDOPTS = '-W error::pytest.PytestUnhandledThreadExceptionWarning'
python scripts/refactor/verify_refactor.py --apply --full
```

For standalone frontend verification, preload `scripts/refactor/node_offline.cjs` through `NODE_OPTIONS`, and run `npm ci --legacy-peer-deps` with `npm_config_offline=true`. Use the Jest coverage options from [TEST_MATRIX.md](TEST_MATRIX.md). The normal production build is `npm run build`.

## Operator notes

- **Stale telemetry.** Check source, producer session, latest sequence and freshness reason. Retained values are last-known readings. A freshness failure shows loss of current measurements. Use the separately presented cooling alarm signals when reviewing the incident.
- **Ambiguous command receipt.** Keep the command ID and session and check the matching runtime receipt. Leave `INDETERMINATE` visible until outcome is verified. Resending can duplicate an action whose first reply was lost.
- **Interrupted VD2 recording.** Preserve the H5 and manifest. Analysis can use complete pairs in the verified prefix. Treat the artifact as interrupted until a completed recording and its counts verify. Use completed projects for rollback and keep the original data copy.
