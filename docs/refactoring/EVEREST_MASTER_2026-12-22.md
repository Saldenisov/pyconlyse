# Everest master maintenance plan · 22 December 2026

The starting point is local `master` at `dd645db7e` on Everest. At audit time `origin/master` was `83c763ac6`. The two histories had 8 and 20 unique commits and 1,582 differing paths. Fifteen files touched by this first pass already differed between those trees. Use the actual release revision for comparisons. Reconcile those histories in a separate review before publishing or porting changes to `develop`. Preserve the local calibration, acquisition and operator changes.

## What changes first

Keep hardware ownership, cancellation and authorization in the current entry points. Extract calculations, parsing and display code so each can be exercised without opening a device. Compare output before changing a numerical rule. Review a behavior fix separately from a code move. See [public contracts](CONTRACTS.md) and [hardware lifecycle](HARDWARE_LIFECYCLE.md).

The baseline inventory used tracked source files at `dd645db7e`. Physical line counts locate mixed responsibilities. They do not measure scientific correctness or reliability. The table counts only the named files. New modules account for most of the reduction.

| File | Before | After | Extracted responsibility |
|---|---:|---:|---|
| `DeviceServers/control/laser_pointing/DS_LaserPointing.py` | 4,036 | 3,977 | Direction ranking, probe statistics and step adaptation in `adaptive_probes.py` |
| `DeviceServers/cameras/andor/DS_ANDOR_CCD.py` | 1,391 | 1,291 | SDK modes and indexed V0 configuration readback in `sdk_modes.py` and `v0_configuration.py` |
| `main_app/ui/main_window.py` | 1,933 | 1,696 | Status widgets, GUI signals and ELYSE telemetry receiver |
| `web/backend/vd2_paired_acquisition.py` | 774 | 688 | Request validation shared by HTTP, preparation and acquisition |
| `web/backend/treatment_od_stitching.py` | 762 | 540 | DAT layout and NumPy operations on wavelength × delay arrays |
| `web/frontend/src/PumpProbeVD2.API_BASE.js` | 1,157 | 706 | Pixel decoding, per-canvas LUT, ROI geometry and profile plots |

Separate fixes preserve map counts and selection policy in folder treatment receipts, reject oversized VD2 manifests before replacement, and prevent a removed queue job from writing into a reassigned path. The historical DG645 readbacks referenced by the timing profile now travel with the source. These files record the contents of M9 on 9 October. They establish neither current timing nor physical waveform calibration.

## Second maintenance pass from `919f7b67b`

[Interrupted H5 recordings](INTERRUPTED_H5.md) describes the V0 Continue path and the VD2 offline command. The new V0 checkpoint reader checks both transport and RAW before creating the child. VD2 stores a pair boundary separately from the camera frame counter. The new publication helper stages H5 and JSON beside the destination and rejects name collisions. Direct HIS and fluorescence DAT use the same no-replace rule.

| Entry point | Before | After | Responsibility moved |
|---|---:|---:|---|
| `pump_probe_v0_storage.py` | 670 | 625 | Shared inspection and transport checks in `pump_probe_v0_checkpoint.py` |
| `DS_VD2.py` | 1,607 | 1,561 | Clock readback, trigger decisions and camera state in `vd2_clock.py` and `vd2_readout.py` |
| `DS_LaserPointing.py` | 3,977 | 3,722 | Contour and centering scores, aperture analysis, observations and journal payloads in `alignment_results.py`, `aperture_results.py` and `alignment_journal.py` |

The controllers retain device writes, trigger sequencing, motion, cancellation and recovery. The next VD2 work concerns the Web coordinator and API. For LaserPointing, preserve event order and stop confirmation while isolating the search worker. For H5, keep continuation of a new physical burst distinct from offline salvage. The latter cannot determine which pulse will occur after a restart.

## Third maintenance pass from `9351acc25`

| Entry point | Before | After | Responsibility moved |
|---|---:|---:|---|
| `treatment_api_queue_execution.py` | 323 | 282 | Both recipe types use `treatment_queue_publication.py`. Batch selection lives in `treatment_queue_scheduling.py`. |
| `vd2_coordinator_api.py` | 982 | 704 | HTTP parameters, camera selection and status payloads in `vd2_coordinator_contract.py`. Prepare and shutdown in `vd2_coordinator_lifecycle.py`. |
| `pump_probe_vd2_api.py` | 898 | 888 | Manual and restored HPD-TA averages share `vd2_live_average.py`. Both verify the frame count before enabling the filter. Only restoration skips already matching values. |
| `DS_LaserPointing.py` / `search_lifecycle.py` | 3,722 / 622 | 3,661 / 584 | Point selection, staged limits, step order, convergence and stagnation in `search_schedule.py`. The worker retains all motion and readback. |

### Data Treatment after an interrupted save

One Web process owns each SQLite queue. Spawned conversion workers inherit the allowed root and skip recovery. Adjacent VD2 jobs with independent manifest recipes can run concurrently. A folder job waits for the preceding batch and runs alone.

For a local DAT, the writer flushes the temporary file, commits its identity and expected manifest entry to SQLite, then archives any prior DAT before replacing it. The original filename remains readable until replacement. An exit between archival and replacement can leave an additional backup. Neither the backup nor a temporary file counts as a published result.

| State at the next server start | Action |
|---|---|
| Local DAT matches the reserved location, allowed root, file identity, length and SHA-256 | Reconcile the folder and applicable VD2 project manifests by job ID. Retain timestamps of previously published entries. Mark the job complete after both checks. |
| Missing, replaced or modified DAT, unavailable saved root, conflicting evidence, or no publication checkpoint | Leave the job interrupted for inspection. Do not recalculate, overwrite the DAT or start a measurement. |
| SMB output or an older running job without a receipt | Retain the previous interrupted-job behavior. Queued work still waits for Run. |

The file and both manifests are separate commits. A project-manifest failure can leave a valid folder receipt. The fourth pass adds an exclusive service lock per SQLite file. Production and development still need separate state files.

### LaserPointing handoff

The alignment worker publishes a candidate before its final verification and automatic acceptance. During that interval, `Stop` and `Cancel` return the existing busy code `-1` so they cannot start a second restore worker or discard the candidate. A pending result that still requires review can be restored or kept after the worker exits. Cancellation while moving retains the original stop and readback checks.

## Fourth maintenance pass from `ca9126cd1`

The main costs measured here are repeated JSON serialization, repeated processing of identical images and small writes spread across H5 chunks. The comparisons below used temporary files or generated frames on Everest. They measure the named software operations. They do not predict acquisition frequency, exposure time or physical motion latency.

| Path | Change and offline evidence |
|---|---|
| Data Treatment | Keep encoded terminal records within 16 MiB and 256 entries across sessions. Snapshot hits before inserting misses. On a synthetic queue with 32 previews of 64 × 64 pixels, ten progress commits, a publication checkpoint and a receipt took a median 315.16 ms across three runs, down from 2,205.22 ms. SQLite retained WAL and `synchronous=FULL`. A separate 100-entry Unicode fixture re-encoded only two records with 98 cached. |
| V0 Tango | Store OD in delay columns and reuse the immutable plan fingerprint and transport evidence. The first 80 cycles of a 400-point, 10-shot scan with 1,024 wavelengths took a median 3.666 ms per cycle across five timed passes, down from 10.698 ms. The comparison included flushes and matched RAW, counts, OD and the last cycle response. |
| VD2 preview | `vd2_coordinator_api.py` went from 704 to 271 lines. `vd2_coordinator_preview.py` owns the frame and two-region cache. `vd2_od_background.py` owns background state. The wire encoder can share PNG pixels between distinct regions. On 24 requests for six generated frames, PNG encodes fell from 24 to 6 and profile calculations from 24 to 12. All 24 camera reads remained. |
| VD2 recovery | A private recovery file receives exactly the camera rows just verified. A replay of 40 synthetic copies with 1,300 committed frames reduced RAW reads from 2,600 to 1,300 and matched all compared datasets and attributes. See [finalization and interrupted recording recovery](INTERRUPTED_H5.md) for the separate read-only check and optional JSON publication. |
| LaserPointing | Reuse image filters and hashes, and broadcast two coordinate vectors instead of allocating two dense grids. On six synthetic 640 × 480 beam cases with single-threaded OpenCV, contour processing fell from 21.158 to 14.790 ms per image and aperture analysis from 34.082 to 22.373 ms per pair. Coordinate arrays occupied 8,960 bytes instead of 4,915,200. No archived pointing frames were used. |

### Ownership, recovery and motion

- Only one serving process can own a local treatment database. The OS releases the lock on exit. The `.owner.lock` file can remain in place. A second owner fails startup before recovery. The development launcher defers ownership to the serving child. Direct execution of `web/backend/app.py` disables the reloader when a durable queue is configured. If the saved root was unavailable, verification can be retried on restart with that same restored root. No acquisition or treatment job is replayed.
- Each unconfirmed OWIS stop remains pending until that device and axis are verified. Failed samples break the stability window. Invalid restore positions and changed axis mappings block restoration before the first movement.
- For configured axes, denied reads and failed refreshes now surface as errors instead of returning the previous value. The inherited read-only position and status methods accept `MOVING`. Write permissions and public Tango command signatures stay unchanged. Update PS90, the aggregator and LaserPointing together in an idle window. An older upstream server can still supply an apparently valid cached position.
- At the fourth pass, the independent PS90 timer could complete five comparisons using a single cached position. The fifth pass addresses that feedback failure.

## Fifth maintenance pass from `1a5a12820`

The integration revision also includes the sample calibration work in `40cffa8d8`. The timing comparisons below used the earlier baseline, synthetic inputs and a local test client on Everest. They exclude hardware timing, network latency and physical exposure. A faster preview does not establish a higher camera rate.

### PS90 feedback and TCP ownership

The follow timer now consumes fresh position evidence for its own move. The existing reads supply the observations. No additional device polling is scheduled. A gap, a failed or overlapping read, a stop or detected movement resets the stability window. Extra viewers cannot advance it twice in a tick. The TCP timer requires a fresh ready indication from `?ASTAT`. The DLL-compatible ON value alone also covers moving states. A newer operation, transport replacement or deletion retires the old timer. A timer startup failure leaves an accepted move intact.

The default window still requires five stable comparisons. After 180 one-second checks without confirmation, the timer logs a timeout and leaves power unchanged. The timer supplies no hard upper bound on powered duration. Confirm the loss-of-feedback policy with the operator before deployment. An axis configured to stay on does not acquire an automatic shutdown timer.

The TCP position getter now rejects invalid counts. Each thread retains its own read error and ready result. Drain, send and receive share a single lock per controller. It is released between exchanges. A stop may wait for an outstanding exchange, including the receive timeout. Check physical stop latency during an agreed idle test. The vendor DLL and standalone client's default behavior are unchanged.

### Processing and acquisition costs

| Workload | Baseline | Updated | Conditions |
|---|---:|---:|---|
| SAM, contiguous float64 | 59.08 ms | 16.44 ms | Median of 11 alternating runs on 96 resident 512 × 256 maps |
| Treatment preview, same maps | 40.73 ms | 11.88 ms | Includes preview list creation |
| SAM, transposed uint16 | 89.37 ms | 70.77 ms | Same dimensions, reusable conversion buffer |
| Treatment preview, transposed uint16 | 45.96 ms | 23.01 ms | Includes conversion |
| VD2 counts with OD profiles | 200.21 ms | 143.11 ms | Median of seven runs, 24 binary GETs over 12 generated 640 × 508 frames |
| VD2 mean OD images | 118.77 ms | 96.13 ms | Same request pattern |
| VD2 reduced OD images | 60.30 ms | 38.45 ms | Same request pattern |
| Open 200 samples, 400 measurements | 616.56 ms | 360.57 ms | Median of five alternating runs, verification disabled |
| Verify 32 samples, 64 measurements | 1,657.14 ms | 94.25 ms | One shared 8 MiB Bruit, verification enabled |

SAM now computes one trace at a time. Incremental peak allocations measured with `tracemalloc` fell from 96.26 to 0.26 MiB for contiguous SAM and from 97.26 to 1.26 MiB for transposed SAM. Resident input arrays, H5 opening and output writes are excluded. The VD2 preview renders OD pixels only when the image needs them. Status requests remain uncached.

### Project history

Opening a project indexes measurements by sample. Each inspection can reuse the digest of an unchanged local Bruit. Each reference still receives its access check. The cache expires at the end of the inspection. UNC paths and files without a usable file ID bypass it. File identity, size and timestamps detect ordinary replacements. These observations cannot rule out every in-place edit with deliberately preserved timestamps.

The paired writer checks job IDs and H5 paths under the existing in-process lock. An identical retry preserves newer sample notes and timestamps. Conflicts produce an error instead of appending a second entry. DAT hashing runs outside the lock and the writer rechecks identity before publication. This does not coordinate independent writer processes. Keep one writer for a project. The [offline H5 guide](INTERRUPTED_H5.md) describes the read-only history comparison and photodiode validation.

## Sixth maintenance pass from `75d3fb8f6`, 23 December 2026

### PS90, OWIS and LaserPointing

All seven PS90 cases previously marked as expected failures now run as ordinary regressions. A blank serial number and invalid, missing or nonfinite position counts no longer resemble zero. A valid zero remains valid. The driver requires a verified microstep scale before converting positions, velocities or targets. Scale, targets and modes expire with the session.

The current TCP transport implements the [PS90 line protocol](../../OWIS_PS90_TANGO_ETHERNET_COMMANDS.md) in Python. The simulated bridge replayed every partition of four short byte streams, 608 cases in total. The former one-receive reader accepted a truncated count in 30 of the 32 partitions of `12345\r`. The new reader accepted all 608 correct results. These partitions are test inputs, not an estimate of field failure rates. Timeout, lost framing or transport failure quarantines the socket against further reads and ordinary writes. An attempted stop can still use that same socket. Recovery requires a new session. No software check can rule out old serial data retained inside a bridge across connections.

Motion now distinguishes rejection before dispatch from missing evidence after a possible `PGO`. Neither case triggers a blind resend. A confirmed native wrong-state error retains its original single retry. The aggregator can route a stop to the known controller in FAULT without probing unrelated controllers. LaserPointing checks fresh readbacks and keeps an unresolved stop pending. Failed attribute writes reach the caller. A fault after the serial probe now ends the polling cycle instead of reporting a healthy controller.

The declaration comparison against `75d3fb8f6` flags the two OWIS `RULES` changes allowing `stop_axis` in FAULT and the private aggregator resolver's stop option. The VD2 and LaserPointing declarations are unchanged. Public Tango signatures are unchanged. A stop can wait for an in-flight exchange or controller lock. There is no ordering guarantee between already dispatched remote requests. The existing follow timeout of 180 checks still leaves motor power unchanged. No physical stop-under-fault test was performed.

### Everest hardware check

The operator confirmed the beam and laser were blocked, the path was clear and other users had paused control. Only `DS_OWIS_PS90/2_IP` was restarted. Starter's running list and acknowledgement temporarily disagreed. Final checks used a new process timestamp, state, initialization and actual position reads. Power-dependent startup ran the site's automatic initialization. Web, the aggregator, the DLL server and LaserPointing were not restarted.

With `5d13c600a`, the absolute long-line test on axis 3 went from 0.000 to -1.000 mm and back to 0.000 mm. Command replies took 688.4 and 541.7 ms. Three consecutive position checks completed by 1,079.2 and 1,304.5 ms from the respective submissions. Those times include software verification and are not travel times. The other two counters remained at zero, with no new server errors during motion. These are controller readings without independent optical metrology.

With `b6b66f075`, an idle pass on three ready axes uses five exchanges instead of seven. Other slots can use the first global ready vector only within the same idle poll. Counters stay independent. Movement, stop, follow and explicit status checks keep their separate reads. The second restart and validation involved no further movement commands. The following comparison used 24 direct Tango commands per row on the same axis, spaced by 45 ms after each answer.

| Query | Median before / after (ms) | Maximum before / after (ms) |
|---|---|---|
| `get_status_axis` | 34.51 / 34.14 | 169.72 / 110.80 |
| `read_position_axis` | 33.04 / 33.22 | 171.77 / 102.36 |

The short runs show a lower observed maximum and nearly unchanged medians. Different background loads can affect these results. The second server reported five denied reads from sample axes while in STANDBY during startup. The count remained at five during the ready-state comparison. Startup and control contention warrant separate measurement. The final PS90 state was ON with initialization SUCCEEDED. The aggregator returned 0.000 mm for axis 3.

### V0, VD2 and Data Treatment

- V0 manual and scan workflows check OWIS command results before relying on position. Duplicate timestamps do not advance settling. Legacy responses without timestamps remain supported. A new server timestamp alone cannot establish a fresh physical measurement.
- VD2 `/refresh` consumes the full state already returned by `RefreshInstrumentValues`. A legacy or incomplete acknowledgement triggers one state lookup. The normal case now needs one coordinator call instead of two. In nine alternating batches of eight requests with three simulated 1 ms delays per call, the median fell from 10.695 to 5.537 ms per request. Response bytes matched. No frame or status value is shared between requests.
- SAM and preview reduce integer detector views directly when every partial sum is exactly representable. Across 600 cases, all 1,200 outputs or exceptions matched the baseline. For 96 resident 512 by 256 transposed uint16 maps, SAM took 75.104 vs 17.011 ms and preview 22.538 vs 14.177 ms across 11 alternating runs. Peak incremental allocations dropped from 1.258 to 0.316 MiB for SAM and 1.253 to 1.019 MiB for preview. Contiguous arrays showed no improvement. The timings exclude file I/O and acquisition.
- V0 authorization tests now exercise the hardware-only requirement and denied production writes explicitly. The production authorization policy is unchanged.
- The main offline selection passed 2,212 tests in 158.12 s. The extra Web selection passed 423 in 47.91 s. The separate motion selection passed 379 tests in 13.00 s and overlaps the main selection. Each run reported one warning.

## Seventh maintenance pass from `6b8590214`, 23 December 2026

### PS90 startup on Everest

The previous **84.7 s** covered a full restart of `DS_OWIS_PS90/2_IP`. About 25 s elapsed before the new process reached the base module. The first start attempt was premature and returned `ALREADY_RUNNING`. The phased restart waited for the old PID to exit, the DServer export to clear and Starter to confirm the stop. This separates service management from device initialization.

The largest delay inside the server came after the axes were configured. The old server recorded completion at 06:54:40.739 local time and finished publishing the result at 06:55:19.228, a gap of 38.489 s. A Tango poll could hold the device monitor while waiting for the lifecycle lock. The worker holding that lock needed the monitor to publish events. A loopback PyTango 10.0.4 test with a simulated controller reproduced a wait of about 3.2 s per contended event. Twelve such waits would explain 38.4 s. The old hardware log did not time each event separately.

The worker now retains its [PyTango thread identity](https://tango-controls.readthedocs.io/projects/pytango/en/latest/how-to/multiprocessing.html) and takes the Tango monitor before the lifecycle lock when a probe is due. Cancellation, the deadline and power are checked again before hardware access. In the loopback test, publishing all twelve events took 0.20 ms. The PS90 driver also reuses one synchronized connection after a fresh serial number check. A serial mismatch or a malformed readiness vector blocks initialization. The configured power delay, current checks and axis setup order are unchanged.

| Milestone on the new run | Seconds after stop request |
|---|---:|
| Starter accepted launch | 5.566 |
| Windows created PID 40156 | 5.712 |
| Base module timestamp | 6.775 |
| Device initialization started | 11.829 |
| Initialization completed internally | 22.576 |
| Client confirmed ON, READY and SUCCEEDED | 22.798 |
| All three direct position reads completed | 22.957 |
| Aggregator confirmed axis 3 at 0.000 mm | 23.092 |

One full restart took **22.8 s**, about 3.7 times faster than the preceding run. Device initialization itself took **10.75 s**, including 5 s of configured settling and 5.69 s for the probe and setup. The approximately 5 s between module import and device initialization is separate from settling. A minimal loopback device without a Tango database or hardware reproduced a 5.06 s delay. Line tracing in a second run localized 4.959 s to `Util.init(args)` before `init_device`. Importing the PS90 module after the base class took 18 ms. The precise source of this delay inside Tango on the production server remains unconfirmed. The two runs had different Starter timing. This comparison does not establish a new upper bound or a speedup of the serial link.

Only the IP instance was restarted, at `94f26b148`. No move was requested. All three axes read 0.000 mm. One status request timed out during serialized setup. Six early axis requests were rejected in STANDBY and the count remained at six after startup. The running aggregator predates the changes below. A successful ping alone cannot certify axis readiness.

### Polling, diagnostics and data processing

- The aggregator defers axis reads in STANDBY or RUNNING. A four-axis poll retains both initial pings and all ten state checks, removing eight redundant pings. A failed status or position read blocks READY. Explicit activation can dispatch `ensure_on` once per backend per refresh. Reconnection after an uncertain reply checks state without resending the command. Fault-stop routing remains independent.
- The restart benchmark records Starter and database transitions separately and requires a new exported PID. Optional lifecycle timestamps help identify stale processes. The benchmark was tested with simulated Starter responses. The physical run above used a separate local probe.
- Four concurrent VD2 preview requests for the same fallback representation shared a single compression. Other formats and newer frames do not wait for that encoding. Disconnect state, phase and gain remain independent reads.
- Data Treatment selects the log scale using finite minima across all kinetics traces. The old and new preview results agreed on 600 generated cases. For 2,048 resident float64 maps of 2 by 1,024 samples with 80 displayed traces, the median of 11 alternating runs fell from 49.505 to 42.427 ms. Peak traced allocations fell from 34.588 to 18.588 MiB. With one NaN, the medians were 53.711 and 47.504 ms. These timings exclude file access.
- The declaration check against `6b8590214` found only internal Python helper changes. Tango command and attribute signatures are unchanged. The aggregator and Web changes take effect after their respective services restart.

### Seventh pass verification

- On Windows with Python 3.12.14 and `--deny-network`, the main selection passed 2,296 tests in 157.79 s and the independent Web selection passed 423 tests in 49.87 s. Each reported one warning. The targeted selection passed 536 tests in 12.74 s and overlaps the main suite.

## Eighth maintenance pass from `3987ff3c3`, 23 December 2026

### Two independent delays before PS90 becomes ready

The five seconds before device construction were spent resolving the local host name. A separate five-second wait after discovery allows the powered equipment to settle. The latter remains configured. Among 21 Everest servers exposing both timestamps, the interval from the base module timestamp to device initialization ranged from 4.845 to 5.386 s, with a median of 4.919 s.

An isolated PyTango 10.0.4 server bound to loopback reproduced the first delay without a database or any instrument. Its sampled native stack passed from `Tango::Util::init_host_name` through `WS2_32!getnameinfo` to DNSAPI. Reverse lookup took 4.938 s on the WSL virtual interface at `172.18.128.1` and 0.0043 s on the laboratory interface at `10.20.30.202`. On this machine, giving [cppTango](https://gitlab.com/tango-controls/cppTango/-/blob/10.0.4/src/server/utils.cpp#L1485-1655) the previously verified host name reduced the loopback interval to the pre-initialization callback from 5.047 to 0.047 s.

`DeviceServers/base/tango_startup.py` temporarily sets the process variable `_CLUSTER_NETWORK_NAME_` used by [Winsock gethostname](https://learn.microsoft.com/en-us/windows/win32/api/winsock2/nf-winsock2-gethostname). This Windows compatibility measure is opt-in. It requires the tested PyTango version, matching local host label, exact Tango database endpoint, approved launch arguments and an explicit server/instance entry. It leaves an existing cluster variable untouched and restores the environment before device construction or on startup failure. System DNS, network interfaces and the hosts file are unchanged.

All 29 running servers reported `everest.lcp.u-psud.fr`. The untracked machine file `C:/dev/pyconlyse/DeviceServers/tango_startup.local.json` contains that `fqdn`, `tango_host` set to `10.20.30.202:10000` and a `servers` list for the 25 instances launched from this checkout. Only PS90 IP was restarted. The running Hamamatsu C13410, DCAM, VD2 and Acquisition telemetry servers use other installations. Confirm the FQDN and database endpoint again after a host or network change. Removing an instance from the list restores normal lookup at its next launch.

### Readability during automatic setup

Automatic TCP setup reserves one synchronized session and releases both locks between verified setup steps. The power worker takes the Tango monitor before the lifecycle lock. A stale supply reply after Init is discarded. Stop cancels subsequent writes. Loss of power or a changed socket invalidates the session. A failed axis ends automatic setup before the next axis. ON requires successful verification of every configured axis. A single stalled bridge transaction or PDU call can still exceed the client timeout.

| Milestone from Starter stop request | Previous run (s) | New run (s) |
|---|---:|---:|
| Starter accepted launch | 5.566 | 5.566 |
| Windows created process | 5.712 | 5.695 |
| Base module timestamp | 6.775 | 6.725 |
| Device initialization started | 11.829 | 6.836 |
| Initialization completed internally | 22.576 | 17.594 |
| Client confirmed ON, READY and SUCCEEDED | 22.798 | 17.661 |
| Three direct position reads completed | 22.957 | 17.722 |
| Aggregator confirmed axis 3 | 23.092 | 20.152 |

The 09:44:52 local restart of `DS_OWIS_PS90/2_IP` used `a9a7a4ef7`. All 88 uncached State calls succeeded with a 3 s timeout, including 27 during IN_PROGRESS. The slowest took 204 ms. The previous run had one timeout. Each axis read 0.000 mm. No movement, homing or PDU switching was requested. The module-to-initialization interval decreased from 5.055 to 0.111 s. Probe and axis configuration took 5.672 s after settling, compared with 5.688 s previously. This comparison measures one restart per version.

The server separately rejected 12 early status requests on axes 1 and 2 in STANDBY. The count remained at 12 after startup. The running aggregator and Web were both observed polling the controller. The split of the 12 rejections between clients is unknown. The preceding aggregator patch and the new Web checks need their own service restarts. Web now reads axis 2 only in ON or MOVING and observes an ongoing setup without sending turn_on again. The subsequent lifecycle patch reports PENDING during scheduled settling and retains NOT_REQUESTED for manual startup. This last change was tested offline and takes effect on the next device server launch.

### Import and processing costs

| Operation | Baseline | Updated | Comparison |
|---|---:|---:|---|
| LaserPointing imports | 1,578.95 ms | 414.11 ms | Five alternating fresh interpreters with hardware bindings stubbed |
| Basler imports | 331.77 ms | 277.40 ms | Same method |
| VD2 counts conversion | 1.725 ms | 0.783 ms | 640 × 508 float32 input, 12 alternating batches of 12 frames |
| VD2 OD conversion | 1.932 ms | 1.350 ms | Same input dimensions and batch count |
| Individual HIS pair processing | 206.115 ms | 160.738 ms | 128 resident 256 × 128 int16 pairs, 11 alternating runs |

Loading scientific dependencies moved about 906 ms to first search preparation before motion and 57 ms to first camera preparation before grabbing. Preview conversion used at most 781,217 traced bytes for counts and 812,945 for OD in these runs, down from 2,601,276 and 2,276,281. Output bytes matched for 600 generated cases. Conversion timings exclude frame acquisition and display.

Data Treatment processes individual HIS pairs in acquisition order. Peak traced allocations fell from 66.230 to 3.192 MiB. Outputs matched for 600 generated arrays and 144 reads of 18 temporary HIS files. The averaged path retains its reduction order. Invalid early data can now end processing before later files are read.

### Eighth pass verification

- Python 3.12.14 with `--deny-network` passed 2,350 main tests in 171.13 s and 436 additional Web tests in 48.73 s. After the final Web readiness change, 182 overlapping activation, API and power tests passed in 7.62 s. Each run reported one warning.
- Two native loopback tests passed in 24.64 s with one warning. A simulated PS90 completed setup in 7.015 s during concurrent polling. All 46 State calls succeeded with a maximum of 0.828 s and 37 competing controller polls. In an earlier isolated harness, in-process event subscription caused an access violation with both default and optimized launches. The final identity test verifies event reception from a separate client process. In-process subscription remains unverified.
- Public Tango command and attribute signatures were preserved. No other hardware server or Web process was restarted.

## Ninth maintenance pass from `121daabb5`, 23 December 2026

### Image lifetimes in VD2 and ELYSE

VD2 retains at most 24 alignment frames during Live. Confirmed stream termination releases history and cached preview variants. A late read cannot repopulate the stopped stream. A transient failure still permits stale readout. The DCAM worker releases successful SDK results. Outstanding and timed-out work keeps its existing lifecycle. Frame reduction accumulates 16-bit samples without materializing a stack, and Live OD uses row blocks after evaluating the reference region.

An ELYSE viewer now suspends the video stream and fallback polling while the tab is hidden. The last image remains visible with its age. Closing the feed releases broker snapshots and half-size previews. Suspended event generators release the original frame and encoded data between deliveries.

The two XP source bundles and the Tango telemetry receiver bound simultaneous handlers to four per server. Excess connections close without an ACK. A retrying relay keeps its outstanding item. Rejected VI traffic still inhibits initialization without advancing the accepted sequence or freshness timestamp. Check retry behavior and concurrent senders on the target before rollout.

### Reproducing the memory check

Run `python -m tools.benchmark_preview_memory --frames 2000` from the repository root with NumPy and psutil installed. Each iteration processes a synthetic 640 x 508 VD2 alignment frame and OD map, then distributes one 384 x 288 ELYSE frame to two local subscribers at full and half resolution. The script collects garbage at sample boundaries, reports process memory and traced allocations separately, and fails if a frame history or subscription survives closure.

Both versions reached a plateau during the 2,000-frame comparison. The earlier version retained 24 frames and one channel after closure. The updated code retained neither. In a separate repeat on Windows, working set was 52.47 MiB initially, 70.13 MiB at 500 frames, 70.17 MiB at 2,000 frames and 52.82 MiB after closure. This synthetic run cannot establish the cause of the earlier XP `MemoryError`.

| Offline comparison with `121daabb5` | Before | After |
|---|---:|---:|
| Traced allocations still live after closing both streams | 15.635 MiB | 0.026 MiB |
| Peak traced allocations during combined replay | 23.404 MiB | 20.141 MiB |
| DCAM rolling reduction, 16 pairs, peak temporary allocations | 13.074 MB | 2.637 MB |
| Same reduction, median duration | 21.29 ms | 12.87 ms |
| Live OD, float32 input and spectral reference, peak temporary allocations | 5.558 MB | 1.932 MB |
| Paired kinetics, `mean_pair_od`, 2,000 pairs, 11 wavelengths, 1,024 delays | 204.50 MiB | 3.38 MiB |
| Paired kinetics, `od_of_means`, same selection | 157.83 MiB | 3.38 MiB |
| ELYSE raw SSE, 16 suspended subscribers after discarding output and retiring snapshots | 11,224,456 B | 21,312 B |

The two ordinary kinetic estimates stream ordered sums and retain block results for uncertainty. Lamp matching still needs band data and SAM needs the individual traces. The small peak for ordinary estimates does not apply to SAM.

Chrome software rendering reproduced full-resolution pixels across the tested palettes and PNG round trips. At 2048 x 2048, strip processing reduced each temporary RGBA allocation from 16 to 1 MiB. The canvas still holds the full image. Median draw time increased from 9.7 to 11.3 ms over 30 draws and PNG decode from 50.1 to 55.7 ms over eight decodes. Only the hardware thumbnail is downsampled to at most 320 x 320.

### Verification and rollout

- The main offline Python selection passed 2,423 tests with five warnings in 183.50 s. The separate Web selection passed 436 with one warning. The frontend selection passed 815 tests in 58 suites. The two updated cooling tests exercise the existing unified telemetry route and cancellation of an outstanding request. Cooling control code did not change.
- The XP files passed Python 3.4 grammar checks. Receiver tests used local loopback on a development machine. No instrument or deployed service was restarted. The Web frontend requires a rebuild. The deployed telemetry tree on F:, remote XP bundles and DCAM release are separate deployment targets.

## Tenth maintenance pass from `859e8d902`, 23 December 2026

### Gamma live analysis during acquisition

The timed Qt test opens an archive during acquisition and then changes the live MCR-ALS rank from one to two. With SciPy 1.13.1 on Everest, a 10 by 2,048 snapshot took 19.32 s for 80 iterations. The test allows 15 s. Consecutive collection starts were up to 7.61 s apart during the fit. The old code solved each wavelength independently, up to 81,920 spectral solves in 40 alternating spectral updates. The worker thread shared the interpreter with acquisition.

Live fits now share factorizations across wavelengths and time points. At ranks one to three, the nonnegative solver tests at most seven nonempty sets of active components. Signed updates use least squares with multiple right-hand sides. Near-dependent designs and ambiguous small positive projections can still take the slower reference path. The default transformer and archive fits retain scalar solves. A settings change while a fit is running now discards the obsolete result and immediately requests the latest settings. This keeps at most one fit in flight.

In a separate replay of the same captured 9 by 2,048 emulator snapshot, with imports warm and one OpenBLAS thread, the scalar call took 13.288 s. The median of three batch calls was 0.0778 s. The largest absolute deviation in the fitted map was 4.89e-15 OD. Both fits reached the 80-iteration limit without convergence. This comparison checks numerical agreement and speed, not the physical validity of a two-component model. In the interactive Qt emulator the updated two-component fit took 0.115 s after changing settings.

The Gamma HDF5 reader selects committed timestamps before reading the OD rows. Zoom searches read at most 4,096 timestamps per block. A synthetic in-memory H5 with a million timestamps and a 240 by 2,048 view reduced peak traced Python allocations from 19.90 to 4.04 MB. The new selection matched the prior algorithm for 2,400 generated intervals. Tests cover both file versions, repeated times, blank subtraction and incomplete processed arrays.

### VD2 Alignment

The one-second summary now reuses at most four scalar comparisons per immutable frame. The key includes the wavelength and vertical limits plus both time windows. Writable buffers bypass the cache. Freshness and generation are checked on every response. Contiguous 8-bit and 16-bit wavelength bands use array views. Disjoint channels and floating samples retain the previous reduction order.

The read-only replay used the first 100 frames in each of four air runs under `E:/DATA_VD2/20261222_Air_WS10_gratings`, with two fixed selections and one automatic selection per frame. All 1,200 serialized readouts matched at the same simulated clock time. Two cache slots repeatedly evicted a third selection. Four slots reduced median readout time from 9.59 to 1.58 ms and p95 from 15.56 to 9.49 ms compared with the original code. These timings exclude HDF5 input, network transport and browser rendering.

### Verification

Run `python -m unittest discover -s tests -v` in `Gamma-spectrometer` with `QT_QPA_PLATFORM=offscreen`. All 92 tests passed in 126.73 s. The unchanged integration test retains its 1.25 s median and 1.75 s maximum interval limits. The Everest main selection passed 2,423 tests with five warnings. The additional Web selection passed 438 tests with one warning. No physical acquisition or service restart was performed.

## Eleventh maintenance pass from `a0c78ba6f`, 23 December 2026

### VD2 project history

Two concurrent processes could both report success after updating the same manifest, yet leave only one DAT receipt. Atomic replacement protected individual writes. Both processes had read the same original history. A writer now locks the project directory before reloading the manifest and holds the lock through publication. Large file digests stay outside the critical section. Completed recordings recheck the HIS and H5 file identities before publishing their fingerprints.

The operating system releases the lock on process exit. Leave the empty `.vd2-manifest.lock` file in place, even when idle. Writers for different directories can proceed independently. Contention has a five-second timeout. Readers close the file before decoding the bounded snapshot. On Windows, transient permission errors during manifest reads or replacement have a separate 400 ms retry budget. These retries repeat only the failed file operation.

In a temporary Windows project, the two-process replay preserved both receipts. Four independent writers then added 25 receipts each. All 100 survived, with no duplicates or lost history across 253 reads. In a separate test, four readers polling every millisecond interfered with 45 of 50 replacements before the Windows retry change. The revised writer completed 50 of 50 replacements alongside 950 successful reads. These counts describe individual runs. The tests also cover child termination, a lock timeout, persistent access denial and replacement of a source file during hashing.

This protection requires cooperating writers on the same local filesystem. An older process can bypass the lock. A hard exit between an H5 edit and its manifest update can still leave different revisions. Project recovery remains read-only.

### Automatic DAT export and Data Treatment

The export queue now retains the chosen inputs and project identity. It skips unrelated paired H5 files and DAT checks. Full project inspection indexes paired treatments once per sample and still requires the exact input IDs, including Bruit. It tries an older matching result when a newer file fails verification.

A synthetic sample had 200 paired recordings, two 64 KiB DAT files per recording and one shared Bruit. Selecting the last recording reduced DAT hashes from 400 to 2. Median time over five alternating warm runs fell from 463.19 to 5.54 ms, including manifest loading and excluding OD calculation and file publication. Full project rows and access checks matched the previous implementation for the synthetic project (803 path checks) and all four air runs in `E:/DATA_VD2/20261222_Air_WS10_gratings` (12 checks). Both comparisons used `verify_files=False` for H5 inputs and retained DAT verification.

For a 2,048 by 2,048 float64 map, assembling the DAT snapshot directly in the output array reduced peak traced allocations from 96.06 to 32.03 MiB above the input. Median preparation time over five calls fell from 44.36 to 18.77 ms. Formatting and disk I/O remain outside the runtime lock. All 84 synthetic comparisons across four dtypes, seven shapes and three layouts matched byte for byte. Tests compare saved bytes at both precisions while replacing the runtime after the snapshot.

For each of the four air recordings, both versions exported the stored `paired_od` map (640 by 508) and `oscilloscope/photodiode_2d_od` map (26 by 508) into a temporary directory. All eight DAT files matched byte for byte, totalling 10,542,642 bytes per version. The H5 files were opened read-only. This checks serialization of stored results. It does not evaluate the physical correction model.

### Verification

On Windows the main offline selection passed 2,437 tests in 178.38 s with five warnings. The additional Web selection passed 438 tests in 48.23 s with one warning. Both ran with network access denied by the test plugin. No device commands or service restarts were performed.

## Twelfth maintenance pass from `d2fb5459b`, 23 December 2026

### Preview and camera access

A viewer previously held the same lock as VD2 camera adjustments through PNG or gzip compression. A regression test that suspended gzip blocked a simulated gain change for the full three seconds. The preview now captures the display bytes, metadata and current response cache under the camera lock, then releases the lock before encoding. A separate lock lets overlapping viewers share the existing read. Fallback responses do not hold either lock during compression. A gain change or Stop detaches the old response cache, even when a client is still encoding that frame.

With a deliberate 150 ms delay in gzip, the median simulated gain request fell from 152.0 to 0.88 ms over seven runs per version. These measurements cover the Flask route with in-process camera and controller doubles. They exclude hardware and network latency. Tests verify a single gain command, a fresh read after the adjustment, shared compression across four simultaneous readers and recovery from a failed PNG encoding.

### Detector transport and recording

DCAM packages the two detector headers and little-endian counts without creating an intermediate copy of contiguous pixels. Across four archived air runs under `E:/DATA_VD2/20261222_Air_WS10_gratings`, each tenth frame was packed with both header formats. All 1,200 packets were byte-identical to the previous version, using the same synthetic timestamps and stamps in each comparison. Peak traced allocations for one 640 by 508 frame fell from 1.24 to 0.62 MiB. A synthetic 2,048 by 2,048 frame used 8 instead of 16 MiB.

The direct HIS writer reuses one little-endian int32 array to preserve the full uint16 range. Paired H5 recording converts the transposed detector view once for storage and hashing. In a temporary replay of 16 archive frames, the complete HIS bytes matched. For H5, the RAW data, digests, sequences, timestamps, role flags and committed pair count matched. Peak traced HIS writes fell from 2.49 to 1.26 MiB. Median write time over five runs fell from 81.78 to 68.37 ms for HIS. H5 timings overlapped (54.58 and 55.03 ms). Flush and pair commit boundaries are unchanged.

### Paired OD maps

Both live recording and interrupted-file recovery subtract the dark reference in float64 strips of about 16,384 pixels. The log difference, validity mask and order of pair accumulation remain unchanged. The uncertainty calculation revisits only the selected region when all its pixels are valid. A shape mismatch fails before either accumulator changes.

The first 50 pairs of each air run were read in the camera layout. The 200 updates used detector columns 80–400 and rows 40–320, inclusive. Comparing the implementations in alternating order gave a median of 17.75 versus 9.66 ms per update and a 95th percentile of 22.80 versus 13.63 ms. Peak traced allocations for a representative pair fell from 15.19 to 3.43 MiB. These timings exclude H5 reads, spectral correction, drawing and trigger waits.

Cumulative OD, per-pixel counts, ROI estimates and gradients matched after every pair. A further 2,400 synthetic updates covered both memory layouts with uint16, uint32 and float32 samples. An invalid pixel on pair 203 reset the precision blocks. Both versions reported the same errors at the same boundaries, including pairs 363 and 383 after that reset.

### Verification

`python -m tools.benchmark_preview_memory --frames 2000` reported a working set of 52.30 MiB initially, 70.26 MiB at 500 frames, 70.30 MiB at 2,000 and 52.98 MiB after closure. No VD2 history frames or ELYSE subscriptions remained. The benchmark uses synthetic input. Real acquisition with multiple browsers and the XP acquisition process still requires a separate check.

All 3,000 pairs in the same four archived H5 files (500, 1,000, 1,000 and 500 pairs) were then processed from RAW with their stored backgrounds and verified phase order. Each reconstructed `paired_od` map matched its stored values exactly, treating coincident NaNs as missing. Every pixel in `valid_pair_count` matched. The files were opened read-only.

The main Windows offline selection passed 2,450 tests in 196.28 s with five warnings. The additional Web selection passed 438 tests in 52.66 s with one warning. No Web or DCAM restart was attempted. Loading these changes requires separate service restarts during an idle window.

## Thirteenth maintenance pass from `e5129684b`, 23 December 2026

### Acquisition and SuperVision on 32-bit Python

These offline comparisons used Python 3.4.4 x86 on Everest. Each row measures a local operation with synthetic inputs. They exclude LabVIEW execution, network latency and time spent waiting for equipment. Peak values are tracked Python allocations during the operation. They do not measure total process memory or establish long-term memory stability.

| Path | Input | Before | After |
| --- | --- | ---: | ---: |
| Signed Acquisition snapshot, tracked legacy server | 256 command receipts, 6 batches of 20 | 7.29 ms | 4.13 ms |
| Legacy Acquisition publication | 27 native banks | 20.18 ms | 12.76 ms |
| Legacy Acquisition VI ingestion | 27 banks, warm schema | 14.32 ms | 4.35 ms |
| Modular Acquisition v8 publication | 27 native banks | 19.16 ms | 11.51 ms |
| Modular Acquisition v8 VI ingestion | 27 banks, warm schema | 17.22 ms | 3.91 ms |
| Modular Acquisition v8 VI ingestion | Peak allocated bytes | 464,663 | 123,527 |
| SuperVision snapshot | 256 receipts, 9 batches of 80 | 8.508 ms | 3.865 ms |
| SuperVision file verification | 8 MiB file, peak allocated bytes | 8,397,517 | 140,430 |
| Camera packet encoding | 1024 by 512 U8, compression level 0, peak allocated bytes | 1,576,107 | 1,051,945 |

Times are medians. Publication and ingestion used five alternating batches of ten calls. Timings for the tracked telemetry and SuperVision receipt optimizations precede the final error-path fixes. Those fixes were covered in the regression runs below.

The legacy snapshot now issues its single-use lease without copying the ledger a second time. At 0 and 256 receipts, signed replies matched with the same clock and lease IDs. The archived modular server already had separate lease issuance. Both telemetry implementations validate the final envelope, retain first-use schema checks and avoid building discarded placeholders on subsequent VI packets. Failed publications preserve the last accepted source and VI receipt time. Incoming VI traffic still inhibits conflicting initialization.

SuperVision copies flat receipts without recursively traversing the ledger. Structured errors remain isolated from changes by the caller or transport. When a lease expires during archival, the command stays blocked and the latest 256 results remain visible. The file check still hashes every byte on every probe and signal. Signed camera frames matched the prior encoding at both tested compression levels.

### Verification and scope

The XP selection passed 180 tests on Python 3.12.14 with eight warnings. It includes localhost signed HTTP, simulated NI and Tango, command approvals, ACK recovery and receiver memory checks. Some receiver tests overlap the main Web selections. The older end-to-end fixtures require local `modulator_stage_catalog.json` and `standard_telemetry_schema.json` under `legacy/xp_acq_control/data`. Those files remain outside Git.

```powershell
$env:PYTHONPATH = "$PWD;$PWD/legacy/xp_acq_control"
python -m pytest -q --deny-network '@docs/refactoring/everest-xp.pytest-args'
python -B tools/acquisition_xp_efficiency/verify_offline.py
python -B tools/supervision_vi_ledger/verify_offline.py
```

The legacy native owner advertises 19 commands. The current Web contract requires 25. The pipeline test verifies rejection of the partial list, then uses a simulated Tango adapter with the six extra commands explicitly disabled. No production authorization or admission rule changed. A separate baseline failure confused 12 expired measurements with 15 unavailable placeholders. The test now checks all 27 age flags and both lists independently.

The [Acquisition verifier](../../tools/acquisition_xp_efficiency/README.md) passed six checks and the [SuperVision verifier](../../tools/supervision_vi_ledger/README.md) passed 32 on both Python 3.4.4 x86 and Python 3.12.14. Both rejected modified patch inputs. Four signed-snapshot tests also passed directly on Python 3.4.4 x86.

The patches target archived local packages. The revisions running on the two XP computers remain unverified. A deployment review must account for local ACK recovery changes on Acquisition and the previously installed receipt window on SuperVision. No service was restarted or hardware commanded.

## Stability and preview memory · 29 December 2026

Baseline `ceaa1e9a4`. Tests used local fixtures, simulated clocks and transports. No physical motion, illumination, beam or recording was requested during verification.

### Recovery boundaries

| Area | Behavior and operational limit |
|---|---|
| VD2 measurement plans | The browser aborts stalled reads, including response bodies. It stores a separate interruption marker and keeps the saved recipe. Use **Check interrupted plan** before another run. A lookup never starts a measurement. For an unknown receipt after a restart the operator must verify the instrument and confirm an idle state. |
| Paired and fluorescence starts | Optional `request_id` correlates the start with a server job. The Web process retains the last 1,024 decisions, without payloads or audio. A missing decision is unknown. A client must never retry a start on that basis. Deploy the backend before enabling the new plan UI. |
| OWIS and PS90 | OWIS has no cross-client motion identifier. A readback failure blocks the plan, with no unsolicited axis stop. The TCP adapter shares a 1.5 s confirmation deadline across exchanges after dispatch. Delayed or missing evidence produces `GO_UNCONFIRMED` without a second move. Physical stopping time remains unmeasured. |
| VD2 files | After successful H5 finalization, metadata, project history and DAT processing report independent failures. A history failure leaves the H5 available for offline verification. A failed H5 close remains a recording failure. |
| Spectral stitching | Normalize descending wavelengths together with the corresponding OD rows at the stitching boundary. Reject duplicate or nonfinite wavelengths. Stitched DAT uses 17 significant digits to retain the preview values and wavelength grid. Unrelated DAT reads retain the original orientation. |
| LaserPointing | A failed restore thread launch preserves the pending decision. A delayed worker checks the owner and session before it can restore. |
| ELYSE commands | The first final receipt stays canonical. The journal stores contradictory final outcomes separately. A session index protects unresolved commands beyond the latest 30 visible entries. A duplicate request never initiates a second dispatch. |

### Deployment and verification

The first open of the ELYSE Web command database creates virtual JSON columns and an index in a transaction. The database requires SQLite with JSON functions and generated columns. Keep a consistent backup before upgrading. A copy of the Everest database migrated in memory with all 709 original row IDs, requests and receipts unchanged. The source file was byte-identical after the check. No live migration was run.

With a temporary database, 256 unchanged receipts produced zero SQL updates, previously 256. The median of five simulated rejected commands with 10,000 rows fell from 118.19 to 1.56 ms. These measurements exclude real device latency.

For one simulated 384 × 288 ELYSE channel and three preview consumers, traced memory after 120 frames fell from 731 to 186 KiB. It fell to 5 KiB after a three-second gap and a stale read. VD2 reuses one scratch array per OD computation and separately reduces the two spectral reference planes. At 640 × 508 with a transposed float64 background and a deliberately wide 480-row reference, traced peak memory fell from 4,951 to 2,557 KiB. Across 300 synthetic OD cases the float32 output matched the baseline byte for byte.

Run the following checks from the repository root with the project interpreter. The second command reuses one Python process across reconnects. Compare Python allocations separately from the OS working set.

```powershell
python -B -m tools.benchmark_preview_memory --frames 2000
python -B -m tools.benchmark_preview_memory --frames 60 --cycles 10
```

All ten simulated stops released frame history, channels and subscribers. Hardware validation still needs real PS90 bridge timing and separate Web, browser, DCAM and XP memory traces. A code update alone does not replace running services.

## Browser startup and preview lifetime · 29 December 2026

Baseline `5072fa82c`. Production builds used the same installed dependencies and disabled source maps. The initial JavaScript entry fell from 1,842,652 to 401,760 bytes with gzip level 9. The 460,338-byte stylesheet was byte-identical. Deploy the build directory as a unit. Data Treatment, Vacuum and V0 request a shared Plotly chunk and their own route code on first use. A failed import leaves navigation available and offers an explicit reload.

In an isolated DOM, visiting Home, Data Treatment, Vacuum, V0 and Home loaded the common plotting code once. All application requests were intercepted locally. No write request was observed. This check covers loading and navigation. It does not measure canvas rendering or device throughput.

### Image buffers and recovery

- Hidden VD2 pages suspend passive preview polling and the display clock. Active Alignment continues to receive measurement frames. Recording and protocol polling remain independent. The separate DCAM readout permits one state read at a time and cancels superseded state reads after a command. Its eight-second read deadline does not apply to commands.
- ELYSE preview consumers share a capability request. The last departing consumer cancels that request. A failed negotiation falls back to full frames for the waiting consumers and permits negotiation on reconnect. A successful response remains cached.
- For legacy full frames, the client validates base64 once and decodes six rows at a time. Six rows keep three-byte groups and two-row averaging aligned at every width. In 4,092 comparisons against the baseline, the pixel bytes and metadata matched across widths 1–33, heights 1–31, both input formats and both display modes. The two versions also returned the same pixels or validation errors in 16,384 cases with one edited base64 character.

| Synthetic ELYSE frame | U8 buffers per preview, before → after | Median decode time, before → after |
|---|---:|---:|
| 768 × 576, server preview | 110,592 → 110,592 bytes | 3.072 → 1.637 ms |
| 768 × 576, full frame | 552,960 → 115,200 bytes | 13.055 → 6.708 ms |
| 1024 × 512, full frame | 655,360 → 137,216 bytes | 14.986 → 8.098 ms |

Node 24.10.0 ran seven alternating batches of 12 decodes per implementation after five warm-up decodes. Buffer counts include the output and scratch arrays allocated by the decoder. They exclude the input string, canvas, JavaScript runtime and OS working set.

## Data Treatment memory and file publication · 29 December 2026

Baseline `80ce762b3`. Synthetic tests used 640 × 508 maps. A local H5 contained 128 unsigned 16-bit frames, one uncompressed chunk per frame, with every fourth frame excluded. The paired HIS fixture yielded 32 signed 16-bit pairs from memory. Traced peaks cover Python and NumPy allocations during each operation. They exclude fixture generation, OS caches and the full process working set. Times are medians of seven alternating runs per implementation on Everest. The output bytes matched for all five comparisons.

| Operation | Peak MiB before → after | Median ms before → after |
|---|---:|---:|
| First selected H5 frame | 158.76 → 0.64 | 79.98 → 3.87 |
| H5 average, 96 selected frames | 158.76 → 4.98 | 143.89 → 85.75 |
| H5 average, all 128 frames | 158.76 → 4.98 | 127.85 → 106.50 |
| HIS average before OD, 32 pairs | 243.17 → 17.75 | 159.74 → 105.98 |
| VD2 logarithm, two positive float64 maps | 10.23 → 2.86 | 13.56 → 6.42 |

H5 readers visit selected frames in acquisition order. A retained map no longer pins the entire H5 cube. A caller stopping early should close the iterator to release the file. The shared reduction matched NumPy output types and bytes across 1,260 combinations of shapes, types and orientations. Single-pixel sequences retain scalar samples for NumPy’s contiguous reduction order. Spectral OD still evaluates two logarithms separately. Invalid input pairs stay NaN.

Conversion writes a sibling temporary file and closes both the input iterator and the output H5 before replacement. The destination directory must have room for the new file alongside the previous one. Tests covered interruption, wrong frame counts, changed dimensions, voice notes, beam labels, background, scope traces and recalculation after recompression. This local file check does not establish crash consistency across H5 and manifest updates or across SMB.

A failed worker launch releases its session reservation. Disk errors terminate compression polling. Only the owning treatment session receives its compression status. Starting another job of the same kind discards terminal progress records at least one hour old, following the SK-Ana retention interval. Running jobs, measurement plans, files and durable queue history are independent of this cleanup.

## VD2 Live and ELYSE camera stability · 29 December 2026

Baseline `f409eac59`. At an average of 16 pairs, a 32-frame VD2 ring lost the oldest complete pair as soon as the first frame of the next pair arrived. The full-window reader returned `vd2-live-wait`, while the partial-window display fell back to 15 pairs. Both now retain the same 16 complete pairs until the next pair closes. The extra history slot costs at most one more uint16 frame, 0.62 MiB at 640 × 508 or 8 MiB at 2048 × 2048. Recording queue capacity, trigger order and the loss-of-phase check are unchanged.

The independent focus reader accumulates validated uint16 frames into one float32 map on the SDK thread. Sums of up to 16 frames are exact. Tests covered a reused noncontiguous SDK buffer, empty windows, a first-valid cutoff and an invalid frame. Completed failures release their traceback references. Timed-out operations retain their existing outstanding-call guard. The class declaration comparison reports the replacement of private `_read_focus_history` with `_read_focus_average`. All 41 public declaration entries matched the baseline.

| Synthetic operation on Everest | Peak traced MiB before → after | Median ms before → after |
|---|---:|---:|
| DCAM focus average, 16 frames, 640 × 508 | 12.41 → 2.48 | 9.41 → 5.61 |
| DCAM focus average, 16 frames, 2048 × 2048 | 160.01 → 32.00 | 127.50 → 84.03 |
| ELYSE centroid, 768 × 576, uniform background and localized spot | 3.51 → 0.17 | 3.98 → 0.72 |
| ELYSE centroid, same geometry, noisy background and localized spot | 3.51 → 3.51 | 4.17 → 2.61 |
| ELYSE centroid, same geometry, uniform field | 3.51 → 0.06 | 4.03 → 0.22 |

Timings are medians of 11 alternating runs per implementation. The memory column reports the median of three separate tracemalloc peaks. The DCAM comparison includes packet assembly with preallocated fake camera inputs, excluding SDK scheduling and transport. All 1,200 focus replies matched byte for byte. All 600 serialized ELYSE analyses matched, including profiles and centroid coordinates. Integer and half-integer thresholds allow exact strip sums. Other thresholds retain the full float64 reduction order.

After a confirmed Stop, a VD2 read or an encode still in progress returns `no_valid_image`. Tests held the camera transfer, PNG encoder and gzip encoder across Stop. In ELYSE a repeated observation can increase the recorded age or expire the centroid. A duplicate cannot make it current again or add an archive entry. The broker drops queued events and cached images before waiting for a stalled source. Its close result still reports whether the worker exited.

The synthetic preview benchmark above reported a process working set of 52.51 MiB initially, 69.64 MiB after 500 frames, 69.63 MiB after 2,000 and 53.14 MiB after closure. Ten separate 60-frame cycles released all VD2 history frames, ELYSE channels and subscribers. These checks do not measure a hardware session, browser process, native DCAM buffers or the XP acquisition service.

Both offline selections ran under Python 3.12.14 with network access denied. The main selection passed 2,601 tests in 219.80 s and the Web selection passed 459 tests in 55.00 s. Each reported an already imported pytest isolation plugin. The main run also reported four `utcnow()` deprecation warnings in the two legacy XP receivers.

## VD2 paired recording and spectral processing · 29 December 2026

Baseline `f4afe9c66`. Spectral precision uses the mean Bruit as a fixed reference. Keeping up to 16 full dark blocks consumed memory without contributing to that estimator. The reader now reuses a single block buffer and preserves the original reduction order, minimum frame count and cancellation checks. Ordinary ROI errors retain the required blocks. Band analysis releases the source blocks after projecting them onto its traces.

Rectangular spectral regions use slices. Irregular delay selections retain explicit indices. Cumulative traces preserve the wavelength summation order. Corrected frames go out of scope before the 20- and 40-pair block calculations. The preview scales common unsigned detector counts through a lookup table and encodes a contiguous buffer without changing the source image.

| Synthetic operation on Everest | Peak traced MiB before → after | Median ms before → after |
|---|---:|---:|
| Read 37 Bruit frames for spectral precision | 47.47 → 10.06 | 98.24 → 70.00 |
| Accumulate one spectral pair | 7.21 → 5.10 | 8.53 → 5.90 |
| Calculate cumulative kinetics and spectrum | 8.73 → 2.89 | 10.78 → 8.26 |
| Build and serialize the corrected OD map | 7.82 → 4.96 | 8.91 → 6.10 |
| Accumulate the pair closing both block sizes | 13.72 → 5.10 | 25.37 → 17.13 |
| Generate a paired preview, 640 × 508 | 2.48 → 1.14 | 8.21 → 5.46 |
| Generate a paired preview, 1024 × 1024 | 8.00 → 3.67 | 37.82 → 20.63 |

Unless specified otherwise, frames were 640 × 508 uint16, with transposed camera input and a float64 background for spectral processing. Each timing is the median of 11 alternating runs per implementation. Each allocation peak is the median of three independent `tracemalloc` runs with fixtures allocated beforehand. These are operation costs. Process RSS, camera transport, SDK scheduling and live display rate were outside the benchmark.

Read-only replay of four files from `E:/DATA_VD2/20261222_Air_WS10_gratings` covered 3,000 pairs. Each replay used the saved spectral reference, the stored background and both precision axes. At all 600 five-pair checkpoints, kinetics, spectra and their error arrays matched the baseline byte for byte. All four corrected OD maps matched as well. This comparison checks numerical equivalence on those recordings.

The stream and HIS paths now publish the pair count immediately after `commit_pair()`. A profile failure after the third commit previously left `metadata/committed_pairs` at 3 and the final summary at 2. Twelve temporary H5 cases per version covered both paths, both frame orders and three outcomes. After reopening, the new summary, pair count and checkpoint agreed in all cases. Four pairs survived a clean run, two survived failure before the third commit and three survived failure in the subsequent profile. Raw counts and frame roles matched the supplied frames.

Lifetime tests check that a consumed DCAM packet, warmup frames and completed pairs are released before the next read. A synthetic stream with a counting writer ran once for 1,000 pairs and five times for 40 pairs at 640 × 508. Weak references confirmed that no completed input pair survived into the next pair and that the detector accumulators were released after each run. Injected failures during thread construction and startup now release camera ownership and allow a fresh job. The 44 cases in `tests/web/test_vd2_paired_buffers.py` are part of the main offline selection.

Both offline selections ran under Python 3.12.14 with network access denied. The main selection passed 2,645 tests in 218.71 s. The Web selection passed 459 tests in 61.62 s. Each reported an already imported pytest isolation plugin. The main run also reported four `utcnow()` deprecation warnings in the legacy XP receivers. No instrument or service was restarted.

## H5 cleaning in Data Treatment · 29 December 2026

Baseline `618ccc621`. The SAM preview held every detector map while drawing a subset of the traces. After analysis the session retained both the selected and the rejected maps. The H5 reader now reduces one map at a time. Sessions retain the traces, surfaces, indices and a process-local fingerprint for each map. Export rereads the source and verifies the axes and pixels against the selection. VD2 recordings with `raw_sha256` also retain the original detector layout and dtype. Export checks the persisted SHA-256 values independently.

| Synthetic operation on Everest | Peak traced MiB before → after | Median ms before → after |
|---|---:|---:|
| Preview 96 maps, show 8 traces | 24.36 → 0.58 | 41.81 → 31.71 |
| Analyze 96 maps | 24.35 → 0.73 | 46.78 → 45.01 |
| Reset the selection on 96 maps, including mask setup | 96.03 → 0.027 | 57.74 → 22.15 |
| Export 24 resident maps as a new gzip H5 | 48.02 → 1.03 | 576.04 → 436.86 |

Inputs were 512 × 256 uint16 maps. The first three timings are medians of seven alternating runs per implementation. Export used five. Peak allocations are medians of three independent `tracemalloc` runs excluding the input fixtures. Timings include local file I/O and can vary with other workloads. Memory retained after analysis and collection fell from 24.04 to 0.22 MiB for one session. Across 25 cycles of analysis, reanalysis and reset, weak references confirmed that all 4,800 traces were released. The HDF5 file handle count returned to zero. These figures exclude native HDF5 caches and process RSS.

The export benchmark used a float64 output and gzip level 4. With chunks confined to a single map and byte shuffling before compression, the output fell from 7,660,048 to 5,092,693 bytes. The compression ratio depends on detector counts. Across 72 synthetic H5 series, both versions produced identical preview values, SAM summaries and saved detector arrays, axes, inclusion masks and removal records. Cases included reversed wavelengths, nonuniform time axes, both detector layouts and three input dtypes.

Read-only checks on the four air captures in `E:/DATA_VD2/20261222_Air_WS10_gratings` covered 6,000 detector frames. The baseline numerical functions ran on groups of eight maps to limit memory. Each trace matched byte for byte. The per-frame surfaces, SAM angles and mean surfaces also matched. No archive was rewritten.

Resetting a canonical selection updates its existing mask and metadata without loading detector pixels. Exceptions during a partial mask write or a metadata update trigger rollback. This in-place operation has no power-loss guarantee. Legacy restoration and SAM exports instead use a temporary file beside the destination, which requires space for the new archive. A changed source revision blocks replacement. When legacy kept indices are absent, retained maps are assumed to follow acquisition order. Conflicting or incomplete indices block migration.

The SAM calculation runs outside the shared service lock. A reset or newer analysis invalidates a pending calculation before it can restore a stale selection. Regression tests also cover voice notes, scope traces, external Bruit links, repeated in-place saves and failures before publication.

The main offline selection passed 2,693 tests in 195.55 s, including 48 new H5 cleaning cases. The Web selection passed 459 tests in 50.33 s. Both used Python 3.12.14 with network access denied. Each reported an already imported pytest isolation plugin. The main run also reported four legacy XP receiver warnings about `utcnow()`. All 20 existing method signatures on the two treatment classes matched the baseline.

## H5 cleaning I/O in Data Treatment · 29 December 2026

Baseline `72c031cda`. The cleaning tab reads on demand. A role change could trigger two requests, and each new threshold caused a complete pass over the detector data. The browser now uses the selected role and paths to decide when to request a view. It accepts a preview supplied by the operation and ignores late replies from previous requests. An in-place save still refreshes the view.

The service shares an in-flight read for the same session and file revision. It retains reduced traces and SAM descriptors for one file per session, up to four sessions with a combined estimated budget of 32 MiB per service. This budget excludes active selections, in-flight operations, native HDF5 buffers and other processes. Files marked as recording and datasets with external or virtual storage bypass retention. File identity, size, modification time and axes determine reuse. An active selection from a replaced H5 requires a reset or new analysis. Export still verifies the source frames. Restoring an already complete selection skips the SMB upload.

| Seven actions on one local H5 | Baseline | Updated |
|---|---:|---:|
| Raw map reads | 576 | 96 |
| Raw array payload (MiB) | 144 | 24 |
| Process read counter (MiB) | 144.11 | 24.10 |
| Median elapsed time (ms) | 393.33 | 93.42 |

The sequence comprised two previews, analysis, a selected preview, two threshold changes and a reset with raw preview. Each of three alternating trials per version started with an empty application cache. The temporary, uncompressed H5 contained 96 synthetic 512 × 256 uint16 maps. The process counter includes metadata and Windows can serve reads from memory. Physical disk traffic was not measured. Export was excluded. The regression test counts one additional source pass during verified export.

In a separate five-trial comparison the first preview took 80.97 → 83.68 ms and a repeat took 81.91 → 5.44 ms. Peak traced allocations for the first preview rose from 0.59 to 0.75 MiB. For repeats they fell from 0.59 to 0.08 MiB. After ten cycles the cache held 96 of the 960 tracked traces. A full runtime reset released all of them and left zero H5 handles open. All 216 response comparisons matched across 24 generated files, including both detector layouts, reversed wavelength axes and three dtypes.

The main offline suite passed 2,706 tests in 509.49 s including 13 cleaning I/O cases. One of 459 Web tests exceeded its 15 s process startup deadline during the concurrent run. A separate Web run passed all 459 in 76.41 s with the same deadline. The timing failure was not reproduced in isolation. Python reported the existing pytest isolation and XP receiver warnings. Six frontend suites passed 49 tests. No production service or equipment was restarted.

## Selection previews and folder I/O · 29 December 2026

Baseline `f26436c54`. Moving a cursor changes the averaging region. For a fixed frame it leaves the calibrated axes, pixels and beam label unchanged. Previously the paired H5 viewer opened the file three times per request and DAT validation parsed the table separately from both display reads. The H5 reader now obtains axes, phase and the selected frame from one handle. The DAT reader detaches axis arrays from their parent table, so retaining file metadata no longer keeps past detector maps alive.

| Local synthetic workload | Baseline | Updated |
|---|---:|---:|
| 20 cursor positions on one H5 frame, file opens | 60 | 1 |
| Raw H5 array payload, MiB | 5 | 0.25 |
| Same 20 views, median ms | 106.06 | 25.26 |
| DAT validation and six views, table parses | 3 | 1 |
| Same DAT workflow, median ms | 71.11 | 25.76 |
| Retained Python allocations after 16 DAT files, MiB | 8.12 | 0.31 |
| Peak Python allocations for finite frame statistics, MiB | 1.126 | 0.134 |

The two workflows used 512 × 256 maps and three alternating trials. The four-frame H5 stored uint16 pixels. The DAT contained six decimal places. The memory checks used 16 distinct 256 × 128 DAT maps under `tracemalloc` after garbage collection, and a contiguous 512 × 256 float64 frame for statistics. These measurements exclude native caches. Timing includes local I/O. Array payload measures decoded samples requested by the service. It does not measure storage-device traffic.

One read-only DAT table up to 16 MiB can remain in each opener. Desktop maps remain writable and independent. The selection cache retains one H5 frame per session, up to four sessions and an estimated 16 MiB combined per service, separate from the SAM cache. The key includes file identity, size, modification time, frame number and the first-frame rule. Recording, external and virtual inputs bypass retention. A full reset released all 32 tracked frames after 96 requests across eight sessions. Four frames remained before the reset. No H5 handles remained open.

Folder summaries now inspect the H5 axes and dataset shape directly. A seekable in-memory SMB test stream served 14,568 of 2,114,080 bytes without staging the file or decoding a detector map. Local mappings take precedence. Non-seekable SMB inputs keep the existing staging path. Network latency and physical disk activity were not measured. File inspection checks metadata only. Export continues to verify source frames independently.

Comparisons matched all 432 file-info, preview and selection responses across 24 H5 and 24 DAT inputs. Cases included legacy indices, beam labels, both detector orientations, square maps, nonfinite pixels and both first-frame rules.

Read-only checks on `E:/DATA_VD2/20261222_Air_WS10_gratings` used the four canonical paired H5 captures and the four photodiode DAT exports. All 24 responses matched the baseline, covering file metadata and two selections on the first frame of each file. Across both implementations the check requested 10,403,840 bytes of raw detector arrays. The updated summary requested no detector pixels. File sizes and modification times were unchanged and no HDF5 handles remained open. The separate instrument dumps with `frames` instead of `raw_data` are outside the canonical reader's schema.

The final offline run passed 2,734 main tests in 196.23 s and 459 Web tests in 48.13 s. This includes 28 new selection and I/O cases. The existing pytest isolation and XP receiver warnings remain. No server, site configuration or hardware state was changed.

## Automatic VD2 OD exports and WaveSurfer reads · 30 December 2026

Compared with `39d1baacd`, automatic treatment collects the ordinary means while scanning active ABS and BASE frames for brightness matching. Dim frames still contribute to the ordinary means. Reused references contribute only once. The BASE lookup stores scalar brightness values and smooths selected spectra on demand. It retains up to eight frames with an 8 MiB limit on detector pixels. Longer series can still require additional reads on cache misses. The 5 Hz path preserves the separate-file mean precision. The 10 Hz path uses the recorded phase labels and embedded Bruit.

Adjacent-pair spectral and photodiode corrections share a second detector pass. They retain independent calibrated bands and use the recorded reference window. Automatic exports skip existing results and avoid building Web previews. On an invalid reference or scope record, independent calculations can still publish valid DAT files. This fallback may repeat reads. Interactive and standalone calculations still support individual modes.

| Offline comparison | Before | After |
|---|---:|---:|
| Detector frames requested for average and matched spectrum | 139 | 64 |
| Detector frames requested for paired spectrum and photodiode OD | 128 | 64 |
| Requested detector pixels across all four modes, MiB | 165.57 | 79.38 |
| ADC dataset reads for 42 flashes on C1 and C2 | 84 | 8 |
| WaveSurfer feature extraction for 512 flashes, median ms | 470.19 | 303.08 |

The detector check used the first 16 frames from each of the four paired air recordings in `E:/DATA_VD2/20261222_Air_WS10_gratings`. The two implementations read identical in-memory copies of those excerpts. All four OD results and the pulse features matched byte for byte for each excerpt. Source sizes and modification times were unchanged. The counts measure logical detector requests for 640 × 508 uint16 maps. Physical disk traffic depends on H5 layout and system caches. The short excerpts fit the BASE cache.

WaveSurfer timing checks precede the ADC reads. Each block contains at most 256 flashes and targets 256 KiB for both channels combined, with a minimum of one flash. The 42-flash test read the same 840,168 ADC bytes, including the final partial block. The timing used three alternating trials on a synthetic local H5 with 10,002 samples per channel per flash. Peak traced allocations were 0.61 and 0.60 MiB respectively.

| Paired average and matched OD, synthetic uint16 | Frame requests | Peak traced MiB | Median ms |
|---|---:|---:|---:|
| 256 pairs, 640 × 32 | 1,213 → 701 | 2.88 → 1.45 | 231.08 → 233.14 |
| 20 pairs, 640 × 508 | 91 → 51 | 23.44 → 21.77 | 256.80 → 247.38 |

These paired calculations used a fresh copy of each requested in-memory frame, five alternating timing trials and three independent `tracemalloc` trials. The timing includes conversion of results to bytes. It excludes file I/O and DAT formatting. Peak figures exclude fixtures, native caches and other processes. The short-row case showed no CPU speedup.

Baseline comparisons matched 576 brightness-matching cases and 48 binned-correction cases, including rejected inputs. Twelve DAT files and their treatment provenance matched for masked paired and separate recordings across uint16, float32 and float64. After 32 repeated paired calculations, no returned maps remained reachable through the 64 weak references, and the H5 file handle count returned to zero.

The offline suites passed 2,755 main tests in 378.25 s and 459 additional Web tests in 106.97 s. The main suite now includes 21 more cases. The existing pytest isolation and XP receiver warnings remain. These validation times include unrelated tests and other host activity. No production service or hardware state changed.

## Hamamatsu acquisition files and detector means · 30 December 2026

The comparison starts at `54ccfcd20`. During conversion the previous VD2 worker wrote a private H5, verified its contents, then copied the entire file into the destination directory. The worker now verifies a temporary sibling and publishes that file directly. It still compares every converted map with an independent HIS read, checks both fingerprints, flushes the file and rejects replacement of an existing result. A competing writer's output must pass verification. Source retirement still requires a separate check after the manifest update.

| Local HIS comparison | Before | After |
|---|---:|---:|
| Complete H5 size, bytes | 9,249,340 | 6,390,494 |
| Median conversion and verification time, ms | 951.9 | 652.6 |
| Opens per 32-frame scan with a warm header | 32 | 1 |
| Median scan time, ms | 6.43 | 1.67 |
| Readers still reachable after discarding 32 readers | 32 | 0 |
| Traced allocations remaining after collection, MiB | 8.213 | 0.003 |

The local conversion used 12 synthetic signed 16-bit frames of 640 × 508 pixels, with counts from 10 to 2,999. Three trials per version produced identical raw values and metadata. The new converter reuses the input buffer and shuffles bytes before gzip level 4. Both versions use float64 detector storage and one frame per chunk in the acquisition dimension. Eliminating the publication copy saves one full read and one full write of the completed container. File sizes and application requests do not measure physical disk traffic.

The scan used seven trials per version on 32 synthetic 256 × 128 frames. The retention check averaged the same input with 32 separate readers, then dropped the readers and results before garbage collection. An opener can now retain one private mean up to 8 MiB. File identity, size and timestamps determine reuse. Callers receive independent, writable maps. Tests cover same-size replacements, progress callbacks, truncation, signed pixel formats, the legacy mean offset and the final duplicated frame for odd-length pair iteration.

The archive check used the first four signal frames and nine Bruit frames from each of four air runs in `E:/DATA_VD2/20261222_Air_WS10_gratings`. Repacking these 52 maps in memory with the two HIS compression settings changed the raw dataset payload from 23,261,574 to 17,183,683 bytes (−26.1%). Pixel values and grouped means matched. The originals were opened read-only. This comparison excludes metadata and does not change the live paired writer.

| Reduction on 13 synthetic 640 × 508 float64 frames | Peak traced MiB | Median ms |
|---|---:|---:|
| Bruit and recovery, groups of four | 14.95 → 6.46 | 120.11 → 123.93 |
| Fluorescence, groups of eight | 24.87 → 7.01 | 115.40 → 116.74 |

Each reduction used three alternating timing trials and three allocation trials on an in-memory H5 with shuffled, gzip-compressed 1 × 128 × 128 chunks. The reduction reads complete rows of chunks within each group. This preserves summation order at each pixel and avoids splitting a chunk between row reads. The 2 MiB target applies to the input strip. One chunk row can exceed it. Contiguous sequences keep reads up to 16 MiB together. The small increase in median time accompanied the reduction in peak temporary allocations. These measurements exclude native caches and process RSS.

Across 45 synthetic HIS sequences, the updated and baseline readers agreed on single maps, sequential and paired frames, averages, axes, writability and timestamps. The comparison covered signed 8-, 16- and 32-bit pixels, three geometries and five frame counts. The offline suites passed 2,796 main tests in 290.25 s and 459 additional Web tests in 69.85 s. The main suite now includes 41 additional cases. The existing pytest isolation and XP receiver warnings remain. No production service, site configuration or hardware state changed.

## VD2 automatic OD and fluorescence exports · 30 December 2026

Compared with `93e5786b4`, the four automatic paired outputs share camera reads. The ordinary average includes all selected frames. The matched spectral sum searches the same ±20-pair window by brightness. The two binned modes use only complete consecutive pairs and the recorded phase labels. A bad photodiode trace can fail its own output while leaving the other three available.

The scan retains up to 21 pending pairs of reduced BASE spectra. If these spectra would exceed 8 MiB, the binned modes use a separate pass. The independent raw BASE cache still holds at most eight frames and 8 MiB of detector pixels. A cache miss can reread a matched frame. Matched sums use strips of up to 32,768 pixels or one full row, whichever is larger. Both sums use the same finite-pixel mask.

| Four-output calculation | Baseline | Updated |
|---|---:|---:|
| Reads of camera frames, four archived excerpts | 128 | 64 |
| Reads of camera frames, 44 synthetic pairs | 208 | 120 |
| Reads of camera frames, same series with exclusions | 148 | 96 |
| Median peak traced allocations, 44 pairs, MiB | 24.24 | 20.48 |
| Median calculation and comparison time, 44 pairs, ms | 528.94 | 432.21 |

Each archived excerpt contained the first 16 camera frames and corresponding scope traces from one recording in `E:/DATA_VD2/20261222_Air_WS10_gratings`. In-memory replays matched the baseline on all 16 maps, axes, map counts, references and DAT text digests. Source sizes and modification times were unchanged. No H5 file handle remained open after replay. Another 576 synthetic spectral comparisons matched on output bytes or rejection, including ties, masks, reversed columns and nonfinite pixels.

The 44-pair fixture used 640 × 508 uint16 frames, 10,002 samples per scope channel per flash and reference slices `2:30` in time and `208:329` in wavelength. Three alternating timing trials and three allocation trials per version ran on an in-memory H5. Timings include hashing result arrays and exclude DAT formatting. Traced allocations exclude the fixture, untracked native caches and process RSS. Frame reads count application requests. Physical disk traffic depends on compression and caching.

### DAT publication

Private detector results stream through 128 KiB numeric blocks with room for at least one row. Resuming a single missing automatic mode skips the interactive preview. Interactive saves still take a snapshot under the session lock. A local automatic OD export that loses a filename race tries the next numbered name with the same staged bytes. SMB retains its existing publication policy.

On a synthetic 640 × 508 fluorescence map, both versions produced the same 6,576,542-byte DAT. Peak traced allocations for a fresh export fell from 8.16 to 3.42 MiB in one run per version. A retry verified the existing rows against the H5 result and avoided writing another 6,576,542-byte temporary file. The retry still reads the existing DAT. Tests cover altered values, trailing or missing rows, nonfinite results and concurrent publication.

| OD formatting to a digest sink | Median peak traced MiB | Median ms |
|---|---:|---:|
| 640 × 508, `%.4f` | 2.524 → 0.259 | 109.69 → 98.95 |
| 40 × 508, `%.12g` | 0.205 → 0.166 | 10.04 → 9.58 |

Each format used 19 alternating timing trials and three allocation trials per version during the offline suite. The smaller map initially took 1.49 ms longer in a three-trial run. On repeating with the same input, its interquartile ranges overlapped (8.95–11.48 and 8.55–11.71 ms), so the small-map timing difference is inconclusive. Both text digests matched. Formatting measurements exclude filesystem writes and flushes.

The offline suites passed 2,819 main tests in 218.46 s and 459 additional Web tests in 50.88 s. The main suite now covers 23 additional cases. The existing pytest assertion-rewrite warning appeared in both suites and four legacy XP receiver warnings concerned `datetime.utcnow()`. No service was restarted and no hardware commands were issued.

## Detector conversion and selection exports · 30 December 2026

Compared with `b9e791ad4`, the H5 converter opens its source once instead of four times. It reads axes, selection and camera data from that handle, closes it before replacement and checks the source revision before publishing. Previously a VD2 copy could retain the original hashes after casting the detector data to float64. None of the 12 hashes in the synthetic conversion below matched the copied bytes. The new converter checks all 12 against the source, including excluded frames, and preserves the original type, byte order and layout. All 12 hashes matched after reopening. An in-place request on an already canonical file still returns immediately without scanning its pixels.

SAM and conversion use the same copy routine. Each job reuses a native frame buffer and reads up to 1,024 digests per block. Legacy H5 maps still use float64 output. HDF5 converts integer counts of up to 32 bits exactly, and other casts follow NumPy in chunk-aligned strips. Square maps keep the time-first storage convention across round trips. DAT conversion borrows the read-only numeric table, even when it exceeds the reader cache.

| Conversion of 12 synthetic 640 × 508 uint16 frames | Baseline | Updated |
|---|---:|---:|
| Legacy H5 file, bytes | 9,617,850 | 6,326,830 |
| Legacy H5 peak traced allocations, MiB | 3.142 | 0.668 |
| H5 with frame digests, bytes | 9,618,618 | 5,964,438 |
| H5 with frame digests peak traced allocations, MiB | 3.145 | 0.668 |

The fixture used seed 42, counts from 10 to 2,999, shuffled gzip level 4 and 1 × 128 × 128 input chunks. Each allocation result covers one conversion and excludes the fixture, untracked native allocations and process RSS. All decoded counts matched in both versions. Tests also cover a 1,025-frame big-endian sequence, cancellation, altered source revision, mismatched dimensions, invalid selection length and corrupt digests. Failed conversions retained the previous destination.

The first four frames of each of the four air recordings in `E:/DATA_VD2/20261222_Air_WS10_gratings` were converted from temporary excerpts with original axes, phase labels and mean Bruit. These legacy recordings have no frame hashes. Stored raw dataset bytes across the four converted excerpts fell from 9,536,461 to 6,374,262. Ordinary and brightness-matched OD maps matched the inputs byte for byte in all eight comparisons. The read-only originals retained their sizes and modification times. No H5 handle remained open after replay.

### Kinetics and spectra

The Web preview and both exports share the selected frame when its revision is stable. A preview followed by both exports on a completed local H5 used one open and one frame read instead of five opens and three frame reads. Both output files matched the baseline. The counters measure application requests. Physical disk traffic also depends on the filesystem cache. Selecting a calculated OD result exports that session's map. An unavailable OD result now blocks the export to prevent a silent fallback to a raw file. Text publication stages the complete output before replacing an earlier result.

Range lookup searches a monotonic axis in either direction and returns offsets in the original detector order. Endpoints are included. Empty intervals are skipped and an all-empty request fails without replacing a previous result. For example, 570 ± 12 nm on [390, 520, 535, 620, 680] nm has no sample. Previously the next bin at 620 nm could be selected. Nonfinite or nonmonotonic search axes are rejected.

On 128 wavelength ranges of a synthetic 640 × 508 float64 map, median calculation time fell from 11.62 to 4.54 ms over seven alternating trials. Median peak traced allocations fell from 2.079 to 1.102 MiB over three trials. Both measurements exclude reading, text formatting and publication. On 2,343 populated intervals across nonuniform ascending axes, values and range metadata matched the baseline exactly. Reversing both the axis and its pixels preserved values within absolute and relative tolerances of 1e-14.

### Windows process I/O and cleanup

An independent run compared `psutil.Process().io_counters()` before and after each operation in a separate Python process. The local input used the same 12 synthetic frames as above, wavelengths from 350 to 760 nm, delays from −0.2 to 1.3 and no frame hashes. The selection workload previewed frame index 2, then exported kinetics for `400 5; 550 4; 625 1` and spectra for `0.1 0.03; 0.4 0.08` in the same session. Each version had a warm-up followed by three trials with a session reset before each. All three returned identical counts within a version. Conversion was measured once per version.

| Operation | Baseline bytes read | Updated bytes read | Baseline bytes written | Updated bytes written |
|---|---:|---:|---:|---:|
| Legacy H5 conversion | 6,113,853 | 6,093,370 | 9,616,802 | 6,326,998 |
| Preview and two exports | 1,597,497 | 527,683 | 45,936 | 45,936 |

The Windows counters include cached I/O. They measure bytes requested by the process. The storage device can see different traffic.

Resetting 10,000 distinct job IDs previously retained 10,000 empty runtime entries and 5.14 MiB of traced allocations after collection. Reset now removes the entry, and the same loop retained zero entries. A separate replay of 32 preview, export and reset cycles read one frame per cycle. The final state contained no runtime entries, cached selections, open H5 handles or temporary exports. The regression test keeps an independent viewer active while repeatedly resetting finished jobs.

The final offline run passed 2,865 main tests in 223.34 s and 459 additional Web tests in 51.11 s. The main suite now includes 46 additional cases. The existing assertion-rewrite warning appeared in both suites, with four further warnings about the legacy XP receivers' use of `datetime.utcnow()`. Tests used no instrument commands. No production service or site configuration changed.

## VD2 detector pairs and HIS backgrounds · 30 December 2026

Compared with `65d7f9df6`, Web OD reads each H5 input through one handle from axis inspection to the last frame. An H5 detector shape must match the calibrated axes in either orientation. Previously a single row could be broadcast across four wavelengths, yielding four identical OD rows despite a warning. A regression test rejects that file before reading any detector pixels.

Averaging ABS and BASE separately now visits selected frames in acquisition order. It retains incomplete pairs and preserves the accumulation order within each phase. Per-pair OD still uses only complete pairs. Adjacent frames in one HDF5 chunk can share a read if their combined raw size is at most 2 MiB. The recorded beam labels determine which is ABS. Two reusable logarithm buffers hold at most 32,768 pixels each, or one row if wider. The H5 pixel counts use the smallest unsigned type that can hold the pair count. HIS streams retain 64-bit counts.

### Read volume and memory

The first 24 frames of `Air_G1_400nm_1000.h5` were copied to a temporary file with the original uncompressed layout, one 640 × 508 uint16 frame per chunk. Two runs used seven and nine timed calls per version. Each run alternated baseline and updated code after one warm-up per version. Separate calls measured peak allocations with `tracemalloc`. The table excludes the input fixture, untracked native allocations and process working set. Concurrent offline tests can affect timings.

| Calculation | Baseline median, ms | Updated median, ms | Baseline peak, MiB | Updated peak, MiB |
|---|---:|---:|---:|---:|
| Average phases before OD, run 1 | 51.22 | 54.32 | 12.43 | 10.32 |
| Average phases before OD, run 2 | 43.30 | 40.43 | 12.43 | 10.32 |
| Average per-pair OD, run 1 | 193.52 | 135.53 | 18.72 | 7.16 |
| Average per-pair OD, run 2 | 198.13 | 148.48 | 18.72 | 7.16 |

The per-pair calculation took 25–30% less time and used 62% less traced peak memory. Timing for phase averages changed direction between runs. Read volume was nearly identical at 18,236,616 and 18,232,904 bytes. All four archived captures store each frame in its own uncompressed chunk.

A separate synthetic fixture held 24 uint16 frames of the same dimensions, with shuffle and gzip level 4 in chunks of 2 × 128 × 128. Windows process reads fell from 26,754,378 to 14,697,721 bytes in both modes because two frames could share a decompression pass. The 45% reduction depends on this layout. Windows counts cached reads, so physical disk traffic remains unknown.

For 12 simulated HIS pairs supplied as transposed int16 arrays from memory, traced peaks fell from 26.36 to 6.08 MiB for per-pair OD and from 22.70 to 9.93 MiB for phase averages. This isolates the reduction step from HIS file decoding.

### Background identity and verification

In a synthetic HIS session, replacing the H5 background with another file of identical size and modification time previously left OD at 0.301030 while a fresh session gave 0.477121. Both now give 0.477121. Reuse requires the same path, file revision and frame selection. Explicit refresh discards the cached map. Active files and external or virtual detector data bypass retention. The cache keeps up to four sessions and 32 MiB of accounted arrays. A reset during a read prevents publication.

Eight simultaneous calculations in one session read the four background frames once in total. After 61 sessions the cache held four entries accounting for 10,440,576 bytes. Reset left no entries, runtimes or open H5 files.

- The first eight pairs from each of the four air captures in `E:/DATA_VD2/20261222_Air_WS10_gratings` gave 16 byte-identical OD maps across the baseline and updated Web and standalone readers. This covers phase averages, per-pair averages and the two matched spectral modes. Source files were opened read-only and their revision stamps stayed unchanged.
- Sixty generated recordings produced 480 matching Web results and 240 matching standalone results across three dtypes, two orientations, varying chunk depth, reversed phase labels, invalid pixels and exclusions. Another 216 comparisons with separate H5 backgrounds matched byte for byte. H5 opens across these 216 calculations fell from 1,260 to 540. Both comparisons ended with zero open H5 files.

The offline suites passed 2,919 main tests in 238.57 s and 459 additional Web tests in 56.90 s. This adds 54 main cases. The same two assertion-rewrite warnings and four legacy XP timestamp warnings remain. No production service, instrument or site configuration changed.

## Next reviewable changes

Follow dependency order within a row. Work on unrelated rows can proceed independently. Each change should leave the old entry point callable, include its offline regression case and fit in one revertible commit.

| Priority | Start here | Boundary and acceptance test |
|---|---|---|
| 1 | Image memory during real acquisition | Compare working set and private bytes across repeated Live, Stop, hidden-tab and reconnect cycles. Check Web, browser, DCAM and XP separately with matched frame rates, image sizes and viewer counts. |
| 1 | PS90 startup and serial polling | Verify early status requests after Web and the aggregator restart. Confirm PENDING during the next PS90 IP startup. Compare per-server pre-init times and exported identity after normal service restarts. Measure bridge and Stop latency during a stalled read. Agree on the maximum powered duration and lost-feedback policy before changing motor power behavior. |
| 1 | VD2 project history | Review proposed entries on local project copies. Check for older writers and review crash consistency across H5 and manifest updates before adding an import command. Keep network files out of automatic recovery until remote identity and rename behavior are verified. |
| 1 | `DS_VD2.py`, `pump_probe_vd2_api.py` | Compare burst phase, persisted gain and command order through disconnects. Check multi-viewer delays on an idle system after the offline polling comparisons. |
| 1 | LaserPointing and Standa | Obtain representative archived pointing images. Compare motion decisions, convergence, restore and stop timing against the simulated sequences before changing search thresholds. |
| 2 | `utilities/dataio`, `treatment_cleaning.py` (895), `spectrokinetic_transformers.py` (1,543), `skana` | Separate format adapters, mask creation, calibration and numerical kernels. Compare Web, batch and desktop outputs on identical arrays. Test missing pulses, invalid pixels, reversed axes and nonuniform times. Stitching now normalizes descending axes. Check other interpolation entry points independently. |
| 2 | `elyse_supervision_service.py` (1,161), `Supervision`, `legacy/xp_acq_control` | Separate telemetry decoding from command planning and execution. Replay stale ACK, missing phase readback, duplicate requests and reconnects. Assert that lost acknowledgement never causes blind command replay. |
| 2 | `pump_probe_v0_scanplan.py`, V0 controller and file routes, VD2 measurement protocol | Share path validation and manifest I/O only where schemas match. Keep roots, sample selection, units and control state independent. Open an archived sample while a simulated scan continues. Verify stop and restart at the correct point. |
| 2 | `TopSection.js` (934), `PumpProbeVD2.renderVd2Acquisition.js` (909), `ITestPSUClient`, V0, Data Treatment and CSS | Measure the first plot after route loading. Check keyboard, wheel, ROI selection, themes, tab changes and polling cleanup in the browser. Track the 401,760-byte initial gzip entry separately from the Plotly chunk and confirm that navigation sends no device command. |
| 3 | `main_app/ui`, `gui`, `Treatment`, `legacy/main_ctrl.py` | Separate client discovery, tab construction and shutdown. Load desktop dependencies only when needed. Test Qt offscreen, receiver cleanup, close during startup, and existing launcher imports. |
| 3 | `add_ds_AVANTES_CCD.py` (4,220), both Avantes viewers, `Gamma-spectrometer` | Inventory calibration literals separately from executable logic. Compare device registration payloads and spectra before sharing readers. Retain instrument-specific configuration and both entry points. |
| 3 | `tools`, `scripts`, `bin`, launchers, firmware and historical assets | Classify deployed, diagnostic, generated and archived files. Retain paths used by Starter, scheduled tasks and external PCs. Test packaging from a clean checkout. Archive only after confirming the deployed references. Exclude bundled libraries and generated UI from manual rewrites. |

## Offline verification

Run from the repository root in the project environment. The two pytest argument files below cover independent selections. Both exclude live hardware and operator tests.

```powershell
$env:QT_QPA_PLATFORM = 'offscreen'
$env:OPENBLAS_NUM_THREADS = '1'
python -m pytest -q --deny-network '@docs/refactoring/everest-master.pytest-args'
python -m pytest -q --deny-network '@docs/refactoring/everest-web-extra.pytest-args'
python scripts/refactor/check_tango_declarations.py --base dd645db7e DeviceServers/cameras/andor/DS_ANDOR_CCD.py DeviceServers/control/laser_pointing/DS_LaserPointing.py DeviceServers/experiments/DS_VD2.py
python scripts/refactor/check_tango_declarations.py --base ca9126cd1 DeviceServers/experiments/DS_VD2.py DeviceServers/control/laser_pointing/DS_LaserPointing.py DeviceServers/motion/owis/DS_OWIS_Aggregator.py DeviceServers/motion/owis/DS_OWIS_PS90.py
git diff --check dd645db7e HEAD
```

Run frontend checks from `web/frontend` with dependencies installed. Build in a temporary directory to keep the deployed web files unchanged.

```powershell
$env:CI = 'true'
npm.cmd test -- --watchAll=false --runInBand --silent
Remove-Item Env:CI
$env:BUILD_PATH = Join-Path $env:TEMP ('pyconlyse-build-' + [Guid]::NewGuid().ToString('N'))
$env:GENERATE_SOURCEMAP = 'false'
npm.cmd run build
```

The PS90 declaration check reports the added lifecycle override described in the fifth pass. The declaration comparison parses top-level `DS_` classes, bases, decorators, method signatures and assignments. It does not evaluate inherited or dynamic Tango behavior. Use the fake-camera and lifecycle suites for runtime behavior. Set `--base` to the last reviewed revision for subsequent work.

### Evidence for this pass

- The offline comparisons against `dd645db7e` used 50 generated pairs of DAT maps with unequal wavelength grids, both header orientations and signed pixel shifts. All stitch and preview results matched, including NumPy array bytes. A separate 500-step synthetic replay returned identical pointing statistics, direction order and step limits.
- On Everest, four archived air runs (`G1`, `G2_before`, `G3` and `G2_after`) were read from `E:/DATA_VD2/20261222_Air_WS10_gratings`. Each replay used 500 pairs. Both `paired_spectral` and `photodiode_2d` ran with temporary DAT output. The largest absolute deviation from the stored reference arrays for G1, G3 and G2_after was 1.73 × 10⁻⁸ mOD. G2_before was training data. This comparison checks reproducibility. Physical accuracy requires independent validation.
- The offline Python selection passed 1,122 tests on Windows with Python 3.12.14 and pytest 8.4.2. The two changed Tango servers retained their class declarations against the baseline.
- The frontend selection passed 431 tests in 38 suites. The optimized build completed with warnings, including React hook dependencies and bundle size. Production assets stayed in place.

### Second pass verification

- The expanded selection passed 1,330 tests in 92.90 s on Windows. The run reported one pytest warning about assertion rewriting for the already loaded isolation plugin. Six tests terminate the synthetic writer process at a flush boundary. The paired publication tests cover two concurrent writers, an existing sidecar, an unrelated temporary file and an injected flush error.
- Temporary copies of each of the four air captures above retained 41 camera frames and 40 matching WaveSurfer traces. Recovery in legacy mode produced 20 pairs per copy. The largest absolute deviation in the mean OD map from a separate calculation using the first 40 original frames was 2.03 × 10⁻¹⁶ OD. For the same frame selection, spectral and 2D photodiode correction reproduced the original corrected arrays and wavelength axes exactly. The archived files were opened read-only.
- Against `919f7b67b`, a comparison over 3,600 DG645 input combinations reproduced output, errors and query order. Seeded synthetic checks reproduced all 300 aperture summaries and 200 centering verification results. Both Tango declaration sets were unchanged. Hardware, timing under load, and physical alignment remain untested in this pass.

### Third pass verification

- On Windows, the main offline selection passed 1,476 tests in 121.52 s. The separate Web selection passed 378 tests in 45.19 s. Each run reported one pytest warning. Six Alignment tests had also failed on the baseline. Their fixtures now accept the existing Live arguments and verify that a second viewer gets a waiting response, then the cached frame or error on its next poll. All 53 Alignment tests passed against both versions.
- The crash tests use an isolated SQLite database and synthetic DAT. One case kills the writer after DAT replacement, then interrupts recovery twice, first after the folder manifest and then just before the terminal SQLite commit. The next restart preserves the DAT and both manifest receipts byte for byte. A separate Windows spawn test confirms that importing the API in a conversion worker leaves a running job unchanged.
- Against `9351acc25`, 31 VD2 routes produced the same arguments or exceptions in 2,201 comparisons, including 813 rejections. All 320 status payloads or errors matched. Each baseline status read issued one `GetState`. The expanded camera suite also passed all 29 cases against the original coordinator.
- The scheduler comparison matched 800 synthetic LaserPointing traces across five modes, with simulated hardware callbacks. Four additional tests stop the worker at publication and exercise both operator commands on converged and nonconverged results. All four reproduced the previous race before the guard was added. These tests do not establish physical stop latency.
- The Tango declaration comparison against `9351acc25` found no changes in `DS_VD2.py` or `DS_LaserPointing.py`.

### Fourth pass verification

- The final Windows run passed 1,753 tests in 177.53 s in the main selection and 378 tests in 49.13 s in the separate Web selection. Both used Python 3.12.14, pytest 8.4.2 and `--deny-network`. Each reported one warning.
- The metadata comparison matched all 40 V0 documents in 20 parent and child pairs. The plans included descending, repeated and nonuniform delays and signed zero. All 20 completed children rejected a second continuation.
- All 48 VD2 terminal documents matched the live JSON builder across both first-frame phases, both naming modes, fixed and precision stops, even and odd lengths and optional WaveSurfer recording. This comparison isolated Bruit lookup. Separate filesystem tests used a real temporary Bruit H5 and compared direct acquisition and recovery at simulated 1, 5 and 50 µs sweeps.
- On 120 synthetic pointing cases, 206 results and 34 rejections agreed with the baseline across the two analyses, excluding elapsed time. The cross-device failure test submitted one move, then injected three failed reads while the cached value equalled the target. It observed one stop and three fresh positions at 7.5 instead of accepting the cached 42.0. No second move was submitted.
- The declaration checks against `ca9126cd1` covered `DS_VD2.py`, `DS_LaserPointing.py`, `DS_OWIS_PS90.py` and `DS_OWIS_Aggregator.py`. The two inherited read permission changes are described above. No services were restarted or hardware accessed.

### Fifth pass verification

- The main run includes `tests/web/test_vd2_plan_reference.py` from the intervening calibration commit. On Windows with Python 3.12.14 and `--deny-network`, 1,923 tests passed and seven produced expected failures in 152.44 s. The separate Web selection passed 378 tests in 45.66 s. Each run reported one warning.
- At the fifth pass, seven strict expected failures reproduced PS90 protocol ambiguities on a simulated socket. Two cases involved serial zero and five involved missing count evidence around `PGO`. The sixth pass converted all seven into passing regressions.
- Comparing declarations to `40cffa8d8` flags one new Python override, `DS_OWIS_PS90.delete_device(self)`. It retires followers and delegates to the inherited lifecycle method. No new Tango command or attribute appears in the diff. The modified PS90 files parse with the Python 3.9 grammar. Runtime checks used Python 3.12 only.
- Across 600 generated cases, both preview and SAM results or exceptions matched the baseline. Twenty-four synthetic H5 series also reproduced the desktop traces and mean surfaces. This comparison excludes the separate desktop filtering rule. Independent checks reproduced 1,702 map traces and 542 VD2 HTTP response bodies across JSON, PNG and binary requests. Four synthetic viewers received 1,200 distinct status responses with 1,200 underlying reads.
- The project comparison matched 640 generated inspection results and 3,648 access callbacks. On the four air captures in `E:/DATA_VD2/20261222_Air_WS10_gratings`, the integrated and baseline readers returned the same project JSON and the same 12 access checks in order. All four entries were ready. The 3,000 pairs, four Bruit files and project manifest totaled 4,189,968,315 bytes. The archive was read-only. This checks project inspection. The legacy recordings predate the current recovery evidence.
- Concurrent tests published two jobs through 16 requests without duplicate entries. During a DAT hash the paired writer could publish, and replacing the DAT with a different file of the same size blocked its receipt. No instrument, production service or site configuration was changed.

## Release and rollback

1. Record the previous revision, configuration versions and test results. Confirm a clean target checkout. Keep private site configuration outside the change.
2. Review one layer at a time. Preserve independent commits for data fixes. If results differ, stop the promotion and isolate the first failing commit with the same fixtures.
3. Deploy the reviewed revision only during an agreed idle window. Verify each affected device separately with the operator. A source update alone does not restart Web, Tango or desktop clients.
4. Revert the affected commit and its dependents in reverse order if necessary. Preserve recorded files, manifests and SQLite history. Reverting the DG645 evidence commit would remove the tracked JSON files, so retain the local copies before reverting it.
