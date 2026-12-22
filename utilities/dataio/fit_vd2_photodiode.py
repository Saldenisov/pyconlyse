"""Rebuild one v2 calibration from the first 500 air pairs in a VD2 H5.

Run with python -m utilities.dataio.fit_vd2_photodiode AIR.h5.
Keep all later pairs and independent repetitions for validation.
"""
import json
from pathlib import Path
import sys

import h5py
import numpy as np

from .vd2_photodiode import BASELINE_V, DECAY_US, MODEL, REFERENCE, WIDTH, basis, pulse_features


def fit(path):
    n = 500
    with h5py.File(path, "r") as h:
        machine = json.loads(h["metadata"].attrs["machine_before"])
        optics = machine["direct_tango"]["optics"]
        if ("physical_beam_on" not in h or h["physical_beam_on"][:2*n].any()
                or not np.array_equal(h["beam_on"][:2*n], np.tile([1, 0], n))):
            raise ValueError("Require 500 complete air pairs with both slots verified beam-off")
        lo, hi = machine["spectral_valid_columns"]
        columns = slice(((lo + WIDTH - 1) // WIDTH) * WIDTH, ((hi + 1) // WIDTH) * WIDTH)
        centers = h["wavelengths"][columns].reshape(-1, WIDTH).mean(1)
        features = pulse_features(h)[:2*n]
        x = np.log(features[::2] / features[1::2])
        scale = np.sqrt(np.mean(x**2, axis=0))
        if not np.all(scale > 0):
            raise ValueError("No variation in air calibration")
        x /= scale
        times = h["timedelays"][:]
        project = np.linalg.pinv(basis(times).astype(float)).T
        dark = h["background"][columns].astype(float)
        targets = []
        for i in range(0, 2*n, 2):
            pair = h["raw_data"][i:i+2, columns, :] - dark
            a, b = pair.reshape(2, len(centers), WIDTH, len(times)).mean(2)
            if not np.all((a > 0) & (b > 0)):
                raise ValueError("Insufficient light in air calibration")
            y = np.log(a / b)
            y -= y[:, :REFERENCE].mean(1, keepdims=True)
            targets.append((y @ project).ravel())
        penalty = .01 * n * np.eye(x.shape[1])
        penalty[0, 0] = 0  # keep the original amplitude feature unpenalized
        beta = np.linalg.solve(x.T @ x + penalty, x.T @ targets) / scale[:, None]
        grating = optics["grating"]
        return dict(id=f"ws10-g{grating}-1us-20261222-v2", model=MODEL,
                    source=Path(path).name + " pairs 1-500", grating=grating,
                    center_nm=round(optics["wavelength_nm"]), first_column=columns.start,
                    centers_nm=centers.tolist(), beta=beta.reshape(len(scale), -1, 3).tolist(),
                    decay_edges_us=list(DECAY_US), baseline_v=BASELINE_V,
                    time_calibration=machine["time_calibration"]["id"],
                    spectral_calibration=machine["spectral_calibration"]["id"])


if __name__ == "__main__":
    print(json.dumps([fit(path) for path in sys.argv[1:]], indent=2, allow_nan=False))
