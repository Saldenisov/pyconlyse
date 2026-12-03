import json

from tools.acq_telemetry_ram_buffer import BANKS, RamBuffer, select_frame


def native_view():
    return dict(quality="FRESH", bridge_age_seconds=0.2, runtime=dict(
        state="RUNNING", session_id="native", sequence=23, stale=False,
        measurement_current=True, age_seconds=0.4,
        latest=dict(source="python_daqmx_acquisition", simulated=False,
                    banks={"C3_DIO96_DI": {"values": [True]}})))


def standard_snapshot():
    return dict(publications={name: dict(session_id="standard", sequence=7, relay_id="relay",
                                        stale=False, age_seconds=0.3, data=[True],
                                        error={"status": False}) for name in BANKS})


def test_standard_snapshot_is_preferred_when_current_and_coherent():
    frame = select_frame(standard_snapshot(), native_view())
    assert frame["source"] == "standard_telemetry"
    assert frame["sequence"] == 7
    assert set(frame["banks"]) == set(BANKS)


def test_stale_or_mixed_standard_snapshot_falls_back_to_native_inputs():
    for change in ({"stale": True}, {"sequence": 8}):
        telemetry = standard_snapshot()
        telemetry["publications"][BANKS[0]].update(change)
        frame = select_frame(telemetry, native_view())
        assert frame["source"] == "python_native_inputs"
        assert list(frame["banks"]) == ["C3_DIO96_DI"]


def test_no_frame_if_native_runtime_is_stale_or_simulated():
    view = native_view()
    view["runtime"]["age_seconds"] = 2.0
    assert select_frame({}, view) is None
    view = native_view()
    view["runtime"]["latest"]["simulated"] = True
    assert select_frame({}, view) is None


def test_buffer_discards_duplicates_and_oldest_frames_but_accepts_new_sessions():
    buffer = RamBuffer(capacity=2)
    frame = select_frame({}, native_view())
    for sequence in (23, 23, 22, 24, 25):
        buffer.append(dict(frame, sequence=sequence))
    assert [item["sequence"] for item in json.loads(buffer.recent(2))] == [24, 25]
    buffer.append(dict(frame, session_id="restarted", sequence=1))
    assert [item["sequence"] for item in json.loads(buffer.recent(2))] == [25, 1]
    assert buffer.status()["total"] == 4
    assert buffer.status()["evicted"] == 2
