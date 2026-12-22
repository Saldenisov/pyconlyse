# Recovering an interrupted H5 recording

First stop the writer and retain the original project directory, including the Bruit file. A successful HDF5 flush gives a boundary that an offline reader can check. A power loss, damaged HDF5 index, or unreadable file can prevent recovery. Never remove HDF5 locks or use repair tools on the only copy.

## V0 Tango scans

Use the existing Continue action and select the incomplete H5 or `.h5.partial`. Inspection and continuation both validate the scan plan, calibration, detector layout, Tango profile, continuous point and shot sequence, and original packet hashes. The Web controller still checks current equipment configuration and approval. The child run gets its own ID and records the parent ID. The parent stays read-only.

`frame_counts` is published after the original transport packet, six RAW spectra and OD have been flushed. On interruption the last packet can exist without its count. The new writer accepts exactly one extra, final transport record only in the absence of a terminal run status. The child excludes that record, keeps packets shared with other shots and rebuilds OD from the committed RAW prefix. An invalid committed record blocks continuation. Runs with every shot already present have no remaining point to continue.

Every new accepted record includes a SHA-256 digest of the six little-endian float32 spectra. `metadata/raw_hash_from` records the first shot index that requires a digest. Earlier shots in a legacy run retain their original packet evidence. Continuing that file does not create historical RAW digests retroactively.

## VD2 paired absorption

Use the project Python environment from the repository root. Start with a read-only inspection. In this example the source and output are siblings in the sample folder.

```powershell
python scripts/recover_vd2_paired.py 'E:\DATA_VD2\project\sample\signal.h5'
python scripts/recover_vd2_paired.py 'E:\DATA_VD2\project\sample\signal.h5' --output 'E:\DATA_VD2\project\sample\signal-recovered.h5'
```

Check `pairs_recorded`, `discarded_frames`, `waveforms` and `source_status`. An inspection creates no file. An output path must be new and in the original sample directory so the relative Bruit link remains valid. An existing output is never replaced.

- `metadata/committed_pairs` advances only after both camera frames, optional WaveSurfer matches and online pair accumulation. The frame counter may include an unclassified or unmatched tail. The source retains this evidence.
- Recovery checks the first-frame selection, alternating roles, sequence numbers, timestamps, axes, frame digests, calibration and reference metadata, voice note, and the linked Bruit file against its stored hash and mean. WaveSurfer recordings require synchronized C1 and C2 rows. Timing checks do not certify a usable optical signal or the physical presence of electrons.
- The copy retains the saved calibration, sample description and audio, RAW, camera timestamps, Bruit link, and associated waveforms. The saved first-frame selection determines the ABS/BASE order. Mean pair OD and valid-pixel counts are recomputed. The copy has status `stopped` and stop reason `recovered`. Its summary identifies the source. It does not update the project manifest, publish DAT files, regenerate corrected maps or start equipment. Recalculate spectral and photodiode results in Data Treatment.
- For older recordings without a pair counter or RAW digests, use `--legacy` only after confirming the old format. This mode requires equal camera dataset lengths and verifies the even prefix. It can discard one unpaired frame. Legacy data cannot establish that the last even pair reached the original online analysis. An ambiguous count or missing synchronized trace stops recovery.
- Completed, already recovered, fluorescence and independent 5 Hz sequences are outside this tool's scope. A subsequent acquisition starts a separate run with its own first-frame confirmation.

## H5 finished before the JSON was written

Use `recover_recording_metadata.py` only after the recording process has stopped. A terminal H5 can survive a process exit before the live writer publishes the per-run JSON. This tool opens the H5 read-only. Inspect first, then use `--publish` to create a missing file beside it.

```powershell
python scripts/recover_recording_metadata.py 'E:\DATA_VD2\project\sample\sample.h5'
python scripts/recover_recording_metadata.py 'E:\DATA_VD2\project\sample\sample.h5' --publish
```

| Report | Meaning |
|---|---|
| `current` | A matching document already exists. The command leaves it unchanged. |
| `missing` | The usual V0 `<run>.settings.json` or VD2 `<recording>.json` can be created. |
| `stale` | V0 settings still say `in_progress`. All original settings must match. Publication preserves that file and writes `<run>.recovered.settings.json` separately. |
| `created` | Publication succeeded. The report names the new file in `sidecar`. |

For **V0 Tango**, the terminal event, saved scan plan, settings, accepted packet mapping, RAW evidence, mean spectra and OD must agree. The check rebuilds the delay grid a settings reload would use, including regular scans with a null delay list. A terminal `.h5.partial` is eligible only if the corresponding final H5 is absent. The document records the actual filename. The tool leaves the H5 name unchanged. Earlier writers could timestamp the settings after closing the H5. A later valid finish timestamp alone does not require rewriting otherwise identical settings.

For **VD2 direct Tango**, use the original guided sample filename or `Absorption_Base-<job>.h5`. The tool requires a completed or operator-stopped recording with at least one committed pair. It checks capture metadata, calibration, camera sequence, RAW digests, Bruit and any WaveSurfer timing, then compares mean pair OD and valid counts with a replay. One final unpaired frame after operator stop is checked, including any associated trace. It contributes to the frame count only. Ordinary photodiode treatment still requires complete pairs. A precision target may have changed during acquisition. The terminal target must satisfy the same range check as the live request.

A conflict, missing dependency or mismatched replay stops publication. The command cannot recreate missing RAW, establish physical beam phase, reconstruct unrecorded settings or establish that a timestamp is correct. It neither edits the shared project manifest nor publishes DAT, restarts acquisition or contacts hardware. Preserve all originals when investigating a conflict.

## Compare local project history

```powershell
python scripts/recover_recording_metadata.py "<path-to-recording.h5>" --check-project
```

Use a complete local copy of the project with the original relative paths. The review runs the full recording checks, has no publication mode and cannot be combined with `--publish`. The top-level `state` still describes the JSON sidecar. Inspect `project_review` separately.

| Experiment | Project review | Meaning |
|---|---|---|
| VD2 | `current` | Exactly one paired entry matches the sample, job, H5 fingerprint and reconstructed metadata. |
| VD2 | `missing` | The report includes a `candidate` for operator review. No entry has been added. Only a verified existing JSON sidecar is included. |
| V0 | `settings_only` | The run ID and verified scan settings come from the H5. V0 stores individual settings documents. Its Real Zero manifest has a different purpose. |

VD2 requires the original sample folder, an existing project and the same completed Bruit artifact saved in the H5. A changed project, duplicate run, reused H5 path or differing evidence stops the review. An edited description can differ from the original acquisition JSON. The candidate uses the current H5 description and the embedded voice note metadata, without copying audio into the report. Repeat the check after any sidecar publication. A receipt written before the sidecar existed can differ from one rebuilt later. Preserve both sources and investigate any conflict.

The waveform check compares summary status and frame count with verified traces. It permits legacy mandatory captures with no optional report, and distinguishes an interrupted optional capture from a complete one. An unpaired final frame after an operator stop still requires its own evidence under mandatory capture.

## Reproducing failure boundaries

```powershell
python -m pytest -q --deny-network tests/web/test_interrupted_h5.py tests/web/test_trancon_tango_storage.py tests/web/test_vd2_paired_recovery.py tests/web/test_vd2_publication.py tests/web/test_recording_metadata_recovery.py tests/web/test_recording_project_review.py tests/web/test_vd2_waveform_evidence.py
```

The subprocess tests exit immediately after selected HDF5 flushes without closing the writer. Two cases span the V0 count update. Four cases interrupt VD2 after one through four camera frames, including a confirmed pair followed by another camera pair whose final trace has not arrived. Three additional cases interrupt finalization after the V0 terminal flush, after its rename, and after the paired VD2 H5 closes. These tests exercise process termination on a working filesystem. They do not simulate loss of power.
