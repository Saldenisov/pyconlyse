import sys
from threading import Event, RLock
from types import SimpleNamespace
from unittest.mock import Mock, call

import numpy as np
import pytest


class CameraNode:
    def __init__(self, value, minimum=None, maximum=None):
        self.value = value
        self.Min = minimum
        self.Max = maximum

    def GetValue(self):
        return self.value

    def SetValue(self, value):
        self.value = value

    __call__ = GetValue


class FakeCamera:
    def __init__(self):
        self.open = True
        self.active = False
        self.events = []
        self.rejected_node = None
        self.DeviceUserID = CameraNode("Offline camera")
        self.TriggerMode = CameraNode("Off")
        self.TriggerSource = CameraNode("Line1")
        self.TriggerDelayAbs = CameraNode(0.0)
        self.ExposureTimeAbs = CameraNode(80.0, 15.0, 800.0)
        self.GainRaw = CameraNode(2, 0, 10)
        self.Width = CameraNode(320, 2, 1280)
        self.Height = CameraNode(240, 2, 1024)
        self.OffsetX = CameraNode(0, 0, 960)
        self.OffsetY = CameraNode(0, 0, 784)
        self.PixelFormat = CameraNode("Mono8")
        self.BinningHorizontal = CameraNode(1)
        self.BinningVertical = CameraNode(1)
        self.ResultingFrameRateAbs = CameraNode(12.5)
        self.SensorReadoutMode = CameraNode("Normal")
        self.RetrieveResult = Mock(side_effect=AssertionError("unscripted grab"))

    def __setattr__(self, name, value):
        node = self.__dict__.get(name)
        if isinstance(node, CameraNode):
            self.events.append(("set", name, value))
            if name == self.rejected_node:
                raise RuntimeError("unsupported node value")
            node.SetValue(value)
        else:
            super().__setattr__(name, value)

    def IsOpen(self):
        return self.open

    def Open(self):
        self.events.append(("open",))
        self.open = True

    def Close(self):
        assert not self.active
        self.events.append(("close",))
        self.open = False

    def IsGrabbing(self):
        return self.active

    def StartGrabbing(self, strategy):
        assert self.open
        self.events.append(("start", strategy))
        self.active = True

    def StopGrabbing(self):
        self.events.append(("stop",))
        self.active = False

    def GetDeviceInfo(self):
        return SimpleNamespace(
            GetSerialNumber=lambda: "B-TEST-1",
            GetModelName=lambda: "Test sensor",
        )


class PylonError(Exception):
    pass


class PylonTimeout(PylonError):
    pass


class FakeWorker:
    def __init__(self, *, target, args):
        self.target = target
        self.args = args
        self.daemon = False
        self.alive = False
        self.join = Mock(side_effect=lambda timeout: setattr(self, "alive", False))

    def start(self):
        self.alive = True

    def is_alive(self):
        return self.alive


class GrabResult:
    def __init__(self, *, valid=True, success=True):
        self.valid = valid
        self.success = success
        self.Release = Mock()

    def IsValid(self):
        return self.valid

    def GrabSucceeded(self):
        return self.success


@pytest.fixture
def basler(monkeypatch, tmp_path):
    monkeypatch.setitem(sys.modules, "pypylon", None)
    monkeypatch.setitem(sys.modules, "cv2", None)
    monkeypatch.setattr(sys, "path", sys.path.copy())
    monkeypatch.setenv("PYCONLYSE_GLOBAL_CONFIG", str(tmp_path / "unused.json"))
    from DeviceServers.cameras.basler import DS_Basler_camera

    return DS_Basler_camera


@pytest.fixture
def sdk(basler, monkeypatch):
    result = SimpleNamespace(
        GrabStrategy_LatestImageOnly="latest",
        GrabStrategy_OneByOne="one-by-one",
        PixelType_RGB8packed="rgb8",
        OutputBitAlignment_MsbAligned="msb",
        TimeoutHandling_Return="return on timeout",
        GenericException=PylonError,
        TimeoutException=PylonTimeout,
        ImageFormatConverter=SimpleNamespace,
    )
    monkeypatch.setattr(basler, "pylon", result)
    monkeypatch.setattr(basler, "Thread", FakeWorker)
    return result


@pytest.fixture
def device(basler, monkeypatch):
    result = object.__new__(basler.DS_Basler_camera)
    result._state = basler.DevState.OFF
    result._lifecycle_lock = RLock()
    result.device_id = "B-TEST-1"
    result.serial_number = "B-TEST-1"
    result.friendly_name = "Offline camera"
    result.archive_state = {}
    result.latestimage = True
    result.trigger_software = False
    result.info = Mock()
    result.warn = Mock()
    result.error = Mock()
    monkeypatch.setattr(basler.DS_CAMERA_CCD, "init_device", lambda self: None)
    result.init_device()
    return result


@pytest.fixture
def camera(device, sdk, basler):
    result = FakeCamera()
    device.camera = result
    device.set_state(basler.DevState.ON)
    return result


def test_missing_optional_sdk_is_recoverable(device, basler):
    assert basler.pylon is basler.genicam is basler.cv2 is None
    assert device.find_device() == (-1, b"")
    assert (device._device_id_internal, device._uri) == (-1, b"")
    assert device._get_camera_device() is None
    assert device.turn_on_local() == "Basler SDK unavailable: install pypylon on this host."
    device.error.assert_called_once_with("Basler SDK unavailable: install pypylon on this host.")
    assert not device.grabbing


@pytest.mark.parametrize("camera_listed", [False, True])
def test_discovery_errors_do_not_create_handle(device, sdk, camera_listed):
    selected = SimpleNamespace(GetSerialNumber=lambda: device.serial_number)
    other = SimpleNamespace(GetSerialNumber=lambda: "another serial")
    factory = SimpleNamespace(
        EnumerateDevices=Mock(return_value=[other, selected] if camera_listed else [other]),
        CreateDevice=Mock(side_effect=PylonError("transport did not create handle")),
    )
    sdk.TlFactory = SimpleNamespace(GetInstance=lambda: factory)
    sdk.InstantCamera = Mock()

    assert device.find_device() == (-1, b"")
    assert (device._device_id_internal, device._uri) == (-1, b"")
    assert device.camera is None
    sdk.InstantCamera.assert_not_called()
    if camera_listed:
        factory.CreateDevice.assert_called_once_with(selected)
        assert device.device is selected
        device.error.assert_called_once_with("Could not open camera. transport did not create handle")
    else:
        factory.CreateDevice.assert_not_called()
        assert device.device is None
        device.error.assert_called_once_with("Could not find camera.")
    assert device.turn_on_local() == "Could not turn on camera, because it does not exist."


def test_close_stops_grabbing_before_releasing_camera(device, camera, basler):
    worker_start = device.start_grabbing_local()
    assert worker_start == 0
    worker = device.grabbing_thread

    assert device.turn_off_local() == 0
    assert device.turn_off_local() == 0
    assert camera.events == [("start", "latest"), ("stop",), ("close",)]
    assert not camera.open
    assert device.get_state() == basler.DevState.OFF
    worker.join.assert_called_once_with(timeout=1.0)


def test_device_identity_and_read_only_limits(device, camera):
    device.device = camera.GetDeviceInfo()
    device.set_camera_friendly_name(123)

    assert device.friendly_name == device.get_camera_friendly_name() == "123"
    assert device.get_camera_serial_number() == "B-TEST-1"
    assert device.get_camera_model_name() == "Test sensor"
    assert device.get_framerate() == 12.5
    assert device.get_sensor_readout_mode() == "Normal"
    reader, dtype = device.archive_state["State"]
    assert reader() == device.get_state()
    assert dtype == "int8"

    device.set_exposure_time(100.5)
    device.set_trigger_delay(17.25)
    device.set_gain(3)
    assert (device.get_exposure_min(), device.get_exposure_time(), device.get_exposure_max()) == (15.0, 100.5, 800.0)
    assert (device.get_gain_min(), device.get_gain(), device.get_gain_max()) == (0, 3, 10)
    assert device.get_trigger_delay() == 17.25
    assert (device.get_width_min(), device.get_width_max()) == (2, 1280)
    assert (device.get_height_min(), device.get_height_max()) == (2, 1024)


def test_roi_writes_stop_resume_and_refresh_current_limits(device, camera):
    assert device.start_grabbing_local() == 0
    attributes = {
        name: Mock(spec_set=["set_min_value", "set_max_value"])
        for name in device.WRITABLE_RANGE_NODES
    }
    device.get_device_attr = lambda: SimpleNamespace(get_w_attr_by_name=attributes.__getitem__)
    camera.Width.SetValue = Mock(side_effect=camera.Width.SetValue)
    camera.Height.SetValue = Mock(side_effect=camera.Height.SetValue)
    start = camera.StartGrabbing
    stop = camera.StopGrabbing
    camera_calls = Mock()
    camera.StartGrabbing = Mock(side_effect=start)
    camera.StopGrabbing = Mock(side_effect=stop)
    camera_calls.attach_mock(camera.StartGrabbing, "start")
    camera_calls.attach_mock(camera.StopGrabbing, "stop")
    camera_calls.attach_mock(camera.Width.SetValue, "width")
    camera_calls.attach_mock(camera.Height.SetValue, "height")

    device.set_width(640)
    device.set_height(480)
    device.set_offsetX(12)
    device.set_offsetY(24)
    device.set_format_pixel("RGB8")
    device.set_binning_horizontal(2)
    device.set_binning_vertical(3)

    assert camera_calls.mock_calls == [
        call.stop(), call.width(640), call.start("latest"),
        call.stop(), call.height(480), call.start("latest"),
        call.stop(), call.start("latest"),
    ]
    assert (device.get_width(), device.get_height()) == (640, 480)
    assert (device.get_offsetX(), device.get_offsetY()) == (12, 24)
    assert device.get_format_pixel() == "RGB8"
    assert (device.get_binning_horizontal(), device.get_binning_vertical()) == (2, 3)
    assert attributes["width"].set_max_value.call_args_list == [call(1280)] * 4
    assert attributes["height"].set_min_value.call_args_list == [call(2)] * 4
    assert device.grabbing


def test_range_publication_skips_closed_camera_and_logs_single_node_error(device, camera):
    width = Mock(spec_set=["set_min_value", "set_max_value"])
    height = Mock(spec_set=["set_min_value", "set_max_value"])
    width.set_min_value.side_effect = ValueError("unavailable range")
    attrs = {"width": width, "height": height}
    device.WRITABLE_RANGE_NODES = {
        "width": ("Width", int),
        "height": ("Height", int),
    }
    device.get_device_attr = Mock(
        return_value=SimpleNamespace(get_w_attr_by_name=attrs.__getitem__)
    )

    camera.open = False
    device._publish_writable_attribute_ranges()
    device.get_device_attr.assert_not_called()

    camera.open = True
    device._publish_writable_attribute_ranges()
    device.warn.assert_called_once_with("Could not publish width camera limits: unavailable range")
    width.set_max_value.assert_not_called()
    height.set_min_value.assert_called_once_with(2)
    height.set_max_value.assert_called_once_with(1024)


@pytest.mark.parametrize("rejected_node", [None, "TriggerMode"])
def test_initialization_applies_sdk_controls_in_order(device, camera, rejected_node):
    camera.rejected_node = rejected_node
    device.converter = SimpleNamespace()
    device.parameters = {
        "Transport_layer": {"Packet_size": 1500, "Inter-Packet_Delay": 10},
        "Analog_Controls": {
            "GainAuto": "Off",
            "GainRaw": 4,
            "BlackLevelRaw": 0,
            "BalanceRatioRaw": 64,
        },
        "AOI_Controls": {"Width": 800, "Height": 600, "OffsetX": 12, "OffsetY": 24},
        "Acquisition_Controls": {
            "ExposureTimeAbs": 77,
            "TriggerMode": "Trigger Software",
            "TriggerDelayAbs": 17,
            "AcquisitionFrameRateAbs": 33,
            "TriggerSource": "Software",
        },
        "Image_Format_Control": {"PixelFormat": "RGB8"},
    }
    assert device.start_grabbing_local() == 0

    result = device.set_param_after_init_local()

    assert camera.GevSCPSPacketSize == 1500
    assert camera.GevSCPD == 10
    assert (camera.GainAuto, camera.GainRaw(), camera.BlackLevelRaw, camera.BalanceRatioRaw) == (
        "Off", 4, 0, 64
    )
    expected_writes = [
        ("set", "GainRaw", 4),
        ("set", "Width", 800),
        ("set", "Height", 600),
        ("set", "OffsetX", 12),
        ("set", "OffsetY", 24),
        ("set", "TriggerSource", "Software"),
        ("set", "TriggerMode", "Trigger Software"),
    ]
    if rejected_node is None:
        assert result == 0
        assert camera.AcquisitionFrameRateAbs == 33
        assert camera.AcquisitionFrameRateEnable is True
        expected_writes.extend([
            ("set", "TriggerDelayAbs", 17),
            ("set", "ExposureTimeAbs", 77),
        ])
    else:
        assert result == (
            'Error appeared: unsupported node value when setting parameter "TriggerMode" '
            "for camera Device B-TEST-1 Offline camera."
        )
        assert camera.ExposureTimeAbs() == 80
    assert [event for event in camera.events if event[0] == "set"] == [
        *expected_writes, ("set", "PixelFormat", "RGB8"),
    ]
    assert device.trigger_software is True
    assert device.converter.OutputPixelFormat == "rgb8"
    assert device.converter.OutputBitAlignment == "msb"
    assert camera.events[-3:] == [("stop",), ("set", "PixelFormat", "RGB8"), ("start", "latest")]
    assert device.grabbing


def test_closed_camera_rejects_settings_without_writing_nodes(device, camera):
    camera.open = False
    assert device._set_parameters({"GainRaw": 3}) == (
        "Basler_Camera Device B-TEST-1 Offline camera connected states False "
        "Camera grabbing status is False."
    )
    assert camera.GainRaw() == 2
    assert camera.events == []


@pytest.mark.parametrize("reject_write", [False, True])
def test_hardware_trigger_change_resumes_grabbing_even_if_write_fails(device, camera, reject_write):
    assert device.get_trigger_mode() == 0
    assert device.start_grabbing_local() == 0
    if reject_write:
        camera.rejected_node = "TriggerMode"

    device.set_trigger_mode(1)

    assert camera.events == [
        ("start", "latest"), ("stop",), ("set", "TriggerMode", "On"), ("start", "latest"),
    ]
    assert device.grabbing
    assert device.get_trigger_mode() == (0 if reject_write else 1)
    if reject_write:
        assert str(device.error.call_args.args[0]) == "unsupported node value"
    else:
        device.error.assert_not_called()


@pytest.mark.parametrize("visible", [True, False], ids=["beam", "ambient"])
def test_beam_metrics_and_centroid_are_reported_and_archived(device, basler, monkeypatch, visible):
    monkeypatch.setattr(basler, "cv2", object())
    image = np.zeros((48, 64, 3), dtype=np.uint8)
    diagnosis = {
        "status": "beam_visible" if visible else "ambient_light_high",
        "message": "Synthetic frame diagnosis",
        "ambient_light_high": not visible,
        "background_level": 5.5,
        "contrast": 100.75,
        "foreground_fraction": 0.125,
        "area": 123.5 if visible else 0,
        "centroid": (11.4, 17.6) if visible else None,
        "beam_visible": visible,
    }
    analyze = Mock(return_value=diagnosis)
    monkeypatch.setattr(basler, "beam_visibility", analyze)
    device.form_archive_data = Mock(return_value={"archived": "centroid"})
    device.write_to_archive = Mock()
    device.write_center_gravity_threshold(44)

    device.calc_cg(image)

    analyze.assert_called_once_with(image, 44)
    assert device.center_gravity_threshold() == 44
    assert device.cg_valid() is visible
    assert device.cg_area() == diagnosis["area"]
    assert device.beam_visibility_status() == diagnosis["status"]
    assert device.beam_visibility_message() == "Synthetic frame diagnosis"
    assert device.ambient_light_high() is not visible
    assert device.beam_background() == 5.5
    assert device.beam_contrast() == 100.75
    assert device.beam_foreground_fraction() == 0.125
    expected = (11, 18) if visible else (1024, 1024)
    assert device.CG_position == dict(zip(("X", "Y"), expected))
    archive_call = device.form_archive_data.call_args
    np.testing.assert_array_equal(archive_call.args[0], [expected])
    assert archive_call.args[1] == "cg_position"
    assert archive_call.kwargs == {"dt": "uint16"}
    device.write_to_archive.assert_called_once_with({"archived": "centroid"})


def test_missing_cv_disables_centroid_and_skips_archive(device):
    device.write_to_archive = Mock()

    device.calc_cg(np.zeros((12, 12), dtype=np.uint8))

    assert device.CG_position == {"X": 1024, "Y": 1024}
    assert device.cg_valid() is False
    device.warn.assert_called_once_with("OpenCV unavailable; center-of-gravity calculation skipped.")
    device.write_to_archive.assert_not_called()


def test_beam_processing_error_records_invalid_centroid(device, basler, monkeypatch):
    monkeypatch.setattr(basler, "cv2", object())
    monkeypatch.setattr(basler, "beam_visibility", Mock(side_effect=ValueError("invalid frame")))
    device.form_archive_data = Mock()
    device.write_to_archive = Mock()

    device.calc_cg(np.ones((8, 8), dtype=np.uint8))

    assert device.cg_valid() is False
    assert device.cg_area() == 0.0
    assert device.CG_position == {"X": 1024, "Y": 1024}
    assert device.ambient_light_high() is False
    assert device.beam_visibility_status() == "unavailable"
    assert device.beam_visibility_message() == "Beam visibility analysis failed: invalid frame"
    device.warn.assert_called_once_with(device.beam_visibility_message())


def test_wait_stacks_rgb_planes_before_releasing_sdk_buffer(device, camera, sdk):
    pixels = np.arange(18, dtype=np.uint8).reshape((2, 3, 3))
    expected = np.array([[0, 3, 6], [9, 12, 15], [1, 4, 7], [10, 13, 16], [2, 5, 8], [11, 14, 17]])
    device.converter = SimpleNamespace(
        Convert=Mock(return_value=SimpleNamespace(GetArray=lambda: pixels))
    )
    device.calc_cg = Mock()
    stop_event = Event()
    frame = GrabResult()
    interrupted_frame = GrabResult()
    camera.active = True
    grabs = iter((frame, interrupted_frame))

    def retrieve(timeout, policy):
        assert (timeout, policy) == (25, sdk.TimeoutHandling_Return)
        result = next(grabs)
        if result is interrupted_frame:
            stop_event.set()
        return result

    camera.RetrieveResult.side_effect = retrieve
    frame.Release.side_effect = lambda: pixels.fill(255)

    device.wait(25, stop_event)

    frame.Release.assert_called_once_with()
    interrupted_frame.Release.assert_called_once_with()
    device.converter.Convert.assert_called_once_with(frame)
    analyzed = device.calc_cg.call_args.args[0]
    np.testing.assert_array_equal(analyzed.reshape(-1), np.arange(18))
    np.testing.assert_array_equal(device.get_image(), expected)
    device.error.assert_not_called()


def test_wait_warns_about_external_trigger_at_most_once_per_minute(device, camera, basler, monkeypatch):
    camera.TriggerMode.SetValue("On")
    camera.TriggerSource.SetValue("Line2")
    camera.active = True
    stop_event = Event()
    elapsed = iter((59.0, 60.0, 119.0, 120.0))
    monkeypatch.setattr(basler, "time", SimpleNamespace(monotonic=lambda: next(elapsed)))
    invalid_frame = GrabResult(valid=False)
    results = iter((None, invalid_frame, invalid_frame, None))

    def retrieve(timeout, policy):
        result = next(results, stop_event)
        if result is stop_event:
            stop_event.set()
            return None
        return result

    camera.RetrieveResult.side_effect = retrieve

    device.wait(30, stop_event)

    warning = call(
        "No frame received for 30 ms; awaiting external trigger on Line2. Acquisition remains active.", True,
    )
    assert device.warn.call_args_list == [warning, warning]
    assert device._last_trigger_timeout_warning == 120.0
    assert camera.IsGrabbing()
    invalid_frame.Release.assert_not_called()
    device.error.assert_not_called()


def test_wait_stops_on_tenth_failed_grab_and_clears_own_worker(device, camera, basler, monkeypatch):
    assert device.start_grabbing_local() == 0
    worker = device.grabbing_thread
    stop_event = device._grabbing_stop_event
    failed = GrabResult(success=False)
    camera.RetrieveResult.side_effect = [PylonTimeout("timed out")] + [failed] * 9
    camera.TriggerMode.GetValue = Mock(side_effect=PylonError("invalid node"))
    fake_sleep = Mock()
    monkeypatch.setattr(basler, "time", SimpleNamespace(sleep=fake_sleep))
    monkeypatch.setattr(basler, "current_thread", lambda: worker)

    device.wait(30, stop_event)

    assert camera.RetrieveResult.call_count == 10
    assert fake_sleep.call_args_list == [call(0.1)] * 9
    assert failed.Release.call_count == 9
    assert device.error.call_args_list[0] == call("Grabbing error 1/10: timed out")
    assert device.error.call_args_list[-2:] == [
        call("Grabbing error 10/10: Grab failed"),
        call("Too many grabbing errors, stopping grabbing thread"),
    ]
    assert camera.events == [("start", "latest"), ("stop",)]
    assert stop_event.is_set()
    assert device.grabbing_thread is None
    worker.join.assert_not_called()


def test_wait_exits_before_retrieval_if_handle_has_closed(device, camera):
    camera.active = True
    camera.open = False

    device.wait(5)

    camera.RetrieveResult.assert_not_called()
    device.info.assert_any_call("Camera no longer available or not grabbing, stopping wait loop")


@pytest.mark.parametrize("ping_reply", [0, 1], ids=["reachable", "unreachable"])
def test_controller_status_uses_inert_reachability_adapter(device, camera, basler, monkeypatch, ping_reply):
    device.set_status = Mock()
    ping = Mock(return_value=ping_reply)
    monkeypatch.setattr(basler, "os", SimpleNamespace(system=ping))
    device.ip_address = "192.0.2.1"

    assert device.get_controller_status_local() == 0
    device.set_status.assert_called_once_with(basler.DevState.ON)
    ping.assert_not_called()

    device.set_status.reset_mock()
    camera.open = False
    result = device.get_controller_status_local()

    ping.assert_called_once_with("ping -c 1 -n 1 -w 1 192.0.2.1")
    if ping_reply == 0:
        assert result == 0
        device.set_status.assert_called_once_with(basler.DevState.OFF)
    else:
        assert result == "192.0.2.1 is not reachable."
        device.set_status.assert_called_once_with(basler.DevState.FAULT)

    device.camera = None
    assert device.get_controller_status_local() == "Basler camera is not initialized"
    ping.assert_called_once()


def test_start_checks_worker_ownership_and_honors_one_by_one_strategy(device, camera):
    device.latestimage = False
    camera.open = False
    assert device.start_grabbing_local() == "Camera not available or not open"
    assert camera.events == []

    camera.open = True
    assert device.start_grabbing_local() == 0
    assert camera.events == [("start", "one-by-one")]
    worker = device.grabbing_thread
    stop_event = device._grabbing_stop_event
    assert worker.target == device.wait
    assert worker.args == [device.timeoutt, stop_event]
    assert worker.daemon and worker.is_alive()
    assert device.start_grabbing_local() == 0
    assert camera.events == [("start", "one-by-one")]

    camera.active = False
    assert device.start_grabbing_local() == "Previous grabbing thread is still exiting"
    assert device.grabbing_thread is worker
    assert device._grabbing_stop_event is stop_event


def test_grab_start_and_stop_errors_return_sdk_reason(device, camera):
    camera.StartGrabbing = Mock(side_effect=PylonError("stream busy"))
    assert device.start_grabbing_local() == "stream busy"
    assert device.grabbing_thread is None
    device.error.assert_called_once_with("Error starting grabbing: stream busy")

    camera.active = True
    camera.StopGrabbing = Mock(side_effect=PylonError("stop rejected"))
    assert device.stop_grabbing_local() == "stop rejected"
    assert device._grabbing_stop_event.is_set()
    camera.StopGrabbing.assert_called_once_with()
