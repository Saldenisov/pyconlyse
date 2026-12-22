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

## Reproducing failure boundaries

```powershell
python -m pytest -q --deny-network tests/web/test_interrupted_h5.py tests/web/test_trancon_tango_storage.py tests/web/test_vd2_paired_recovery.py tests/web/test_vd2_publication.py
```

The subprocess tests exit immediately after selected HDF5 flushes without closing the writer. Two cases span the V0 count update. Four cases interrupt VD2 after one through four camera frames, including a confirmed pair followed by another camera pair whose final trace has not arrived. These tests exercise process termination on a working filesystem. They do not simulate loss of power.
