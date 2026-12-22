"""Read-only competing numerical explanations for the archival water DAT."""

from pathlib import Path
import hashlib
import itertools
import json
import sys
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "web/backend"))
from pump_probe_v0_dataset import read_dataset
from pump_probe_v0_processing import trancon_shot_od

p = Path(r"E:\DATA_VD\2026\20260924_DES\9_24_2026-2-46 PM-DES\2_water-2-53 PM.zip")
payload = p.read_bytes()
datp = p.with_suffix(".dat")
datbytes = datp.read_bytes()
source, _ = read_dataset(p, payload)
target, _ = read_dataset(datp, datbytes)
blocks = np.array(source.blocks).astype(np.float64)
with np.errstate(divide="ignore", invalid="ignore"):
    shots = np.array([trancon_shot_od(b) for b in blocks])
    meanfirst = np.array([trancon_shot_od(b.mean(axis=1)) for b in blocks])
    nobg = np.log10((blocks[:, 4] / blocks[:, 2]) / (blocks[:, 5] / blocks[:, 3])).mean(axis=1)

def compare(a):
    mask = np.isfinite(a) & np.isfinite(target.od)
    delta = a[mask] - target.od[mask]
    return {"RMSE_OD": float(np.sqrt(np.mean(delta**2))), "max_abs_delta_OD": float(np.max(np.abs(delta))),
            "finite_pairs": int(mask.sum()), "within_5_01e_5": int(np.sum(np.abs(delta) <= 5.01e-5))}

candidates = {"mean_shot_log": shots.mean(axis=1), "log_of_mean_counts": meanfirst,
              "median_shot_log": np.median(shots, axis=1), "mean_log_without_BG": nobg,
              "negative_mean_shot_log": -shots.mean(axis=1), "absolute_mean_shot_log": np.abs(shots.mean(axis=1))}
for k in range(1, 4):
    for indices in itertools.combinations(range(3), k):
        candidates["shot_subset_" + "_".join(map(str, indices))] = shots[:, indices].mean(axis=1)
results = {name: compare(a) for name, a in candidates.items()}

# Same-delay and all-delay comparisons discriminate chronology/reordering from
# arithmetic errors without changing source coordinates or selecting a new fit.
a, b = shots.mean(axis=1), target.od
dist = ((a[:, None] - b[None])**2).mean(axis=2)**.5
nearest = dist.argmin(axis=0)
data = {"source": str(p), "source_sha256": hashlib.sha256(payload).hexdigest(),
        "stored_DAT": str(datp), "DAT_sha256": hashlib.sha256(datbytes).hexdigest(),
        "delays": source.delays.tolist(), "candidate_formula_results": results,
        "nearest_RAW_delay_index_for_each_DAT_delay": nearest.tolist(),
        "nearest_RAW_delay_RMSE_OD": dist[nearest, np.arange(len(b))].tolist(),
        "per_shot_vs_DAT_row_RMSE": np.sqrt(np.mean((shots-b[:, None])**2, axis=2)).tolist(),
        "group_count_ranges": {name: [float(blocks[:, i].min()), float(blocks[:, i].max())]
                               for i, name in enumerate(source.groups)}}
assert hashlib.sha256(p.read_bytes()).hexdigest() == data["source_sha256"]
assert hashlib.sha256(datp.read_bytes()).hexdigest() == data["DAT_sha256"]
data["sources_unchanged"] = True
out = Path(__file__).with_name("water-hypotheses.json")
out.write_text(json.dumps(data, indent=2, allow_nan=False), encoding="utf-8")
print(json.dumps({"candidates": sorted(results.items(), key=lambda kv: kv[1]["RMSE_OD"]),
                  "nearest_RAW_indices": nearest.tolist(), "nearest_RMSE": data["nearest_RAW_delay_RMSE_OD"]}, indent=2))
