"""Carry optional 5 Hz scope traces across the separate HIS conversion process."""
from contextlib import ExitStack, contextmanager
import json
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import h5py
import numpy as np

from vd2_measurement_protocol import Vd2ProtocolError
from vd2_project_manifest import fingerprint
from vd2_waveforms import capture_scope


@contextmanager
def phase_scope(request, machine, flash, update):
    status = {}

    def report(**fields):
        status.update(fields)
        update(**fields)

    with ExitStack() as stack:
        reader = capture_scope(stack, machine, request.photodiode_mode, report, flash=flash)
        if reader is None:
            yield None, status
            return
        path = Path(request.his_path).with_name(f".vd2-scope-{uuid4().hex}.tmp")
        handle = stack.enter_context(h5py.File(path, "x"))
        reader.start(SimpleNamespace(file=handle, metadata=handle.create_group("metadata")), "auto")
        sequence = []

        def track(frames):
            for timestamp, stamp, pixels in frames:
                reader.match(stamp, timestamp / 1000, False)
                sequence.append(stamp)
                yield timestamp, stamp, pixels

        yield track, status
        reader.verify()
        handle["camera_sequence"] = np.asarray(sequence, dtype="i8")
        status["trace_file"] = str(path)


def _trace_path(request):
    path = Path(request.trace_file)
    if (path.parent.resolve() != Path(request.his_path).parent.resolve()
            or not path.match(".vd2-scope-*.tmp") or path.is_symlink()):
        raise Vd2ProtocolError("Unexpected WaveSurfer staging path")
    return path


def attach_phase_traces(handle, request):
    """Only attach rows whose camera IDs and host timing match this sequence."""
    meta = handle["metadata"].attrs
    meta["photodiode_mode"] = request.photodiode_mode
    meta["photodiode"] = json.dumps(request.photodiode)
    if not request.trace_file:
        return
    path = _trace_path(request)
    with h5py.File(path, "r") as source:
        sequence = source["camera_sequence"][:]
        if len(sequence) != len(handle["raw_data"]) or not np.all(np.diff(sequence) == 1):
            raise Vd2ProtocolError("WaveSurfer camera sequence differs from HIS")
        handle["camera_sequence"] = sequence
        if request.photodiode["frames"]:
            group = source["oscilloscope"]
            ids = group["camera_sequence"][:]
            indices = ids - sequence[0]
            if (len(ids) != request.photodiode["frames"] or not np.all(np.diff(indices) > 0)
                    or indices[0] < 0 or indices[-1] >= len(sequence)):
                raise Vd2ProtocolError("WaveSurfer frame IDs differ from HIS")
            t = handle["camera_timestamp_ms"][:][indices] / 1000
            start = group["pc_request_time_s"][:] - t
            end = group["pc_response_time_s"][:] - t
            if not np.all((start >= -.04) & (start < .055) & (end >= start) & (end > -.025) & (end < .075)):
                raise Vd2ProtocolError("WaveSurfer timestamps differ from HIS")
            source.copy("oscilloscope", handle)
    meta["scope_source_sha256"] = fingerprint(path)["sha256"]


def retire_phase_traces(request, output):
    path = _trace_path(request)
    with h5py.File(output, "r") as h:
        digest = h["metadata"].attrs.get("scope_source_sha256")
        if (digest != fingerprint(path)["sha256"]
                or len(h.get("oscilloscope/camera_sequence", ())) != request.photodiode["frames"]):
            raise Vd2ProtocolError("Cannot verify published WaveSurfer data. Source retained.")
    path.unlink()
