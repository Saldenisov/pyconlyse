"""Preserve archival inputs and distinguish a numerical error from lost lineage."""

from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil
import sys

import h5py
import numpy as np

ROOT = next(p for p in Path(__file__).resolve().parents if (p / "web/backend").is_dir())
sys.path.insert(0, str(ROOT / "web/backend"))
from pump_probe_v0_dataset import read_dataset
from pump_probe_v0_processing import trancon_shot_od


def sha(data):
    return hashlib.sha256(data).hexdigest()


def source_proof(path):
    path = Path(path)
    return {"path": str(path), "sha256": sha(path.read_bytes())}


def nodes(body, context=""):
    for node in body:
        if node.get("kind") == "instance":
            yield {"uid": node["uid"], "context": context, "name": node["name"],
                   "inputs": {x["terminal"]: x.get("net", {}).get("bare") for x in node["inputs"]}}
        for frame in node.get("frames", []):
            yield from nodes(frame.get("body", []), context + "/" + node["uid"] + ":" + frame.get("label", ""))


work = Path(__file__).resolve().parent
output = ROOT / "docs/data-treatment/v0-andor-water-2026-10-19"
output.mkdir(exist_ok=False)
archive = Path(r"E:\DATA_VD\2026\20260924_DES\9_24_2026-2-46 PM-DES\2_water-2-53 PM.zip")
dat_path = archive.with_suffix(".dat")
raw_bytes, dat_bytes = archive.read_bytes(), dat_path.read_bytes()
raw_sha, dat_sha = sha(raw_bytes), sha(dat_bytes)
data, _ = read_dataset(archive, raw_bytes)
stored, _ = read_dataset(dat_path, dat_bytes)
raw = np.asarray(data.blocks)
calculated = np.asarray([trancon_shot_od(b).mean(axis=0) for b in raw])
np.testing.assert_allclose(calculated, data.od, rtol=1e-14, atol=1e-14)
pair_deltas = calculated[:, None] - stored.od[None]
pair_rmse = np.sqrt(np.mean(pair_deltas**2, axis=2))
pair_max = np.max(np.abs(pair_deltas), axis=2)
matched = np.argwhere(pair_max <= 5.01e-5)
assert matched.tolist() == [[28, 0], [29, 1]], "Reconsider the data-lineage explanation if new matches appear"
matches = [{"RAW_index": int(i), "DAT_index": int(j),
            "RAW_stored_delay": float(data.delays[i]), "DAT_stored_delay": float(stored.delays[j]),
            "RMSE_OD": float(pair_rmse[i, j]), "max_abs_delta_OD": float(pair_max[i, j])}
           for i, j in matched]

contract_path = ROOT / "docs/data-treatment/client-coverage-2026-10-17/gap-closure-2026-10-17/web-contract.json"
contracts = json.loads(contract_path.read_text(encoding="utf-8"))["source_contracts"]
reset = contracts["C07-C03"]
read = contracts["C23_sequence"]
for entry in (reset, read):
    assert sha(Path(entry["source_absolute"]).read_bytes()) == entry["source_sha256"]

exports = {
    "raw_append": Path(r"C:\dev\TRANCON-analysis\dataflow-2026-10-05\Classes__Experiments__Experiment__add_data_raw_line_exp.vi.json"),
    "OD_indexed_insert": Path(r"C:\dev\TRANCON-analysis\dataflow-2026-10-05\Classes__Experiments__Experiment__add_data_line#_exp.vi.json"),
    "save": Path(r"C:\dev\TRANCON-analysis\reports\client-corpus\Classes__Control__Control-Client__Save_exp.vi.json"),
    "raw_export": Path(r"C:\dev\TRANCON-analysis\reports\continuation-2026-10-02\dependecies__Data_raw-save.vi.json")}
relevant = {"Insert Into Array", "Array Subset", "Array Size", "Index Array", "DVR Read", "Start Asynchronous Call",
            "get_data_exp.vi", "get_timedelays_exp.vi", "Read Data Raw reference.vi"}
export_proofs = {}
for label, path in exports.items():
    export = json.loads(path.read_text(encoding="utf-8"))
    export_proofs[label] = {**source_proof(path), "source": source_proof(export["vi"]),
                           "selected_nodes": [node for node in nodes(export["body"]) if node["name"] in relevant]}

# Counterexample from the established lifecycle contracts: rebuilding a scan
# clears OD but leaves old RAW, subsequent replies append, export selects the
# first N entries using the current delay axis. This predicts the two measured
# off-diagonal matches without changing any OD arithmetic. It is not a claim
# that the archive recorded the operator's exact sequence.
old_point_ids = ["old_" + str(i) for i in range(28)]
new_point_ids = ["new_" + str(i) for i in range(30)]
retained_raw_ids = old_point_ids + new_point_ids
saved_raw_ids = retained_raw_ids[:len(new_point_ids)]
model_matches = [[i, new_point_ids.index(v)] for i, v in enumerate(saved_raw_ids) if v in new_point_ids]
assert model_matches == matched.tolist()

h5_path = output / "water-comparison.h5"
with h5py.File(h5_path, "x") as f:
    f.attrs.update({"schema": "v0-legacy-water-forensic-v1", "commissioned": False,
                    "RAW_zip_sha256": raw_sha, "DAT_sha256": dat_sha,
                    "RAW_axis_status": "legacy stored coordinates; inconsistent with the paired DAT",
                    "current_Andor_fingerprint": "unavailable; not present in archival RAW"})
    original = f.create_group("original_bytes")
    original.create_dataset("zip", data=np.frombuffer(raw_bytes, dtype=np.uint8))
    original.create_dataset("dat", data=np.frombuffer(dat_bytes, dtype=np.uint8))
    inputs = f.create_group("legacy_RAW")
    inputs.create_dataset("counts", data=raw, compression="gzip")
    inputs.create_dataset("stored_delays", data=data.delays)
    inputs.create_dataset("wavelengths", data=data.wavelengths)
    inputs.create_dataset("group_names", data=np.asarray(data.groups, dtype=h5py.string_dtype()))
    outputs = f.create_group("comparison_only")
    outputs.create_dataset("OD_recomputed_from_RAW", data=calculated, compression="gzip")
    outputs.create_dataset("OD_stored_DAT", data=stored.od, compression="gzip")
    outputs.create_dataset("DAT_stored_delays", data=stored.delays)
    outputs.create_dataset("all_RAW_DAT_pair_RMSE_OD", data=pair_rmse)
    outputs.create_dataset("all_RAW_DAT_pair_max_abs_delta_OD", data=pair_max)
    outputs.attrs["axis_alignment_repaired"] = False
with h5py.File(h5_path, "r") as f:
    assert sha(f["original_bytes/zip"][:].tobytes()) == raw_sha
    assert sha(f["original_bytes/dat"][:].tobytes()) == dat_sha
    np.testing.assert_array_equal(f["legacy_RAW/counts"][:], raw)
assert sha(archive.read_bytes()) == raw_sha
assert sha(dat_path.read_bytes()) == dat_sha

hypotheses = json.loads((work / "water-hypotheses.json").read_text(encoding="utf-8"))
report = {
    "schema": "v0-water-lineage-investigation-v1", "created_at_utc": datetime.now(timezone.utc).isoformat(),
    "observation": "The stored water DAT does not describe the same per-delay RAW blocks under the established TronCon six-group OD calculation.",
    "inputs": {"archive": source_proof(archive), "DAT": source_proof(dat_path)},
    "original_files_unchanged": True, "original_bytes_preserved_in": str(h5_path),
    "counts_shape": list(raw.shape), "all_delay_pairs_checked": int(pair_max.size),
    "same_index_RMSE_OD": float(np.sqrt(np.mean((calculated-stored.od)**2))),
    "same_index_max_abs_delta_OD": float(np.max(np.abs(calculated-stored.od))),
    "tolerance_OD": 5.01e-5, "all_within_tolerance_pairs": matches,
    "DAT_rows_without_any_matching_RAW_block": [int(j) for j in range(30) if not np.any(pair_max[:, j] <= 5.01e-5)],
    "numerical_alternatives_checked": hypotheses["candidate_formula_results"],
    "rejected_explanations": ["Changing mean(log) to log(mean) does not remove the discrepancy.",
                              "No fixed subset of the three stored shots reproduces the DAT.",
                              "No permutation of the 30 exported RAW delay blocks can reproduce all DAT rows."],
    "best_supported_mechanism": {
        "status": "source_supported_hypothesis_not_recorded_runtime_history",
        "mechanism": "A rebuilt scan can clear OD while retaining old RAW. New OD is indexed and RAW is appended. Export then labels the first N RAW entries using the current delay axis.",
        "counterexample": {"retained_old_RAW_blocks": 28, "new_DAT_points": 30,
                           "in_memory_RAW_blocks_in_model": 58, "exported_RAW_blocks_in_model": 30,
                           "predicted_matching_pairs": model_matches},
        "limits": "The archive does not store run IDs, in-memory RAW length or the operator's reset/save sequence. Those exact events cannot be established retrospectively."},
    "source_contracts": {"reset": reset, "receive": read, "exports": export_proofs,
                         "contract_receipt": source_proof(contract_path)},
    "decision": "Preserve DAT and RAW independently. Do not relabel or overwrite source delays, alter the OD formula, or use this pair to qualify current hardware.",
    "reconstruction_limit": "28 DAT rows have no matching exported RAW block; their original shot data cannot be recovered from this archive alone.",
    "screen_access": False, "acquisition_started": False, "commissioned": False}
with (output / "water-report.json").open("x", encoding="utf-8") as stream:
    json.dump(report, stream, indent=2, ensure_ascii=False, allow_nan=False)
    stream.write("\n")
for name in ("water_hypotheses.py", "water-hypotheses.json", "water_evidence.py", "andor_readback.py",
             "andor-readback-attempt.json", "andor-database-readback.json", "andor-registration-details.json",
             "andor-registration-properties.json", "andor-startup-read-only-audit.json"):
    shutil.copyfile(work / name, output / name)
print(json.dumps({"report": str(output / "water-report.json"), "original_files_unchanged": True,
                  "matching_pairs": matches, "missing_DAT_RAW_rows": 28,
                  "hypothesis_model_matches_observed_pair_locations": True}, indent=2))
