"""VD2 fluorescence in counts. Keep signal and dark frame counts independent."""
from pathlib import Path
import os
from tempfile import NamedTemporaryFile

import h5py
import numpy as np

from vd2_sample_notes import export_stem
from vd2_project_manifest import MANIFEST_NAME, artifact_file, load_manifest


def linked_dat(source, allowed):
    """Resolve the exact fluorescence artifact, including archived replacements."""
    try:
        path = Path(allowed(str(source)))
        folder = path.parent
        if folder.name.isdecimal() and folder.parent.name == "FLUORESCENCE" and folder.parent.parent.name == ".versions":
            folder = folder.parents[2]
        root = folder.parent
        manifest = load_manifest(Path(allowed(str(root / MANIFEST_NAME))))
        for item in manifest["artifacts"].values():
            if (item.get("phase") != "FLUORESCENCE" or item.get("status") != "completed"
                    or item.get("h5", {}).get("path") != path.relative_to(root).as_posix()):
                continue
            dat = (item.get("dat_paths") or {}).get("fluorescence")
            if dat and Path(dat).suffix.lower() == ".dat":
                return str(allowed(str(root / Path(dat).name)))
    except (ValueError, KeyError, TypeError, OSError, AttributeError):
        return None


def mean_frames(handle):
    raw = handle["raw_data"]
    if raw.ndim != 3 or not len(raw):
        raise ValueError("Empty or invalid fluorescence sequence")
    total = np.zeros(raw.shape[1:], dtype=np.float64)
    for start in range(0, len(raw), 8):
        total += raw[start:start + 8].sum(axis=0, dtype=np.float64)
    return total / len(raw)


def corrected_map(signal, root, mean=None):
    meta = signal["metadata"].attrs
    if meta.get("phase") != "FLUORESCENCE":
        raise ValueError("Expected fluorescence frames")
    reference = meta["bruit_reference"]
    project = load_manifest(root / MANIFEST_NAME)
    dark = project["artifacts"].get(reference, {})
    if dark.get("phase") != "BRUIT" or dark.get("status") != "completed":
        raise ValueError("Missing completed fluorescence Bruit")
    with h5py.File(artifact_file(root, dark), "r") as noise:
        if noise["metadata"].attrs.get("phase") != "NOISE":
            raise ValueError("Referenced H5 is not a Bruit")
        for key in ("wavelengths", "timedelays"):
            if (not np.array_equal(signal[key][:], noise[key][:])
                    or signal[key].attrs.get("unit") != noise[key].attrs.get("unit")):
                raise ValueError(f"Fluorescence and Bruit {key} differ")
        if signal["raw_data"].shape[1:] != noise["raw_data"].shape[1:]:
            raise ValueError("Fluorescence and Bruit image shapes differ")
        background = noise["bruit_mean"][:] if "bruit_mean" in noise else mean_frames(noise)
        if background.shape != signal["raw_data"].shape[1:]:
            raise ValueError("Invalid Bruit mean shape")
        dark_count = len(noise["raw_data"])
    if mean is None:
        mean = mean_frames(signal)
    return mean, background, mean - background, dark_count


def embed_map(handle, root, mean):
    signal, background, corrected, dark_count = corrected_map(handle, root, mean)
    group = handle.create_group("fluorescence")
    group.attrs.update({"unit": "counts", "formula": "mean(signal) - mean(bruit)",
                        "signal_frames": len(handle["raw_data"]), "bruit_frames": dark_count,
                        "bruit_reference": handle["metadata"].attrs["bruit_reference"]})
    for name, image in (("mean", signal), ("bruit_mean", background), ("corrected", corrected)):
        group.create_dataset(name, data=image, compression="gzip", compression_opts=1, shuffle=True)


def export_map(root, sample, source):
    """Write a standard wavelength-by-delay DAT without replacing an earlier result."""
    root, source = Path(root), Path(source)
    if not sample or sample in {".", ".."} or Path(sample).name != sample:
        raise ValueError("Invalid fluorescence sample name")
    relative = source.resolve().relative_to((root / sample).resolve())
    suffix = ""
    if len(relative.parts) > 1:
        if (len(relative.parts) != 4 or relative.parts[:2] != (".versions", "FLUORESCENCE")
                or not relative.parts[2].isdecimal()):
            raise ValueError("Invalid fluorescence version path")
        suffix = "_v" + relative.parts[2]
    with h5py.File(source, "r") as handle:
        stem = export_stem(sample, handle)
        target = root / f"{stem}{suffix}_fluo.dat"
        if handle["metadata"].attrs.get("phase") != "FLUORESCENCE":
            raise ValueError("Expected a fluorescence H5")
        corrected = (handle["fluorescence/corrected"][:] if "fluorescence/corrected" in handle
                     else corrected_map(handle, root)[2])
        table = np.empty((len(handle["wavelengths"]) + 1, len(handle["timedelays"]) + 1))
        table[0, 0] = 0
        # Standard fluorescence DAT uses µs, including earlier short sweeps.
        delay = handle["timedelays"]
        unit = str(delay.attrs.get("unit") or handle["metadata"].attrs.get("scaling_yunit") or "").lower()
        factor = {"s": 1e6, "ms": 1e3, "us": 1., "ns": 1e-3, "ps": 1e-6}.get(unit.replace("µ","u").replace("μ","u"))
        if factor is None:
            raise ValueError("Unknown fluorescence time unit")
        table[0, 1:] = np.asarray(delay[:], dtype=np.float64) * factor
        table[1:, 0] = handle["wavelengths"][:]
        table[1:, 1:] = corrected
    if not np.isfinite(table).all():
        raise ValueError("Invalid fluorescence values or axes")
    with NamedTemporaryFile(dir=root, suffix=".tmp", delete=False) as stream:
        temporary = Path(stream.name)
    try:
        np.savetxt(temporary, table, delimiter="\t", fmt="%.17g")
        if not np.array_equal(np.loadtxt(temporary), table):
            raise ValueError("Fluorescence DAT verification failed")
        try:
            if os.name == "nt":
                temporary.rename(target)
            else:
                os.link(temporary, target)
        except FileExistsError:
            if target.is_symlink() or not np.array_equal(np.loadtxt(target), table):
                raise ValueError(f"Different fluorescence result already exists: {target}")
        return str(target)
    finally:
        temporary.unlink(missing_ok=True)
