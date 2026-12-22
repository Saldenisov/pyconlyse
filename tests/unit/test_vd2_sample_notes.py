"""Synthetic VD2 captures only. No Tango calls or real project writes."""
import base64
from dataclasses import replace
import io
import json
from pathlib import Path
import sys
import threading
import wave

import h5py
import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "web/backend"))
from vd2_fluorescence import export_map, linked_dat
from vd2_measurement_protocol import Vd2MeasurementProtocol, Vd2ProtocolError
from vd2_project_manifest import MANIFEST_NAME, SCHEMA
from vd2_sample_notes import export_stem, validate_voice, note_metadata
from vd2_sequence_processing import process_saved_sequence


def test_sample_note_in_phase_h5(tmp_path):
    from tests.unit.test_vd2_sequence_processing import request_file
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setparams((1, 2, 8000, 0, "NONE", "NONE"))
        w.writeframes(bytes(1600))
    note = validate_voice(dict(mime="audio/wav", data=base64.b64encode(buf.getvalue()).decode(),
                               transcript="PS, référence"))
    request = replace(request_file(tmp_path, "BASE"), sample_voice=note, sample_description="Sample 2")
    with h5py.File(process_saved_sequence(request)["h5_path"]) as f:
        assert f["metadata"].attrs["sample_description"] == "Sample 2"
        dataset = f["metadata/voice_note"]
        assert dataset[:].tobytes() == buf.getvalue()
        assert dataset.attrs["transcript"] == note["transcript"]
        assert dataset.attrs["sha256"] == note_metadata(note)["voice_note"]["sha256"]
        assert note["data"] not in json.dumps(note_metadata(note))
    from vd2_paired_storage import DarkReference, PairedRecording
    dark = DarkReference("test", {"h5":{"path":"PS/BRUIT.h5"}}, np.zeros((2,3)), (),
                         np.array([400., 410.]), np.arange(3), "us", "")
    sample = tmp_path / "PS"
    sample.mkdir()
    paired = PairedRecording(sample/"PS.h5", dark, {"sample_voice":note, "sample_description":"PS"},
                             {"readout_backend":"tango"})
    with paired.file as handle:
        assert handle["metadata/voice_note"][:].tobytes() == buf.getvalue()
        assert handle["metadata"].attrs["sample_description"] == "PS"
        assert note["data"] not in handle["metadata"].attrs["configuration"]
    for changes in (dict(mime="audio/ogg"), dict(data="!!!"), dict(transcript="x"*4001)):
        with pytest.raises(ValueError):
            validate_voice({**note, **changes})


def test_dat_tied_to_capture_and_linked_by_manifest(tmp_path):
    folder = tmp_path / "PS"
    folder.mkdir()
    path = folder / "FLUORESCENCE.h5"
    with h5py.File(path, "w") as f:
        meta = f.create_group("metadata")
        meta.attrs["phase"] = "FLUORESCENCE"
        assert export_stem("PS", f) == "PS"
        meta.attrs["machine_before"] = json.dumps({"direct_tango":{
            "camera":{"mcp_gain":10}, "time_range":"1 µs",
            "optics":{"wavelength_nm":400.00000000000006,"grating":3,"blaze_wavelength_nm":500}}})
        assert export_stem("PS", f) == "PS_400nm_G3_Blaze500_1us_X10"
        f["wavelengths"] = [399., 400., 401.]
        f["timedelays"] = [100., 200.]
        f["timedelays"].attrs["unit"] = "ns"
        f["fluorescence/corrected"] = np.ones((3, 2)) * 7.5
    dat = export_map(tmp_path, "PS", path)
    assert Path(dat).name == "PS_400nm_G3_Blaze500_1us_X10_fluo.dat"
    assert np.all(np.loadtxt(dat)[1:, 1:] == 7.5)
    (tmp_path / MANIFEST_NAME).write_text(json.dumps({
        "schema":SCHEMA, "version":1, "project_id":"test", "samples":{"PS":{"name":"PS","folder":"PS","phases":{"FLUORESCENCE":"a"}}},
        "artifacts":{"a":{"id":"a","sample":"PS","phase":"FLUORESCENCE","status":"completed",
                          "h5":{"path":"PS/FLUORESCENCE.h5"},"dat_paths":{"fluorescence":dat}}}}))
    assert linked_dat(path, lambda p:p) == dat
    assert linked_dat(folder / "BRUIT.h5", lambda p:p) is None


def test_stop_bruit_retry_and_reject_delayed_stop(tmp_path):
    ready, resume = threading.Event(), threading.Event()
    published, parked = [], []
    def record(request, update, *_):
        try:
            update(status="acquiring")
            ready.set()
            assert resume.wait(6)
            update.checkpoint()
            update(status="saving")
            published.append(request.run_name)
            return request, {}
        finally:
            parked.append(True)
    protocol = Vd2MeasurementProtocol(lambda:None, direct_recording=record)
    start = dict(phase="BRUIT", frames_per_his=10, output_root=str(tmp_path), run_name="PS")
    job = protocol.start(**start)
    assert ready.wait(5)
    assert protocol.stop(job["job_id"])["stop_requested"]
    resume.set()
    protocol.wait(5)
    assert protocol.status()["status"] == "stopped"
    assert not published and parked == [True]
    ready.clear()
    resume.clear()
    retry = protocol.start(**start)
    assert ready.wait(5) and retry["job_id"] != job["job_id"]
    with pytest.raises(Vd2ProtocolError, match="no longer active"):
        protocol.stop(job["job_id"])
    resume.set()
    protocol.wait(5)
    assert protocol.status()["status"] == "completed"
    assert published == ["PS"] and parked == [True, True]
