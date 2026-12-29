import importlib
import json
import struct
import sys
import threading
import time
from contextlib import contextmanager
from types import SimpleNamespace

import numpy as np
import pytest


def test_dcam_enumeration_and_camera_open_share_one_sdk_reference(monkeypatch):
    module = importlib.import_module("DeviceServers.cameras.hamamatsu_streak.dcam_readout_probe")
    camera = SimpleNamespace(get_device_info=lambda: SimpleNamespace(model=module.READOUT_MODEL))
    calls = []

    @contextmanager
    def sdk_reference():
        calls.append("retain SDK")
        try:
            yield
        finally:
            calls.append("release temporary reference")

    def enumerate_devices():
        calls.append("enumerate")
        return 1

    def open_camera(*, idx):
        assert idx == 0
        calls.append("open camera")
        return camera

    driver = SimpleNamespace(libctl=SimpleNamespace(temp_open=sdk_reference),
                             get_cameras_number=enumerate_devices, DCAMCamera=open_camera)
    monkeypatch.setitem(sys.modules, "pylablib.devices.DCAM", SimpleNamespace(DCAM=driver))
    monkeypatch.setattr(module, "require_exclusive_readout", lambda: calls.append("verify exclusive"))
    assert module.open_readout()[0] is camera
    assert calls == ["verify exclusive", "retain SDK", "enumerate", "open camera", "release temporary reference"]


class FakeCamera:
    def __init__(self):
        self.trigger = "ext"
        self.running = False
        self.closed = False
        self.frame = None
        self.pending_frames = []
        self.properties = {}
        self.geometry = (0, 2, 0, 2, 1, 1)
        self.exposure = 0.025
        self.threads = set()

    def record_thread(self):
        self.threads.add(threading.get_ident())

    def close(self):
        self.record_thread()
        self.closed = True

    def get_detector_size(self):
        self.record_thread()
        return (2048, 2048)

    def get_roi(self):
        self.record_thread()
        return self.geometry

    def set_roi(self, *geometry):
        self.record_thread()
        self.geometry = geometry

    def get_exposure(self):
        self.record_thread()
        return self.exposure

    def set_exposure(self, seconds):
        self.record_thread()
        self.exposure = seconds + 0.000004

    def acquisition_in_progress(self):
        self.record_thread()
        return self.running

    def get_attribute_value(self, name):
        self.record_thread()
        return self.properties.get(name, 0)

    def set_attribute_value(self, name, value):
        self.record_thread()
        if name == "TRIGGER GLOBAL EXPOSURE" and getattr(self, "buffer_allocated", False):
            raise RuntimeError("Release buffers before changing global exposure")
        self.properties[name] = value

    def read_oldest_image(self, *, peek, return_info):
        self.record_thread()
        assert self.running and not peek and return_info
        return self.pending_frames.pop(0) if self.pending_frames else None

    def get_trigger_mode(self):
        self.record_thread()
        return self.trigger

    def set_trigger_mode(self, value):
        self.record_thread()
        self.trigger = value
        return value

    def start_acquisition(self, *, mode, nframes):
        self.record_thread()
        assert mode == "sequence" and nframes == (16 if self.trigger == "int" else 8)
        self.running = True
        self.buffer_allocated = True

    def stop_acquisition(self):
        self.record_thread()
        self.running = False

    def clear_acquisition(self):
        self.stop_acquisition()
        self.buffer_allocated = False

    def read_newest_image(self, *, peek, return_info):
        self.record_thread()
        assert peek and return_info and self.running
        return self.frame


@pytest.fixture
def session(monkeypatch):
    tango = sys.modules["tango"]
    monkeypatch.setattr(tango, "DevUShort", int, raising=False)
    monkeypatch.setattr(tango, "DevLong64", int, raising=False)
    monkeypatch.setattr(tango.server.Device, "delete_device", lambda self: None, raising=False)
    monkeypatch.setattr(tango.server.Device, "set_status", lambda self, status: None, raising=False)
    dcam = importlib.import_module("DeviceServers.cameras.hamamatsu_streak.DS_HAMAMATSU_DCAM")
    camera = FakeCamera()
    opened = []

    def open_camera():
        camera.record_thread()
        opened.append(True)
        return camera, SimpleNamespace(model="C13440-20CU", serial_number="S/N: 303256")

    monkeypatch.setattr(dcam, "open_readout", open_camera)
    device = dcam.DS_HAMAMATSU_DCAM()
    device.init_device()
    try:
        yield dcam, device, camera, opened
    finally:
        device.delete_device()


def test_explicit_lifecycle_and_full_resolution_unsigned_readback(session):
    dcam, proxy, camera, opened = session
    assert proxy.get_state() == dcam.DevState.OFF
    assert opened == []
    with pytest.raises(RuntimeError, match="OpenReadout"):
        proxy.StartLive()
    proxy.OpenReadout()
    proxy.OpenReadout()
    assert opened == [True]
    assert proxy.model() == "C13440-20CU"
    assert proxy.get_state() == dcam.DevState.ON
    assert not proxy.acquisition_active()
    proxy.StartLive()
    assert proxy.get_state() == dcam.DevState.RUNNING
    assert proxy.acquisition_active()
    assert camera.trigger == "int"
    with pytest.raises(RuntimeError, match="Waiting for a DCAM frame"):
        _ = proxy.raw_frame()
    assert proxy.get_state() == dcam.DevState.RUNNING
    assert proxy.frame_stamp() == -1
    image = np.array([[0, 65535], [1234, 49999]], dtype=np.uint16)
    camera.frame = (image, SimpleNamespace(timestamp_us=17_941_000_000_123_456, framestamp=42))
    np.testing.assert_array_equal(proxy.raw_frame(), image)
    assert proxy.raw_frame().dtype == np.uint16
    assert proxy.frame_timestamp_us() == 17_941_000_000_123_456
    assert proxy.frame_stamp() == 42
    proxy.StopLive()
    assert proxy.get_state() == dcam.DevState.ON
    assert proxy.frame_stamp() == -1
    assert not camera.running
    assert camera.trigger == "ext"
    proxy.CloseReadout()
    assert proxy.get_state() == dcam.DevState.OFF
    assert camera.closed
    assert len(camera.threads) == 1


def test_roi_and_exposure_are_read_back_and_match_frame_geometry(session):
    _, proxy, camera, _ = session
    proxy.OpenReadout()
    assert proxy.detector_size() == (2048, 2048)
    with pytest.raises(ValueError, match="within"):
        proxy.SetROI([0, 2049, 0, 2048, 1])
    assert camera.geometry == (0, 2, 0, 2, 1, 1)
    expected_roi = (352, 1632, 516, 1532, 2, 2)
    assert proxy.SetROI(expected_roi[:5]) == expected_roi
    assert proxy.sensor_roi() == expected_roi
    proxy.write_exposure_ms(10)
    assert proxy.exposure_ms() == pytest.approx(10.004)
    proxy.StartLive()
    with pytest.raises(RuntimeError, match="StopLive"):
        proxy.SetROI([0, 2048, 0, 2048, 1])
    with pytest.raises(RuntimeError, match="StopLive"):
        proxy.write_exposure_ms(25)
    camera.frame = (np.zeros((508, 640), dtype=np.uint16), SimpleNamespace(timestamp_us=123, framestamp=7))
    assert proxy.raw_frame().shape == (508, 640)
    proxy.StopLive()
    assert len(camera.threads) == 1


def test_rejects_other_model_and_closes_it(session, monkeypatch):
    dcam, proxy, camera, _ = session
    monkeypatch.setattr(dcam, "open_readout", lambda: (camera, SimpleNamespace(model="C11440-36U")))
    with pytest.raises(RuntimeError, match="Expected C13440-20CU"):
        proxy.OpenReadout()
    assert camera.closed
    assert proxy.get_state() == dcam.DevState.FAULT
    proxy.CloseReadout()
    assert proxy.get_state() == dcam.DevState.OFF


@pytest.mark.parametrize("shutter", ["Open", "Closed"])
def test_dark_software_trigger_uses_the_selected_sweep(session, monkeypatch, shutter):
    _, device, _, _ = session
    starts = []
    monkeypatch.setattr(device, "_start_synchronized_live", lambda sweep, **settings: starts.append((sweep, settings)))
    device.StartSynchronizedDarkAt(["50 us", "10", shutter])
    assert starts == [("50 us", {"accept_open": shutter == "Open", "software_rate": 10,
                                 "open_shutter": shutter == "Open"})]


@pytest.mark.parametrize("recording", [False, True])
def test_synchronized_sweep_rearms_once_per_camera_frame_without_client_reads(session, monkeypatch, recording):
    dcam, proxy, camera, _ = session
    camera.properties = dict.fromkeys(dcam.SWEEP_SENSOR_PROPERTIES, 0)
    head_values = {"ALL": "verified", "OPE": "OPE", "VSR": "VSR 1US", "SHT": "SHT C", "MCP": "MCP 0",
                   "GMD": "GMD N", "VTM": "VTM S", "VTS": "VTS P", "VTL": "VTL 1.0V"}
    commands = []
    reads = []
    received = threading.Event()

    class Head:
        def read(self, key):
            reads.append(key)
            return head_values[key]

        def write(self, value):
            commands.append(value)
            head_values["SHT"] = value

        def rearm(self):
            commands.append("VRT")
            if commands.count("VRT") == 3:
                received.set()

        def close(self):
            commands.append("closed")

    monkeypatch.setattr(dcam, "C13410Usb", Head)
    proxy.OpenReadout()
    proxy.write_exposure_ms(10)
    proxy.StartSynchronizedLive()
    assert camera.trigger == "ext"
    assert camera.properties == dcam.SWEEP_SENSOR_PROPERTIES
    armed = json.loads(proxy.ReadoutConfiguration())["streak_head_arm_readbacks"]
    assert armed == head_values
    assert [reads.count(key) for key in ("VSR", "GMD", "VTM", "VTS", "VTL")] == [1, 1, 1, 1, 1]
    if recording:
        proxy.BufferContinuousSequence()
    for stamp in (7, 8):
        frame = np.full((2, 2), 10 if stamp == 7 else 100, dtype=np.uint16)
        camera.pending_frames.append((frame, SimpleNamespace(timestamp_us=stamp * 100_000, framestamp=stamp)))
    assert received.wait(1)
    deadline = time.monotonic() + 1
    while proxy.sweep_frame_count() != 2 and time.monotonic() < deadline:
        time.sleep(.001)
    assert proxy.sweep_frame_count() == 2
    for _ in range(2):
        np.testing.assert_array_equal(proxy.raw_frame(), frame)
    assert proxy.frame_stamp() == 8
    assert proxy.ReadPreviewFrame() == (
        "vd2-preview-v1", struct.pack("<qqHH4H", 800_000, 8, 2, 2, 100, 100, 100, 100),
    )
    encoding, display = proxy.ReadLiveDisplay([5, 1, 1, 0])
    assert encoding == "vd2-live-display-v1"
    assert dcam.LIVE_DISPLAY_HEADER.unpack_from(display) == (800_000, 8, 2, 2, 1)
    np.testing.assert_array_equal(np.frombuffer(display, dtype="<f4", offset=dcam.LIVE_DISPLAY_HEADER.size),
                                  np.full(4, 1000))
    assert proxy.ReadOpticalDensityFrames([2, 1, 1, 1, 0]) == ("vd2-live-wait", b"")
    encoding, alternate = proxy.ReadOpticalDensityFrames([1, 1, 1, 1, 0])
    assert encoding == "vd2-od-means-v1"
    np.testing.assert_array_equal(np.frombuffer(alternate, dtype="<f4", offset=dcam.LIVE_DISPLAY_HEADER.size),
                                  [10] * 4 + [100] * 4)
    if recording:
        encoding, captured = proxy.ReadSequenceFrame()
        assert encoding == "vd2-frame-v1"
        assert struct.unpack_from("<qq", captured) == (700_000, 7)
        np.testing.assert_array_equal(np.frombuffer(captured, dtype="<u2", offset=16), np.full(4, 10))
    assert proxy.sweep_vrt_count() == 3
    proxy.StopLive()
    assert commands == ["SHT O", "VRT", "VRT", "VRT", "SHT C", "closed"]
    assert camera.properties == dict.fromkeys(dcam.SWEEP_SENSOR_PROPERTIES, 0)
    assert len(camera.threads) == 1


@pytest.fixture
def ready_with_head(session, monkeypatch):
    dcam, device, camera, _ = session

    class Head:
        values = {"ALL": "verified", "OPE": "OPE", "VSR": "VSR 1US", "SHT": "SHT C", "MCP": "MCP 0",
                  "GMD": "GMD N", "VTM": "VTM S", "VTS": "VTS P", "VTL": "VTL 1.0V"}
        events = []
        unknown_gain = False
        reject_reset = False

        def read(self, key):
            camera.record_thread()
            if key == "MCP" and self.unknown_gain:
                return "invalid"
            return self.values[key]

        def write(self, command):
            camera.record_thread()
            self.events.append(command)
            if command == "MCP 2" and self.reject_reset:
                self.unknown_gain = True
            if command == "MCP 0" and not self.reject_reset:
                self.unknown_gain = False
            self.values[command.split()[0]] = command

        def rearm(self):
            camera.record_thread()
            self.events.append("VRT")

        def close(self):
            camera.record_thread()
            self.events.append("close")

    head = Head()
    monkeypatch.setattr(dcam, "C13410Usb", lambda: head)
    device.OpenReadout()
    device.write_exposure_ms(10)
    return dcam, device, camera, head


@pytest.fixture
def gain_live(ready_with_head):
    dcam, device, camera, head = ready_with_head
    device.StartSynchronizedLive()
    return dcam, device, camera, head


@pytest.mark.parametrize("origin", [1, 2])
def test_full_od_window_survives_first_half_of_next_pair(gain_live, origin):
    dcam, device, camera, _ = gain_live
    window = dcam.MAX_LIVE_AVERAGE

    def publish(first, last):
        for i in range(first, last + 1):
            info = SimpleNamespace(timestamp_us=i * 100_000, framestamp=i)
            camera.pending_frames.append((np.full((2, 2), i, dtype=np.uint16), info))
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            if device._display_frames and device._display_frames[-1][0] == last:
                return
            time.sleep(.001)
        pytest.fail("Simulated camera did not publish its frames")

    def snapshots():
        return (device.ReadOpticalDensityFrames([window, origin, 1, 1, 1]),
                device.ReadLiveDisplay([window, origin, 1, 1]))

    end = origin + 2 * window - 1
    publish(1, end)
    before = snapshots()
    assert before[0][0] == "vd2-od-means-v1"
    assert before[1][0] == "vd2-live-display-v1"
    publish(end + 1, end + 1)
    assert snapshots() == before
    publish(end + 2, end + 2)
    for _, packet in snapshots():
        assert dcam.LIVE_DISPLAY_HEADER.unpack_from(packet) == (
            (end + 2) * 100_000,
            end + 2,
            2,
            2,
            window,
        )
    assert len(device._display_frames) == 2 * window + 1
    device.StopLive()
    assert not device._display_frames


@pytest.mark.parametrize("synchronized", [False, True])
def test_late_start_stops_on_sdk_thread_and_never_arms_after_timeout(
        ready_with_head, monkeypatch, synchronized):
    dcam, device, camera, head = ready_with_head
    released = threading.Event()
    start = camera.start_acquisition
    camera.properties = dict.fromkeys(dcam.SWEEP_SENSOR_PROPERTIES, 0)
    previous = camera.properties.copy()
    camera.trigger = "software"
    initial = camera.trigger
    status = []
    monkeypatch.setattr(device, "set_status", status.append)

    def late_start(**kwargs):
        assert released.wait(3)
        start(**kwargs)

    monkeypatch.setattr(camera, "start_acquisition", late_start)
    monkeypatch.setattr(dcam, "SDK_TIMEOUT_S", .05)
    try:
        with pytest.raises(RuntimeError, match="timed out"):
            (device.StartSynchronizedLive if synchronized else device.StartLive)()
        assert device.get_state() == dcam.DevState.FAULT
        with pytest.raises(RuntimeError, match="still running"):
            device.CloseReadout()
        with pytest.raises(RuntimeError, match="fault"):
            device.StartLive()
    finally:
        released.set()
    device._pending.result(timeout=2)
    assert not camera.running and not camera.closed
    assert camera.trigger == initial and camera.properties == previous
    assert head.events == (["close"] if synchronized else [])
    assert head.values["SHT"] == "SHT C"
    assert device._sweep_token is None and device._sweep_head is None
    assert device.get_state() == dcam.DevState.FAULT
    assert "Acquisition stopped" in status[-1]
    device.CloseReadout()
    assert device.get_state() == dcam.DevState.OFF
    assert len(camera.threads) == 1


def test_timeout_reading_sensor_settings_skips_later_writes(ready_with_head, monkeypatch):
    dcam, device, camera, head = ready_with_head
    released = threading.Event()
    writes = []
    camera.trigger = "software"

    def delayed_read(name):
        assert released.wait(3)
        return -1

    monkeypatch.setattr(camera, "get_attribute_value", delayed_read)
    monkeypatch.setattr(camera, "set_attribute_value", lambda *args: writes.append(args))
    monkeypatch.setattr(dcam, "SDK_TIMEOUT_S", .05)
    try:
        with pytest.raises(RuntimeError, match="timed out"):
            device.StartSynchronizedLive()
    finally:
        released.set()
    device._pending.result(timeout=2)
    assert not writes and not camera.running and head.events == ["close"]
    assert camera.trigger == "software"


def test_timeout_during_shutter_open_closes_it_and_skips_rearm(ready_with_head, monkeypatch):
    dcam, device, camera, head = ready_with_head
    released = threading.Event()
    write = head.write

    def late_write(value):
        if value == "SHT O":
            assert released.wait(3)
        write(value)

    monkeypatch.setattr(head, "write", late_write)
    monkeypatch.setattr(dcam, "SDK_TIMEOUT_S", .05)
    try:
        with pytest.raises(RuntimeError, match="timed out"):
            device.StartSynchronizedLive()
    finally:
        released.set()
    device._pending.result(timeout=2)
    assert head.events == ["SHT O", "SHT C", "close"]
    assert not camera.running and device.get_state() == dcam.DevState.FAULT


def test_late_start_cleanup_failure_is_visible_and_can_be_retried(ready_with_head, monkeypatch):
    dcam, device, camera, _ = ready_with_head
    released = threading.Event()
    start, stop = camera.start_acquisition, camera.stop_acquisition
    status = []
    monkeypatch.setattr(device, "set_status", status.append)

    def delayed(**kwargs):
        assert released.wait(3)
        start(**kwargs)

    monkeypatch.setattr(camera, "start_acquisition", delayed)
    monkeypatch.setattr(camera, "stop_acquisition", lambda: None)
    monkeypatch.setattr(dcam, "SDK_TIMEOUT_S", .05)
    try:
        with pytest.raises(RuntimeError, match="timed out"):
            device.StartLive()
    finally:
        released.set()
    with pytest.raises(RuntimeError, match="still acquiring"):
        device._pending.result(timeout=2)
    assert device.get_state() == dcam.DevState.FAULT
    assert "cleanup failed" in status[-1]
    monkeypatch.setattr(camera, "stop_acquisition", stop)
    device.CloseReadout()
    assert not camera.running and camera.closed


def test_live_mcp_gain_requires_a_configured_limit_and_uses_the_live_owner(gain_live):
    dcam, device, camera, head = gain_live
    assert device.live_mcp_gain_limit() == 0
    with pytest.raises(ValueError, match="Only gain 0"):
        device.SetLiveMcpGain(2)
    device.live_mcp_gain_max = 64
    with pytest.raises(ValueError, match="Only gain 0"):
        device.SetLiveMcpGain(2)
    assert head.events == ["SHT O", "VRT"]

    device.live_mcp_gain_max = 4
    with pytest.raises(ValueError, match="between 0 and 4"):
        device.SetLiveMcpGain(5)
    assert device.SetLiveMcpGain(2) == 2
    assert json.loads(device.ReadoutConfiguration())["mcp_gain"] == 2
    assert device.get_state() == dcam.DevState.RUNNING
    assert camera.running

    device.CloseReadoutKeepShutter()
    assert head.events == ["SHT O", "VRT", "MCP 2", "MCP 0", "close"]
    assert head.values["SHT"] == "SHT O"
    assert len(camera.threads) == 1


def test_live_mcp_gain_blocks_changes_during_sequence(gain_live):
    dcam, device, _, head = gain_live
    device.live_mcp_gain_max = 4
    device.BufferSequence(2)
    with pytest.raises(RuntimeError, match="Finish the VD2 recording"):
        device.SetLiveMcpGain(2)
    assert device.get_state() == dcam.DevState.RUNNING
    assert head.events == ["SHT O", "VRT"]


def test_unverified_gain_fault_closes_shutter_and_retains_head_until_zero(gain_live):
    dcam, device, camera, head = gain_live
    device.live_mcp_gain_max = 4
    head.reject_reset = True
    try:
        with pytest.raises(RuntimeError, match="Acquisition cleanup failed.*did not verify MCP 0"):
            device.SetLiveMcpGain(2)
        assert device.get_state() == dcam.DevState.FAULT
        assert head.events == ["SHT O", "VRT", "MCP 2", "SHT C", "MCP 0"]
        assert head.values["SHT"] == "SHT C"
        assert not camera.running
        assert json.loads(device.ReadoutConfiguration())["mcp_gain"] is None
    finally:
        head.reject_reset = False
    device.CloseReadout()
    assert head.events[-2:] == ["MCP 0", "close"]
    assert device.get_state() == dcam.DevState.OFF


def test_timed_out_gain_turns_off_and_resets_after_the_native_write_returns(gain_live, monkeypatch):
    dcam, device, camera, head = gain_live
    device.live_mcp_gain_max = 4
    release = threading.Event()
    write = head.write

    def slow_gain_write(command):
        if command == "MCP 2":
            assert release.wait(2)
        write(command)

    monkeypatch.setattr(dcam, "SDK_TIMEOUT_S", .05)
    monkeypatch.setattr(head, "write", slow_gain_write)
    try:
        with pytest.raises(RuntimeError, match="timed out"):
            device.SetLiveMcpGain(2)
        with pytest.raises(RuntimeError, match="still running"):
            device.CloseReadout()
    finally:
        release.set()
    device._pending.result(timeout=1)
    assert head.events[-4:] == ["MCP 2", "SHT C", "MCP 0", "close"]
    assert not camera.running


def test_close_refuses_to_race_a_timed_out_call(session, monkeypatch):
    dcam, proxy, camera, _ = session
    release = threading.Event()
    returned = threading.Event()

    def slow_open():
        try:
            assert release.wait(2)
            return camera, SimpleNamespace(model="C13440-20CU", serial_number="S/N: 303256")
        finally:
            returned.set()

    monkeypatch.setattr(dcam, "OPEN_TIMEOUT_S", 0.05)
    monkeypatch.setattr(dcam, "open_readout", slow_open)
    try:
        with pytest.raises(RuntimeError, match="timed out"):
            proxy.OpenReadout()
        assert proxy.get_state() == dcam.DevState.FAULT
        with pytest.raises(RuntimeError, match="still running"):
            proxy.CloseReadout()
        assert not camera.closed
    finally:
        release.set()
    assert returned.wait(1)
    proxy._pending.result(timeout=1)
    proxy.CloseReadout()
    assert camera.closed
    assert proxy.get_state() == dcam.DevState.OFF


def test_idle_worker_does_not_keep_last_successful_focus_window(session):
    import weakref

    _, device, _, _ = session
    window = device._sdk(lambda: [np.zeros((128, 128), dtype="uint16") for _ in range(16)])
    frames = [weakref.ref(image) for image in window]
    del window
    # Ensure the executor has dropped its local work item without replacing
    # the device's last pending call with another SDK operation.
    device._worker.submit(lambda: None).result(timeout=2)
    assert not any(ref() is not None for ref in frames)


@pytest.mark.parametrize(
    ("acquired", "window", "floor"),
    [(0, 3, 0), (2, 5, 1), (19, 16, 0), (8, 6, 6), (8, 6, 8), (8, 6, 9)],
)
def test_focus_preview_averages_before_reused_sdk_buffer_changes(
    session, acquired, window, floor
):
    dcam, device, camera, _ = session
    device.OpenReadout()
    device.StartLive()
    camera.get_frames_status = lambda: SimpleNamespace(acquired=acquired)
    source = np.random.default_rng(42).integers(
        65536, size=(acquired, 2, 2), dtype="uint16"
    )
    source[:, 0, 0] = 65535

    def read(bounds, *, peek, return_info):
        camera.record_thread()
        assert acquired and bounds == (max(0, acquired - window), acquired)
        assert peek and return_info
        indices = range(*bounds)

        def reused_buffer():
            buf = np.empty((2, 2), dtype="uint16").T
            for i in indices:
                buf[:] = source[i]
                yield buf

        return reused_buffer(), [
            SimpleNamespace(frame_index=i, timestamp_us=123 + i, framestamp=87 + i)
            for i in indices
        ]

    camera.read_multiple_images = read
    result = device.ReadLiveDisplay([window, 0, 1, floor])
    expected = source[max(0, acquired - window, floor - 1) :]
    if len(expected):
        header = dcam.LIVE_DISPLAY_HEADER.pack(
            122 + acquired, 86 + acquired, 2, 2, len(expected)
        )
        assert result == (
            "vd2-live-display-v1",
            header + expected.mean(axis=0, dtype="<f4").tobytes(),
        )
    else:
        assert result == ("vd2-live-wait", b"")
    assert len(camera.threads) == 1


def test_fault_does_not_pin_failed_focus_read_until_manual_close(session):
    import gc
    import weakref

    dcam, device, camera, _ = session
    device.OpenReadout()
    device.StartLive()
    camera.get_frames_status = lambda: SimpleNamespace(acquired=1)
    frames = []

    def malformed_read(*args, **kwargs):
        bad = np.zeros((128, 128), dtype="uint16")
        frames.append(weakref.ref(bad))
        return [bad], [SimpleNamespace()]

    camera.read_multiple_images = malformed_read
    with pytest.raises(RuntimeError, match="Unexpected DCAM raw frame"):
        device.ReadLiveDisplay([1, 0, 1, 0])
    assert device.get_state() == dcam.DevState.FAULT
    device._worker.submit(lambda: None).result(timeout=2)
    gc.collect()
    assert frames[0]() is None
