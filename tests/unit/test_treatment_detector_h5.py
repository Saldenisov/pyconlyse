"""Offline VD2 detector conversion and readback contracts."""

import sys
import weakref
from hashlib import sha256
from pathlib import Path

import numpy as np
import pytest

h5py = pytest.importorskip("h5py")
BACKEND = Path(__file__).resolve().parents[2] / "web/backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from treatment_detector_h5 import copy_verified_maps


def capture(path, raw, *, signed=True, transpose=False):
    with h5py.File(path, "w") as f:
        nw, nt = raw.shape[1:][::-1] if transpose else raw.shape[1:]
        f["wavelengths"] = np.linspace(600, 400, nw, dtype="f4")
        f["timedelays"] = np.linspace(-1, 2, nt)
        f["timedelays"].attrs["unit"] = "us"
        f["raw_data"] = raw
        f["raw_data"].attrs["sensor"] = "detector"
        if signed:
            f["raw_sha256"] = np.array(
                [sha256(m).hexdigest().encode() for m in raw], dtype="S64"
            )
        f.create_group("metadata").attrs["description"] = "test"


def test_reuse_one_detector_buffer_across_digest_blocks(tmp_path):
    raw = np.arange(1025 * 6, dtype=">u2").reshape(-1, 3, 2)
    src = tmp_path / "input.h5"
    capture(src, raw)
    seen = []
    progress = []

    def check(i, frame):
        if seen:
            assert frame is seen[0]()
        seen.append(weakref.ref(frame))
        assert np.array_equal(frame, raw[i])

    with h5py.File(src, "r") as source, h5py.File(tmp_path / "output.h5", "w") as dest:
        copy_verified_maps(
            source,
            dest,
            len(raw),
            check=check,
            progress=lambda n, total: progress.append((n, total)),
        )
        assert dest["raw_data"][:].tobytes() == raw.tobytes()
        assert dest["raw_data"].dtype == raw.dtype
        assert dest["wavelengths"].dtype == np.dtype("f4")
    assert len(seen) == len(raw) and seen[0]() is None
    assert progress == [(i + 1, len(raw)) for i in range(len(raw))]
