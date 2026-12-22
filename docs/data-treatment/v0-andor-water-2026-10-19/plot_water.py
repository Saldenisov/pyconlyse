"""Display the independent archive comparisons; no correction is applied."""

from pathlib import Path

import h5py
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.colors import LogNorm
import numpy as np


folder = Path(__file__).resolve().parent
with h5py.File(folder / "water-comparison.h5", "r") as f:
    delays = f["legacy_RAW/stored_delays"][:]
    raw = f["comparison_only/OD_recomputed_from_RAW"][:]
    stored = f["comparison_only/OD_stored_DAT"][:]
    rmse = f["comparison_only/all_RAW_DAT_pair_RMSE_OD"][:]
fig, axes = plt.subplots(1, 2, figsize=(11.7, 4.6), layout="constrained")
axes[0].plot(delays, raw.mean(axis=1), "o-", markersize=4, color="#C65141", label="OD recomputed from stored RAW")
axes[0].plot(delays, stored.mean(axis=1), "o-", markersize=4, color="#247B70", label="Stored DAT")
axes[0].set_xlabel("Stored delay coordinate")
axes[0].set_ylabel("OD averaged over 1024 pixels (display only)")
axes[0].set_title("A   Same nominal axis, different curves")
axes[0].grid(alpha=.2)
axes[0].legend(frameon=False, fontsize=9, loc="upper left")
im = axes[1].imshow(rmse, origin="lower", norm=LogNorm(vmin=2e-5, vmax=1), cmap="viridis_r", aspect="equal")
axes[1].plot([0, 29], [0, 29], "--", color="#888888", linewidth=1)
axes[1].plot([0, 1], [28, 29], "*", markersize=10, color="#F3A000", markeredgecolor="black", label="Two matches within DAT precision")
axes[1].set_xlabel("DAT row index")
axes[1].set_ylabel("RAW block index")
axes[1].set_title("B   All 900 possible row pairings")
fig.colorbar(im, ax=axes[1], label="RMSE (OD)", shrink=.8)
axes[1].legend(frameon=False, fontsize=8, loc="lower left")
fig.suptitle("water: RAW[28,29] match DAT[0,1]; 28 DAT rows have no matching exported RAW", fontsize=12)
fig.savefig(folder / "water-lineage.png", dpi=160)
fig.savefig(folder / "water-lineage.svg")
