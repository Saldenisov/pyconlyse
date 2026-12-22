import importlib
import json
import sys
from types import SimpleNamespace

import pytest


@pytest.fixture
def rig(monkeypatch, tmp_path):
    tango = sys.modules["tango"]
    monkeypatch.setattr(tango.server.Device, "set_status", lambda self, status: None, raising=False)
    module = importlib.import_module("DeviceServers.experiments.DS_VD2")
    device = module.DS_VD2()
    device.timing_database = str(tmp_path / 'vd2_timing.sqlite3')
    device.init_device()
    events = []
    now = [100.0]
    monkeypatch.setattr(module, "monotonic", lambda: now[0])

    class Camera:
        current_state = tango.DevState.OFF
        SweepFrameCount = 0
        AcquisitionActive = False
        reject_start = False
        LiveMcpGainMax = 0
        gain = 0
        ExposureMs = 10.0
        SensorROI = ()

        def state(self):
            return self.current_state

        def ReadoutConfiguration(self):
            return json.dumps({"exposure_ms": self.ExposureMs, "mcp_gain": self.gain})

        def command_inout(self, command, value=None):
            events.append((command, value))
            if command == "OpenReadout":
                self.current_state = tango.DevState.ON
            elif command == "SetROI":
                self.SensorROI = (*value, value[-1])
                return self.SensorROI
            elif command in {"StartSynchronizedLiveWithOpenShutterAt", "StartSynchronizedLiveWithClosedShutterAt",
                             "StartSynchronizedDarkAt", "StartLive"}:
                if self.reject_start:
                    raise RuntimeError("Test CCD refused Live")
                self.current_state = tango.DevState.RUNNING
                self.AcquisitionActive = True
            elif command == "StopLiveKeepShutter":
                self.current_state = tango.DevState.ON
                self.AcquisitionActive = False
                self.gain = 0
            elif command in {"CloseReadout", "CloseReadoutKeepShutter"}:
                self.current_state = tango.DevState.OFF
                self.AcquisitionActive = False
                self.gain = 0
            elif command == "SetLiveStreakShutter":
                return value
            elif command == "SetLiveMcpGain":
                self.gain = value
                return value

    class Generator:
        settings = {**{f"DLAY? {i}": "0,+0.0" for i in range(3,10)},
                    **{f"PRES? {i}": "1" for i in range(5)},
                    **{f"{key}? {i}": "0" for key in ("LAMP", "LOFF", "LPOL") for i in range(5)},
                    **{f"PHAS? {i}": "0" for i in range(1, 5)},
                    **{key: "0" for key in ("*IDN?", "TLVL?", "ADVT?", "HOLD?", "INHB?", "TIMB?")},
                    "BURD?": "0", "BURT?": "0", "BURC?": "1", "BURP?": "0.1",
                    "TSRC?": "5", "TRAT?": "5", "BURM?": "0", "DLAY? 2": "0,+0.0020417",
                    "DLAY? 6": "0,+0.0022065", "*OPC?": "1", "LERR?": "0"}

        def state(self):
            return tango.DevState.ON

        def command_inout(self, method, value):
            if method == "scpi_query":
                return self.settings[value]
            events.append(value)
            if value.startswith("DLAY "):
                channel, settings = value.removeprefix("DLAY ").split(",", 1)
                self.settings[f"DLAY? {channel}"] = settings
            elif value == "*SAV 9":
                pass
            elif value.startswith("TRAT "):
                self.settings["TRAT?"] = value.removeprefix("TRAT ")
            elif value.startswith(("BURC ", "BURP ", "BURM ")):
                register, setting = value.split()
                self.settings[f"{register}?"] = setting
            else:
                self.settings["TSRC?"] = value.removeprefix("TSRC ")

    head_mode = ["Focus"]

    def head_readback(command, value=None):
        if command == "ReadMode":
            return head_mode[0]
        if command == "ConfigureSweep":
            head_mode[0] = "Operate"
        elif command == "Park":
            head_mode[0] = "Focus"
        events.append((command, value))
        return value

    ccd, generator = Camera(), Generator()
    lamp = SimpleNamespace(ids=[1, 2, 3, 4], names=["Flash Lamp", "Xe-lamp-CW", "Zaber", "NO plug"], states=[1, 1, 1, 0])
    def write_lamp(command, actions):
        assert command == "set_channels_states"
        events.append(tuple(actions))
        lamp.states[0] = actions[0]
    lamp.command_inout = write_lamp
    class Kymera(SimpleNamespace):
        def __setattr__(self, name, value):
            if name in {"shutter", "wavelength_nm", "grating"}:
                self.writes.append((name, value))
            if name == "grating":
                assert self.shutter == "Closed"
                self.blaze_wavelength_nm = module.GRATING_BLAZE_NM[value]
            if name == "wavelength_nm":
                assert self.shutter == "Closed"
                if self.reject_wavelength:
                    raise RuntimeError("Kymera motion timed out")
            if name == "shutter" and value == "Open" and self.reject_reopen:
                raise RuntimeError("Kymera shutter write timed out")
            super().__setattr__(name, value)

    kymera = Kymera(state=lambda: tango.DevState.ON, shutter="Closed", wavelength_nm=550.,
                    grating=3, blaze_wavelength_nm=500., writes=[],
                    reject_wavelength=False, reject_reopen=False)
    kymera.read_attributes = lambda names: [SimpleNamespace(name=name, value=getattr(kymera, name, 0)) for name in names]
    devices = {device.ccd_device: ccd, device.dg645_device: generator,
               device.kymera_device: kymera, device.lamp_pdu_device: lamp,
               device.camera_pdu_device: SimpleNamespace(ids=[1, 2], states=[1, 1]),
               device.head_device: SimpleNamespace(command_inout=head_readback)}
    monkeypatch.setattr(device, "_proxy", lambda name, timeout=6000: devices[name])
    return device, events, ccd, generator, kymera, lamp, now


@pytest.fixture
def lima_rig(rig, monkeypatch):
    vd2, events, dcam, generator, kymera, lamp, _ = rig
    lima = type(dcam)()
    lima.ReadoutBackend = "LImA/hamamatsu"
    original = vd2._proxy
    monkeypatch.setattr(vd2, "_proxy", lambda name, *args:
                        lima if name == "vd2/camera/lima" else original(name, *args))
    lamp.states[0] = 0
    return vd2, events, dcam, lima, generator, kymera


def test_lima_selection_is_idle_only_and_unprepare_restores_dcam(lima_rig):
    vd2, events, dcam, lima, dg, kymera = lima_rig
    assert json.loads(vd2.GetState())["camera_backend"] == "dcam"
    assert vd2.SetCameraBackend("lima") == "lima"
    assert not events
    with pytest.raises(RuntimeError, match="dedicated dark"):
        vd2.PrepareStandard()
    with pytest.raises(RuntimeError, match="changed"):
        vd2.PrepareDarkCheckout()
    assert not events
    vd2.PrepareLimaDarkCheckout()
    assert vd2._parked_camera is lima
    assert not json.loads(vd2.GetState())["camera_switchable"]
    with pytest.raises(RuntimeError, match="Unprepare"):
        vd2.SetCameraBackend("dcam")
    vd2.StartLive()
    assert lima.AcquisitionActive and not dcam.AcquisitionActive
    assert dg.settings["TSRC?"] == "5"
    with pytest.raises(RuntimeError, match="Unprepare"):
        vd2.SetCameraBackend("dcam")
    vd2.StopLive()
    vd2.SetStreakMode("Operate")
    for action in (vd2.StartLiveWithShutters, vd2.StartAlignmentWithShutters,
                   lambda: vd2.SetSpectrographShutter("Open"), lambda: vd2.SetStreakShutter("Open"),
                   lambda: vd2.SetMcpGain(1), lambda: vd2.SetGateMode("Gate")):
        with pytest.raises(RuntimeError, match="LIMA"):
            action()
    with pytest.raises(ValueError, match="5 Hz"):
        vd2.SetRate(10)
    vd2.StartLive()
    assert lima.AcquisitionActive and kymera.shutter == "Closed"
    assert dg.settings["TSRC?"] == "0"
    configuration = json.loads(vd2.StartPhase("BRUIT"))
    assert configuration["dark_checkout"] and configuration["ccd_trigger"] == "external"
    assert configuration["rate_hz"] == 5 and configuration["dg_trigger_source"] == 0
    assert ("StartSynchronizedLiveWithClosedShutterAt", "1 us") in events
    assert not any(name == "StartSynchronizedDarkAt" for name, *_ in events)
    vd2.Unprepare()
    assert lima.state() == dcam.state() == sys.modules["tango"].DevState.OFF
    assert json.loads(vd2.GetState())["camera_backend"] == "dcam"
    vd2.PrepareStandard()
    assert vd2._parked_camera is dcam


def test_lima_selection_rejects_bad_identity_and_owned_camera(lima_rig):
    vd2, events, dcam, lima, _, _ = lima_rig
    with pytest.raises(ValueError, match="DCAM or LIMA"):
        vd2.SetCameraBackend("vd2/camera/lima")
    for camera in (dcam, lima):
        camera.AcquisitionActive = True
        with pytest.raises(RuntimeError, match="Close"):
            vd2.SetCameraBackend("lima")
        camera.AcquisitionActive = False
    lima.ReadoutBackend = "LImA/simulator"
    with pytest.raises(RuntimeError, match="Hamamatsu"):
        vd2.SetCameraBackend("lima")
    assert json.loads(vd2.GetState())["camera_backend"] == "dcam"
    assert not events


def test_lima_release_failure_preserves_backend_for_retry(lima_rig, monkeypatch):
    vd2, _, _, lima, _, _ = lima_rig
    vd2.SetCameraBackend("lima")
    vd2.PrepareLimaDarkCheckout()
    with monkeypatch.context() as patch:
        patch.setattr(lima, "command_inout", lambda *args: None)
        with pytest.raises(RuntimeError, match="OFF"):
            vd2.Unprepare()
    assert json.loads(vd2.GetState())["camera_backend"] == "lima"
    with pytest.raises(RuntimeError, match="Unprepare"):
        vd2.SetCameraBackend("dcam")
    vd2.Unprepare()
    assert json.loads(vd2.GetState())["camera_backend"] == "dcam"



def test_sweep_profiles_persist_and_restore_a_through_h_on_change_and_prepare(rig):
    vd2, events, _, generator, _, _, _ = rig
    vd2.PrepareStandard()
    assert float(generator.settings["DLAY? 2"].split(",")[1]) == .0021887
    vd2.SetDelay(["e", "0.002207"])
    vd2.SetDelay(["h", "0.00006"])
    saved_one = vd2.SaveTimingProfile("1 µs")
    assert vd2.SetTimeRange("2 us") == "2 us"
    assert generator.settings["DLAY? 6"] == "0,0.0022054"
    vd2.SetDelay(["a", "0.00219"])
    vd2.SetDelay(["e", "0.002206"])
    vd2.SetDelay(["h", "0.00004"])
    vd2.SaveTimingProfile("2 us")
    with pytest.raises(RuntimeError, match="current prepared VD2 sweep"):
        vd2.SaveTimingProfile("1 us")
    assert vd2.SetTimeRange("1 us") == "1 us"
    assert [float(generator.settings[f"DLAY? {channel}"].split(",")[1])
            for channel in (2, 6, 9)] == [.0021887, .002207, .00006]
    assert json.loads(vd2.GetState())["timing_profile"] == {
        "ready": True, "saved_at": saved_one, "edited": False, "calibrated_delay_e_us": 2206.5,
    }
    vd2.Unprepare()
    generator.settings["DLAY? 2"] = "0,0.0020417"
    vd2.init_device()
    vd2.PrepareStandard()
    assert float(generator.settings["DLAY? 2"].split(",")[1]) == .0021887
    assert vd2.SetTimeRange("2 us") == "2 us"
    assert [float(generator.settings[f"DLAY? {channel}"].split(",")[1])
            for channel in (2, 6, 9)] == [.00219, .002206, .00004]
    assert not any(isinstance(event, str) and event.startswith(("*RCL", "*SAV")) for event in events)


def test_save_m9_is_explicit_and_does_not_create_a_sweep_profile(rig):
    vd2, events, _, generator, _, _, _ = rig
    with pytest.raises(RuntimeError, match="Prepare the 1 us VD2 sweep"):
        vd2.SaveDg645M9()
    assert "*SAV 9" not in events
    vd2.PrepareStandard()
    vd2.SetTimeRange("2 us")
    assert json.loads(vd2.GetState())["timing_profile"]["calibrated_delay_e_us"] == 2205.4
    with pytest.raises(RuntimeError, match="Prepare the 1 us VD2 sweep"):
        vd2.SaveDg645M9()
    assert "*SAV 9" not in events
    vd2.SetTimeRange("1 us")
    events.clear()
    saved = vd2.SaveDg645M9()
    assert events == ["*SAV 9"]
    assert json.loads(vd2.GetState())["m9_saved_at"] == saved
    assert vd2._timing_store.load("1 us") is None
    generator.settings["LERR?"] = "9"
    with pytest.raises(RuntimeError, match="did not confirm the save to M9"):
        vd2.SaveDg645M9()
    assert events == ["*SAV 9", "*SAV 9"]

def test_range_updates_head_and_e_then_starts_clock_only_after_arming_camera(rig):
    vd2, events, ccd, generator, kymera, _, _ = rig
    vd2.Prepare()
    events.clear()
    assert vd2.SetTimeRange("2 µs") == "2 us"
    assert events == [("SetShutter", "Closed"), ("ConfigureSweep", "2 us"), "DLAY 6,0,0.0022054"]
    assert generator.settings["DLAY? 2"] == "0,+0.0020417"
    vd2.StartLiveWithShutters()
    assert events[-2:] == [("StartSynchronizedLiveWithOpenShutterAt", "2 us"), "TSRC 0"]
    assert ccd.ExposureMs == 10.0
    assert kymera.shutter == "Open"
    events.clear()
    assert vd2.SetTimeRange("1 us") == "1 us"
    assert events[:4] == ["TSRC 5", ("CloseReadoutKeepShutter", None),
                          ("SetShutter", "Closed"), ("ConfigureSweep", "1 us")]
    assert events[-2:] == [("StartSynchronizedLiveWithOpenShutterAt", "1 us"), "TSRC 0"]
    vd2.StopLive()
    assert events[-2:] == ["TSRC 5", ("CloseReadoutKeepShutter", None)]
    assert kymera.shutter == "Open"
    assert json.loads(vd2.GetState())["phase"] == "idle"


@pytest.mark.parametrize(("mode", "source"), [("Internal", "0"), ("Ext. rising", "1"), ("Ext. falling", "2")])
def test_output_pauses_live_trigger_and_restores_the_selected_source(rig, mode, source):
    vd2, events, ccd, generator, _, _, _ = rig
    vd2.Prepare()
    vd2.SetLiveTriggerSource(mode)
    vd2.StartLiveWithShutters()
    events.clear()

    assert json.loads(vd2.GetDg645Output())["trigger_source"] == mode
    assert json.loads(vd2.SetDg645Output(False))["enabled"] is False
    assert generator.settings["TSRC?"] == "5"
    assert ccd.AcquisitionActive
    assert json.loads(vd2.GetState())["values"]["dg_output"] == "Standby"
    assert json.loads(vd2.SetDg645Output(True))["trigger_source"] == mode
    assert generator.settings["TSRC?"] == source
    assert events == ["TSRC 5", f"TSRC {source}"]
    assert ccd.AcquisitionActive


def test_manual_output_cannot_change_the_source_owned_by_a_recording(rig):
    vd2, events, _, generator, _, _, _ = rig
    vd2.Prepare()
    vd2.StartPhase("BASE")
    events.clear()
    source = generator.settings["TSRC?"]
    with pytest.raises(RuntimeError, match="Finish the VD2 measurement"):
        vd2.SetDg645Output(False)
    assert generator.settings["TSRC?"] == source
    assert events == []


def test_hardware_trigger_selection_while_off_and_external_burst(rig):
    vd2, events, _, generator, _, _, _ = rig
    generator.settings["TRAT?"] = "190"
    vd2.PrepareStandard()
    events.clear()

    assert vd2.SetDg645TriggerSource("Ext. falling") == "Ext. falling"
    assert events == []
    assert json.loads(vd2.GetDg645Output())["selected_trigger_source"] == "Ext. falling"
    assert vd2.SetAlignmentBurst(True) is True
    assert generator.settings["TSRC?"] == "5"
    assert generator.settings["BURM?"] == "1"
    with pytest.raises(RuntimeError, match="Turn off DG645 Burst"):
        vd2.SetDg645TriggerSource("Internal")

    assert json.loads(vd2.SetDg645Output(True))["trigger_source"] == "Ext. falling"
    assert generator.settings["TSRC?"] == "2"
    assert vd2.SetAlignmentBurst(False) is False
    assert generator.settings["TSRC?"] == "2"
    assert vd2.SetDg645TriggerSource("Internal") == "Internal"
    assert events[-3:] == ["TSRC 5", "TRAT 5", "TSRC 0"]
    with pytest.raises(RuntimeError, match="Select an external DG645 trigger"):
        vd2.SetAlignmentBurst(True)
    assert generator.settings["BURM?"] == "0"


def test_alignment_internal_source_keeps_camera_running_and_recording_uses_elyse(rig):
    vd2, events, camera, generator, _, _, _ = rig
    vd2.PrepareStandard()
    vd2.SetStreakMode("Operate")
    vd2.SetDg645TriggerSource("Internal")
    vd2.StartAlignmentWithShutters()
    assert generator.settings["TSRC?"] == "0"
    assert camera.AcquisitionActive
    vd2.SetDg645TriggerSource("Ext. falling")
    vd2.SetAlignmentBurst(True)
    assert generator.settings["TSRC?"] == "2"
    assert generator.settings["BURM?"] == "1"
    assert camera.AcquisitionActive

    vd2.StopLive()
    vd2.PrepareMeasurement()
    assert generator.settings["TSRC?"] == "1"
    assert camera.AcquisitionActive
    events.clear()
    with pytest.raises(RuntimeError, match="Finish the VD2 measurement"):
        vd2.SetDg645TriggerSource("Internal")
    assert events == []


def test_alignment_burst_is_independent_of_flash_lamp_power(rig):
    vd2, _, camera, generator, _, lamp, _ = rig
    lamp.states[0] = 0
    vd2.PrepareStandard()
    vd2.SetStreakMode("Operate")
    vd2.StartAlignmentWithShutters()
    assert vd2.SetAlignmentBurst(True) is True
    assert json.loads(vd2.GetDg645Output())["burst_enabled"] is True
    assert generator.settings["TSRC?"] == "1"
    assert camera.AcquisitionActive
    assert lamp.states[0] == 0


@pytest.mark.parametrize("sweep", ["1 us", "10 us", "50 us", "2 ms"])
def test_paired_mode_arms_before_the_first_burst_and_returns_to_five_hz(rig, sweep):
    vd2, events, ccd, generator, _, lamp, _ = rig
    vd2.Prepare()
    vd2.SetTimeRange(sweep)
    lamp.states[0] = int(sweep == "1 us")
    vd2.SetRate(10)
    with pytest.raises(RuntimeError, match="together"):
        vd2.StartPhase("ABSORPTION")
    armed = json.loads(vd2.ArmPaired(1))
    assert armed["rate_hz"] == 10 and armed["time_range"] == sweep
    assert ("StartSynchronizedLiveWithOpenShutterAt", sweep) in events
    assert generator.settings["TSRC?"] == "5" and generator.settings["BURM?"] == "0"
    assert ("BufferContinuousSequence", None) in events
    vd2.FirePaired()
    assert events[-4:] == ["BURC 2", "BURP 0.1", "BURM 1", "TSRC 1"]
    assert json.loads(vd2.PairedConfiguration())["dg_trigger_source"] == 1
    display = json.loads(vd2.GetState())["live_display"]
    assert display["paired"] and display["burst_first_frame"] == ccd.SweepFrameCount + 1
    vd2.StopPaired()
    assert events[-3:] == ["TSRC 5", "BURM 0", ("CloseReadoutKeepShutter", None)]
    assert generator.settings["TRAT?"] == "5"
    assert not ccd.AcquisitionActive and lamp.states[0] == int(sweep == "1 us")


def test_50us_bruit_and_base_keep_the_sweep_without_flash_power(rig):
    vd2, events, _, generator, _, lamp, _ = rig
    vd2.Prepare()
    vd2.SetTimeRange("50 us")
    lamp.states[0] = 0

    dark = json.loads(vd2.StartPhase("BRUIT"))
    assert (dark["time_range"], dark["ccd_trigger"]) == ("50 us", "software")
    assert ("StartSynchronizedDarkAt", ["50 us", "5", "Open"]) in events
    assert generator.settings["TSRC?"] == "5"
    vd2.StopLive()

    base = json.loads(vd2.StartPhase("BASE"))
    assert (base["time_range"], base["ccd_trigger"]) == ("50 us", "external")
    assert ("StartSynchronizedLiveWithOpenShutterAt", "50 us") in events
    vd2.StopLive()


@pytest.mark.parametrize("rate", [5, 10])
def test_internal_trigger_and_warmup_follow_selected_rate(rig, rate):
    vd2, events, ccd, generator, _, lamp, now = rig
    generator.settings["TSRC?"] = "1"
    lamp.states[0] = 0
    with pytest.raises(RuntimeError, match="flashlamp"):
        vd2.PrepareMeasurement()
    assert events == []
    lamp.states[0] = 1
    assert vd2.SetRate(rate) == rate
    vd2.Prepare()
    vd2.PrepareMeasurement()
    assert json.loads(vd2.GetState())["phase"] == "warming"
    now[0] += 10
    ccd.SweepFrameCount = rate * 10 - 1
    assert json.loads(vd2.GetState())["phase"] == "waiting_for_trigger"
    ccd.SweepFrameCount = rate * 10
    assert json.loads(vd2.GetState())["phase"] == "measurement_ready"
    vd2.Unprepare()
    assert generator.settings["TSRC?"] == "5"
    assert int(generator.settings["TRAT?"]) == rate
    assert events[-3:] == ["TSRC 5", ("CloseReadout", None), ("Park", None)]
    assert not json.loads(vd2.GetState())["prepared"]


def test_ccd_start_failure_releases_handles_without_emitting_pulses(rig):
    vd2, events, ccd, _, kymera, _, _ = rig
    vd2.Prepare()
    ccd.reject_start = True
    with pytest.raises(RuntimeError, match="refused Live"):
        vd2.StartLiveWithShutters()
    assert events[-1] == ("CloseReadout", None)
    assert "TSRC 0" not in events
    assert kymera.shutter == "Closed"
    assert json.loads(vd2.GetState())["phase"] == "fault"


def test_missing_optics_readback_cannot_arm_or_enable_trigger(rig, monkeypatch):
    vd2, events, ccd, generator, kymera, _, _ = rig
    vd2.Prepare()

    def fail_read(names):
        raise RuntimeError("Kymera readback unavailable")

    monkeypatch.setattr(kymera, "read_attributes", fail_read)
    with pytest.raises(RuntimeError, match="Kymera readback unavailable"):
        vd2.StartLiveWithShutters()
    assert not any(isinstance(event, tuple) and event[0].startswith("StartSynchronized") for event in events)
    assert generator.settings["TSRC?"] == "5"
    assert ccd.current_state.name == "OFF"
    assert kymera.shutter == "Closed"


def test_standard_prepare_keeps_idle_readout_ready_until_unprepare(rig):
    vd2, events, camera, generator, _, _, _ = rig
    vd2.PrepareStandard()
    assert camera.current_state.name == "ON" and not camera.AcquisitionActive
    assert generator.settings["TSRC?"] == "5"
    assert not any(isinstance(event, tuple) and event[0].startswith("Start") for event in events)
    prepared_events = len(events)

    for _ in range(2):
        vd2.StartLive()
        assert camera.AcquisitionActive
        timings = json.loads(vd2.GetState())["live_start_timings_ms"]
        assert not {"open_dcam", "set_roi", "set_exposure"} & timings.keys()
        vd2.StopLive()
        assert camera.current_state.name == "ON" and not camera.AcquisitionActive
        assert generator.settings["TSRC?"] == "5"

    assert ("OpenReadout", None) in events[:prepared_events]
    assert ("OpenReadout", None) not in events[prepared_events:]
    assert events.count(("StopLiveKeepShutter", None)) == 2

    vd2.Unprepare()
    assert camera.current_state.name == "OFF"
    assert ("CloseReadout", None) in events[prepared_events:]


def test_warm_live_failure_releases_readout_before_retry(rig):
    vd2, events, camera, generator, _, _, _ = rig
    vd2.PrepareStandard()
    camera.reject_start = True
    with pytest.raises(RuntimeError, match="CCD refused Live"):
        vd2.StartLive()
    assert camera.current_state.name == "OFF"
    assert generator.settings["TSRC?"] == "5"

    camera.reject_start = False
    vd2.StartLive()
    assert camera.AcquisitionActive
    assert events.count(("OpenReadout", None)) == 2


def test_live_reuses_confirmed_mode_and_closed_shutter_from_preparation(rig, monkeypatch):
    vd2, events, _, generator, _, lamp, _ = rig
    lamp.states[0] = 0
    vd2.PrepareDarkCheckout()
    vd2.SetStreakMode("Operate")
    head = vd2._proxy(vd2.head_device)
    original = head.command_inout

    def command(name, value=None):
        if name in {"ReadMode", "SetShutter"}:
            pytest.fail(f"Unnecessary USB action {name} during Live start")
        return original(name, value)

    monkeypatch.setattr(head, "command_inout", command)
    vd2.StartLive()
    assert ("StartSynchronizedLiveWithClosedShutterAt", "1 us") in events
    assert generator.settings["TSRC?"] == "0"
    assert "close_streak_shutter" not in json.loads(vd2.GetState())["live_start_timings_ms"]


def test_bruit_keeps_dg_in_standby_and_leaves_shutters_and_power_alone(rig):
    vd2, events, _, generator, kymera, lamp, _ = rig
    vd2.Prepare()
    config = json.loads(vd2.StartPhase("BRUIT"))
    assert config["dg_trigger_source"] == 5 and config["ccd_trigger"] == "software"
    assert lamp.states == [1, 1, 1, 0] and kymera.shutter == "Open"
    assert ("StartSynchronizedDarkAt", ["1 us", "5", "Open"]) in events and "TSRC 0" not in events
    vd2.StopLive()
    assert lamp.states[0] == 1 and kymera.shutter == "Open" and generator.settings["TSRC?"] == "5"
    assert json.loads(vd2.StartPhase("BASE"))["dg_trigger_source"] == 0


def test_live_kymera_changes_restore_open_shutter_and_wait_for_new_calibrated_frames(rig):
    vd2, events, ccd, generator, kymera, _, _ = rig
    vd2.Prepare()
    vd2.StartLiveWithShutters()
    ccd.SweepFrameCount = 20
    events.clear()
    kymera.writes.clear()

    assert vd2.SetGrating(2) == 2
    assert vd2.SetWavelength(600.) == 600.

    assert kymera.writes == [
        ("shutter", "Closed"), ("grating", 2), ("shutter", "Open"),
        ("shutter", "Closed"), ("wavelength_nm", 600.), ("shutter", "Open"),
    ]
    assert events == []
    assert generator.settings["TSRC?"] == "0"
    assert json.loads(vd2.GetState())["optics"]["blaze"] == 800.
    ccd.SweepFrameCount = 22
    state = json.loads(vd2.GetState())
    assert state["preview_configuration_pending"] and state["preview_configuration"] is None
    ccd.SweepFrameCount = 23
    state = json.loads(vd2.GetState())
    assert not state["preview_configuration_pending"]
    assert state["preview_configuration"]["optics"]["wavelength_nm"] == 600.
    assert state["preview_configuration"]["optics"]["shutter"] == "Open"


def test_idle_kymera_keeps_an_initially_closed_shutter_closed(rig):
    vd2, _, _, _, kymera, _, _ = rig
    vd2.Prepare()
    assert vd2.SetWavelength(600.) == 600.
    assert kymera.writes == [("wavelength_nm", 600.)]


def test_unconfirmed_kymera_motion_leaves_shutter_closed_and_invalidates_preview(rig):
    vd2, _, ccd, _, kymera, _, _ = rig
    vd2.Prepare()
    vd2.StartLiveWithShutters()
    kymera.reject_wavelength = True
    with pytest.raises(RuntimeError, match="shutter was left closed"):
        vd2.SetWavelength(600.)
    assert kymera.shutter == "Closed"
    ccd.SweepFrameCount = 100
    state = json.loads(vd2.GetState())
    assert state["preview_configuration_pending"] and state["preview_configuration"] is None
    assert "wavelength_nm" not in state["optics"]


def test_unconfirmed_shutter_reopening_preserves_verified_spectral_position(rig):
    vd2, _, _, _, kymera, _, _ = rig
    vd2.Prepare()
    vd2.StartLiveWithShutters()
    kymera.reject_reopen = True
    with pytest.raises(RuntimeError, match="shutter reopening is unverified"):
        vd2.SetGrating(2)
    state = json.loads(vd2.GetState())
    assert state["optics"]["grating_index"] == 2
    assert "spectrograph_shutter" not in state["optics"]
    assert state["preview_configuration_pending"]


@pytest.mark.parametrize("command", ["PrepareMeasurement", "StartPhase"])
def test_measurement_blocks_all_kymera_adjustments_before_shutter_changes(rig, command):
    vd2, _, _, _, kymera, _, _ = rig
    vd2.Prepare()
    if command == "StartPhase":
        vd2.StartPhase("BRUIT")
    else:
        vd2.PrepareMeasurement()
    kymera.writes.clear()
    for change, value in ((vd2.SetGrating, 2), (vd2.SetWavelength, 600.), (vd2.SetSpectrographShutter, "Closed")):
        with pytest.raises(RuntimeError, match="Finish the VD2 measurement"):
            change(value)
    assert kymera.writes == []


def test_live_dg_delay_rate_and_source_use_readback_without_reopening_camera(rig):
    vd2, events, camera, generator, _, _, _ = rig
    vd2.Prepare()
    vd2.StartLiveWithShutters()
    events.clear()
    generator.settings["DLAY? 3"] = "2,+0.000001"
    assert vd2.SetDelay(["b", "0.000002"]) == 0.000002
    assert vd2.SetRate(10) == 10
    assert vd2.SetLiveTriggerSource("Ext. falling") == "Ext. falling"
    assert events == ["DLAY 3,2,0.000002", "TRAT 10", "TSRC 5", "TRAT 5",
                      "BURC 2", "BURP 0.1", "BURM 1", "TSRC 2"]
    assert camera.AcquisitionActive
    assert generator.settings["DLAY? 3"] == "2,0.000002"
    vd2.StopLive()
    assert generator.settings["TSRC?"] == "5"


def test_external_preview_switches_burst_on_and_off_without_reopening_readout(rig):
    vd2, events, camera, generator, _, _, _ = rig
    generator.settings["TRAT?"] = "190"
    vd2.PrepareStandard()
    vd2.StartLiveWithShutters()
    assert generator.settings["TSRC?"] == "1"
    assert generator.settings["TRAT?"] == "190"
    events.clear()

    assert vd2.SetRate(10) == 10
    assert events == ["TSRC 5", "BURC 2", "BURP 0.1", "BURM 1", "TSRC 1"]
    assert generator.settings["TRAT?"] == "190"
    assert json.loads(vd2.GetDg645Output())["rate_hz"] == 10
    assert json.loads(vd2.GetState())["live_display"]["burst_first_frame"] == camera.SweepFrameCount + 1
    vd2.SetDg645Output(False)
    assert generator.settings["TSRC?"] == "5"
    vd2.SetDg645Output(True)
    assert generator.settings["TSRC?"] == "1"
    assert generator.settings["BURM?"] == "1"
    assert json.loads(vd2.GetState())["live_display"]["burst_first_frame"] == camera.SweepFrameCount + 1

    events.clear()
    assert vd2.SetRate(5) == 5
    assert events == ["BURM 0"]
    assert camera.AcquisitionActive
    assert json.loads(vd2.GetState())["values"]["delay_burst_mode"] == "Off"
    vd2.StopLive()
    assert generator.settings["TSRC?"] == "5"


@pytest.mark.parametrize("rate", [5, 10])
def test_live_reuses_owned_output_and_gates_only_for_new_burst(rig, rate):
    vd2, events, camera, generator, _, _, _ = rig
    vd2.PrepareStandard()
    vd2.SetDg645Output(True)
    events.clear()

    assert vd2.SetRate(rate) == rate
    assert events == []
    vd2.StartLiveWithShutters()
    assert camera.AcquisitionActive
    assert [event for event in events if isinstance(event, str) and event.startswith("TSRC ")] == (
        ["TSRC 5", "TSRC 1"] if rate == 10 else [])
    assert generator.settings["TSRC?"] == "1"
    assert generator.settings["BURM?"] == ("1" if rate == 10 else "0")
    if rate == 10:
        assert events.index(("StartSynchronizedLiveWithOpenShutterAt", "1 us")) < events.index("BURM 1")
    vd2.StopLive()
    assert generator.settings["TSRC?"] == "5"


def test_live_refuses_an_external_output_owned_by_another_client(rig):
    vd2, events, _, generator, _, _, _ = rig
    vd2.PrepareStandard()
    generator.settings["TSRC?"] = "1"
    events.clear()
    with pytest.raises(RuntimeError, match="DG645 must be in standby"):
        vd2.StartLiveWithShutters()
    assert events == []


@pytest.mark.parametrize("source", [1, 2])
@pytest.mark.parametrize("previous_frames", [10, 11])
def test_alignment_burst_anchors_after_pending_single_frame(rig, monkeypatch, source, previous_frames):
    vd2, events, camera, generator, _, lamp, _ = rig
    vd2.PrepareStandard()
    vd2.SetStreakMode("Operate")
    if source == 2:
        vd2.SetDg645TriggerSource("Ext. falling")
    vd2.StartAlignmentWithShutters()
    camera.SweepFrameCount = previous_frames
    lamp.states[0] = 1
    events.clear()

    def finish_exposure(seconds):
        assert generator.settings["TSRC?"] == "5"
        assert seconds >= .12
        camera.SweepFrameCount += 1

    monkeypatch.setattr("DeviceServers.experiments.DS_VD2.sleep", finish_exposure)
    assert vd2.SetAlignmentBurst(True)
    assert events == ["TSRC 5", "BURC 2", "BURP 0.1", "BURM 1", f"TSRC {source}"]
    info = json.loads(vd2.GetState())["live_display"]
    assert info["burst_first_frame"] == previous_frames + 2
    assert info["burst_first_abs"] is True
    assert info["first_valid_frame"] == info["burst_first_frame"] + 2
    assert camera.AcquisitionActive and lamp.states[0] == 1
    events.clear()
    camera.SweepFrameCount += 5
    assert vd2.SetAlignmentBurst(True)
    assert not events
    assert json.loads(vd2.GetState())["live_display"]["burst_first_frame"] == previous_frames + 2
    assert not vd2.SetAlignmentBurst(False)
    assert events == ["BURM 0"]
    assert not json.loads(vd2.GetState())["live_display"]["burst_first_abs"]


def test_alignment_burst_reanchors_on_new_edge_and_respects_output_off(rig, monkeypatch):
    vd2, events, camera, generator, _, _, _ = rig
    vd2.PrepareStandard()
    vd2.SetStreakMode("Operate")
    vd2.StartAlignmentWithShutters()
    monkeypatch.setattr("DeviceServers.experiments.DS_VD2.sleep", lambda _: None)
    vd2.SetDg645Output(False)
    events.clear()
    vd2.SetAlignmentBurst(True)
    assert generator.settings["TSRC?"] == "5"
    assert json.loads(vd2.GetState())["live_display"]["burst_first_frame"] is None
    vd2.SetDg645Output(True)
    camera.SweepFrameCount = 13
    events.clear()
    vd2.SetDg645TriggerSource("Ext. falling")
    assert events == ["TSRC 5", "TSRC 2"]
    assert json.loads(vd2.GetState())["live_display"]["burst_first_frame"] == 14
    assert camera.AcquisitionActive


def test_burst_never_resumes_external_trigger_after_failed_configuration(rig):
    vd2, events, camera, generator, _, _, _ = rig
    vd2.PrepareStandard()
    vd2.SetStreakMode("Operate")
    vd2.StartAlignmentWithShutters()
    events.clear()
    generator.settings["BURD?"] = "0.01"
    with pytest.raises(RuntimeError, match="zero burst delay"):
        vd2.SetAlignmentBurst(True)
    assert generator.settings["TSRC?"] == "5"
    assert "TSRC 1" not in events and "BURM 1" not in events
    assert vd2._preview_burst_first_frame is None


def test_alignment_clears_acquisition_burst_and_preserves_rate_selection(rig):
    vd2, events, camera, generator, _, _, _ = rig
    vd2.PrepareStandard()
    vd2.SetRate(10)
    vd2.StartLiveWithShutters()
    assert generator.settings["BURM?"] == "1"
    events.clear()

    assert vd2.SetAlignmentBurst(False) is False
    assert events == ["BURM 0"]
    assert camera.AcquisitionActive
    assert json.loads(vd2.GetState())["trigger_rate_hz"] == 10
    assert json.loads(vd2.GetDg645Output())["rate_hz"] == 5

    assert vd2.SetAlignmentBurst(True) is True
    assert json.loads(vd2.GetDg645Output())["burst_enabled"] is True
    vd2.SetDg645Output(False)
    assert vd2.SetAlignmentBurst(False) is False
    assert generator.settings["TSRC?"] == "5"
    assert generator.settings["BURM?"] == "0"

    vd2.StopLive()
    vd2.SetStreakMode("Operate")
    vd2.SetTimeRange("2 us")
    vd2.StartAlignmentWithShutters()
    assert generator.settings["BURM?"] == "0"
    assert json.loads(vd2.GetState())["time_range"] == "2 us"
    assert json.loads(vd2.GetDg645Output())["rate_hz"] == 5
    vd2.StopLive()
    vd2.SetLiveTriggerSource("Ext. rising")
    vd2.StartLiveWithShutters()
    assert generator.settings["BURM?"] == "1"

def test_dg645_burst_in_live_keeps_measurement_rate_and_reconfigures_without_alignment(rig):
    vd2, events, camera, generator, _, _, _ = rig
    vd2.PrepareStandard()
    vd2.StartLiveWithShutters()
    events.clear()

    assert vd2.SetDg645Burst(True) is True
    assert events == ["TSRC 5", "BURC 2", "BURP 0.1", "BURM 1", "TSRC 1"]
    assert json.loads(vd2.GetState())["trigger_rate_hz"] == 5
    assert json.loads(vd2.GetDg645Output())["rate_hz"] == 10
    assert not vd2._alignment_preview

    vd2.SetLiveExposure(12)
    assert generator.settings["BURM?"] == "1"
    assert camera.AcquisitionActive
    assert vd2.SetDg645Burst(False) is False
    assert json.loads(vd2.GetDg645Output())["rate_hz"] == 5
    assert not vd2._alignment_preview


def test_external_ten_hz_preview_starts_burst_after_arming_and_cleans_up(rig):
    vd2, events, camera, generator, _, _, _ = rig
    generator.settings["TRAT?"] = "190"
    vd2.PrepareStandard()
    with pytest.raises(ValueError, match="Elyse accelerator trigger"):
        vd2.SetLiveTriggerSource("Ext. falling")
    with pytest.raises(ValueError, match="Elyse accelerator trigger"):
        vd2.SetLiveTriggerSource("Internal")
    vd2.SetRate(10)
    events.clear()
    vd2.StartLiveWithShutters()
    assert events[-5:] == [("StartSynchronizedLiveWithOpenShutterAt", "1 us"),
                           "BURC 2", "BURP 0.1", "BURM 1", "TSRC 1"]
    assert json.loads(vd2.GetState())["live_display"]["burst_first_frame"] == camera.SweepFrameCount + 1
    vd2.StopLive()
    assert json.loads(vd2.GetState())["live_display"]["burst_first_frame"] is None
    assert generator.settings["BURM?"] == "0"
    assert generator.settings["TSRC?"] == "5"
    assert camera.current_state.name == "ON" and not camera.AcquisitionActive


@pytest.mark.parametrize("phase", ["BRUIT", "BASE", "ABSORPTION", "PAIRED"])
def test_standard_recordings_use_accelerator_without_setting_internal_rate(rig, phase):
    vd2, events, _, generator, _, _, _ = rig
    generator.settings["TRAT?"] = "190"
    vd2.PrepareStandard()
    vd2.SetStreakMode("Operate")

    if phase == "PAIRED":
        vd2.SetRate(10)
        with pytest.raises(ValueError, match="Elyse accelerator trigger"):
            vd2.ArmPaired(2)
        configuration = json.loads(vd2.ArmPaired(1))
        assert generator.settings["TSRC?"] == "5"
        vd2.FirePaired()
    else:
        configuration = json.loads(vd2.StartPhase(phase))

    assert generator.settings["TSRC?"] == "1"
    assert configuration["dg_trigger_source"] == 1
    assert configuration["ccd_trigger"] == "external"
    vd2.StopLive()
    assert generator.settings["TRAT?"] == "190"
    assert generator.settings["TSRC?"] == "5"
    assert generator.settings["BURM?"] == "0"
    assert not any(isinstance(event, str) and event.startswith("TRAT ") for event in events)


def test_exposure_rearms_live_and_preserves_closed_shutter(rig):
    vd2, events, camera, _, _, _, _ = rig
    vd2.Prepare()
    vd2.StartLiveWithShutters()
    assert vd2.SetStreakShutter("Closed") == "Closed"
    assert vd2.SetLiveExposure(18.25) == "18.25 ms"
    assert camera.ExposureMs == 18.25
    assert ("StartSynchronizedLiveWithClosedShutterAt", "1 us") in events
    assert json.loads(vd2.GetState())["optics"]["streak_shutter"] == "Closed"


def test_unprepare_releases_camera_opened_without_coordinator_reference(rig):
    vd2, events, camera, generator, _, _, _ = rig
    vd2.Prepare()
    camera.command_inout("OpenReadout")
    events.clear()
    generator.settings["TSRC?"] = "0"
    vd2.Unprepare()
    assert not json.loads(vd2.GetState())["prepared"]
    assert camera.state() == sys.modules["tango"].DevState.OFF
    assert events == ["TSRC 5", ("CloseReadout", None), ("Park", None)]


def test_unprepare_releases_dcam_even_if_powered_dg645_does_not_reply(rig, monkeypatch):
    vd2, events, camera, generator, _, _, _ = rig
    camera.command_inout("OpenReadout")
    events.clear()

    def unavailable(*args):
        raise RuntimeError("DG645 timeout")

    monkeypatch.setattr(generator, "command_inout", unavailable)
    with pytest.raises(RuntimeError, match="DG645 timeout"):
        vd2.Unprepare()
    assert camera.state() == sys.modules["tango"].DevState.OFF
    assert events == [("CloseReadout", None)]


def test_mode_change_requires_idle_and_focus_parks_head(rig):
    vd2, events, _, _, _, _, _ = rig
    vd2.Prepare()
    vd2.StartLiveWithShutters()
    with pytest.raises(RuntimeError, match="Stop Live"):
        vd2.SetStreakMode("Focus")
    vd2.StopLive()
    assert vd2.SetStreakMode("Focus") == "Focus"
    assert events[-1] == ("Park", None)
    state = json.loads(vd2.GetState())
    assert state["values"]["streak_mode"] == "Focus"
    assert state["optics"]["streak_shutter"] == "Closed"


def test_dark_checkout_disables_light_during_focus_preview_and_recording(rig):
    vd2, events, camera, generator, kymera, lamp, _ = rig
    with pytest.raises(RuntimeError, match="flashlamp supply off"):
        vd2.PrepareDarkCheckout()
    assert not events
    lamp.states[0] = 0
    vd2.PrepareDarkCheckout()
    vd2.SetRate(10)
    with pytest.raises(RuntimeError, match="Select Operate"):
        vd2.StartLiveWithShutters()
    vd2.StartLive()
    focus = json.loads(vd2.GetState())
    assert focus["values"]["streak_mode"] == "Focus"
    assert focus["optics"]["streak_shutter"] == kymera.shutter == "Closed"
    assert camera.AcquisitionActive and generator.settings["TSRC?"] == "5"
    vd2.StopLive()
    vd2.SetStreakMode("Operate")
    vd2.StartLive()
    assert json.loads(vd2.GetState())["optics"]["streak_shutter"] == "Closed"
    vd2.StopLive()
    vd2.StartLiveWithShutters()
    assert json.loads(vd2.GetState())["optics"]["streak_shutter"] == "Open"
    configuration = json.loads(vd2.StartPhase("BASE"))
    assert configuration["dark_checkout"] and configuration["ccd_trigger"] == "software"
    assert configuration["optics"]["shutter"] == "Closed" and configuration["rate_hz"] == 10
    assert ("StartSynchronizedDarkAt", ["1 us", "10", "Closed"]) in events and generator.settings["TSRC?"] == "5"


@pytest.mark.parametrize("source,burst,expected_rate,enabled", [
    ("1", "0", 5, True), ("2", "1", 10, True), ("5", "1", 10, False), ("3", "0", 5, None),
])
def test_external_status_poll_does_not_read_internal_rate_or_write(rig, monkeypatch, source, burst,
                                                                  expected_rate, enabled):
    device, events, _, generator, optics, *_ = rig
    device._accelerator_sync = True
    device._live_output_resume_source = 2
    generator.settings.update({"TSRC?": source, "BURM?": burst, "TRAT?": "not available"})
    queries = []
    original = generator.command_inout

    def observed(method, value):
        queries.append((method, value))
        return original(method, value)

    monkeypatch.setattr(generator, "command_inout", observed)
    for _ in range(2):
        result = json.loads(device.GetDg645Output())
        assert result["rate_hz"] == expected_rate and result["enabled"] is enabled
        if source == "5":
            assert result["selected_trigger_source"] == "Ext. falling"
    assert queries == [("scpi_query", "TSRC?"), ("scpi_query", "BURM?")] * 2
    assert not events and not optics.writes


def test_timing_snapshot_uses_confirmed_zero_values_and_preserves_cache_on_disconnect(rig, monkeypatch):
    device, events, _, generator, *_ = rig
    calls = []

    def read(method, key):
        calls.append((method, key))
        if key == "DLAY? 5":
            raise TimeoutError("DG645 disconnected")
        return "0,0.012"

    monkeypatch.setattr(generator, "command_inout", read)
    device._read_timing_values(generator, verified_delays={i: 0. for i in range(3, 10)}, source=0, rate=5, burst=0)
    assert calls == [("scpi_query", "DLAY? 2")]
    assert device._timing_values["delay_a"] == .012 and device._timing_values["delay_e"] == 0.
    previous = device._timing_values.copy()
    with pytest.raises(TimeoutError, match="disconnected"):
        device._read_timing_values(generator)
    assert device._timing_values == previous and not events


def test_live_status_reads_do_not_rearm_after_camera_loss(rig, monkeypatch):
    device, events, camera, generator, optics, *_ = rig
    device.PrepareStandard()
    device.StartLive()
    commands, settings, shutters = events.copy(), generator.settings.copy(), optics.writes.copy()
    camera.SweepFrameCount = 4
    first = json.loads(device.GetState())
    assert first["phase"] == "live"
    assert json.loads(device.GetState()) == first
    camera.AcquisitionActive = False
    monkeypatch.setattr(camera, "status", lambda: "lost camera", raising=False)
    fault = json.loads(device.GetState())
    assert fault["phase"] == "fault" and fault["error"] == "lost camera"
    assert events == commands and generator.settings == settings and optics.writes == shutters
