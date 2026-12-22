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

## Next reviewable changes

Follow dependency order within a row. Work on unrelated rows can proceed independently. Each change should leave the old entry point callable, include its offline regression case and fit in one revertible commit.

| Priority | Start here | Boundary and acceptance test |
|---|---|---|
| 1 | `treatment_queue_store.py`, `treatment_state_repository.py`, `treatment_api_queue_execution.py` | Separate scheduling from result publication. Inject a process exit between writing DAT, recording its receipt and publishing the manifest. Reopen SQLite and reconcile the existing file before retry. Preserve ordered folder jobs and independent sample concurrency. |
| 1 | `vd2_paired_storage.py`, `vd2_paired_export.py`, V0 recording and resume | Extend the process-exit matrix to finalization and manifest publication. Verify missing or stale JSON can be reconciled against the H5 without replacing a newer result. |
| 1 | `DS_VD2.py`, `vd2_coordinator_api.py` (982), `pump_probe_vd2_api.py` (898) | Extend coordinator and HTTP regression tests. Replay Prepare, Live, paired capture, cancellation and disconnects. Assert command order, persisted gain, burst phase, optional scope timeout, and no writes on status reads. Keep device interlocks with their owners. |
| 1 | `DS_LaserPointing.py` and OWIS / Standa motion | Separate worker scheduling from device ownership. Replay image sequences, missing readbacks, lock conflicts and cancellation. Compare decisions, limits and stop confirmation. Keep one owner for motion and recovery. |
| 2 | `utilities/dataio`, `treatment_cleaning.py` (895), `spectrokinetic_transformers.py` (1,543), `skana` | Separate format adapters, mask creation, calibration and numerical kernels. Compare Web, batch and desktop outputs on identical arrays. Test missing pulses, invalid pixels, reversed axes and nonuniform times. DAT accepts descending wavelengths while interpolation expects ascending input. Decide the intended behavior in a dedicated scientific change. |
| 2 | `elyse_supervision_service.py` (1,161), `Supervision`, `legacy/xp_acq_control` | Separate telemetry decoding from command planning and execution. Replay stale ACK, missing phase readback, duplicate requests and reconnects. Assert that lost acknowledgement never causes blind command replay. |
| 2 | `pump_probe_v0_scanplan.py`, V0 controller and file routes, VD2 measurement protocol | Share path validation and manifest I/O only where schemas match. Keep roots, sample selection, units and control state independent. Open an archived sample while a simulated scan continues. Verify stop and restart at the correct point. |
| 2 | `TopSection.js` (934), `PumpProbeVD2.renderVd2Acquisition.js` (909), `ITestPSUClient`, V0, Data Treatment and CSS | Split by screen and user action. Load heavy plots and analysis views on demand. Check keyboard, wheel, ROI selection, themes, tab changes and polling cleanup. Compare initial JS size with the 1.83 MB compressed build and verify that switching tabs sends no device command. |
| 3 | `main_app/ui`, `gui`, `Treatment`, `legacy/main_ctrl.py` | Separate client discovery, tab construction and shutdown. Load desktop dependencies only when needed. Test Qt offscreen, receiver cleanup, close during startup, and existing launcher imports. |
| 3 | `add_ds_AVANTES_CCD.py` (4,220), both Avantes viewers, `Gamma-spectrometer` | Inventory calibration literals separately from executable logic. Compare device registration payloads and spectra before sharing readers. Retain instrument-specific configuration and both entry points. |
| 3 | `tools`, `scripts`, `bin`, launchers, firmware and historical assets | Classify deployed, diagnostic, generated and archived files. Retain paths used by Starter, scheduled tasks and external PCs. Test packaging from a clean checkout. Archive only after confirming the deployed references. Exclude bundled libraries and generated UI from manual rewrites. |

## Offline verification

Run from the repository root in the project environment. The pytest argument file lists this pass's scope. It excludes live hardware and operator tests.

```powershell
$env:QT_QPA_PLATFORM = 'offscreen'
$env:OPENBLAS_NUM_THREADS = '1'
python -m pytest -q --deny-network '@docs/refactoring/everest-master.pytest-args'
python scripts/refactor/check_tango_declarations.py --base dd645db7e DeviceServers/cameras/andor/DS_ANDOR_CCD.py DeviceServers/control/laser_pointing/DS_LaserPointing.py DeviceServers/experiments/DS_VD2.py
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

## Release and rollback

1. Record the previous revision, configuration versions and test results. Confirm a clean target checkout. Keep private site configuration outside the change.
2. Review one layer at a time. Preserve independent commits for data fixes. If results differ, stop the promotion and isolate the first failing commit with the same fixtures.
3. Deploy the reviewed revision only during an agreed idle window. Verify each affected device separately with the operator. A source update alone does not restart Web, Tango or desktop clients.
4. Revert the affected commit and its dependents in reverse order if necessary. Preserve recorded files, manifests and SQLite history. Reverting the DG645 evidence commit would remove the tracked JSON files, so retain the local copies before reverting it.
