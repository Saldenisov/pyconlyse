"""Read-only historical RAW checks. No hardware access or profile activation."""

from datetime import datetime, timezone
import argparse
import hashlib
import json
from pathlib import Path
import sys

import numpy as np

ROOT = next(p for p in Path(__file__).resolve().parents if (p / "web/backend/pump_probe_v0_dataset.py").is_file())
sys.path.insert(0, str(ROOT / "web/backend"))
sys.path.insert(0, str(ROOT))

from pump_probe_v0_commissioning import _i32_interval
from pump_probe_v0_dataset import read_dataset
from pump_probe_v0_processing import TRANCON_GROUPS, trancon_shot_od


def sha(data):
    return hashlib.sha256(data).hexdigest()


def inspect(path):
    payload = path.read_bytes()
    source_sha = sha(payload)
    data, kind = read_dataset(path, payload)
    if kind != "raw" or data.groups != TRANCON_GROUPS or data.blocks is None:
        raise ValueError("Expected a six-group, shot-resolved TronCon archive")
    dat_path = path.with_suffix(".dat")
    dat_payload = dat_path.read_bytes()
    dat_sha = sha(dat_payload)
    stored, _ = read_dataset(dat_path, dat_payload)
    if stored.od.shape != data.od.shape:
        raise ValueError("RAW and DAT dimensions disagree")
    if (not np.allclose(stored.wavelengths, data.wavelengths, atol=0.0000501, rtol=0)
            or not np.allclose(stored.delays, data.delays, atol=0.0000501, rtol=0)):
        raise ValueError("RAW and DAT axes disagree beyond the four-decimal export precision")

    sums_by_delay = []
    oracles = []
    zero_slots = 0
    for block in data.blocks:
        zero_slots += int(np.sum(np.all(block == 0, axis=(0, 2))))
        sums = np.zeros((3, block.shape[1]), dtype=np.float32)
        for index, group in enumerate((1, 3, 5)):
            for pixel in range(block.shape[2]):
                sums[index] = np.add(sums[index], block[group, :, pixel], dtype=np.float32)
        sums_by_delay.append(sums)
        with np.errstate(invalid="ignore", over="ignore"):
            oracles.append(trancon_shot_od(block).mean(axis=0))

    sums = np.concatenate(sums_by_delay, axis=1)
    oracle = np.asarray(oracles)
    np.testing.assert_array_equal(np.isfinite(oracle), np.isfinite(data.od))
    oracle_finite = np.isfinite(oracle) & np.isfinite(data.od)
    oracle_delta = float(np.max(np.abs(oracle[oracle_finite] - data.od[oracle_finite])))
    np.testing.assert_allclose(data.od, oracle, atol=1e-14, rtol=1e-14, equal_nan=True)
    finite = np.isfinite(data.od) & np.isfinite(stored.od)
    delta = (data.od - stored.od)[finite]
    # DAT exports use four decimal places. The extra 1e-7 exposes the bounded
    # native/Python arithmetic allowance; this is not a universal qualification.
    tolerance = 0.0000501
    above = sums < np.float32(560000)
    counts = above.sum(axis=0)
    correct = above[0] & (counts == 1)
    archive_unchanged = sha(path.read_bytes()) == source_sha
    dat_unchanged = sha(dat_path.read_bytes()) == dat_sha
    if not archive_unchanged or not dat_unchanged:
        raise ValueError("Source content changed during read-only analysis")
    result = {
        "archive": {"path": str(path), "bytes": len(payload), "sha256": source_sha,
                    "sha256_after": source_sha, "unchanged": archive_unchanged},
        "stored_DAT": {"path": str(dat_path), "bytes": len(dat_payload), "sha256": dat_sha,
                       "sha256_after": dat_sha, "unchanged": dat_unchanged},
        "format": "legacy_TronCon_ZIP_RAW_S_E_six_canonical_groups",
        "groups": list(data.groups), "dtype": str(data.blocks[0].dtype),
        "delays": len(data.delays), "wavelengths": len(data.wavelengths),
        "stored_cycle_slots": int(sums.shape[1]), "whole_zero_slots": zero_slots,
        "shots_per_delay": [int(b.shape[1]) for b in data.blocks],
        "detector_II_SGL_sum_ranges": {
            name: [float(sums[i].min()), float(sums[i].max())]
            for i, name in enumerate(("BGII", "IeII", "I0II"))},
        "BG_level_560000": {
            "matches_stored_BG": int(correct.sum()), "cycle_slots": int(sums.shape[1]),
            "all_three_above_or_equal_threshold": int((counts == 0).sum()),
            "all_three_below_threshold": int((counts == 3).sum()),
            "one_below_threshold": int((counts == 1).sum())},
        "empirical_I32_interval_if_stored_BG_labels_correct":
            _i32_interval(float(sums[0].max()), float(sums[1:].min())),
        "OD_formula": "mean_shots(log10(((I0I-BGI)/(IeI-BGI))/((I0II-BGII)/(IeII-BGII))))",
        "independent_numpy_oracle_max_abs_delta_OD": oracle_delta,
        "DAT_comparison": {
            "axis_max_abs_delta_nm": float(np.max(np.abs(stored.wavelengths-data.wavelengths))),
            "axis_max_abs_delta_delay": float(np.max(np.abs(stored.delays-data.delays))),
            "finite_pairs": int(finite.sum()), "total_cells": int(finite.size),
            "max_abs_delta_OD": float(np.max(np.abs(delta))),
            "RMSE_OD": float(np.sqrt(np.mean(delta*delta))),
            "tolerance_OD": tolerance,
            "within_tolerance_cells": int(np.sum(np.abs(delta) <= tolerance)),
            "all_finite_pairs_within_tolerance": bool(np.all(np.abs(delta) <= tolerance)),
            "row_RMSE_OD": [float(np.sqrt(np.mean((a[np.isfinite(a-b)]-b[np.isfinite(a-b)])**2)))
                            for a, b in zip(data.od, stored.od)],
            "interpretation": "Comparison only; DAT treatment/precalculation history is unavailable. No source values were adjusted to obtain a match."},
        "commissionable": False,
        "qualification_limits": [
            "Stored six-group labels are historical source annotations, not independent optical BG labels.",
            "Canonical groups do not preserve original chronological frames, rejected trips, SDK frame IDs or V0ReadOrder bytes.",
            "Camera configuration and sampling fingerprint are absent; uint16 here does not identify current SDK output dtype.",
            "The empirical threshold interval is descriptive of stored accepted samples only; it cannot commission a current camera profile."]}
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "docs/data-treatment/v0-andor-bg-check-2026-10-19/archive-discovery")
    args = parser.parse_args()
    folder = args.output.resolve()
    folder.mkdir(exist_ok=False)
    profile = ROOT / "web/pump_probe/config/v0_tango_raw_profile.json"
    profile_before = sha(profile.read_bytes())
    paths = [
        Path(r"E:\DATA_VD\2026\20260924_DES\9_24_2026-2-46 PM-DES\2_water-2-53 PM.zip"),
        Path(r"E:\DATA_VD\2026\20260924_DES\9_24_2026-2-46 PM-DES\3_ethaline-2-56 PM.zip"),
        Path(r"E:\DATA_VD\2026\20260916\9_IL-acetone-4-57 PM.zip")]
    results = [inspect(p) for p in paths]
    inventory_path = Path(__file__).with_name("h5-inventory.json")
    if not inventory_path.is_file():
        inventory_path = Path(__file__).with_name("h5-metadata-inventory.json")
    inventory = json.loads(inventory_path.read_text(encoding="utf-8"))
    original_profile = json.loads(profile.read_text(encoding="utf-8"))
    assert sha(profile.read_bytes()) == profile_before
    assert original_profile["commissioned"] is False
    report = {
        "schema": "v0-legacy-archive-discovery-v1", "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "status": "historical_RAW_found_current_Andor_not_qualified",
        "hardware_access": False, "screen_access": False, "commissioned": False,
        "scanned_roots": [r"E:\DATA_VD\2025", r"E:\DATA_VD\2026", r"E:\Recovered_V0_students_20261014"],
        "HDF5_inventory": {"files": len(inventory), "with_transport": sum(r["transport"] for r in inventory),
                           "legacy_six_group_files": sum(r["keys"] == ["raw_data", "timedelays", "wavelengths"] for r in inventory),
                           "emulator_files_excluded_from_hardware_evidence": [r["path"] for r in inventory if r["emulator"]],
                           "metadata_inventory_sha256": sha(inventory_path.read_bytes())},
        "selected_archives": results,
        "production_profile": {"path": str(profile), "sha256_before": profile_before,
                               "sha256_after": sha(profile.read_bytes()), "unchanged": True,
                               "commissioned": False, "background_level": original_profile["background_level"],
                               "expected_config_fingerprint": original_profile["expected_config_fingerprint"]},
        "remaining_inputs": ["Fresh V0Capabilities snapshot from the selected current Andor readout",
                             "Original chronological V0ReadOrder packet bytes with all accepted/rejected trips",
                             "Independent BG annotations from optical control or verified trigger timing"],
        "analysis_source": {"path": str(Path(__file__).resolve()), "sha256": sha(Path(__file__).read_bytes())}}
    for name, value in (("report.json", report), ("h5-metadata-inventory.json", inventory)):
        with (folder / name).open("x", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")
    with (folder / "inspect_archives.py").open("xb") as stream:
        stream.write(Path(__file__).read_bytes())
    print(json.dumps({"report": str(folder / "report.json"),
                      "stored_cycle_slots": sum(r["stored_cycle_slots"] for r in results),
                      "DAT_comparisons": [{"archive": Path(r["archive"]["path"]).name, **r["DAT_comparison"]}
                                          for r in results], "hardware_access": False}, indent=2))


if __name__ == "__main__":
    main()
