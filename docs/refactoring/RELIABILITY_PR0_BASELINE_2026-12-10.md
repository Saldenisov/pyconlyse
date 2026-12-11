# PyConlyse reliability baseline

The integration worktree starts at `origin/master` `0ff373bd1fb4bb0c56c197d75997a7d588e51a12`. The remote heads verified on 10 December also placed `develop` at `6805a1c6ea864a4e64999ffc855800b39c34be7e`. The operating checkout was at `514ce0f6b85e4f7f4d96e0f02cc15e3172bcf062` with local edits. It was left in place.

The operating command route differs from the baseline in `get_control` and `post_command`. It advertises inline approval and checks the corresponding header against the existing SuperVision session and subject. Its local `dispatch_authorized_command` owns the reservation, dispatch and receipt write and adds timing headers. Receipt reconciliation in `_history` is common to both copies. Port receipt changes to both write sites when integrating the local overlay.

## Release inputs

SHA-256 values for source text use LF line endings. Artifact and external receipt hashes use their original bytes.

| Input | SHA-256 | Origin |
| --- | --- | --- |
| `elyseControlPanels.json` | `027c610d413ea3004ef31a1d4dd9ae05b8d627769f31669d21dc7305de3802ab` | `export_sup_control_panels.py` |
| `elyseSupervisionHeader.json` | `bc9b8662d8ef9442b84bf3c51da7151b636c933c8dd0fe9d91406a80996fa97e` | `export_sup_header.py` |
| `elyseSupervisionWorkspace.json` | `a8ccf9bbe193fb40f65b976bc22e8e402cbad6c5ed31465c64e734b4da5af74d` | `export_sup_workspace.py` and the existing tracked synoptic image |
| `elyseAcqPinout.json` | `9b15fabf94dfc27c006669af797cac10a5ac413c2b44ecc8996f0a1245cb6db9` | Local reviewed display map for 14 banks. See the input-source list in the JSON and the tracked XP channel map. |
| `coolingTemperaturePolicy.json` | `a6fdfa2ecf22108172570767add2d31515faf3129e93dd85af8484ba67645acb` | Local version 1 Web display parameters used by `coolingTemperature.js` |
| `tools/acq_telemetry_ram_buffer.py` | `37f06f882d7fd29370448a390ba129d25c019f9bdabfc055ae7ccf5cc569033e` | In-memory selection and buffering from the local read-only tool. The branch packages the pure functions exercised by the existing tests. The local Tango polling and HTTP launcher stay with the operating copy. |
| `web/frontend/package-lock.json` | `b5e7985682b47fcc871e3e0641516847cc7daf741aee45bdd77bc675ae45eded` | Tracked baseline lockfile. Install with the existing `npm ci --legacy-peer-deps` command. |

The three exports regenerated against the pinned VI SHA-256 `b7b79636e77d7756a5896edd132f7e3b24301394a04893d9a73938073c210a7b` and source receipt `fe605f15d9a481749c945af7f406315c73ba78e572c8225a6658ec4396042fd5`. The output maps compared equal to the local JSON. The original workspace synoptic compared byte-for-byte against the tracked PNG. The clean build consumes these reviewed outputs directly. The original VI, parser receipt, local launcher configuration and keys remain outside the release.

## Deployment inventory

| Component | Available artifact evidence | Verification boundary |
| --- | --- | --- |
| Web | Everest frontend `build/asset-manifest.json` SHA-256 `91ab79fdfca3820be26e685e5e019f846e37294f386db0cf0be6af2cfcac5f6d`. Operating command route SHA-256 `b592bcda0f993b99f11938739f4183204c128bf1b9a1620bf88df5eb4a450040`. | OS shows a Python listener on port 5000. Its launcher path is unavailable to this account. The disk fingerprints do not identify the process image. |
| Tango VD2 | Local release `vd2-paired-dcam-20261118`, coordinator source SHA-256 `64d55bf33f5189ec2d34b0f9c209df6100a1918b516786ad87e30c8b1ac6c5c2`. | Artifact fingerprint. Running Tango versions and hardware recovery remain commissioning checks. |
| XP SuperVision VI bridge | Sibling package `SuperVision_VI_Bridge_20261124`, release candidate `persistent_bridge_20261208_r2`. Bundle identity is manifest SHA-256 `2388f9f337aff9f6899e8bfa4f537f5045d23b5d5764434eafaF94d1ea9820d8`. Transport `57378ed289fd5474ca1978daf5427b587531cea334fdb84f404b92191743afb6` and worker `ff7fa406d0a10142d2286bca63fdba57271defffbe30898c3ccb6c834185f8bf` match the sibling source and manifest. | Both modules import under local 32-bit Python 3.4.4 without creating a worker. Actual XP installation parity and LabVIEW 12.0 COM attachment require a separate qualification. The package pins the WSH worker and `install_bridge.pyw`. |

## Other Python tooling gaps

These imports have no tracked module in the reference checkout. The inventory includes imports inside individual tests, which may fail during execution instead of collection:

```text
tools.acq_manual_observation
tools.acq_psp_telemetry_check
tools.acq_runtime_telemetry_check
tools.analysis.commission_v0_andor
tools.audit_acq_fault_window
tools.audit_acq_lvkit_native_contracts
tools.audit_sup_lvkit_native_contracts
tools.build_elyse_acq_supervision
tools.chroma_readonly_server
tools.decode_labview_original_primitives
tools.decode_labview_pointer_heap
tools.export_sup_control_panels
tools.inventory_acq_telemetry_publishers
tools.package_acq_web_control
tools.package_acquisition_runtime
tools.prepare_acq_readonly_review
tools.resolve_legacy_labview_types
tools.run_acq_telemetry_soak
tools.snapshot_psp_telemetry_reference
tools.validate_acq_modulator_start_event_guards
tools.validate_acq_native_nested_stop
tools.validate_acq_native_static_observations
tools.validate_acq_telemetry_sender
tools.watch_acq_telemetry_soak
```

The release-wide software lane still needs ownership and explicit inputs for these tests. Live endpoints, local keys and commissioning tools are not needed by the focused build.

## Reproduction and rollback

Before the patch, clean Node resolution failed for both SuperVision imports and pytest collection failed with `ModuleNotFoundError: No module named 'tools'`. A scan of relative imports identified the three additional absent browser inputs. The lockfile uses the peer-dependency mode documented in `TEST_MATRIX.md`.

```powershell
python -m pytest --deny-network -q -o addopts= tests/unit/test_acq_telemetry_ram_buffer.py
cd web/frontend
npm ci --legacy-peer-deps
npm test -- --watchAll=false --runInBand SupervisionControlPanels.test.js SupervisionHeader.test.js SupervisionWorkspace.test.js AcqTelemetry.test.js coolingTemperature.test.js
npm run build
```

The isolated checkout passed 4 RAM-buffer tests and 57 frontend tests across 5 suites. The production build completed on Node 24.10.0 and npm 11.6.1, with existing ESLint, Browserslist and bundle-size warnings. A second clean checkout collected all 4 RAM-buffer tests, ran the same frontend suites with TCP denied and produced the same build asset manifest SHA-256 `5a8c8975012145a10e59486d5d03fef0766af7606146ed426098b3cdeb63196a`. Eleven canonical input hashes matched. Existing jsdom requests were blocked during the repeat. Python used `pyconlyse312` with `--deny-network`.

Rollback is a source-only revert of this commit. The prior clean-checkout build and RAM-buffer collection failures would return.

## PR 1 command journal

The base for this patch is `d79854556`. Fake transport tests reproduced delayed `QUEUED` replacing `COMPLETED` in both GET and POST, and the loss of `dispatch_attempted=False` on a reconciled rejection. Both write sites now use the same conditional update. A conflicting terminal receipt is recorded alongside the established result. VI `DISPATCHED` still reports delivery with physical acknowledgement false.

The focused command and saved-dispatch suites passed 30 tests with `--deny-network`. Coverage includes two concurrent pollers, an older POST after a terminal GET, a mismatched boot with unchanged revision and reconciliation after an ambiguous send. Asserted dispatch count is one. The wider pipeline fixture still stops at the reference checkout's missing `legacy/xp_acq_control/acquisition_control_server.pyw` build input. This is separate from the HTTP receipt regression.

Rollback is a code revert with the same three-column journal schema. Previously stored receipts remain readable. Preserve the journal and reconcile any ambiguous receipts before admitting further commands.

## PR 3 treatment queue

The base for this patch is `a82902412`. Fault injection reproduced a leaked reservation after a failed enqueue, persistent running state after thread launch refusal and an unhandled exception after a malformed result. Admission, queued removal and history pruning now persist the candidate state before publishing it. The exact owning worker clears its registration on exit. Work begins after the running record is durable, and actual save evidence is recorded before manifest updates. Unverified completion is an interrupted job with its output still reserved, including after reopening the repository.

The store suite passed all 20 tests on 20 repetitions with `PytestUnhandledThreadExceptionWarning` treated as an error. Tests inject failures before execution and at terminal commit, reopen SQLite, and check a synthetic output separately. The broader queue API suite had the same four failures before and after the patch in isolated checkouts. Three require a pre-pulse reference fixture and one differs on treatment-manifest record structure.

Rollback keeps the SQLite schema. Preserve interrupted jobs and their output paths. An older build will not restore reservations for the added `completion_unverified` marker. Reconcile those paths against saved artifacts before reverting.

## PR 4 manifest size guard

The base for this patch is `090e4231`. The unpatched writer accepted one byte over the reader limit. The bounded writer uses the same limit as the reader and checks the byte length after UTF-8 encoding and flush, before replacement. The 8 MiB boundary remains readable, an update one byte over is rejected, and an oversized update through `record_project_treatment` preserves both the previous manifest and the DAT result. The sample name in the boundary fixture contains non-ASCII text.

All 52 focused project-manifest, manifest-treatment and paired-acquisition tests passed with `--deny-network` and worker exceptions treated as errors. To diagnose a history rejected before this release, check the existing file size with `(Get-Item -LiteralPath 'path/to/vd2-manifest.json').Length`. Values above 8,388,608 bytes exceed the current reader contract. Preserve that file and work from a copy for any recovery. A code revert requires no migration, but would reintroduce oversized writes. The partial HDF5 frame tail remains a separate patch.

## PR 2 command reservation

Base `feed7ecb4`. A fake preflight previously held the database writer throughout its remote call. The Web route now reads the remote state before taking the write lock. Inside the transaction it rechecks the ID and unresolved-session guard and commits the reservation. Existing target-side session, revision, capability and lease validation still governs dispatch.

A partial expression index on unresolved receipts is built by SQLite from existing rows. The three command columns remain unchanged. Tests reopen the database using the old three-value insert and confirm index maintenance on old inserts and receipt updates. A failed index migration preserves the legacy rows and admits no dispatches. A failed reservation returns 503 before sending. A failed final receipt write preserves the reservation and reports the correlated reply with an explicit unverified-storage indication.

Measurements on the same host used nine synthetic repetitions per condition. Values are p50 / p95 in milliseconds. The competing writer tried to start during an injected 500 ms read. The quick POST used the same fixture without the delay. These are local benchmark values, with laboratory network and hardware timing outside the sample.

| Historical receipts | Competing writer before → after | Stalled POST before → after | Quick POST before → after |
| ---: | --- | --- | --- |
| 0 | 543.45 / 554.08 → 0.47 / 0.73 | 511.87 / 515.63 → 511.70 / 518.00 | 9.14 / 11.17 → 8.97 / 13.04 |
| 10,000 | 543.13 / 548.16 → 0.58 / 0.84 | 570.16 / 582.50 → 511.38 / 516.25 | 70.65 / 79.52 → 10.59 / 15.53 |
| 100,000 | 548.09 / 556.01 → 0.49 / 0.68 | 1146.08 / 1221.62 → 510.61 / 518.79 | 579.88 / 695.02 → 10.97 / 12.44 |

The HTTP response exposes approval, remote preflight, lock wait, local SQL, submission and receipt-storage spans through `Server-Timing`. The browser measures from receipt delivery to its React layout commit in Performance entries. These milestones describe Web work and target reply handling. Equipment state still comes from telemetry. Roll back by reverting the route with the same table schema. The old writer can leave the additive index in place. Preserve ambiguous reservations during rollback.

The focused command API and saved-dispatch suites passed 37 tests with `--deny-network`. The 12 `AcquisitionCommands` tests passed with outbound sockets blocked, including the browser fence after receipt-storage failure. The deployed overlay and XP launcher remain outside this software-only verification.

## PR 5 Tango discovery cache and monitor

Base `bc9425c0`. A blocking fake database observed six scans for six cold requests and 33 scans for 33 cold requests. Both cases now perform one scan. Requests for the same key share the outcome across cold, forced and background refresh. Each follower waits up to 2 seconds. A slow leader retains its slot after a follower times out, so a timeout does not launch a second scan. A different probe/filter key remains independent. Cached responses retain the existing fields and stale-while-refresh behavior.

Snapshot age starts on scan completion and uses monotonic time. The fixture takes 9 seconds to collect and reports age 1 second after another second passes, across tests that also exercise UTC jumps of +1 hour and −1 hour relative to the starting clock. Monitor start can be retried after construction or launch failure. Web runner shutdown signals the worker and joins it for up to 2 seconds. A pending read retains ownership until the warmer exits. Development autoreload starts the warmer in the serving process only.

72 discovery, device API and Web startup tests passed with `--deny-network` and unhandled worker exceptions treated as errors. A separate integrated lane covering discovery, command dispatch and treatment queue passed 73 tests under the same settings. The changes require no migration. Rollback restores the previous process-local cache and worker behavior. Live Tango latency and hardware behavior await separate qualification.

## PR 4 paired HDF5 write protection

Base `8f74cdee`. The writer flushes raw pixels, sequence, timestamps and beam roles before advancing `frame_count`. It acknowledges the frame only after the marker flush succeeds. Finalization checks the last confirmed marker, dataset lengths, detector geometry, numeric dtypes, beam order and 10 Hz cadence. An invalid row ends the verified prefix. Finalized `pair_count` can further limit the pairs used. The recorded status follows the final data and summary flush. A partial write retains the original raw tail with failed or interrupted status.

OD and SAM use the complete capture pairs in the verified prefix. SAM can save a separate copy with the raw tail and its marker preserved, with tail maps excluded from the selection. Existing per-frame SAM selection still applies to the complete capture pairs when calculating OD. Normal manifest and folder workflows check finalization before offering a run. Published manifest counts are checked against the H5. External Bruit references and legacy role-labelled H5 files without a commit marker retain support. A failed manifest update leaves the completed H5 independently readable.

Before the change, 19 of the original 25 partial-tail reduction cases failed. The focused run passed 146 tests with `--deny-network` and unhandled worker exceptions treated as errors. It covers the four OD modes, invalid dataset geometry and metadata, faults after each frame-dataset resize and assignment, both append flushes, the commit marker update, derived writes, finalization flushes, manifest publication, and a child process that exits after storing an uncommitted frame. In that case the file retained four frame rows, the marker recorded three frames, and only the first pair contributed to OD. A physically unreadable test file produces a distinct HDF5 open error.

The on-disk datasets and marker names remain compatible. Older readers can open completed files but lack the verified-prefix guard, so interrupted files require the guarded reader. The test lane verifies process interruption and HDF5 flush ordering. Power-loss durability and live capture throughput remain unqualified.

## PR 6 telemetry freshness and source

Base `e11e46e45`. A successful HTTP read previously reset the browser clock even when Tango returned the same snapshot with unchanged age. The Everest control bridge also accepted repeated runtime age as fresh evidence. Web and browser now retain a monotonic age floor per producer session, sequence and bank. The control bridge reports transport and sample age separately. Failed or missing bank data remains unavailable and latched cooling indications remain visible when surveillance goes stale.

A synthetic 27-bank publication followed XP enqueue, the signed relay request and ACK, Everest RAM, a fake fixed Tango proxy, and the HTTP projection. The relay ACK and receiver receipt matched producer boot, sequence 18, relay ID and message 1. The ACK recorded 0.125 seconds of local round trip and the receiver recorded 0.25 seconds of age at XP send. After 1.75 more seconds of receiver residence, all 27 banks were stale at the existing 2-second boundary. Source wall-clock steps of +1 hour and −1 hour preserved freshness as the sequence advanced. The matching browser fixture replayed the same producer sequence across a receiver change, expired the displayed temperature and pressostat, and required a new producer observation to recover. The RAM-only trace attempted zero archive writes.

Both relay variants expose pending bytes and oldest pending age. The FIFO rejects new arrivals at its entry or byte limit. The snapshot outbox retains one immutable in-flight snapshot and one replaceable pending snapshot. Everest rejects a replayed coherent sequence, a retired producer boot and new identities at capacity. The receiver reports counts and rejection reasons without evicting an identity. A receiver-only restart clears its RAM cursor, while an already-running Web process or browser retains its observed progress. Simultaneous loss of all RAM state still lacks a previous observation against which to verify the first authenticated receipt. Recovery after the receiver reaches capacity requires the existing explicit receiver lifecycle and a newly established baseline. The signed wire envelope and ACK rules remain compatible.

Cooling aliases select the fixed facade. The response and UI label the observed source, including `federated_orchestrators`, and use provenance present in the banks. This checkout contains the federated reader contract and no matching producer implementation, so federated behavior was tested with a synthetic payload. Its aggregate label carries no verified shutdown authority. The retired `xp_runtime` alias returns 503 without a Tango read. Unmigrated banks remain null and a source or Web journal error remains separate from the cooling indication.

The focused lanes passed 123 Python and 63 frontend tests with outbound networking blocked, with loopback fixtures retained in the Python lane. The four XP modules parsed with the Python 3.4 grammar and both relay copies matched byte for byte. An additional 26 native and dual-mode cases passed under the same network guard with the local standard telemetry schema loaded into test memory and a synthetic build identity. The clean reference lacks that schema, the XP launcher, and the package and recorder tools, so the two release-artifact cases remain outside that supplemental lane. Live hardware, XP interpreter execution and deployment remain separate qualification steps. This patch changes in-memory state and additive status fields. Rollback requires no data migration.

## PR 7 video recovery and loss measurement

Base `b2a407266`. Refusing the broker thread launch previously retained an unstarted thread and prevented a second attempt. Refusing the first push attachment left the broker polling indefinitely. The regression fixtures now retry worker launch, poll between attachment attempts with 250 ms to 2 s backoff, and hand off once to the feed pump. The pump owns subsequent reconnects. A partial record or producer EOF causes a reconnect. Shutdown interrupts the local read, bounds joins, and retains ownership evidence for a reader that has yet to exit. If the numeric writer fails to start, its retry reuses the existing image worker. Browser polling fills in while the initial SSE connection is unavailable, then the attached SSE connection owns reconnects.

The broker records feed receipts, partial records, queue admissions, drops, high-water mark, queue residence, publication sequence gaps, duplicate and replayed frames, and SSE deliveries and skips. The selected-channel alias shares the publication. A duplicate retains its original age through an outage. A retired capture cannot replace a current capture. SSE keepalives contain no repeated pixels. The React fixture counts one successful Canvas draw when two accepted frames coalesce, and distinguishes duplicates from missing sequences.

### Synthetic benchmark

Run the fixture from the isolated checkout. The six cases in each analysis group run concurrently. Each emits for 60 seconds and allows 0.6 seconds for subscriber drain. The slow subscriber waits 125 ms after receiving each frame. The producer uses 640 × 480 U8 pixels and the broker emits a 320 × 240 full-field preview. The fixture uses independent processes, a private socket pair, the actual broker, gzip SSE and frontend U8 codec. The Node sink copies the RGBA pixels into memory. The React tests separately assert `Canvas.putImageData` calls. Source creation and XP reception in this run are synthetic stages. Hardware, production transport and real browser rendering remain separate measurements.

```powershell
$env:OPENBLAS_NUM_THREADS = '1'
$env:OMP_NUM_THREADS = '1'
python -m tests.web.bench_acq_video --seconds 60 --workers 6
```

There were 600, 900 and 1,500 frames per 10, 15 and 25 Hz case. Every synthetic frame reached the Everest-side feed. Two of 12,000 were dropped in the eight-record broker queue. SSE skipped 3,415 publications across subscriber observations. All 18 subscribers consumed their case's final sequence. Delivered, decoded and in-memory draw counts agreed within every subscriber. Age is the elapsed time from synthetic grab to subscriber delivery measured with one host clock. CPU is process CPU time per case, including synthetic input and the command fixture for Python.

| Source Hz | Analysis | Slow subscriber | Broker frames | Fast / slow draws | Fast / slow p95 age, ms | Python CPU, s | Node CPU fast / slow, s | Command p95, ms |
| ---: | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 10 | Off | No | 600 | 600 / — | 20.8 / — | 5.84 | 1.20 / — | 38.23 |
| 15 | Off | No | 900 | 899 / — | 19.5 / — | 8.95 | 1.80 / — | 35.80 |
| 25 | Off | No | 1500 | 1494 / — | 22.3 / — | 17.42 | 2.38 / — | 41.82 |
| 10 | Off | Yes | 600 | 600 / 466 | 22.2 / 104.5 | 7.39 | 0.81 / 0.91 | 34.67 |
| 15 | Off | Yes | 900 | 899 / 460 | 23.7 / 79.9 | 11.77 | 1.70 / 1.02 | 41.31 |
| 25 | Off | Yes | 1500 | 1495 / 460 | 47.8 / 53.9 | 18.44 | 2.58 / 0.98 | 43.76 |
| 10 | On | No | 600 | 600 / — | 37.2 / — | 14.08 | 1.28 / — | 87.43 |
| 15 | On | No | 900 | 892 / — | 37.3 / — | 19.84 | 1.67 / — | 51.90 |
| 25 | On | No | 1498 | 1458 / — | 64.6 / — | 33.34 | 2.95 / — | 54.51 |
| 10 | On | Yes | 600 | 597 / 445 | 37.3 / 115.3 | 14.70 | 1.28 / 1.08 | 117.11 |
| 15 | On | Yes | 900 | 887 / 439 | 39.0 / 83.6 | 22.06 | 1.86 / 0.92 | 105.42 |
| 25 | On | Yes | 1500 | 1461 / 431 | 69.8 / 85.2 | 35.86 | 2.83 / 0.80 | 68.58 |

Each case sampled 20 command POSTs through the existing fake command proxy, with a successful queued receipt for each unique ID. The measurement includes the first journal initialization. At 25 Hz with analysis and a slow subscriber, delivery peaked at 322.3 ms for the fast subscriber and 299.2 ms for the slow subscriber. The queue emptied in every case. The results locate most observed skips at delivery, with measurable analysis overhead at 25 Hz. Live display remains capped at the existing selectable 25 or 12.5 Hz, pending camera and browser qualification.

109 Python tests passed with `--deny-network` and unhandled worker exceptions treated as errors. 35 frontend tests passed with outbound networking blocked. The local feed record format and image contract remain compatible. The patch adds in-memory counters and can be reverted without data migration.
