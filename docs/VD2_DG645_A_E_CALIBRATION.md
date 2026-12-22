# VD2 DG645 timing calibration

## What the two delays determine

Both delays are referenced to T0. A sets the timing of the lamp trigger chain. E sets the EF trigger for the streak camera. At a fixed sweep and fixed B, C, and D, moving either A or E shifts the lamp front relative to the camera. The lamp image determines their relative alignment. An independent fiducial tied to electron arrival is needed to determine the camera time origin.

## Reference settings and observations

| Sweep | Existing E from T0, µs | Lamp observation at A = 2191.4 µs |
|---|---:|---|
| 50 µs | 2150.0 | First visible row 37. Detector saturated. |
| 20 µs | 2185.0 | First visible row 60. |
| 10 µs | 2197.0 | First visible row 160. |
| 5 µs | 2202.0 | Separate C sweep. A was varied with C. |
| 2 µs | 2205.4 | E calibration available. A to be checked. |
| 1 µs | 2206.5 | DG645 readback of this pair on 2026-12-01. Optical placement to be checked. |

At 50 µs, changing A from 2188.4 to 2191.4 µs moved the first visible lamp signal from row 8 to row 37 at fixed E. The resulting local response was 9.7 rows per µs. At 5 µs, 100-shot runs with C at 13 and 14 µs gave 1.9 and 2.0 rows RMS onset jitter, respectively. These observations guide the initial search. Fine steps use the time calibration and measured jitter for the current sweep.

## Session procedure

1. **Record the baseline.** Save the DG645 readbacks for A through F, their references, and the trigger source and rate. Record the sweep, camera time-axis calibration, ROI, gain, exposure, and optical attenuation. Begin with the existing external rising trigger at 5 Hz and II-Gain 0. The current lamp profile has B = 1.6 µs after A, C = 13.6 µs after A, and D = 1.6 µs after C. Keep these delays fixed during the A search.
2. **Determine E independently.** Use an electron-pulse pickup or a calibrated timing fiducial with a measured relation to electron arrival. Locate it on the calibrated streak time axis. Adjust E so the fiducial sits at the agreed time-zero position, with the required pre-trigger rows visible. Confirm the fiducial position and DG645 readback. For a sweep without a new fiducial measurement, retain the existing E in the table and record it as retained.
3. **Find A at fixed E.** Acquire dark frames using the same camera settings. On 50 µs, start near the earlier A of 2191.4 µs. For each candidate, verify A and E, collect six distinct frames, and measure the lamp front on a dark-subtracted intensity profile from a fixed wavelength band. Use detector counts for final comparison. Limit the search to candidates that show the front and usable illumination. The 50 µs acceptance criterion is a dark baseline over the first 30 rows. Reduce light level before comparing candidates if the detector saturates.
4. **Reduce the sweep.** Repeat the check at 20, 10, 5, 2, and 1 µs. Apply the E for each sweep first. Use the preceding A as the starting point and choose steps from the calibrated local row spacing. At each sweep, record the accepted front position and verify that the part of the trace used for measurement stays within the frame. Record A separately if the narrower sweep needs a different value. For 1 µs, use the stored 508-row calibration only when the camera ROI and binning match it.
5. **Validate and save.** Repeat the selected setting after testing neighbouring A values. Record 100 distinct shots at boundaries where jitter or intensity variation affects the choice. Save A, E, their references, the E fiducial or retained-calibration label, the median front position and jitter, integrated-intensity variation, and saturated-frame count. Use the confirmed 1 µs pair for M9, then recall it and read back A and E. Compare the other DG645 settings with the pre-save preset.

## Result record

| Sweep | E origin | A, µs | E, µs | Shots | Front median and RMS jitter | Full-scale pixels or saturated frames | Accepted |
|---|---|---:|---:|---:|---|---|---|
| 50 µs |  |  |  |  |  |  |  |
| 20 µs |  |  |  |  |  |  |  |
| 10 µs |  |  |  |  |  |  |  |
| 5 µs |  |  |  |  |  |  |  |
| 2 µs |  |  |  |  |  |  |  |
| 1 µs |  |  |  |  |  |  |  |

## Evidence

- [Existing E table and 2026-11-25 checks](../web/pump_probe/config/vd2_streak_dg645_recall9.json)
- [1 µs streak time axis and camera geometry](../web/pump_probe/config/vd2_dcam_time_axis_1us.json)
