# SuperVision VI receipt window

Deployed to the unified Python 3.4 bridge on SuperVision on 2026-12-21.
The patch input is
`server/elyse_agent/supervision_vi_commands.py` from
`C:\dev\SuperVision_VI_Bridge_20261124`, SHA-256
`167f4e5a21befbcf75ca072002e9d47cda440dee32a5ede330177953f3fc2ff1`.

The running default has no fixed command count per session. Signed snapshots
publish the last 256 results, `receipt_window=256`, total `ledger_size` and
`ledger_capacity=null`. An explicit numeric capacity remains available for
compatibility. The bridge keeps recent receipts in memory and moves older
completed requests and receipts into a private temporary SQLite database.
Only commands enter the database. It grows with session usage and closes
with the bridge. An identical request returns a duplicate receipt. Reusing
an ID with different content fails. A history storage error blocks dispatch
with `VI_COMMAND_HISTORY_UNAVAILABLE`. Check free temporary storage and
reconcile outstanding commands before restarting.

The 257th command goes through the same admission checks as the first.
The rolling view performs no resets, session changes, lease renewals, arming
or retries. An uncertain outcome still blocks command admission. An event
receipt does not confirm equipment state.

Run from the Pyconlyse checkout using Python 3.12 and Git on Everest.

```powershell
& 'C:\Users\elyse\miniconda3\envs\pyconlyse312\python.exe' -B tools/supervision_vi_ledger/verify_offline.py
```

The verifier checks the input hash, copies only the Python dependencies
and tests into a temporary directory, applies the patch there and runs the
existing and additional offline tests on Python 3.4.4 x86, including
10,000 simulated commands, replay of the first command, a storage
failure and a lease expiring during archival. No device,
configuration, key, service or live installation is accessed. A controlled
deployment is separate. This patch cannot recover a running, already full
process in place.

The deployed module is
`C:\SV_READY_20261030\runtime\elyse_agent\supervision_vi_commands.py`
with SHA-256 `3d24a777864b3b77821225de88a6c7f3ad2f61dbf080f612142acbb66810e15d`.
The original is at
`C:\SV_READY_20261030\runtime\receipt_backup_8vpyad9g\supervision_vi_commands.py`.
For rollback, stop the idle Python server normally, restore that file and
restart with the same active profile. Keep LabVIEW running.
