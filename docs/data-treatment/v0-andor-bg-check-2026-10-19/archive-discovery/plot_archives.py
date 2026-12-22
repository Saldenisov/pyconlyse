"""Plot the read-only archival evidence; no hardware or source-RAW writes."""

from pathlib import Path
import json

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.ticker import FuncFormatter
import numpy as np


folder = Path(__file__).resolve().parent
report = json.loads((folder / "report.json").read_text(encoding="utf-8"))
rows = report["selected_archives"]
labels = ["2026-09-24 / water\n90 stored cycles", "2026-09-24 / ethaline\n785 stored cycles",
          "2026-09-16 / IL-acetone\n320 stored cycles"]
colors = ["#C65141", "#C65141", "#247B70"]
fig, axes = plt.subplots(1, 2, figsize=(12.4, 4.7), layout="constrained")
for i, row in enumerate(rows):
    low, high = row["detector_II_SGL_sum_ranges"]["BGII"]
    axes[0].plot([low, high], [i, i], color=colors[i], linewidth=7, solid_capstyle="round")
axes[0].axvline(560000, color="#222222", linestyle="--", label="BG_level = 560000")
axes[0].set_yticks(np.arange(3), labels)
axes[0].invert_yaxis()
axes[0].set_ylim(2.5, -.5)
axes[0].set_xlim(475000, 645000)
axes[0].xaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v/1000:.0f}k"))
axes[0].set_xlabel("Stored BGII: sequential float32 sum")
axes[0].set_title("A   Historical BG ranges")
axes[0].legend(loc="lower right", frameon=False)
axes[0].grid(axis="x", alpha=.2)
errors = [r["DAT_comparison"]["max_abs_delta_OD"] for r in rows]
axes[1].barh(np.arange(3), errors, color=["#C65141", "#247B70", "#247B70"], height=.5)
axes[1].set_yticks(np.arange(3), ["water", "ethaline", "IL-acetone"])
axes[1].invert_yaxis()
axes[1].set_xlim(1e-5, 3)
axes[1].set_xscale("log")
axes[1].axvline(5.01e-5, color="#222222", linestyle="--", label="Four-decimal DAT tolerance + 1e-7")
for i, value in enumerate(errors):
    axes[1].text(value*1.15, i, f"{value:.3g}", va="center", fontsize=10)
axes[1].set_xlabel("max |Python RAW OD - stored DAT OD|")
axes[1].set_title("B   Stored DAT comparison")
axes[1].legend(loc="lower right", frameon=False, fontsize=8)
axes[1].grid(axis="x", alpha=.2)
fig.suptitle("TronCon archival RAW: 1195 stored cycles; current Andor fingerprint unavailable", fontsize=13)
for ax in axes:
    ax.spines[["top", "right"]].set_visible(False)
fig.savefig(folder / "archive-check.png", dpi=160)
fig.savefig(folder / "archive-check.svg")
