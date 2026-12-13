# PR 11 · Recover the 408 outstanding software tests

Base `bad5da62b` on `codex/reliability-20261210` in `D:/dev/pyconlyse-reliability-20261210`.

The [PR 10 inventory](RELIABILITY_PR10_COLLECTION_2026-12-12.tsv) records 103 failures and 311 setup errors. Match `D:/dev/pyconlyse-pr10-test-20261212.xml` against `D:/dev/pyconlyse-pr10-close-smoke-20261212.xml` by class and full case name. The 154 passing checks cleared five running-fault cases and one V0 CLI case. This leaves 97 failures and 311 errors in 62 files. The [full run](RELIABILITY_PR10_RESULTS_2026-12-12.md) preceded those six corrections.

## Repair order

Counts identify the first observed blocker. Run one affected test per dependency before repeating the entire group. Record each newly exposed dependency against the same test identity.

| Group | Errors | Failures | Work |
| --- | ---: | ---: | --- |
| Supervision | 240 | 27 | Recover the original `00.json` and `04.json` receipts, heap and timeout manifests, referenced XML, image configuration and reviewed `saved_types.py`. Resolve historical paths against verified local inputs. Check missing, altered and substituted inputs. |
| Parser dependencies | 43 | 21 | Verify pinned offline versions of PyLabVIEW, NetworkX and LVKit. Reproduce parser imports in a fresh process and run converter differential and mutation tests. |
| ACQ and control evidence | 28 | 4 | Verify the TPG300 startup archive and nine XML member hashes. Read XML only. Recover original census XML, converter output and TRANCON wire evidence. |
| Previously collected cases | 0 | 45 | Separate VD2 (21), Data Treatment (10), NETIO (7) and seven acquisition, packaging, registration and provenance failures. Compare test doubles with current interfaces. Preserve identity checks, operator authorization, lifecycle isolation, write limits and rejection paths. |

Record source revisions or SHA-256 values alongside the [PR 10 provenance](RELIABILITY_PR10_SOURCES_2026-12-12.tsv). Review each input and child process. Exclude credentials, operating configuration and bulk checkout copies. Keep native resources inert. No external network, hardware, live services, restarts or deployment. If original evidence cannot be verified, retain the failure and name the missing input.

## Verification and rollback

Use `pyconlyse312` with the [offline settings](RELIABILITY_PR10_RESULTS_2026-12-12.md#reproduction), thread warnings as errors and unchanged pytest selection. Run affected files first. Repeat collection and the full pytest run from a clean export with documented dependencies. Run the wrapper and Git checks in the isolated worktree.

```powershell
$rows = Import-Csv docs/refactoring/RELIABILITY_PR10_COLLECTION_2026-12-12.tsv -Delimiter "`t"
$affected = $rows | Where-Object {
    [int]$_.errors -gt 0 -or [int]$_.failed -gt [int]$_.failed_then_passed_in_focused_rerun
} | Select-Object -ExpandProperty test_file
python -m pytest --deny-network --strict-config -ra @affected
python -m pytest --deny-network --strict-config --collect-only -q --color=no
python -m pytest --deny-network --strict-config -ra --junitxml ../pr11.xml
python scripts/refactor/verify_refactor.py --apply --full
git diff --check
git diff --cached --check
```

- Preserve all 6,763 distinct identities in 411 files. Compare sorted UTF-8 identities with LF endings against PR 10 SHA-256 `06ab237c765b73384446e44b079920faa83b5a5f9805c566a1ab41092ada154d`. Report added tests separately.
- Require all 408 cases to pass, zero failures or errors, no regressions and no new skips or expected failures. Reconcile all 141 prior skips by identity and reason. With unchanged skips, 6,622 original cases must pass.
- Record exits, durations and unexecuted stages. Check changed Python outside wrapper roots explicitly. Keep release blocked until the [software gate](TEST_MATRIX.md#full-verification-gate), coverage floors, frontend checks and independent review pass.

Revert PR 11 changes together, including dependency pins and evidence mappings. Preserve the PR 10 inputs and leave operating data untouched.
