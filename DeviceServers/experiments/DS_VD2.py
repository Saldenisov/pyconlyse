"""Coordinate the direct VD2 optical instruments without HPD-TA."""

import json
import math
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from time import monotonic, monotonic_ns, sleep

import tango
from tango import DevState, DeviceProxy
from tango.server import Device, command, device_property
from DeviceServers.cameras.hamamatsu_streak.c13410_usb import GATE_MODES, TRIGGER_MODES

from DeviceServers.instruments.dg645.vd2_timing import (
    ACCELERATOR_TRIGGER_SOURCE, apply_timing, timing_for_range, uses_flash_lamp, verify_timing,
)
from DeviceServers.instruments.dg645.vd2_timing_profiles import (
    Vd2TimingStore, apply_delays, default_delays, read_delays,
)


SENSOR_ROI = (352, 1632, 516, 1532, 2)
GRATING_BLAZE_NM = {1: 300, 2: 800, 3: 500}
LAMP_WARMUP_S = 10
TRIGGER_RATES_HZ = (5, 10)
LIVE_TRIGGER_SOURCES = {"Internal": 0, "Ext. rising": 1, "Ext. falling": 2, "Standby": 5}
LIVE_TRIGGER_NAMES = {source: name for name, source in LIVE_TRIGGER_SOURCES.items()}
DG_CHANNELS = dict(zip("abcdefgh", range(2, 10)))
RECORDING_PHASES = {"BRUIT", "BASE", "ABSORPTION"}
LIMA_CCD = "vd2/camera/lima"


class DS_VD2(Device):
    """Own a VD2 Live session and the devices that it starts."""

    head_device = device_property(dtype=str, default_value="vd2/head/c13410")
    ccd_device = device_property(dtype=str, default_value="vd2/camera/dcam")
    dg645_device = device_property(dtype=str, default_value="manip/sync/DG645")
    kymera_device = device_property(dtype=str, default_value="manip/CR/ANDOR_KYMERA1")
    camera_pdu_device = device_property(dtype=str, default_value="manip/SD2/PDU_SD2")
    lamp_pdu_device = device_property(dtype=str, default_value="manip/VD2/PDU_VD2")
    timing_database = device_property(dtype=str, default_value="")

    def init_device(self):
        super().init_device()
        self._camera_backend = "dcam"
        self._camera = None
        self._parked_camera = None
        self._keep_readout_ready = False
        self._clock = None
        self._manual_clock = None
        self._kymera = None
        self._time_range = "1 us"
        self._rate_hz = 5
        self._live_trigger_source = 0
        self._live_output_resume_source = 0
        self._live_exposure_ms = 10.0
        self._operating_mcp_gain = 0
        self._prepared = False
        self._dark_checkout = False
        self._accelerator_sync = False
        self._focus_preview = False
        self._optics = {}
        self._warmup_until = None
        self._warmup_frame = None
        self._recording_phase = None
        self._paired_source = None
        self._paired_dg_readbacks = None
        self._preview_burst = False
        self._preview_burst_first_frame = None
        self._preview_stream_id = None
        self._preview_alternating_first_frame = 1
        self._alignment_preview = False
        self._preview_configuration = None
        self._preview_first_frame = 0
        self._live_start_timings_ms = None
        self._timing_values = {}
        timing_database = self.timing_database or Path.home() / ".pyconlyse" / "vd2_timing.sqlite3"
        self._timing_store = Vd2TimingStore(timing_database)
        self._timing_ready = False
        self._saved_timing_at = None
        self._timing_edited = False
        self._m9_saved_at = None
        self._camera_values = {}
        self._manual_head_modes = {"gate_mode": "Normal", "streak_trigger_mode": "Single"}
        self._reset_after_vrt = None
        self._fault = ""
        self.set_state(DevState.ON)
        self.set_status("VD2 idle")

    def delete_device(self):
        try:
            self._release()
        finally:
            super().delete_device()

    @staticmethod
    def _proxy(name, timeout=6000):
        device = DeviceProxy(name)
        device.set_timeout_millis(timeout)
        return device

    def _ccd_name(self):
        return LIMA_CCD if self._camera_backend == "lima" else self.ccd_device

    def _camera_switchable(self):
        return (self.get_state() == DevState.ON and not self._prepared and not self._dark_checkout
                and all(owner is None for owner in (
                    self._camera, self._parked_camera, self._clock, self._manual_clock,
                    self._kymera, self._recording_phase, self._warmup_until, self._paired_source)))

    @command(dtype_in=str, dtype_out=str)
    def SetCameraBackend(self, backend):
        """Select the next readout without opening a camera or changing power."""
        if backend not in ("dcam", "lima"):
            raise ValueError("Choose DCAM or LIMA")
        if not self._camera_switchable():
            raise RuntimeError("Unprepare VD2 before changing the camera server")
        dcam = self._proxy(self.ccd_device)
        if dcam.state() != DevState.OFF or dcam.AcquisitionActive:
            raise RuntimeError("Close the DCAM readout before switching camera servers")
        if backend == "lima" or self._camera_backend == "lima":
            lima = self._proxy(LIMA_CCD)
            if lima.state() != DevState.OFF or lima.AcquisitionActive:
                raise RuntimeError("Close the LIMA readout before switching camera servers")
            if backend == "lima" and lima.ReadoutBackend != "LImA/hamamatsu":
                raise RuntimeError("LIMA requires the Hamamatsu detector backend")
        self._camera_backend = backend
        return backend

    def _require_idle(self):
        if any(device is not None for device in (self._camera, self._clock, self._kymera)):
            raise RuntimeError("Stop the current VD2 operation first")
        camera = self._parked_camera
        state = (camera if camera is not None else self._proxy(self._ccd_name())).state()
        if state == DevState.OFF:
            self._parked_camera = None
        elif camera is None or state != DevState.ON or camera.AcquisitionActive:
            raise RuntimeError("The VD2 CCD is already in use")

    def _claim_readout(self):
        parked = self._parked_camera
        camera = parked if parked is not None else self._proxy(self._ccd_name(), 30000)
        if self._camera_backend == "lima" and camera.ReadoutBackend != "LImA/hamamatsu":
            raise RuntimeError("LIMA requires the Hamamatsu detector backend")
        self._camera = camera
        self._parked_camera = None
        return self._camera, parked is not None

    @staticmethod
    def _configure_readout(camera, exposure_ms, parked, measure):
        expected_roi = (*SENSOR_ROI, SENSOR_ROI[-1])
        if not parked:
            measure("open_dcam", camera.command_inout, "OpenReadout")
        if not parked or tuple(camera.SensorROI) != expected_roi:
            applied = measure("set_roi", camera.command_inout, "SetROI", SENSOR_ROI)
            if tuple(applied) != expected_roi:
                raise RuntimeError("CCD ROI did not verify")
        if not parked or abs(camera.ExposureMs - exposure_ms) > 0.05:
            measure("set_exposure", setattr, camera, "ExposureMs", exposure_ms)

    @staticmethod
    def _query(generator, name):
        return float(generator.command_inout("scpi_query", name))

    @classmethod
    def _set_clock(cls, generator, source):
        generator.command_inout("scpi_write", f"TSRC {source}")
        if cls._query(generator, "TSRC?") != source:
            raise RuntimeError("DG645 did not verify its trigger source")

    @classmethod
    def _verify_standby(cls, generator):
        if generator.state() != DevState.ON or cls._query(generator, "BURM?") != 0:
            raise RuntimeError("DG645 must be ON with Burst off")
        if cls._query(generator, "TSRC?") != 5:
            raise RuntimeError("DG645 must be in standby")

    @classmethod
    def _write_rate(cls, generator, rate):
        if cls._query(generator, "TRAT?") != rate:
            generator.command_inout("scpi_write", f"TRAT {rate}")
            if cls._query(generator, "TRAT?") != rate:
                raise RuntimeError("DG645 did not verify its trigger rate")

    def _output_state(self, generator, *, live=False):
        if generator.state() != DevState.ON:
            raise RuntimeError("DG645 is not ON")
        source = self._query(generator, "TSRC?")
        if self._accelerator_sync and source != 0:
            supported = source in LIVE_TRIGGER_NAMES
            rate = 5
        else:
            rate = self._query(generator, "TRAT?")
            if not math.isfinite(rate) or rate <= 0:
                raise RuntimeError("DG645 did not return a valid internal trigger rate")
            supported = source in (LIVE_TRIGGER_NAMES if live or self._manual_clock is not None else {0, 5})
        burst = self._query(generator, "BURM?")
        if burst not in {0, 1}:
            raise RuntimeError("DG645 Burst readback is unavailable")
        if burst and source in {1, 2, 5}:
            rate = 10
        elif self._alignment_preview and source != 0:
            rate = 5
        return {"enabled": source != 5 if supported else None, "rate_hz": rate,
                "trigger_source": LIVE_TRIGGER_NAMES.get(source), "burst_enabled": bool(burst),
                "selected_trigger_source": LIVE_TRIGGER_NAMES.get(source if source != 5 else self._live_output_resume_source)}

    @command(dtype_out=str)
    def GetDg645Output(self):
        live = (
            self.get_state() == DevState.RUNNING and self._clock is not None and not self._focus_preview
            and self._recording_phase is None and self._warmup_until is None
        )
        generator = self._clock if live else self._proxy(self.dg645_device)
        return json.dumps(self._output_state(generator, live=live))

    @command(dtype_in=bool, dtype_out=str)
    def SetDg645Output(self, enabled):
        state = self.get_state()
        if self._recording_phase is not None or self._warmup_until is not None:
            raise RuntimeError("Finish the VD2 measurement before changing manual DG645 Output")
        live = state == DevState.RUNNING and self._adjusting_live()
        if not live and any(device is not None for device in (self._camera, self._clock, self._kymera)):
            raise RuntimeError("Release the retained VD2 devices before changing manual DG645 Output")
        if enabled and (not self._prepared or not self._timing_ready or self._dark_checkout
                        or state not in {DevState.ON, DevState.RUNNING}):
            raise RuntimeError("Manual DG645 Output requires standard VD2 preparation")
        generator = self._clock if live else self._proxy(self.dg645_device)
        previous = self._output_state(generator, live=live)
        if previous["enabled"] is None:
            raise RuntimeError("DG645 is using another trigger source")
        if previous["enabled"]:
            self._live_output_resume_source = LIVE_TRIGGER_SOURCES[previous["trigger_source"]]
        source = self._live_output_resume_source if enabled else 5
        if enabled:
            if previous["burst_enabled"] and (live and self._preview_burst or self._manual_clock is not None):
                self._verify_burst(generator)
            elif previous["burst_enabled"]:
                raise RuntimeError("Turn off DG645 Burst before enabling manual Output")
            if not self._accelerator_sync and previous["rate_hz"] != self._rate_hz:
                raise RuntimeError("DG645 rate does not match the configured VD2 rate")
            # Retain ownership even if the write succeeds but its readback fails.
            if not live:
                self._manual_clock = generator
        if previous["enabled"] != enabled:
            if live and enabled:
                # The previous trigger may still have an exposure in flight.
                sleep(.12)
                self._preview_alternating_first_frame = int(self._camera.SweepFrameCount) + 1
            if enabled and source == 0 and self._accelerator_sync:
                self._write_rate(generator, 5)
            if live and enabled and self._preview_burst and previous["burst_enabled"]:
                self._resume_preview_burst(generator, source, settle=False)
            else:
                self._set_clock(generator, source)
                if live:
                    self._preview_burst_first_frame = None
        if not live and not enabled and not previous["burst_enabled"]:
            self._manual_clock = None
        mode = LIVE_TRIGGER_NAMES[source]
        self._timing_values.update(delay_trigger_mode=mode,
                                   dg_output="On" if enabled else "Standby")
        if live or enabled:
            self._live_trigger_source = source
        self._timing_values["live_trigger_selection"] = LIVE_TRIGGER_NAMES[self._live_output_resume_source]
        if live and previous["enabled"] != enabled:
            self._mark_preview_changed()
        return json.dumps({**previous, "enabled": enabled, "trigger_source": mode,
                           "selected_trigger_source": LIVE_TRIGGER_NAMES[self._live_output_resume_source],
                           "rate_hz": 5 if enabled and source == 0 and self._accelerator_sync else previous["rate_hz"]})

    def _stop_manual_output(self):
        if self._manual_clock is not None:
            if self._query(self._manual_clock, "TSRC?") != 5:
                self._set_clock(self._manual_clock, 5)
            self._disable_burst(self._manual_clock)
            self._manual_clock = None
            self._timing_values.update(delay_trigger_mode="Standby", dg_output="Standby", delay_burst_mode="Off")

    @command(dtype_in=str, dtype_out=str)
    def SetDg645TriggerSource(self, value):
        source = LIVE_TRIGGER_SOURCES.get(value)
        if source not in {0, 1, 2}:
            raise ValueError("Choose Internal, Ext. rising or Ext. falling")
        live = self._adjusting_live()
        if not self._prepared or not self._timing_ready or self._dark_checkout or self.get_state() not in {
            DevState.ON, DevState.RUNNING,
        }:
            raise RuntimeError("Manual DG645 Output requires standard VD2 preparation")
        generator = self._clock if live else self._proxy(self.dg645_device)
        previous = self._output_state(generator, live=live)
        if previous["enabled"] is None:
            raise RuntimeError("DG645 is using another trigger source")
        if previous["burst_enabled"] and source == 0:
            raise RuntimeError("Turn off DG645 Burst before selecting Internal")
        if previous["enabled"] and value != previous["trigger_source"]:
            if not live:
                self._manual_clock = generator
            if source == 0 and self._accelerator_sync:
                self._set_clock(generator, 5)
                self._write_rate(generator, 5)
            if live and previous["burst_enabled"] and self._preview_burst:
                self._change_preview_clock(generator, source, 10)
            else:
                if live:
                    self._preview_alternating_first_frame = int(self._camera.SweepFrameCount) + 1
                    self._preview_burst_first_frame = None
                self._set_clock(generator, source)
            if live:
                self._mark_preview_changed()
            self._timing_values["delay_trigger_mode"] = value
        if not live or previous["enabled"]:
            self._live_trigger_source = source
        self._live_output_resume_source = source
        self._timing_values["live_trigger_selection"] = value
        return value

    @command(dtype_in=int, dtype_out=int)
    def SetRate(self, value):
        if self._camera_backend == "lima" and value != 5:
            raise ValueError("LIMA dark checkout requires 5 Hz")
        if value not in TRIGGER_RATES_HZ:
            raise ValueError("Choose 5 or 10 Hz")
        live = self._adjusting_live()
        manual_external = not live and self._accelerator_sync and self._manual_clock is not None
        # With manual Elyse output running, the capture rate is a preview
        # setting. Apply its Burst configuration after DCAM has armed.
        if (live or self._prepared) and not (manual_external or (live and self._alignment_preview)):
            generator = self._clock if live else self._proxy(self.dg645_device)
            if not live:
                self._verify_standby(generator)
            if live and (self._preview_burst or self._needs_preview_burst(value, self._live_trigger_source)):
                was_burst = self._preview_burst
                self._change_preview_clock(generator, self._live_trigger_source, value)
                if was_burst != self._preview_burst:
                    self._mark_preview_changed()
            elif not self._accelerator_sync:
                self._write_rate(generator, value)
        self._rate_hz = value
        if not (live and self._alignment_preview):
            self._timing_values["delay_repetition_rate"] = value
        return value

    def _adjusting_live(self):
        if self._recording_phase is not None or self._warmup_until is not None:
            raise RuntimeError("Finish the VD2 measurement before changing Live settings")
        if self.get_state() == DevState.RUNNING:
            if self._focus_preview:
                raise RuntimeError("Stop Focus preview before changing synchronized Live settings")
            if self._camera is None or self._clock is None or not self._camera.AcquisitionActive:
                raise RuntimeError("VD2 Live is no longer active. Stop Live and retry.")
            return True
        self._require_idle()
        return False

    @command(dtype_in=(str,), dtype_out=float)
    def SetDelay(self, selection):
        if len(selection) != 2:
            raise ValueError("Supply a DG645 channel and a delay in seconds")
        name, requested = selection
        if name not in DG_CHANNELS:
            raise ValueError("Select DG645 channel A–H")
        try:
            seconds = Decimal(requested)
        except InvalidOperation:
            raise ValueError("Enter a numerical DG645 delay in seconds") from None
        if not seconds.is_finite() or seconds < 0 or seconds > 2000:
            raise ValueError("DG645 delay must be between 0 and 2000 seconds")
        live = self._adjusting_live()
        dg = self._clock if live else self._proxy(self.dg645_device)
        channel = DG_CHANNELS[name]
        reference, before = dg.command_inout("scpi_query", f"DLAY? {channel}").split(",")
        ref = int(reference)
        if Decimal(before) != seconds:
            dg.command_inout("scpi_write", f"DLAY {channel},{ref},{seconds:f}")
        actual_reference, actual = dg.command_inout("scpi_query", f"DLAY? {channel}").split(",")
        if int(actual_reference) != ref or abs(Decimal(actual) - seconds) > Decimal("5e-12"):
            raise RuntimeError(f"DG645 delay {name.upper()} did not verify. Check the delay readback.")
        self._timing_values[f"delay_{name}"] = float(actual)
        if Decimal(before) != Decimal(actual):
            self._timing_edited = True
        if live:
            if self._preview_configuration is not None:
                self._preview_configuration["dg_delay_seconds"] = {
                    key: self._timing_values[f"delay_{key}"] for key in DG_CHANNELS
                }
            self._mark_preview_changed()
        return float(actual)

    @command(dtype_in=str, dtype_out=str)
    def SetLiveTriggerSource(self, value):
        if self._camera_backend == "lima" and value not in {"Internal", "Standby"}:
            raise ValueError("LIMA dark checkout uses the internal DG645 clock")
        if value not in LIVE_TRIGGER_SOURCES:
            raise ValueError("Choose Internal, Ext. rising, Ext. falling or Standby")
        source = LIVE_TRIGGER_SOURCES[value]
        if self._accelerator_sync and source != ACCELERATOR_TRIGGER_SOURCE:
            raise ValueError("Standard VD2 uses the Elyse accelerator trigger")
        if self._adjusting_live():
            if self._preview_burst or self._needs_preview_burst(self._rate_hz, source):
                self._change_preview_clock(self._clock, source, self._rate_hz)
            else:
                self._set_clock(self._clock, source)
            self._timing_values.update(delay_trigger_mode=value, dg_output="Standby" if source == 5 else "On")
            self._mark_preview_changed()
        self._live_trigger_source = source
        if source != 5:
            self._live_output_resume_source = source
        self._timing_values["live_trigger_selection"] = value
        return value

    def _needs_preview_burst(self, rate, source):
        external = self._live_output_resume_source if source == 5 else source
        return not self._dark_checkout and rate == 10 and external in {1, 2}

    def _configure_preview_clock(self, generator, source, rate):
        burst = self._needs_preview_burst(rate, source)
        actual_source = self._query(generator, "TSRC?")
        # BURM cannot establish which in-flight CCD frame belongs to the first
        # pair. Gate external triggers once, then anchor before restoring TSRC.
        external_running = self._accelerator_sync and actual_source == source and source in {1, 2}
        anchored = self._preview_burst and self._preview_burst_first_frame is not None
        retain_external = external_running and (not burst or anchored)
        settle = not retain_external and actual_source != 5
        if settle:
            self._set_clock(generator, 5)
        if not burst:
            if self._preview_burst:
                self._preview_alternating_first_frame = int(self._camera.SweepFrameCount) + 1
            if retain_external:
                self._disable_burst(generator)
            else:
                self._disable_burst_in_standby(generator)
            self._preview_burst = False
            self._preview_burst_first_frame = None
        if not self._accelerator_sync:
            self._write_rate(generator, 5 if burst else rate)
        if burst:
            if self._preview_burst or (external_running and self._query(generator, "BURM?") == 1):
                self._preview_burst = True
                self._verify_burst(generator)
            else:
                # Retain cleanup ownership even if enabling Burst times out.
                self._preview_burst = True
                self._preview_burst_first_frame = None
                self._enable_burst(generator)
        if source != 5 and not retain_external:
            if burst:
                self._resume_preview_burst(generator, source, settle=settle)
            else:
                self._set_clock(generator, source)
        elif source == 5:
            self._preview_burst_first_frame = None
        self._timing_values["delay_burst_mode"] = "On" if burst else "Off"

    def _resume_preview_burst(self, generator, source, *, settle):
        # A previous pulse can still be in the CCD pipeline after standby.
        # Let it finish before anchoring the next external two-pulse sequence.
        if settle:
            sleep(.12)
        first = int(self._camera.SweepFrameCount) + 1
        self._set_clock(generator, source)
        self._preview_burst_first_frame = first

    def _disable_burst(self, generator):
        if self._query(generator, "BURM?") != 0:
            generator.command_inout("scpi_write", "BURM 0")
            if self._query(generator, "BURM?") != 0:
                raise RuntimeError("DG645 did not confirm Burst off")

    def _disable_burst_in_standby(self, generator):
        self._disable_burst(generator)
        self._verify_standby(generator)

    @command(dtype_in=bool, dtype_out=bool)
    def SetAlignmentBurst(self, enabled):
        return self._set_dg645_burst(enabled, alignment=True)

    @command(dtype_in=bool, dtype_out=bool)
    def SetDg645Burst(self, enabled):
        return self._set_dg645_burst(enabled, alignment=False)

    def _set_dg645_burst(self, enabled, *, alignment):
        if not self._prepared or not self._accelerator_sync or self._dark_checkout:
            raise RuntimeError("DG645 Burst requires standard VD2 preparation")
        if self._focus_preview and not enabled:
            self._verify_standby(self._clock)
            return False
        live = self._adjusting_live()
        generator = self._clock if live else self._proxy(self.dg645_device)
        if generator.state() != DevState.ON:
            raise RuntimeError("DG645 is not ON")
        source = self._query(generator, "TSRC?")
        if source not in LIVE_TRIGGER_NAMES:
            raise RuntimeError("DG645 is using another trigger source")
        if enabled and (self._live_output_resume_source if source == 5 else source) not in {1, 2}:
            raise RuntimeError("Select an external DG645 trigger for Burst")
        burst = self._query(generator, "BURM?")
        if live:
            missing_origin = enabled and source in {1, 2} and self._preview_burst_first_frame is None
            if burst != int(enabled) or self._preview_burst != enabled or missing_origin:
                self._change_preview_clock(generator, int(source), 10 if enabled else 5)
                self._mark_preview_changed()
            elif enabled:
                self._verify_burst(generator)
            self._alignment_preview = self._alignment_preview or alignment
            self._timing_values["delay_repetition_rate"] = 10 if enabled else 5
        elif enabled:
            if source != 5 and self._manual_clock is None:
                raise RuntimeError("Use DG645 Output to take control before enabling Burst")
            self._manual_clock = generator
            if burst == 1:
                self._verify_burst(generator)
            else:
                self._enable_burst(generator)
        else:
            if burst != 0 and (source == 5 or self._manual_clock is not None):
                self._disable_burst(generator)
            elif burst != 0:
                raise RuntimeError("Turn DG645 Output off before clearing Burst in standby")
            if source == 5:
                self._manual_clock = None
        self._timing_values["delay_burst_mode"] = "On" if enabled else "Off"
        return enabled

    def _change_preview_clock(self, generator, source, rate):
        try:
            self._configure_preview_clock(generator, source, rate)
        except Exception as exc:
            self._fail_live(exc)

    def _mark_preview_changed(self):
        self._preview_first_frame = int(self._camera.SweepFrameCount) + 3

    @contextmanager
    def _reconfigure_preview(self):
        live = self._adjusting_live()
        if live:
            streak_open = self._optics["streak_shutter"] == "Open"
            kymera_open = self._optics["spectrograph_shutter"] == "Open"
            gain = self._camera_values.get("mcp_gain", 0)
            flash = uses_flash_lamp(self._time_range)
            alignment = self._alignment_preview
            preview_rate = 10 if self._preview_burst else 5
            self.StopLive()
        yield
        if live:
            self._start_live(streak_open=streak_open, kymera_open=kymera_open, alignment=alignment,
                             preview_rate=preview_rate)
            if (streak_open and gain != self._camera_values.get("mcp_gain")
                    and flash == uses_flash_lamp(self._time_range)):
                self.SetMcpGain(gain)

    @command
    def Prepare(self):
        self._prepare()

    def _prepare(self, *, keep_readout_ready=False, accelerator_sync=False, lima_checkout=False):
        if (self._camera_backend == "lima") != lima_checkout:
            raise RuntimeError("LIMA requires a dedicated dark checkout")
        self._require_idle()
        self._stop_manual_output()
        dg = self._proxy(self.dg645_device)
        ky = self._proxy(self.kymera_device)
        if ky.state() != DevState.ON or ky.shutter not in {"Closed", "Open"}:
            raise RuntimeError("Verify Kymera is ON and its shutter state is known")
        if dg.state() != DevState.ON or self._query(dg, "BURM?") != 0:
            raise RuntimeError("DG645 must be ON with Burst off")
        if not self._prepared and self._query(dg, "TSRC?") != 5:
            self._set_clock(dg, 5)
        self._verify_standby(dg)
        if not accelerator_sync:
            self._write_rate(dg, self._rate_hz)
        if self._prepared and self._timing_ready:
            stored = self._timing_store.load(self._time_range)
            if stored is None:
                verify_timing(dg, timing_for_range(self._time_range), live=True)
            else:
                self._apply_stored_timing(dg, *stored)
        else:
            self._set_time_range(self._time_range, restore_defaults=keep_readout_ready)
        self._read_optics(ky)
        self._read_timing_values(dg)
        self._camera_values.setdefault("live_exposure_time", f"{self._live_exposure_ms:.9g} ms")
        # A new ConfigureSweep verifies Operate on the USB head.
        actual_mode = self._camera_values.get("streak_mode")
        if actual_mode is None:
            actual_mode = self._proxy(self.head_device).command_inout("ReadMode")
        self._camera_values.update(streak_mode=actual_mode, mcp_gain=0, **self._manual_head_modes)
        if keep_readout_ready:
            camera, parked = self._claim_readout()
            try:
                self._configure_readout(camera, self._live_exposure_ms, parked,
                                        lambda name, operation, *args: operation(*args))
                if camera.state() != DevState.ON or camera.AcquisitionActive:
                    raise RuntimeError("CCD did not verify idle after preparation")
                self._camera_values["operating_mcp_gain_max"] = int(camera.LiveMcpGainMax)
            except Exception as exc:
                self._prepared = False
                self._fail_live(exc)
            self._parked_camera, self._camera = camera, None
            self._keep_readout_ready = True
        if accelerator_sync:
            self._live_trigger_source = self._live_output_resume_source = ACCELERATOR_TRIGGER_SOURCE
        elif self._accelerator_sync:
            self._live_trigger_source = self._live_output_resume_source = 0
        self._timing_values["live_trigger_selection"] = LIVE_TRIGGER_NAMES[self._live_trigger_source]
        self._accelerator_sync = accelerator_sync
        self._prepared = True
        self._fault = ""
        self.set_state(DevState.ON)
        self.set_status("VD2 prepared; trigger in standby")

    @command
    def PrepareDarkCheckout(self):
        self._prepare_dark_checkout("dcam")

    @command
    def PrepareLimaDarkCheckout(self):
        self._prepare_dark_checkout("lima")

    def _prepare_dark_checkout(self, backend):
        if backend != self._camera_backend:
            raise RuntimeError("VD2 camera server changed before preparation")
        self._verify_dark_lamp()
        self._require_idle()
        if backend == "lima":
            self._manual_head_modes = {"gate_mode": "Normal", "streak_trigger_mode": "Single"}
            self._live_trigger_source = self._live_output_resume_source = 0
            self._rate_hz = 5
            self._operating_mcp_gain = 0
            self._dark_checkout = True
        self._proxy(self.head_device).command_inout("SetShutter", "Closed")
        self._prepare(keep_readout_ready=True, lima_checkout=backend == "lima")
        self.SetStreakMode("Focus")
        self._dark_checkout = True
        self._camera_values.pop("operating_mcp_gain_max", None)

    @command
    def PrepareStandard(self):
        self._prepare(keep_readout_ready=True, accelerator_sync=True)
        self._dark_checkout = False

    def _verify_dark_lamp(self):
        if self._outlet_power(self.lamp_pdu_device):
            raise RuntimeError("Switch the VD2 flashlamp supply off before dark checkout")

    @command
    def Unprepare(self):
        self._prepared = False
        self._operating_mcp_gain = 0
        self._camera_values.pop("operating_mcp_gain_max", None)
        self._keep_readout_ready = False
        self._stop_live(keep_shutters=False)
        camera = self._proxy(self._ccd_name(), 30000)
        try:
            if self._outlet_power(self.camera_pdu_device, outlet=2):
                dg = self._proxy(self.dg645_device)
                if self._query(dg, "TSRC?") != 5:
                    self._set_clock(dg, 5)
        finally:
            if camera.state() != DevState.OFF:
                camera.command_inout("CloseReadout")
            if camera.state() != DevState.OFF:
                raise RuntimeError(f"Cannot verify {self._camera_backend.upper()} handle released. Retry Unprepare before opening HPD-TA.")
        if self._outlet_power(self.camera_pdu_device):
            self._proxy(self.head_device).command_inout("Park")
            self._optics["streak_shutter"] = "Closed"
            self._camera_values.update(streak_mode="Focus", mcp_gain=0, ccd_trigger_source="Idle")
        kymera = self._proxy(self.kymera_device)
        state = kymera.state()
        if state == DevState.ON:
            self._set_kymera_shutter(kymera, "Closed")
        elif state != DevState.OFF:
            raise RuntimeError("Kymera shutter state unverified; power retained")
        self._dark_checkout = False
        self._camera_backend = "dcam"
        self.set_status("VD2 unprepared")

    @command(dtype_in=str, dtype_out=str)
    def SaveTimingProfile(self, time_range):
        requested = timing_for_range(time_range).time_range
        if not self._prepared or not self._timing_ready or requested != self._time_range:
            raise RuntimeError("Verify the current prepared VD2 sweep before saving its timing")
        live = self._adjusting_live()
        dg = self._clock if live else self._proxy(self.dg645_device)
        if dg.state() != DevState.ON:
            raise RuntimeError("DG645 must be ON before saving timing")
        delays = read_delays(dg)
        self._saved_timing_at = self._timing_store.save(requested, delays)
        self._timing_edited = False
        self._timing_values.update({f"delay_{name}": float(delays[str(channel)].split(",")[1])
                                    for name, channel in DG_CHANNELS.items()})
        return self._saved_timing_at

    @command(dtype_out=str)
    def SaveDg645M9(self):
        self._require_idle()
        if self._time_range != "1 us" or not self._prepared or not self._timing_ready:
            raise RuntimeError("Prepare the 1 us VD2 sweep before saving M9")
        dg = self._proxy(self.dg645_device)
        if dg.state() != DevState.ON:
            raise RuntimeError("DG645 must be ON before saving M9")
        dg.command_inout("scpi_write", "*SAV 9")
        if self._query(dg, "*OPC?") != 1 or self._query(dg, "LERR?") != 0:
            raise RuntimeError("DG645 did not confirm the save to M9")
        self._m9_saved_at = datetime.now(timezone.utc).isoformat()
        return self._m9_saved_at

    @command(dtype_in=str, dtype_out=str)
    def SetTimeRange(self, value):
        profile = timing_for_range(value)
        if profile.time_range == self._time_range and self._timing_ready:
            return self._time_range
        with self._reconfigure_preview():
            self._optics.pop("streak_shutter", None)
            self._proxy(self.head_device).command_inout("SetShutter", "Closed")
            self._optics["streak_shutter"] = "Closed"
            actual = self._set_time_range(value)
        return actual

    @command(dtype_in=str, dtype_out=str)
    def SetStreakMode(self, value):
        if self._adjusting_live():
            raise RuntimeError("Stop Live before changing the streak camera mode")
        if value == "Focus":
            self._camera_values.pop("streak_mode", None)
            self._optics.pop("streak_shutter", None)
            self._proxy(self.head_device).command_inout("Park")
            self._optics["streak_shutter"] = "Closed"
            self._camera_values["mcp_gain"] = 0
        elif value == "Operate":
            self._set_time_range(self._time_range, preserve_delays=self._timing_ready)
        else:
            raise ValueError("Choose Focus or Operate")
        self._camera_values["streak_mode"] = value
        return value

    @command(dtype_in=str, dtype_out=str)
    def SetGateMode(self, value):
        return self._set_head_control("gate_mode", value)

    @command(dtype_in=str, dtype_out=str)
    def SetStreakTriggerMode(self, value):
        return self._set_head_control("streak_trigger_mode", value)

    @command(dtype_in=str, dtype_out=str)
    def ResetStreakTrigger(self, value):
        return self._set_head_control("streak_trigger_status", value)

    def _set_head_control(self, field, value):
        if self._camera_backend == "lima":
            raise RuntimeError("Manual head controls are disabled for LIMA dark checkout")
        choices = {"gate_mode": GATE_MODES, "streak_trigger_mode": TRIGGER_MODES,
                   "streak_trigger_status": ("Do Reset",)}
        if value not in choices[field]:
            raise ValueError(f"Unknown C13410 setting for {field}")
        reset = field == "streak_trigger_status"
        if self._recording_phase is not None or self._warmup_until is not None:
            if reset:
                # The synchronized worker already owns each frame's VRT.
                self._reset_after_vrt = int(self._camera.SweepVrtCount)
                self._camera_values[field] = "Awaiting next frame reset"
                return self._camera_values[field]
            self._manual_head_modes[field] = value
            return value
        if self.get_state() not in (DevState.ON, DevState.RUNNING):
            raise RuntimeError("C13410 control unavailable in the current coordinator state")
        if self.get_state() == DevState.RUNNING and not self._focus_preview:
            owner = self._camera
        else:
            if self.get_state() == DevState.ON:
                self._require_idle()
            owner = self._proxy(self.head_device)
        actual = owner.command_inout("ApplyHeadControl", [field, value])
        if actual != ("Reset acknowledged" if reset else value):
            raise RuntimeError(f"C13410 did not confirm {field}")
        self._camera_values[field] = actual
        if not reset:
            self._manual_head_modes[field] = actual
        if self._preview_configuration is not None:
            self._refresh_preview_configuration(self._preview_configuration["optics"])
        return actual

    @command(dtype_in=float, dtype_out=str)
    def SetLiveExposure(self, value):
        if not math.isfinite(value) or not 1 <= value <= 25:
            raise ValueError("VD2 Live exposure must be between 1 and 25 ms")
        with self._reconfigure_preview():
            self._live_exposure_ms = value
            self._camera_values["live_exposure_time"] = f"{value:.9g} ms"
        return self._camera_values["live_exposure_time"]

    def _apply_stored_timing(self, dg, delays, saved_at):
        self._timing_ready = False
        actual = apply_delays(dg, delays)
        self._timing_values.update({f"delay_{name}": actual[channel] for name, channel in DG_CHANNELS.items()})
        self._saved_timing_at = saved_at
        self._timing_edited = False
        self._timing_ready = True

    def _set_time_range(self, value, *, restore_defaults=False, preserve_delays=False):
        self._require_idle()
        profile = timing_for_range(value)
        stored = None if preserve_delays else self._timing_store.load(profile.time_range)
        head = self._proxy(self.head_device)
        dg = self._proxy(self.dg645_device)
        self._stop_manual_output()
        self._verify_standby(dg)
        self._timing_ready = False
        self._camera_values.pop("streak_mode", None)
        gate, trigger = self._manual_head_modes["gate_mode"], self._manual_head_modes["streak_trigger_mode"]
        if (gate, trigger) == ("Normal", "Single"):
            actual = head.command_inout("ConfigureSweep", profile.time_range)
        else:
            actual = head.command_inout("ConfigureManualSweep", [profile.time_range, gate, trigger])
        if actual != profile.time_range:
            raise RuntimeError(f"C13410 did not verify {profile.time_range}")
        if preserve_delays:
            verify_timing(dg, profile, live=True)
        elif stored is not None:
            self._apply_stored_timing(dg, *stored)
        elif restore_defaults or (self._accelerator_sync and profile.time_range == "1 us"):
            self._apply_stored_timing(dg, default_delays(profile), None)
        else:
            apply_timing(dg, profile)
            self._timing_values["delay_e"] = float(profile.delay_e_ms) / 1000
            self._saved_timing_at = None
            self._timing_edited = False
        if uses_flash_lamp(actual) != uses_flash_lamp(self._time_range):
            self._operating_mcp_gain = 0
        self._time_range = actual
        self._camera_values["streak_mode"] = "Operate"
        self._camera_values.update(self._manual_head_modes)
        self._timing_ready = True
        return actual

    @command(dtype_in=float, dtype_out=float)
    def SetWavelength(self, value):
        if not math.isfinite(value) or value <= 0:
            raise ValueError("Choose a positive, finite wavelength")
        with self._move_kymera(30000) as ky:
            ky.wavelength_nm = value
            actual = float(ky.wavelength_nm)
            if not math.isclose(value, actual, rel_tol=0, abs_tol=.1):
                raise RuntimeError("Kymera wavelength did not verify")
        return actual

    @command(dtype_in=int, dtype_out=int)
    def SetGrating(self, value):
        if value not in GRATING_BLAZE_NM:
            raise ValueError("Choose an installed Kymera grating (1, 2, or 3)")
        with self._move_kymera(65000) as ky:
            ky.grating = value
            if int(ky.grating) != value or not math.isclose(
                float(ky.blaze_wavelength_nm), GRATING_BLAZE_NM[value], rel_tol=0, abs_tol=.01
            ):
                raise RuntimeError("Kymera's grating and blaze did not verify")
        return value

    @contextmanager
    def _move_kymera(self, timeout):
        ky = self._kymera_for_adjustment(timeout)
        try:
            initial_shutter = ky.shutter
        except Exception as exc:
            self._optics.pop("spectrograph_shutter", None)
            raise RuntimeError("Cannot read the Kymera shutter. Refresh the instrument status and retry.") from exc
        if initial_shutter not in {"Open", "Closed"}:
            raise RuntimeError("Select Open or Closed on the Kymera shutter before changing the optics")
        self._preview_configuration = None
        try:
            self._set_kymera_shutter(ky, "Closed")
        except Exception as exc:
            self._optics.pop("spectrograph_shutter", None)
            raise RuntimeError("Could not confirm the Kymera shutter closed. Check the shutter and retry.") from exc
        try:
            yield ky
            optics = self._read_optics(ky)
        except Exception as exc:
            for name in ("wavelength_nm", "grating_index", "blaze"):
                self._optics.pop(name, None)
            raise RuntimeError("Kymera did not confirm the new setting. Its shutter was left closed.") from exc
        if initial_shutter == "Open":
            try:
                optics["shutter"] = self._set_kymera_shutter(ky, "Open")
            except Exception as exc:
                self._optics.pop("spectrograph_shutter", None)
                raise RuntimeError("Kymera moved, but shutter reopening is unverified. Check the shutter.") from exc
        try:
            self._refresh_preview_configuration(optics)
        except Exception as exc:
            raise RuntimeError("Kymera settings changed. Live calibration is unavailable. Restart Live to retry.") from exc

    def _kymera_for_adjustment(self, timeout=6000):
        if self._recording_phase is not None or self._warmup_until is not None:
            raise RuntimeError("Finish the VD2 measurement before adjusting Kymera")
        if self.get_state() != DevState.RUNNING:
            self._require_idle()
        ky = self._proxy(self.kymera_device, timeout)
        if ky.state() != DevState.ON:
            raise RuntimeError("Kymera must be ON before adjusting its controls")
        return ky

    def _refresh_preview_configuration(self, optics):
        if self._camera is not None and not self._focus_preview:
            configuration = self._read_calibration_configuration(optics)
            # Skip an in-flight exposure and allow for frame publication after the counter advances.
            self._mark_preview_changed()
            self._preview_configuration = configuration

    @command
    def StartLive(self):
        if self._read_head_mode() == "Focus":
            self._start_focus_preview()
            return
        self._start_live(streak_open=False, kymera_open=False, allow_active_output=True)

    @command
    def StartLiveWithShutters(self):
        if self._read_head_mode() != "Operate":
            raise RuntimeError("Select Operate before opening the shutters for Live")
        self._start_live(allow_active_output=True)

    @command
    def StartAlignment(self):
        self._start_alignment(open_shutters=False)

    @command
    def StartAlignmentWithShutters(self):
        self._start_alignment(open_shutters=True)

    def _start_alignment(self, *, open_shutters):
        mode = self._read_head_mode()
        if open_shutters and mode != "Operate":
            raise RuntimeError("Select Operate before opening the shutters for Live")
        if self._accelerator_sync and not self._dark_checkout:
            self.SetAlignmentBurst(False)
        if mode == "Focus":
            self._start_focus_preview()
            return
        self._start_live(streak_open=open_shutters, kymera_open=open_shutters, alignment=True,
                         allow_active_output=True)

    def _read_head_mode(self):
        self._require_idle()
        if not self._prepared:
            raise RuntimeError("Prepare VD2 before starting Live")
        mode = self._camera_values.get("streak_mode")
        if mode is None:
            mode = self._proxy(self.head_device).command_inout("ReadMode")
            self._camera_values["streak_mode"] = mode
        return mode

    def _start_focus_preview(self):
        self._live_start_timings_ms = None
        if self._dark_checkout:
            self._verify_dark_lamp()
        self._stop_manual_output()
        dg = self._proxy(self.dg645_device)
        self._verify_standby(dg)
        ky = self._proxy(self.kymera_device)
        self._proxy(self.head_device).command_inout("SetShutter", "Closed")
        self._optics["streak_shutter"] = "Closed"
        self._set_kymera_shutter(ky, "Closed")
        camera, parked = self._claim_readout()
        self._kymera = ky
        self._clock = dg
        try:
            self._configure_readout(camera, self._live_exposure_ms, parked,
                                    lambda name, operation, *args: operation(*args))
            camera.command_inout("StartLive")
            if camera.state() != DevState.RUNNING or not camera.AcquisitionActive:
                raise RuntimeError("CCD did not confirm Focus preview")
            self._camera_values.update(streak_mode="Focus", ccd_trigger_source="Internal",
                                       mcp_gain=0, live_mcp_gain_max=0,
                                       live_exposure_time=f"{camera.ExposureMs:.9g} ms")
        except Exception as exc:
            self._fail_live(exc)
        self._focus_preview = True
        self._fault = ""
        self.set_state(DevState.RUNNING)
        self.set_status("VD2 Focus preview; shutters closed")

    def _read_optics(self, ky):
        values = self._read_kymera(ky)
        self._optics.update(grating_index=int(values["grating"]), blaze=float(values["blaze_wavelength_nm"]),
                            wavelength_nm=float(values["wavelength_nm"]), exit_mirror=values["exit_mirror"],
                            focus_mirror=values["focus_mirror"], slit_width_um=values["active_input_slit_um"],
                            spectrograph_shutter=values["shutter"], ruling=values["lines_per_mm"])
        return values

    @staticmethod
    def _read_kymera(ky):
        names = ["grating", "wavelength_nm", "lines_per_mm", "blaze_wavelength_nm", "exit_mirror",
                 "focus_mirror", "turret", "side_entry_iris", "shutter", "active_input_slit_um"]
        return {item.name.lower(): item.value for item in ky.read_attributes(names)}

    def _read_timing_values(self, dg, *, verified_delays=None, source=None, rate=None, burst=None):
        verified_delays = verified_delays or {}
        delays = {f"delay_{name}": (verified_delays[channel] if channel in verified_delays else
                                  float(dg.command_inout("scpi_query", f"DLAY? {channel}").split(",")[1]))
                  for name, channel in DG_CHANNELS.items()}
        source = int(self._query(dg, "TSRC?")) if source is None else source
        rate = self._query(dg, "TRAT?") if rate is None else rate
        burst = self._query(dg, "BURM?") if burst is None else burst
        mode = {0: "Internal", 1: "Ext. rising", 2: "Ext. falling", 5: "Standby"}.get(source, f"Source {source}")
        self._timing_values.update(delays, delay_repetition_rate=rate,
                                   delay_trigger_mode=mode, dg_output="Standby" if source == 5 else "On",
                                   delay_burst_mode="On" if burst else "Off")

    @command(dtype_out=str)
    def RefreshInstrumentValues(self):
        ky = self._proxy(self.kymera_device)
        dg = self._proxy(self.dg645_device)
        if ky.state() == DevState.ON:
            self._read_optics(ky)
        if dg.state() == DevState.ON:
            self._read_timing_values(dg)
        return self.GetState()

    def _set_kymera_shutter(self, kymera, value):
        if self._camera_backend == "lima" and value != "Closed":
            raise RuntimeError("LIMA dark checkout requires closed shutters")
        if value not in {"Open", "Closed"}:
            raise ValueError("Choose Open or Closed")
        if kymera.shutter != value:
            kymera.shutter = value
            if kymera.shutter != value:
                raise RuntimeError("Kymera shutter did not verify")
        self._optics["spectrograph_shutter"] = value
        return value

    @command(dtype_in=str, dtype_out=str)
    def SetSpectrographShutter(self, value):
        if self._camera_backend == "lima" and value != "Closed":
            raise RuntimeError("LIMA dark checkout requires closed shutters")
        if value not in {"Open", "Closed"}:
            raise ValueError("Choose Open or Closed")
        ky = self._kymera_for_adjustment()
        if self._preview_configuration is None:
            return self._set_kymera_shutter(ky, value)
        self._preview_configuration = None
        actual = self._set_kymera_shutter(ky, value)
        self._refresh_preview_configuration(self._read_optics(ky))
        return actual

    @command(dtype_in=int, dtype_out=int)
    def SetMcpGain(self, value):
        if self._camera_backend == "lima" and value != 0:
            raise RuntimeError("LIMA dark checkout requires zero gain")
        if self._recording_phase is not None or self._warmup_until is not None:
            raise RuntimeError("Finish the VD2 measurement before adjusting II-Gain")
        if self.get_state() != DevState.RUNNING or self._camera is None:
            raise RuntimeError("Start VD2 Live before adjusting II-Gain")
        if self._preview_configuration is None:
            raise RuntimeError("Wait for verified Live settings before adjusting II-Gain")
        limit = int(self._camera.LiveMcpGainMax)
        if value < 0 or value > limit:
            raise ValueError("II-Gain is outside the configured VD2 Live range")
        optics = self._preview_configuration["optics"]
        self._preview_configuration = None
        try:
            actual = self._write_live_mcp_gain(self._camera, value)
            self._refresh_preview_configuration(optics)
        except Exception as exc:
            self._fail_live(RuntimeError(f"Could not confirm II-Gain. VD2 Live stopped. {exc}"))
        self._camera_values["mcp_gain"] = actual
        return actual

    @command(dtype_in=int, dtype_out=int)
    def SetOperatingMcpGain(self, value):
        """Set the II-Gain to use for synchronized Live and recording."""
        if not self._prepared or self._dark_checkout:
            raise RuntimeError("Prepare standard VD2 before setting II-Gain")
        if self._adjusting_live():
            value = self.SetMcpGain(value)
        else:
            camera = self._parked_camera if self._parked_camera is not None else self._proxy(self._ccd_name())
            limit = int(camera.LiveMcpGainMax)
            if not 0 <= value <= limit:
                raise ValueError("II-Gain is outside the configured VD2 Live range")
            self._camera_values["operating_mcp_gain_max"] = limit
        self._operating_mcp_gain = value
        return value

    @staticmethod
    def _write_live_mcp_gain(camera, value):
        actual = int(camera.command_inout("SetLiveMcpGain", value))
        if actual != value:
            raise RuntimeError("DCAM returned a different II-Gain")
        return actual

    @command(dtype_in=str, dtype_out=str)
    def SetStreakShutter(self, value):
        if self._camera_backend == "lima" and value != "Closed":
            raise RuntimeError("LIMA dark checkout requires closed shutters")
        if value not in {"Open", "Closed"}:
            raise ValueError("Choose Open or Closed")
        if self._adjusting_live():
            if value == "Open" and self._camera_values.get("mcp_gain") != 0:
                raise RuntimeError("Set II-Gain to zero before opening the streak shutter")
            try:
                result = self._camera.command_inout("SetLiveStreakShutter", value)
                self._mark_preview_changed()
            except Exception as exc:
                self._fail_live(exc)
        else:
            self._optics.pop("streak_shutter", None)
            result = self._proxy(self.head_device).command_inout("SetShutter", value)
        self._optics["streak_shutter"] = result
        return result

    def _start_live(self, *, dark=False, recording=False, streak_open=True, kymera_open=True,
                    hold_clock=False, alignment=False, allow_active_output=False, measurement_clock=False,
                    preview_rate=None):
        if self._camera_backend == "lima" and (not self._dark_checkout or streak_open or kymera_open or dark):
            raise RuntimeError("LIMA dark checkout requires closed shutters and external CCD triggers")
        timings = {}
        self._live_start_timings_ms = timings
        started = monotonic()

        def measure(name, operation, *args, **kwargs):
            before = monotonic()
            try:
                return operation(*args, **kwargs)
            finally:
                timings[name] = round((monotonic() - before) * 1000)

        def read_in_tango_thread(name, operation, *args, **kwargs):
            with getattr(tango, "EnsureOmniThread", nullcontext)():
                return measure(name, operation, *args, **kwargs)

        self._require_idle()
        if not self._prepared or not self._timing_ready:
            raise RuntimeError("Prepare VD2 before starting synchronized Live")
        if self._dark_checkout:
            self._verify_dark_lamp()
        dg = self._proxy(self.dg645_device)
        source = self._recording_trigger_source() if recording or measurement_clock else self._live_trigger_source
        if dark or hold_clock:
            source = 5
        retain_external = (
            allow_active_output and self._accelerator_sync and self._manual_clock is not None
            and source in {1, 2} and dg.state() == DevState.ON
            and self._query(dg, "TSRC?") == source and self._query(dg, "BURM?") == 0
        )
        if not retain_external:
            self._stop_manual_output()
            self._verify_standby(dg)
        if not self._accelerator_sync and self._query(dg, "TRAT?") != self._rate_hz:
            raise RuntimeError(f"DG645 rate did not verify at {self._rate_hz} Hz")
        if preview_rate is None:
            preview_rate = 5 if alignment else self._rate_hz
        if self._accelerator_sync and source == 0:
            self._write_rate(dg, 5)
            preview_rate = 5
        verified_delays = verify_timing(dg, timing_for_range(self._time_range), live=True)
        timings["standby_and_safety_checks"] = round((monotonic() - started) * 1000)
        ky = self._proxy(self.kymera_device)
        if not streak_open and self._optics.get("streak_shutter") != "Closed":
            measure("close_streak_shutter", self.SetStreakShutter, "Closed")
        camera, parked = self._claim_readout()
        self._kymera = ky
        try:
            # Verify timing and optics before arming, in parallel with any readout setup.
            with ThreadPoolExecutor(max_workers=2) as readers:
                timing_read = readers.submit(read_in_tango_thread, "dg645_delays", self._read_timing_values, dg,
                                             verified_delays=verified_delays, source=source if retain_external else 5,
                                             rate=preview_rate, burst=False)
                optics_read = readers.submit(read_in_tango_thread, "kymera_optics", self._read_optics, ky)
                exposure_ms = 10.0 if recording and self._dark_checkout else self._live_exposure_ms
                self._configure_readout(camera, exposure_ms, parked, measure)
                timing_read.result()
                optics = optics_read.result()
            gate, trigger = "Normal", "Single"
            if not (recording or measurement_clock or dark):
                gate = self._manual_head_modes["gate_mode"]
                trigger = self._manual_head_modes["streak_trigger_mode"]
            if (gate, trigger) != ("Normal", "Single"):
                measure("arm_dcam", camera.command_inout, "StartManualSweep",
                        [self._time_range, gate, trigger, "Open" if streak_open else "Closed"])
            elif dark:
                measure("arm_dcam", camera.command_inout, "StartSynchronizedDarkAt",
                        [self._time_range, str(self._rate_hz), "Open" if streak_open else "Closed"])
            else:
                command_name = ("StartSynchronizedLiveWithOpenShutterAt" if streak_open
                                else "StartSynchronizedLiveWithClosedShutterAt")
                measure("arm_dcam", camera.command_inout, command_name, self._time_range)
            if camera.state() != DevState.RUNNING or not camera.AcquisitionActive:
                raise RuntimeError("CCD did not confirm synchronized Live")
            self._optics["streak_shutter"] = "Open" if streak_open else "Closed"
            optics["shutter"] = measure("kymera_shutter", self._set_kymera_shutter, ky,
                                        "Open" if kymera_open else "Closed")
            gain = self._operating_mcp_gain if streak_open and kymera_open and not self._dark_checkout else 0
            gain_limit = int(camera.LiveMcpGainMax)
            if gain:
                if dark or gain > gain_limit:
                    raise RuntimeError("The selected II-Gain is unavailable for this VD2 capture")
                measure("restore_mcp_gain", self._write_live_mcp_gain, camera, gain)
                self._mark_preview_changed()
            self._preview_configuration = self._read_calibration_configuration(optics)
            if self._preview_configuration["camera"].get("mcp_gain", 0) != gain:
                raise RuntimeError("CCD did not verify the selected II-Gain")
            self._camera_values.update(
                streak_mode="Operate", gate_mode=gate, streak_trigger_mode=trigger,
                mcp_gain=self._preview_configuration["camera"].get("mcp_gain", 0),
                live_mcp_gain_max=gain_limit,
                operating_mcp_gain_max=0 if self._dark_checkout else gain_limit,
                acquire_exposure_time=f'{self._preview_configuration["camera"]["exposure_ms"]:.9g} ms',
                ccd_trigger_source="Software" if dark else "External")
            if not recording:
                self._camera_values["live_exposure_time"] = f'{self._preview_configuration["camera"]["exposure_ms"]:.9g} ms'
            self._clock = dg
            if retain_external:
                self._manual_clock = None
                if self._query(dg, "TSRC?") != source:
                    raise RuntimeError("DG645 trigger source changed while arming Live")
            if not (recording or dark or hold_clock) and self._needs_preview_burst(preview_rate, source):
                measure("enable_clock", self._configure_preview_clock, dg, source, preview_rate)
            elif source != 5 and not retain_external:
                measure("enable_clock", self._set_clock, dg, source)
            mode = next(name for name, code in LIVE_TRIGGER_SOURCES.items() if code == source)
            self._timing_values.update(delay_trigger_mode=mode, dg_output="Standby" if source == 5 else "On")
        except Exception as exc:
            self._fail_live(exc)
        self._alignment_preview = alignment
        self._preview_stream_id = str(monotonic_ns())
        self._fault = ""
        timings["total"] = round((monotonic() - started) * 1000)
        self.set_state(DevState.RUNNING)
        self.set_status("VD2 synchronized Live")

    def _fail_live(self, error):
        try:
            self._release()
        except RuntimeError as cleanup:
            error = RuntimeError(f"{error}. {cleanup}")
        self._camera_values.pop("streak_mode", None)
        self._optics.pop("streak_shutter", None)
        self._fault = str(error)
        self.set_state(DevState.FAULT)
        self.set_status(self._fault)
        raise error

    @command
    def PrepareMeasurement(self):
        """Warm the powered flash lamp at the selected clock before measuring."""
        if self._dark_checkout:
            raise RuntimeError("Dark checkout does not warm the flashlamp")
        if not self._outlet_power(self.lamp_pdu_device):
            raise RuntimeError("Verify the VD2 flashlamp supply is ON")
        if self._camera is None and self._read_head_mode() != "Operate":
            raise RuntimeError("Select Operate before starting a VD2 measurement")
        if self._camera is not None and (self._camera_values.get("gate_mode") != "Normal"
                                        or self._camera_values.get("streak_trigger_mode") != "Single"):
            self.StopLive()
        if self._camera is None:
            self._start_live(recording=not self._accelerator_sync, measurement_clock=True)
        elif self.get_state() != DevState.RUNNING or not self._camera.AcquisitionActive:
            raise RuntimeError("Stop the current VD2 operation first")
        elif self._query(self._clock, "TSRC?") != self._recording_trigger_source():
            source = LIVE_TRIGGER_NAMES[self._recording_trigger_source()]
            raise RuntimeError(f"DG645 must use {source} before warming the flash lamp")
        self._start_warmup()

    def _start_warmup(self):
        if self._warmup_until is not None:
            return
        self._warmup_frame = int(self._camera.SweepFrameCount)
        self._warmup_until = monotonic() + LAMP_WARMUP_S
        self.set_status("VD2 warming the flash lamp")

    def _recording_trigger_source(self):
        return ACCELERATOR_TRIGGER_SOURCE if self._accelerator_sync else 0

    def _software_triggered_phase(self, phase):
        if self._camera_backend == "lima":
            # The LIMA CCD receives DG645 pulses even for dark frames.
            return False
        return self._dark_checkout or (phase == "BRUIT" and not self._accelerator_sync)

    @command(dtype_in=str, dtype_out=str)
    def StartPhase(self, phase):
        if phase not in RECORDING_PHASES:
            raise ValueError("Unknown VD2 recording phase")
        if self._rate_hz == 10 and not self._software_triggered_phase(phase):
            raise RuntimeError("At 10 Hz use Paired acquisition to record Bruit and capture ABS and BASE together")
        if self._recording_phase is not None:
            raise RuntimeError("A VD2 sequence is already running")
        if self._camera is not None:
            self.StopLive()
        self._require_idle()
        if not self._prepared:
            raise RuntimeError("Prepare VD2 before recording")
        if self._read_head_mode() != "Operate":
            raise RuntimeError("Select Operate before starting a VD2 measurement")
        illuminated = not self._dark_checkout and phase != "BRUIT"
        if illuminated and uses_flash_lamp(self._time_range) and not self._outlet_power(self.lamp_pdu_device):
            raise RuntimeError("Verify the VD2 flashlamp supply is ON")
        self._start_live(dark=self._software_triggered_phase(phase), recording=True,
                         streak_open=not self._dark_checkout, kymera_open=not self._dark_checkout)
        self._recording_phase = phase
        try:
            if illuminated:
                self._start_warmup()
            return self.PhaseConfiguration()
        except Exception as exc:
            self._fail_live(exc)

    @command(dtype_in=int, dtype_out=str)
    def ArmPaired(self, source):
        if source not in {1, 2}:
            raise ValueError("Select the external 5 Hz electron trigger for paired acquisition")
        self._require_idle()
        if not self._prepared or self._dark_checkout:
            raise RuntimeError("Pairing requires standard VD2 preparation")
        if self._read_head_mode() != "Operate":
            raise RuntimeError("Select Operate before paired acquisition")
        if uses_flash_lamp(self._time_range) and not self._outlet_power(self.lamp_pdu_device):
            raise RuntimeError("Verify the VD2 flashlamp supply is ON before paired acquisition")
        if self._accelerator_sync:
            if source != ACCELERATOR_TRIGGER_SOURCE:
                raise ValueError("Standard VD2 uses the Elyse accelerator trigger")
        else:
            self.SetRate(5)
        self._start_live(recording=True, hold_clock=True)
        self._recording_phase = "PAIRED"
        self._paired_source = source
        try:
            # The reader is armed before the first pulse so it begins at the start of a burst.
            self._camera.command_inout("BufferContinuousSequence")
            dg = self._clock
            queries = ["*IDN?", "TLVL?", "ADVT?", "HOLD?", "INHB?", "TIMB?", "BURD?", "BURT?"]
            queries += [f"{key}? {output}" for key in ("PRES", "LAMP", "LOFF", "LPOL")
                        for output in range(5)]
            queries += [f"PHAS? {output}" for output in range(1, 5)]
            self._paired_dg_readbacks = {
                query: dg.command_inout("scpi_query", query).strip() for query in queries
            }
            return self._paired_configuration(5)
        except Exception as exc:
            self._fail_live(exc)

    def _paired_configuration(self, source):
        if self._recording_phase != "PAIRED" or not self._camera.AcquisitionActive:
            raise RuntimeError("Paired camera acquisition is no longer active")
        if (self._query(self._clock, "TSRC?") != source
                or (not self._accelerator_sync and self._query(self._clock, "TRAT?") != 5)):
            raise RuntimeError("Paired DG645 clock changed")
        configuration = self._read_calibration_configuration()
        if configuration["optics"]["shutter"] != "Open":
            raise RuntimeError("Kymera shutter is closed")
        delays = {name: self._clock.command_inout("scpi_query", f"DLAY? {channel}").strip()
                  for name, channel in DG_CHANNELS.items()}
        return json.dumps({**configuration, "phase": "PAIRED", "rate_hz": 10,
                           "dg_trigger_source": self._paired_source, "ccd_trigger": "external",
                           "delays": delays, "dark_checkout": False,
                           "dg645_arm_readbacks": self._paired_dg_readbacks,
                           "dg645_capture_settings": {"burst_enabled": True, "burst_count": 2,
                                                       "burst_period_s": .1, "base_rate_hz": 5}})

    def _enable_burst(self, dg):
        for query in ("BURD?", "BURT?"):
            if self._query(dg, query) != 0:
                raise RuntimeError("Pairing requires zero burst delay and T0 on both pulses")
        for output in range(5):
            if self._query(dg, f"PRES? {output}") != 1:
                raise RuntimeError("Pairing requires DG645 output prescales of one")
        for keyword, value in (("BURC", 2), ("BURP", .1), ("BURM", 1)):
            dg.command_inout("scpi_write", f"{keyword} {value}")
            if self._query(dg, f"{keyword}?") != value:
                raise RuntimeError(f"DG645 did not verify {keyword}")

    def _verify_burst(self, dg):
        for keyword, value in (("BURM", 1), ("BURC", 2), ("BURP", .1)):
            if self._query(dg, f"{keyword}?") != value:
                raise RuntimeError("DG645 burst changed during VD2 acquisition")

    @command
    def FirePaired(self):
        self._paired_configuration(5)
        dg = self._clock
        try:
            self._enable_burst(dg)
            self._resume_preview_burst(dg, self._paired_source, settle=False)
            self._timing_values.update(delay_repetition_rate=10, delay_burst_mode="On",
                                       delay_trigger_mode=next(name for name, source in LIVE_TRIGGER_SOURCES.items()
                                                               if source == self._paired_source),
                                       dg_output="On")
            self.set_status("VD2 paired capture · two pulses per external trigger")
        except Exception as exc:
            self._fail_live(exc)

    @command(dtype_out=str)
    def PairedConfiguration(self):
        configuration = self._paired_configuration(self._paired_source)
        self._verify_burst(self._clock)
        return configuration

    @command
    def StopPaired(self):
        if self._recording_phase == "PAIRED" or self._paired_source is not None:
            self.StopLive()

    @command(dtype_out=str)
    def PhaseConfiguration(self):
        if self._recording_phase is None or self.get_state() != DevState.RUNNING:
            raise RuntimeError("VD2 has no active sequence")
        dark = self._software_triggered_phase(self._recording_phase)
        if self._dark_checkout:
            self._verify_dark_lamp()
        trigger_source = 5 if dark else self._recording_trigger_source()
        if not self._camera.AcquisitionActive or self._query(self._clock, "TSRC?") != trigger_source:
            raise RuntimeError("VD2 synchronized sequence is no longer active")
        if (self._query(self._clock, "BURM?") != 0
                or (not self._accelerator_sync and self._query(self._clock, "TRAT?") != self._rate_hz)):
            raise RuntimeError("DG645 rate or burst changed during recording")
        configuration = self._read_calibration_configuration()
        if configuration["optics"]["shutter"] != ("Closed" if self._dark_checkout else "Open"):
            raise RuntimeError("Kymera shutter changed during recording")
        delays = {name: self._clock.command_inout("scpi_query", f"DLAY? {channel}").strip()
                  for channel, name in enumerate("abcdefgh", 2)}
        return json.dumps({**configuration, "phase": self._recording_phase,
                           "rate_hz": self._rate_hz, "dg_trigger_source": trigger_source,
                           "ccd_trigger": "software" if dark else "external", "delays": delays,
                           "dark_checkout": self._dark_checkout})

    def _read_calibration_configuration(self, optics=None):
        return {"time_range": self._time_range, "camera": json.loads(self._camera.ReadoutConfiguration()),
                "kymera_device": self.kymera_device,
                "optics": self._read_kymera(self._kymera) if optics is None else optics,
                "dg_delay_seconds": {name: self._timing_values[f"delay_{name}"] for name in DG_CHANNELS}}

    def _outlet_power(self, device, *, outlet=1):
        pdu = self._proxy(device)
        outlets = tuple(map(int, pdu.ids))
        states = tuple(map(int, pdu.states))
        if len(states) != len(outlets) or outlets.count(outlet) != 1 or states[outlets.index(outlet)] not in {0, 1}:
            raise RuntimeError(f"Invalid power readback from {device} outlet {outlet}")
        return states[outlets.index(outlet)] == 1

    @command
    def StopLive(self):
        self._stop_live(keep_shutters=True)

    def _stop_live(self, *, keep_shutters):
        recording_profile = self._recording_phase is not None or self._warmup_until is not None
        try:
            self._release(keep_shutters=keep_shutters)
            if recording_profile and keep_shutters:
                for field, selected in self._manual_head_modes.items():
                    if self._camera_values.get(field) != selected:
                        self._camera_values.pop(field, None)
                        actual = self._proxy(self.head_device).command_inout("ApplyHeadControl", [field, selected])
                        if actual != selected:
                            raise RuntimeError(f"C13410 did not restore {field}")
                        self._camera_values[field] = actual
        except RuntimeError as exc:
            self._fault = str(exc)
            self.set_state(DevState.FAULT)
            self.set_status(self._fault)
            raise
        self._fault = ""
        self.set_state(DevState.ON)
        self.set_status("VD2 idle")

    def _release(self, *, keep_shutters=False):
        errors = []
        try:
            self._stop_manual_output()
        except Exception as exc:
            errors.append(f"DG645 manual output: {exc}")
        if self._clock is not None:
            try:
                if self._query(self._clock, "TSRC?") != 5:
                    self._set_clock(self._clock, 5)
                if self._paired_source is not None or self._preview_burst:
                    if self._query(self._clock, "BURM?") != 0:
                        self._clock.command_inout("scpi_write", "BURM 0")
                    self._verify_standby(self._clock)
                    rate = 5 if self._paired_source is not None else self._rate_hz
                    if not self._accelerator_sync:
                        self._write_rate(self._clock, rate)
                    self._timing_values.update(delay_repetition_rate=rate, delay_burst_mode="Off")
                    self._paired_source = None
                    self._paired_dg_readbacks = None
                    self._preview_burst = False
                self._timing_values.update(delay_trigger_mode="Standby", dg_output="Standby")
                self._clock = None
            except Exception as exc:
                errors.append(f"DG645: {exc}")
        if self._kymera is not None:
            try:
                if not keep_shutters:
                    self._set_kymera_shutter(self._kymera, "Closed")
                self._kymera = None
            except Exception as exc:
                errors.append(f"Kymera: {exc}")
        try:
            self._release_readout(keep_shutters=keep_shutters and not errors)
        except Exception as exc:
            errors.append(f"DCAM: {exc}")
        self._warmup_until = None
        self._warmup_frame = None
        self._preview_configuration = None
        self._focus_preview = False
        self._alignment_preview = False
        self._preview_first_frame = 0
        self._preview_burst_first_frame = None
        self._preview_stream_id = None
        self._preview_alternating_first_frame = 1
        self._reset_after_vrt = None
        self._camera_values.pop("streak_trigger_status", None)
        self._camera_values["ccd_trigger_source"] = "Idle"
        if not errors:
            self._recording_phase = None
        if errors:
            raise RuntimeError("Could not stop VD2. " + " | ".join(errors))

    def _release_readout(self, *, keep_shutters):
        if self._camera is None:
            if not keep_shutters and self._parked_camera is not None:
                self._close_readout(self._parked_camera, keep_shutters=False)
                self._parked_camera = None
            return
        camera = self._camera
        if keep_shutters and self._keep_readout_ready and camera.state() == DevState.RUNNING:
            camera.command_inout("StopLiveKeepShutter")
            if camera.state() != DevState.ON or camera.AcquisitionActive:
                raise RuntimeError("CCD did not verify idle")
            self._parked_camera = camera
        else:
            self._close_readout(camera, keep_shutters=keep_shutters)
        self._camera = None
        self._camera_values.update(mcp_gain=0, live_mcp_gain_max=0)

    @staticmethod
    def _close_readout(camera, *, keep_shutters):
        camera.command_inout("CloseReadoutKeepShutter" if keep_shutters else "CloseReadout")
        if camera.state() != DevState.OFF:
            raise RuntimeError("CCD did not verify OFF")

    @command(dtype_out=str)
    def GetState(self):
        state = str(self.get_state()).split(".")[-1]
        readout = {"camera_backend": self._camera_backend, "camera_switchable": self._camera_switchable()}
        if state == "RUNNING" and (self._camera.state() != DevState.RUNNING or not self._camera.AcquisitionActive):
            return json.dumps({**readout, "state": "FAULT", "phase": "fault", "time_range": self._time_range,
                               "prepared": self._prepared, "trigger_rate_hz": self._rate_hz,
                               "frames": 0, "remaining_warmup_s": None, "error": str(self._camera.status())})
        acquired_frames = int(self._camera.SweepFrameCount) if state == "RUNNING" else 0
        if state == "RUNNING" and self._reset_after_vrt is not None and int(self._camera.SweepVrtCount) > self._reset_after_vrt:
            self._reset_after_vrt = None
            self._camera_values["streak_trigger_status"] = "Reset acknowledged"
        phase = {"ON": "idle", "RUNNING": "live", "FAULT": "fault"}.get(state, state.lower())
        remaining = None
        if self._warmup_until is not None:
            remaining = max(0.0, self._warmup_until - monotonic())
            sufficient_frames = acquired_frames - self._warmup_frame >= LAMP_WARMUP_S * self._rate_hz
            phase = "warming" if remaining else ("measurement_ready" if sufficient_frames else "waiting_for_trigger")
        elif phase == "live" and not acquired_frames and not self._focus_preview:
            phase = "waiting_for_trigger"
        preview_pending = state == "RUNNING" and not self._focus_preview and (
            self._preview_configuration is None or acquired_frames < self._preview_first_frame
        )
        return json.dumps({**readout, "state": state, "phase": phase, "time_range": self._time_range,
                           "frames": acquired_frames, "remaining_warmup_s": remaining,
                           "prepared": self._prepared, "trigger_rate_hz": self._rate_hz,
                           "operating_mcp_gain": self._operating_mcp_gain,
                           "dark_checkout": self._dark_checkout, "accelerator_sync": self._accelerator_sync,
                           "timing_profile": {
                               "ready": self._timing_ready,
                               "saved_at": self._saved_timing_at,
                               "edited": self._timing_edited,
                               "calibrated_delay_e_us": float(timing_for_range(self._time_range).delay_e_ms * 1000),
                           },
                           "m9_saved_at": self._m9_saved_at,
                           "optics": self._optics, "values": {**self._camera_values, **self._timing_values,
                               "manual_head_modes": dict(self._manual_head_modes),
                               "recording_head_profile": self._recording_phase is not None or self._warmup_until is not None},
                           "preview_configuration": None if preview_pending else self._preview_configuration,
                           "preview_configuration_pending": preview_pending,
                           "live_display": {
                               "available": self._recording_phase is None and self._warmup_until is None,
                               "paired": self._recording_phase == "PAIRED",
                               "od": bool(self._preview_stream_id and not self._dark_checkout
                                          and self._recording_phase != "BRUIT"),
                               "stream_id": self._preview_stream_id,
                               "alternating_first_frame": self._preview_alternating_first_frame,
                               "burst_first_frame": self._preview_burst_first_frame,
                               "burst_first_abs": (self._accelerator_sync and self._preview_burst
                                                   and self._preview_burst_first_frame is not None
                                                   and self._recording_phase is None),
                               "first_valid_frame": self._preview_first_frame,
                           },
                           "error": self._fault,
                           "live_start_timings_ms": self._live_start_timings_ms})


if __name__ == "__main__":
    DS_VD2.run_server()
