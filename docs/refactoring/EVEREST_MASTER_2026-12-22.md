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
- The independent PS90 `follow_after_moving` power-off timer still compares cached positions when automatic power-off is enabled. Five equal comparisons can occur without a fresh read. Its power policy requires separate review and hardware verification.

## Next reviewable changes

Follow dependency order within a row. Work on unrelated rows can proceed independently. Each change should leave the old entry point callable, include its offline regression case and fit in one revertible commit.

| Priority | Start here | Boundary and acceptance test |
|---|---|---|
| 1 | `DS_OWIS_PS90.follow_after_moving` | Establish the required maximum powered duration and the expected response to lost position telemetry with the operator. Test frozen polling, real stationary samples, disconnect and reconnect before changing automatic power-off. |
| 1 | `vd2_project_manifest.py`, V0 project history | Verify how a run missing from shared history can be proposed for import. Preserve newer entries and detect conflicting job IDs. Cover concurrent publications. Keep network files out of automatic recovery until remote file identity and rename behavior have been verified. |
| 1 | `DS_VD2.py`, `pump_probe_vd2_api.py` | Profile status polling under multiple viewers and isolate remaining device coordination from route dispatch. Compare burst phase, persisted gain and command order through disconnects. |
| 1 | LaserPointing and Standa | Obtain representative archived pointing images. Compare motion decisions, convergence, restore and stop timing against the simulated sequences before changing search thresholds. |
| 2 | `utilities/dataio`, `treatment_cleaning.py` (895), `spectrokinetic_transformers.py` (1,543), `skana` | Separate format adapters, mask creation, calibration and numerical kernels. Compare Web, batch and desktop outputs on identical arrays. Test missing pulses, invalid pixels, reversed axes and nonuniform times. DAT accepts descending wavelengths while interpolation expects ascending input. Decide the intended behavior in a dedicated scientific change. |
| 2 | `elyse_supervision_service.py` (1,161), `Supervision`, `legacy/xp_acq_control` | Separate telemetry decoding from command planning and execution. Replay stale ACK, missing phase readback, duplicate requests and reconnects. Assert that lost acknowledgement never causes blind command replay. |
| 2 | `pump_probe_v0_scanplan.py`, V0 controller and file routes, VD2 measurement protocol | Share path validation and manifest I/O only where schemas match. Keep roots, sample selection, units and control state independent. Open an archived sample while a simulated scan continues. Verify stop and restart at the correct point. |
| 2 | `TopSection.js` (934), `PumpProbeVD2.renderVd2Acquisition.js` (909), `ITestPSUClient`, V0, Data Treatment and CSS | Split by screen and user action. Load heavy plots and analysis views on demand. Check keyboard, wheel, ROI selection, themes, tab changes and polling cleanup. Compare initial JS size with the 1.83 MB compressed build and verify that switching tabs sends no device command. |
| 3 | `main_app/ui`, `gui`, `Treatment`, `legacy/main_ctrl.py` | Separate client discovery, tab construction and shutdown. Load desktop dependencies only when needed. Test Qt offscreen, receiver cleanup, close during startup, and existing launcher imports. |
| 3 | `add_ds_AVANTES_CCD.py` (4,220), both Avantes viewers, `Gamma-spectrometer` | Inventory calibration literals separately from executable logic. Compare device registration payloads and spectra before sharing readers. Retain instrument-specific configuration and both entry points. |
| 3 | `tools`, `scripts`, `bin`, launchers, firmware and historical assets | Classify deployed, diagnostic, generated and archived files. Retain paths used by Starter, scheduled tasks and external PCs. Test packaging from a clean checkout. Archive only after confirming the deployed references. Exclude bundled libraries and generated UI from manual rewrites. |

## Offline verification

Run from the repository root in the project environment. The two pytest argument files cover independent selections. Both exclude live hardware and operator tests.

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
npm.cmd test -- --watchAll=false --runInBand --silent VD2 vd2 plotNavigation RoiProfiles
Remove-Item Env:CI
$env:BUILD_PATH = Join-Path $env:TEMP ('pyconlyse-build-' + [Guid]::NewGuid().ToString('N'))
$env:GENERATE_SOURCEMAP = 'false'
npm.cmd run build
```

The declaration comparison parses top-level `DS_` classes, bases, decorators, method signatures and assignments. It does not evaluate inherited or dynamic Tango behavior. Use the fake-camera and lifecycle suites for runtime behavior. Set `--base` to the last reviewed revision for subsequent work.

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

## Release and rollback

1. Record the previous revision, configuration versions and test results. Confirm a clean target checkout. Keep private site configuration outside the change.
2. Review one layer at a time. Preserve independent commits for data fixes. If results differ, stop the promotion and isolate the first failing commit with the same fixtures.
3. Deploy the reviewed revision only during an agreed idle window. Verify each affected device separately with the operator. A source update alone does not restart Web, Tango or desktop clients.
4. Revert the affected commit and its dependents in reverse order if necessary. Preserve recorded files, manifests and SQLite history. Reverting the DG645 evidence commit would remove the tracked JSON files, so retain the local copies before reverting it.
