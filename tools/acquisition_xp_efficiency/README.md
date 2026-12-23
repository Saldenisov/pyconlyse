# Acquisition telemetry on XP

`telemetry.patch` targets the archived modular v8 package. It changes
`standard_banks.py`, `telemetry_publisher.py` and `dual_mode_telemetry.py`.
The tracked legacy package uses `native_telemetry.py` and has its own tests.
The modular HTTP handler already separates lease issuance from snapshot
creation. Keep the two package layouts separate.

Run the verifier from a Pyconlyse checkout on Everest with Python 3.12 and Git.

```powershell
& 'C:\Users\elyse\miniconda3\envs\pyconlyse312\python.exe' -B tools/acquisition_xp_efficiency/verify_offline.py
```

The default source is `C:\dev\pyconlyse\.tmp\acq-isolated-xp-20261022-v8`.
Use `--acquisition` for another trusted copy of that package and `--python34`
for the path to Python 3.4.4 x86. The verifier checks the original bytes of
the three patch inputs and the schema before applying the diff in a temporary
directory. It copies only the needed modules, schema and tests. No configuration
files, keys or NI drivers are needed.

The six offline tests cover native publication, VI packet replacement,
busy owners, source changes and a concurrent poll. A failed publication
preserves the source and time of the last accepted packet. Detection of VI
traffic remains independent of packet acceptance.

This is a candidate for review. The live XP revision has not been verified.
Compare the installed sources and any local ACK recovery changes before
deployment. A mismatch requires review against those sources. The verifier
does not install the patch or restart a service.
