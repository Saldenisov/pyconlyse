"""VD2 coordinator polling through delayed and interrupted synthetic camera reads."""

from concurrent.futures import ThreadPoolExecutor
import json
from statistics import median
from threading import Barrier, Lock
from time import perf_counter, sleep

import pytest

from tests.unit import test_vd2_coordinator

rig = test_vd2_coordinator.rig


LIVE_READS = ["state", "AcquisitionActive", "SweepFrameCount"]
RESET_READS = [*LIVE_READS, "SweepVrtCount"]


class PollCamera:
    """Expose just the read-only Tango operations permitted during a poll."""

    def __init__(self, camera, *, delay=0):
        self.camera = camera
        self.delay = delay
        self.calls = []
        self.disconnect = None

    def read(self, name):
        self.calls.append(name)
        if self.delay:
            sleep(self.delay)
        if name == self.disconnect:
            raise TimeoutError(f"disconnected during {name}")

    def state(self):
        self.read("state")
        return self.camera.state()

    def status(self):
        self.read("status")
        return "camera stopped"

    @property
    def AcquisitionActive(self):
        self.read("AcquisitionActive")
        return self.camera.AcquisitionActive

    @property
    def SweepFrameCount(self):
        self.read("SweepFrameCount")
        return self.camera.SweepFrameCount

    @property
    def SweepVrtCount(self):
        self.read("SweepVrtCount")
        return self.camera.SweepVrtCount


@pytest.fixture
def paired(rig):
    device, events, camera, *_ = rig
    camera.LiveMcpGainMax = 20
    device.PrepareStandard()
    device.SetStreakMode("Operate")
    device.SetOperatingMcpGain(11)
    device.ArmPaired(1)
    device.FirePaired()
    camera.SweepFrameCount = 8
    camera.SweepVrtCount = 4
    events.clear()
    return device, events, camera


@pytest.mark.parametrize("disconnect", RESET_READS)
def test_disconnect_preserves_pending_reset_burst_gain_and_stop_order(paired, monkeypatch, disconnect):
    device, events, camera = paired
    assert device.ResetStreakTrigger("Do Reset") == "Awaiting next frame reset"
    poll = PollCamera(camera)
    with monkeypatch.context() as patch:
        patch.setattr(device, "_camera", poll)
        poll.disconnect = disconnect
        with pytest.raises(TimeoutError, match=f"disconnected during {disconnect}"):
            device.GetState()
        assert poll.calls == RESET_READS[:RESET_READS.index(disconnect) + 1]

        poll.disconnect = None
        poll.calls.clear()
        pending = json.loads(device.GetState())
        assert pending["values"]["streak_trigger_status"] == "Awaiting next frame reset"
        camera.SweepVrtCount += 1
        camera.SweepFrameCount += 1
        acknowledged = json.loads(device.GetState())
        assert acknowledged["values"]["streak_trigger_status"] == "Reset acknowledged"
        assert acknowledged["frames"] == 9
        assert acknowledged["operating_mcp_gain"] == acknowledged["values"]["mcp_gain"] == 11
        assert acknowledged["live_display"] == pending["live_display"]
        assert acknowledged["live_display"]["paired"]
        assert acknowledged["live_display"]["burst_first_frame"] == 1
        assert json.loads(device.GetState()) == acknowledged
        assert poll.calls == RESET_READS * 2 + LIVE_READS

    assert not events
    device.StopPaired()
    assert events == ["TSRC 5", "BURM 0", ("StopLiveKeepShutter", None)]
    idle = json.loads(device.GetState())
    assert idle["phase"] == "idle" and idle["live_display"]["burst_first_frame"] is None
    assert idle["operating_mcp_gain"] == 11 and idle["values"]["mcp_gain"] == 0


@pytest.mark.parametrize("inactive", [False, True])
def test_fault_short_circuits_counter_reads_and_propagates_status_timeout(paired, monkeypatch, inactive):
    from tango import DevState

    device, events, camera = paired
    device.ResetStreakTrigger("Do Reset")
    poll = PollCamera(camera)
    monkeypatch.setattr(device, "_camera", poll)
    if inactive:
        camera.AcquisitionActive = False
    else:
        camera.current_state = DevState.FAULT
    expected = ["state", "AcquisitionActive", "status"] if inactive else ["state", "status"]
    fault = json.loads(device.GetState())
    assert fault["state"] == "FAULT" and fault["frames"] == 0
    assert fault["error"] == "camera stopped" and "live_display" not in fault
    poll.disconnect = "status"
    with pytest.raises(TimeoutError, match="disconnected during status"):
        device.GetState()
    assert poll.calls == expected * 2
    assert not events


def test_refresh_returns_camera_status_after_reading_optics_and_timing(rig, paired, monkeypatch):
    device, events, camera = paired
    _, _, _, generator, optics, *_ = rig
    poll = PollCamera(camera)
    monkeypatch.setattr(device, "_camera", poll)
    optics.active_input_slit_um = 35.
    generator.settings["DLAY? 5"] = "0,0.0007"
    original = generator.command_inout

    def query(command, name):
        assert command == "scpi_query"
        assert not poll.calls
        if name == "BURM?":
            camera.SweepFrameCount += 1
        return original(command, name)

    monkeypatch.setattr(generator, "command_inout", query)
    refreshed = json.loads(device.RefreshInstrumentValues())
    assert poll.calls == LIVE_READS
    assert refreshed["optics"]["slit_width_um"] == 35.
    assert refreshed["values"]["delay_d"] == .0007
    assert refreshed["frames"] == 9
    assert refreshed == json.loads(device.GetState())
    assert poll.calls == LIVE_READS * 2
    assert not events


@pytest.mark.parametrize("viewers", [1, 4])
@pytest.mark.parametrize("delay_ms", [0, 1])
def test_serialized_viewer_polls_read_every_frame(paired, monkeypatch, viewers, delay_ms):
    """Model a serialized device. Report timings with -s, never gate CI on them."""
    device, events, camera = paired
    poll = PollCamera(camera, delay=delay_ms / 1000)
    monkeypatch.setattr(device, "_camera", poll)
    gate = Barrier(viewers, timeout=10)
    dispatch = Lock()

    def request():
        gate.wait()
        start = perf_counter()
        with dispatch:
            camera.SweepFrameCount += 1
            payload = device.GetState()
        return start, perf_counter(), json.loads(payload)["frames"]

    initial = camera.SweepFrameCount
    durations = []
    frames = []
    with ThreadPoolExecutor(max_workers=viewers) as pool:
        for _ in range(10):
            batch = [pool.submit(request) for _ in range(viewers)]
            starts, ends, results = zip(*(task.result() for task in batch))
            durations.append((max(ends) - min(starts)) * 1000)
            frames.extend(results)
    assert sorted(frames) == list(range(initial + 1, initial + 1 + 10 * viewers))
    assert poll.calls == LIVE_READS * (10 * viewers)
    assert not events
    print(f"{viewers} viewer(s), {delay_ms} ms per read, median batch {median(durations[1:]):.3f} ms")
