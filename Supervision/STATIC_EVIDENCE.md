# Supervision static evidence

The checked-in LVKit receipts, trace inputs, reports, and DPS crosswalk support
offline regression checks. The receipts and reports retain their original
provenance and byte hashes. Reports containing archived Windows paths preserve
those strings so relocation does not change the recorded evidence.

Set `PYCONLYSE_SUP_EVIDENCE_ROOT` to the directory containing the authorized
`pyconlyse` and `ELYSE-ACQ-analysis` evidence trees. The validators prefer files
present in the checkout. Published receipts and reports are required in the
checkout and are authenticated before parsing. The root supplies missing diagram
XML, archived VI and LLB bytes, supplement receipts, screenshots, saved camera
files, and historical parser components. On the evidence host, the root is
`C:/dev`. Keep the paths
beneath that root as recorded in the receipts and their nested references.

Set `PYCONLYSE_SUP_NI_EVIDENCE_ROOT` to relocate the archived National
Instruments support files. Its default is
`C:/Program Files (x86)/National Instruments`. Tests read the pinned headers,
help archives, and library bytes as data. The evidence trees also supply the
original and resaved fixtures used for the LabVIEW 7 descriptor boundary tests.

```powershell
$env:PYCONLYSE_SUP_EVIDENCE_ROOT = 'C:/dev'
$env:PYCONLYSE_DENY_NETWORK = '1'
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:TANGO_HOST = '127.0.0.1:1'
$env:QT_QPA_PLATFORM = 'offscreen'
$scope = @(Get-ChildItem tests/unit/test_sup_*.py | ForEach-Object FullName)
$scope += 'tests/unit/test_legacy_labview_types.py'
python -m pytest --deny-network --strict-config --color=no -W error::pytest.PytestUnhandledThreadExceptionWarning @scope
```
