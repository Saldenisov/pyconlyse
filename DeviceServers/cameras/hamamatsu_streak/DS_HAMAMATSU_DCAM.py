"""Standalone Tango device for the C13440 USB sensor in a streak system."""

from collections import deque
from concurrent.futures import ThreadPoolExecutor
import json
import math
import struct
from threading import Event
import time

import numpy as np
from tango import AttrWriteType, DevLong64, DevState, DevUShort
from tango.server import Device, attribute, command, device_property

from DeviceServers.cameras.hamamatsu_streak.dcam_readout_probe import (
    READOUT_MODEL,
    open_readout,
)
from DeviceServers.cameras.hamamatsu_streak.c13410_usb import (
    C13410Usb,
    MCP_GAIN_MAX,
    GATE_MODES,
    TRIGGER_MODES,
    apply_head_control,
    configure_synchronized_sweep,
    set_mcp_gain,
    set_streak_shutter,
)
from DeviceServers.instruments.dg645.vd2_timing import timing_for_range
from DeviceServers.cameras.hamamatsu_streak.live_display import (
    LIVE_DISPLAY_HEADER,
    MAX_LIVE_AVERAGE,
    OD_BACKGROUND_FRAMES,
    alternating_means,
    detector_bytes,
    display_bytes,
    mean_counts,
    reduce_live_display,
)


SDK_TIMEOUT_S = 5.0
OPEN_TIMEOUT_S = 25.0
SWEEP_SENSOR_PROPERTIES = {
    "TRIGGER ACTIVE": 1,     # Edge
    "TRIGGER POLARITY": 2,   # Falling
    "TRIGGER TIMES": 1,
    "TRIGGER DELAY": 0,
    "READOUT SPEED": 2,
    "TRIGGER GLOBAL EXPOSURE": 5,  # Global reset starts exposure for all rows together.
}


class DS_HAMAMATSU_DCAM(Device):
    """Explicitly open, run and close a direct DCAM readout session."""

    live_mcp_gain_max = device_property(dtype=int, default_value=0)

    def init_device(self):
        super().init_device()
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="dcam-tango")
        self._pending = None
        self._camera = None
        self._model = ""
        self._prior_trigger = None
        self._prior_sweep_properties = {}
        self._sweep_head = None
        self._sweep_shutter_requested = False
        self._sweep_mcp_gain = None
        self._sweep_readbacks = None
        self._mcp_reset_required = False
        self._sweep_token = None
        self._sweep_frame = None
        self._sweep_frame_count = 0
        self._sweep_vrt_count = 0
        # A leading half-pair must not evict the oldest complete pair yet.
        self._display_frames = deque(maxlen=2 * MAX_LIVE_AVERAGE + 1)
        self._capture_buffer = None
        self._capture_remaining = 0
        self._software_period = None
        self._next_software_trigger = None
        self._detector_size = ()
        self._sensor_roi = ()
        self._exposure_ms = None
        self._timestamp_us = -1
        self._frame_stamp = -1
        self.set_state(DevState.OFF)
        self.set_status("DCAM closed. Use OpenReadout to connect.")

    def delete_device(self):
        self._sweep_token = None
        try:
            # Teardown, including Tango Init, waits for release before reinitializing.
            self._worker.submit(self._close).result()
        finally:
            self._worker.shutdown(wait=True)
            super().delete_device()

    def _sdk(self, operation, *args, timeout=None, stop_after_timeout=False, starting=False):
        # Never enqueue a request behind a native call with an unresolved outcome.
        if self._pending is not None and not self._pending.done():
            raise RuntimeError("Previous DCAM call is still running")
        cancel = Event() if starting else None
        kwargs = {"cancel": cancel} if starting else {}
        pending = self._pending = self._worker.submit(operation, *args, **kwargs)
        timeout = SDK_TIMEOUT_S if timeout is None else timeout
        try:
            result = pending.result(timeout=timeout)
        except TimeoutError as exc:
            if cancel is not None:
                cancel.set()
            self._sweep_token = None
            self.set_state(DevState.FAULT)
            message = f"DCAM {operation.__name__} timed out after {timeout:g} s"
            self.set_status(message)
            if stop_after_timeout or starting:
                # Stop serially after the native call, including a success at the timeout boundary.
                self._pending = self._worker.submit(self._stop_after_timeout, message)
            raise RuntimeError(message) from exc
        except Exception as exc:
            # A failed Future retains the SDK traceback, including any raw
            # images. Keep the guard only while a call is still in flight.
            if self._pending is pending and pending.done():
                self._pending = None
            self._sweep_token = None
            self.set_state(DevState.FAULT)
            self.set_status(f"DCAM {operation.__name__} failed: {exc}")
            raise
        # A completed Future owns its result, sometimes a full camera frame.
        # Keep unresolved calls and queued timeout cleanup visible to the guard.
        if self._pending is pending:
            self._pending = None
        return result

    def _stop_after_timeout(self, message):
        try:
            self._stop()
            if self._camera is not None and self._camera.acquisition_in_progress():
                raise RuntimeError("Camera still acquiring")
        except Exception as exc:
            self.set_status(f"{message}. Acquisition cleanup failed: {exc}")
            raise
        self.set_status(f"{message}. Acquisition stopped. CloseReadout required.")

    @command
    def OpenReadout(self):
        if self.get_state() == DevState.FAULT:
            raise RuntimeError("CloseReadout must resolve the previous DCAM failure")
        if self._camera is None:
            self._sdk(self._open, timeout=OPEN_TIMEOUT_S)
            self.set_state(DevState.ON)
            self.set_status("DCAM connected. Sensor acquisition idle.")

    def _open(self):
        camera, info = open_readout()
        self._camera = camera
        if info.model.strip().upper() != READOUT_MODEL:
            camera.close()
            self._camera = None
            raise RuntimeError(f"Expected {READOUT_MODEL}, got {info.model}")
        self._detector_size = tuple(camera.get_detector_size())
        self._sensor_roi = tuple(camera.get_roi())
        self._exposure_ms = self._read_exposure_ms()
        self._model = info.model
        self._serial = info.serial_number

    @command(dtype_out=str)
    def ReadoutConfiguration(self):
        if self._camera is None:
            raise RuntimeError("DCAM is closed")
        configuration = {"model": self._model, "serial": self._serial,
                         "roi": self._sensor_roi, "exposure_ms": self._exposure_ms}
        if self._sweep_head is not None:
            configuration["mcp_gain"] = self._sweep_mcp_gain
            configuration.update(self._sweep_readbacks or {})
        return json.dumps(configuration)

    @attribute(name="LiveMcpGainMax", dtype=int)
    def live_mcp_gain_limit(self):
        """Administrative ceiling for the qualified optical setup."""
        return self._configured_mcp_gain_limit()

    def _configured_mcp_gain_limit(self):
        limit = self.live_mcp_gain_max
        return limit if 0 <= limit <= MCP_GAIN_MAX else 0

    @command(dtype_in=int, dtype_out=int)
    def SetLiveMcpGain(self, value):
        limit = self._configured_mcp_gain_limit()
        if type(value) is not int or not 0 <= value <= limit:
            if limit == 0:
                raise ValueError("Only gain 0 is enabled for VD2 Live")
            raise ValueError(f"Choose an integer MCP gain between 0 and {limit}")
        if (self.get_state() != DevState.RUNNING or self._sweep_token is None
                or self._software_period is not None):
            raise RuntimeError("MCP gain adjustment requires synchronized Live")
        if self._capture_buffer is not None:
            raise RuntimeError("Finish the VD2 recording before changing MCP gain")
        return self._sdk(self._set_live_mcp_gain, value, stop_after_timeout=True)

    def _set_live_mcp_gain(self, value):
        token = self._sweep_token
        head = self._sweep_head
        if token is None or head is None:
            raise RuntimeError("Synchronized Live ended before the MCP gain change")
        try:
            if head.read("OPE") != "OPE" or (value and head.read("SHT") != "SHT O"):
                raise RuntimeError("Verify Operate and the streak shutter before changing MCP gain")
            self._sweep_mcp_gain = None
            self._mcp_reset_required = True
            actual = set_mcp_gain(head, value)
            if self._sweep_token is not token:
                raise RuntimeError("Live ended before the MCP gain change was confirmed")
            self._sweep_mcp_gain = actual
            self._mcp_reset_required = actual != 0
            return actual
        except Exception as error:
            if self._sweep_token is token:
                self._sweep_token = None
                try:
                    self._stop()
                except Exception as cleanup:
                    raise RuntimeError(f"{error}. Acquisition cleanup failed: {cleanup}") from error
            raise

    @command(dtype_in=str, dtype_out=str)
    def SetLiveStreakShutter(self, value):
        if value not in {"Open", "Closed"}:
            raise ValueError("Choose Open or Closed")
        if self.get_state() != DevState.RUNNING or self._sweep_token is None or self._capture_buffer is not None:
            raise RuntimeError("Streak shutter adjustment requires Live preview")
        if value == "Open" and self._sweep_mcp_gain != 0:
            raise RuntimeError("Set II-Gain to zero before opening the streak shutter")
        return self._sdk(self._set_live_shutter, value, stop_after_timeout=True)

    def _set_live_shutter(self, value):
        if self._sweep_head is None or self._sweep_token is None:
            raise RuntimeError("Live ended before the shutter change")
        self._sweep_shutter_requested = True
        actual = set_streak_shutter(self._sweep_head, value)
        self._sweep_shutter_requested = actual == "Open"
        return actual

    @command
    def CloseReadout(self):
        self._close_readout()

    @command
    def CloseReadoutKeepShutter(self):
        self._close_readout(keep_shutter=self.get_state() != DevState.FAULT)

    def _close_readout(self, keep_shutter=False):
        self._sweep_token = None
        self._sdk(self._close, keep_shutter)
        self.set_state(DevState.OFF)
        self.set_status("DCAM closed.")

    def _close(self, keep_shutter=False):
        try:
            self._stop(keep_shutter)
        finally:
            if self._camera is not None:
                self._camera.close()
                self._camera = None
                self._prior_trigger = None
                self._prior_sweep_properties.clear()
                self._model = ""
                self._serial = ""
                self._detector_size = ()
                self._sensor_roi = ()
                self._exposure_ms = None
                self._clear_frame_metadata()

    @command
    def StartLive(self):
        if self.get_state() == DevState.RUNNING:
            return
        if self.get_state() != DevState.ON:
            raise RuntimeError("OpenReadout and resolve any DCAM fault before StartLive")
        self._sdk(self._start, starting=True)
        self.set_state(DevState.RUNNING)
        self.set_status("DCAM sensor is acquiring with its internal trigger.")

    def _start(self, *, cancel):
        if cancel.is_set():
            return
        self._clear_frame_metadata()
        self._prior_trigger = self._camera.get_trigger_mode()
        try:
            if cancel.is_set():
                return
            if self._camera.set_trigger_mode("int") != "int":
                raise RuntimeError("DCAM internal trigger did not verify")
            if not cancel.is_set():
                self._camera.start_acquisition(mode="sequence", nframes=MAX_LIVE_AVERAGE)
        except Exception:
            self._stop()
            raise

    @command
    def StartSynchronizedLive(self):
        """Acquire a synchronized Live stream at 1 us."""
        self._start_synchronized_live("1 us")

    @command(dtype_in=str)
    def StartSynchronizedLiveAt(self, time_range):
        """Acquire a synchronized Live stream at an explicitly calibrated range."""
        self._start_synchronized_live(timing_for_range(time_range).time_range)

    @command(dtype_in=str)
    def StartSynchronizedLiveWithOpenShutterAt(self, time_range):
        self._start_synchronized_live(timing_for_range(time_range).time_range, True)

    @command(dtype_in=str)
    def StartSynchronizedLiveWithClosedShutterAt(self, time_range):
        self._start_synchronized_live(timing_for_range(time_range).time_range, open_shutter=False)

    @command(dtype_in=int)
    def StartSynchronizedDark(self, rate):
        if rate not in {5, 10}:
            raise ValueError("Choose the qualified 5 or 10 Hz dark frame rate")
        self._start_synchronized_live("1 us", True, software_rate=rate)

    @command(dtype_in=int)
    def StartSynchronizedDarkClosed(self, rate):
        if rate not in {5, 10}:
            raise ValueError("Choose 5 or 10 Hz")
        self._start_synchronized_live("1 us", software_rate=rate, open_shutter=False)

    @command(dtype_in=(str,))
    def StartSynchronizedDarkAt(self, settings):
        """Use software CCD triggers at the selected streak sweep."""
        if len(settings) != 3:
            raise ValueError("Specify the sweep, 5 or 10 Hz, and shutter state")
        sweep, rate, shutter = settings
        if rate not in {"5", "10"} or shutter not in {"Open", "Closed"}:
            raise ValueError("Choose 5 or 10 Hz and Open or Closed")
        time_range = timing_for_range(sweep).time_range
        open_shutter = shutter == "Open"
        self._start_synchronized_live(time_range, accept_open=open_shutter,
                                      software_rate=int(rate), open_shutter=open_shutter)

    @command(dtype_in=(str,))
    def StartManualSweep(self, settings):
        time_range, gate, trigger, shutter = settings
        if shutter not in {"Open", "Closed"} or gate not in GATE_MODES or trigger not in TRIGGER_MODES:
            raise ValueError("Unknown C13410 preview settings")
        self._start_synchronized_live(timing_for_range(time_range).time_range, shutter == "Open",
                                      open_shutter=shutter == "Open", gate=gate, trigger=trigger)

    @command(dtype_in=(str,), dtype_out=str)
    def ApplyHeadControl(self, settings):
        field, value = settings
        if self._capture_buffer is not None or self._sweep_token is None:
            raise RuntimeError("C13410 controls require an active manual sweep")
        if field not in {"gate_mode", "streak_trigger_mode", "streak_trigger_status"} or value not in {
            "gate_mode": GATE_MODES, "streak_trigger_mode": TRIGGER_MODES, "streak_trigger_status": ("Do Reset",)
        }[field]:
            raise ValueError("Unknown C13410 control")
        return self._sdk(self._apply_head_control, field, value, stop_after_timeout=True)

    def _apply_head_control(self, field, value):
        if self._sweep_head is None or self._sweep_token is None:
            raise RuntimeError("C13410 preview no longer owns the head")
        if self._capture_buffer is not None:
            raise RuntimeError("Recording owns the C13410 profile")
        registers = self._sweep_readbacks["streak_head_arm_readbacks"]
        try:
            actual = apply_head_control(self._sweep_head, field, value)
            if field == "gate_mode":
                registers["GMD"] = GATE_MODES[actual]
            elif field == "streak_trigger_mode":
                if actual == "Single" and registers["VTM"] != TRIGGER_MODES["Single"]:
                    self._sweep_head.rearm()
                    self._sweep_vrt_count += 1
                registers["VTM"] = TRIGGER_MODES[actual]
            else:
                self._sweep_vrt_count += 1
            if field != "streak_trigger_status":
                registers["ALL"] = self._sweep_head.read("ALL")
        except Exception:
            self._sweep_token = None
            self._stop()
            raise
        return actual

    def _start_synchronized_live(self, time_range, accept_open=False, software_rate=None, open_shutter=True,
                                 gate="Normal", trigger="Single"):
        self._require_idle()
        if not .95 <= self._exposure_ms <= 25.05:
            raise RuntimeError("Set ExposureMs between 1 and 25 before starting the synchronized sweep")
        self._sdk(self._start_synchronized, time_range, accept_open, software_rate, open_shutter,
                  gate, trigger, starting=True)
        self.set_state(DevState.RUNNING)
        ccd_trigger = "Software CCD trigger" if software_rate else "External CCD trigger"
        self.set_status(f"{ccd_trigger}, C13410 {time_range} Operate, {gate} gate, {trigger} sweep.")
        token = object()
        self._sweep_token = token
        self._worker.submit(self._poll_synchronized_frame, token)

    def _start_synchronized(self, time_range, accept_open=False, software_rate=None, open_shutter=True,
                            gate="Normal", trigger="Single", *, cancel):
        if cancel.is_set():
            return
        self._clear_frame_metadata()
        self._sweep_frame = None
        self._sweep_frame_count = 0
        self._sweep_vrt_count = 0
        self._display_frames.clear()
        self._sweep_head = head = C13410Usb()
        try:
            if cancel.is_set():
                return
            _, head_readbacks = configure_synchronized_sweep(head, time_range, accept_open=accept_open,
                                                            gate=gate, trigger=trigger)
            if cancel.is_set():
                return
            self._sweep_mcp_gain = 0
            camera = self._camera
            camera.clear_acquisition()
            self._prior_trigger = camera.get_trigger_mode()
            if cancel.is_set():
                return
            ccd_trigger = "software" if software_rate else "ext"
            if camera.set_trigger_mode(ccd_trigger) != ccd_trigger:
                raise RuntimeError("DCAM trigger mode did not verify")
            for name, value in SWEEP_SENSOR_PROPERTIES.items():
                if cancel.is_set():
                    return
                current = camera.get_attribute_value(name)
                if cancel.is_set():
                    return
                if current != value:
                    self._prior_sweep_properties[name] = current
                    camera.set_attribute_value(name, value)
                    if camera.get_attribute_value(name) != value:
                        raise RuntimeError(f"DCAM {name} did not verify")
            if cancel.is_set():
                return
            camera.start_acquisition(mode="sequence", nframes=8)
            if cancel.is_set():
                return
            if open_shutter:
                self._sweep_shutter_requested = True
                set_streak_shutter(head, "Open")
                head_readbacks["SHT"] = "SHT O"
                head_readbacks["ALL"] = head.read("ALL")
            self._sweep_readbacks = {
                "ccd_trigger_mode": ccd_trigger,
                "ccd_verified_properties": SWEEP_SENSOR_PROPERTIES,
                "streak_head_arm_readbacks": head_readbacks,
            }
            if cancel.is_set():
                return
            if trigger == "Single":
                head.rearm()
                self._sweep_vrt_count = 1
            if software_rate:
                self._software_period = 1 / software_rate
                self._next_software_trigger = time.perf_counter()
        except Exception:
            self._stop()
            raise

    def _poll_synchronized_frame(self, token):
        if self._sweep_token is not token:
            return
        try:
            if self._next_software_trigger is not None:
                now = time.perf_counter()
                if now >= self._next_software_trigger:
                    self._camera.send_software_trigger()
                    self._next_software_trigger += self._software_period
            newest = self._camera.read_oldest_image(peek=False, return_info=True)
            if self._sweep_token is not token:
                return
            if newest is None:
                time.sleep(0.001 if self._software_period else 0.005)
            else:
                pixels, info = newest
                self._validate_frame(pixels, info)
                stamp = int(info.framestamp)
                if self._sweep_frame is not None and stamp != self._sweep_frame[1] + 1:
                    raise RuntimeError(f"DCAM skipped a synchronized frame at stamp {stamp}")
                if self._sweep_readbacks["streak_head_arm_readbacks"]["VTM"] == TRIGGER_MODES["Single"]:
                    self._sweep_head.rearm()
                    self._sweep_vrt_count += 1
                self._sweep_frame_count += 1
                timestamp = int(info.timestamp_us)
                previous = self._sweep_frame
                self._sweep_frame = (timestamp, stamp, pixels.copy(order="C"))
                last_gap = self._display_frames[-1][1] if self._display_frames else 0
                if previous is not None and abs(timestamp - previous[0] - 100_000) > 5_000:
                    last_gap = self._sweep_frame_count
                self._display_frames.append((self._sweep_frame_count, last_gap, self._sweep_frame))
                if self._capture_remaining != 0:
                    if len(self._capture_buffer) == self._capture_buffer.maxlen:
                        raise RuntimeError("DCAM recording buffer overflowed; sequence incomplete")
                    self._capture_buffer.append(self._sweep_frame)
                    if self._capture_remaining is not None:
                        self._capture_remaining -= 1
        except Exception as error:
            self._sweep_token = None
            detail = str(error)
            try:
                self._stop()
            except Exception as cleanup_error:
                detail += f". Acquisition cleanup failed: {cleanup_error}"
            self.set_state(DevState.FAULT)
            self.set_status(f"Synchronized sweep failed: {detail}")
            return
        if self._sweep_token is token:
            self._worker.submit(self._poll_synchronized_frame, token)

    @attribute(name="SweepFrameCount", dtype=DevLong64)
    def sweep_frame_count(self):
        return self._sweep_frame_count

    @attribute(name="SweepVrtCount", dtype=DevLong64)
    def sweep_vrt_count(self):
        """Acknowledged VRT commands, including the initial rearm."""
        return self._sweep_vrt_count

    @command(dtype_in=int)
    def BufferSequence(self, count):
        if self.get_state() != DevState.RUNNING or not 1 <= count <= 65535:
            raise RuntimeError("A synchronized sweep and 1–65535 frames are required")
        self._sdk(self._begin_sequence, count)

    @command
    def BufferContinuousSequence(self):
        if self.get_state() != DevState.RUNNING:
            raise RuntimeError("A synchronized sweep is required")
        self._sdk(self._begin_sequence, None)

    def _begin_sequence(self, count):
        if self._sweep_head is None or self._capture_buffer is not None:
            raise RuntimeError("DCAM synchronized sequence is unavailable or already started")
        self._capture_buffer = deque(maxlen=32)
        self._capture_remaining = count

    @command(dtype_out="DevEncoded")
    def ReadSequenceFrame(self):
        if self.get_state() != DevState.RUNNING:
            raise RuntimeError("DCAM synchronized sequence is not running")
        frame = self._sdk(self._take_sequence_frame)
        if frame is None:
            return "vd2-frame-v1", b""
        timestamp, stamp, pixels = frame
        return "vd2-frame-v1", detector_bytes(struct.pack("<qq", timestamp, stamp), pixels)

    @command(dtype_out="DevEncoded")
    def ReadPreviewFrame(self):
        if self.get_state() != DevState.RUNNING:
            return "vd2-idle-v1", b""
        frame = self._sweep_frame
        if self._sweep_head is None:
            pixels = self._sdk(self._latest_frame)
            if pixels is not None:
                frame = (self._timestamp_us, self._frame_stamp, pixels)
        if frame is None:
            return "vd2-frame-v1", b""
        timestamp, stamp, pixels = frame
        height, width = pixels.shape
        header = struct.pack("<qqHH", timestamp, stamp, width, height)
        return "vd2-preview-v1", detector_bytes(header, pixels)

    @command(dtype_in=(DevLong64,), dtype_out="DevEncoded")
    def ReadLiveDisplay(self, settings):
        """Reduce the latest raw Live frames independently of the recording buffer."""
        if len(settings) != 4:
            raise ValueError("Specify the window, Burst start, phase order and first valid frame")
        window, burst_start, first_abs, first_valid = map(int, settings)
        if not 1 <= window <= MAX_LIVE_AVERAGE or burst_start < 0 or first_valid < 0 or first_abs not in (0, 1):
            raise ValueError("Invalid Live display settings")
        if self.get_state() != DevState.RUNNING:
            return "vd2-live-wait", b""
        if self._sweep_head is None:
            if burst_start:
                return "vd2-live-wait", b""
            reduced = self._sdk(self._read_focus_average, window, first_valid)
        else:
            frames = tuple(self._display_frames)
            if burst_start and frames and frames[-1][1] > burst_start:
                return "vd2-live-phase-lost", b""
            reduced = reduce_live_display(
                frames, window, burst_start, bool(first_abs), first_valid
            )
        if reduced is None:
            return "vd2-live-wait", b""
        frame, used, image = reduced
        timestamp, stamp = frame[:2]
        height, width = image.shape
        header = LIVE_DISPLAY_HEADER.pack(timestamp, stamp, width, height, used)
        return "vd2-live-display-v1", display_bytes(header, image)

    @command(dtype_in=(DevLong64,), dtype_out="DevEncoded")
    def ReadOpticalDensityFrames(self, settings):
        """Return full phase means or the first ten dark frames' mean."""
        if len(settings) != 5:
            raise ValueError("Specify window, phase origin, phase order, frame floor and Burst verification")
        window, phase_start, first_abs, floor, burst = map(int, settings)
        if (not 1 <= window <= MAX_LIVE_AVERAGE or phase_start < 0 or floor < 1
                or first_abs not in (0, 1) or burst not in (0, 1)
                or (phase_start == 0 and window != OD_BACKGROUND_FRAMES)):
            raise ValueError("Invalid OD frame window")
        if self.get_state() != DevState.RUNNING or self._sweep_head is None:
            return "vd2-live-wait", b""
        frames = tuple(self._display_frames)
        usable = [(number, frame) for number, _, frame in frames if number >= max(phase_start, floor)]
        if phase_start:
            if burst and frames and frames[-1][1] > phase_start:
                return "vd2-live-phase-lost", b""
            reduced = alternating_means(usable, window, phase_start, bool(first_abs))
            if reduced is None:
                return "vd2-live-wait", b""
            (timestamp, stamp, _), count, image = reduced
            encoding = "vd2-od-means-v1"
        else:
            if self._capture_buffer is not None:
                raise RuntimeError("Finish the recording before collecting a preview background")
            if usable and usable[0][0] != floor:
                raise RuntimeError("DCAM no longer holds the first requested dark frame")
            if len(usable) < window:
                return "vd2-live-wait", b""
            dark = usable[:window]
            timestamp, stamp, _ = dark[-1][1]
            count = window
            image = mean_counts([frame[2] for _, frame in dark])
            encoding = "vd2-od-bruit-v1"
        height, width = image.shape[-2:]
        header = LIVE_DISPLAY_HEADER.pack(timestamp, stamp, width, height, count)
        return encoding, display_bytes(header, image)

    def _read_focus_average(self, window, first_valid):
        """Average borrowed images before the SDK can reuse their buffers."""
        acquired = self._camera.get_frames_status().acquired
        if not acquired:
            return None
        images, metadata = self._camera.read_multiple_images(
            (max(0, acquired - window), acquired), peek=True, return_info=True)
        if images is None or metadata is None:
            return None
        used = 0
        for image, info in zip(images, metadata):
            self._validate_frame(image, info)
            number = int(info.frame_index) + 1
            stamp = int(info.timestamp_us), int(info.framestamp)
            if number < first_valid:
                continue
            # All sums of up to 16 uint16 frames are exact in float32.
            if used == 0:
                average = image.astype(np.float32, order="C")
            else:
                average += image
            used += 1
            last_stamp = stamp
        if not used:
            return None
        if used > 1:
            average /= used
        return last_stamp, used, average

    def _take_sequence_frame(self):
        if self._capture_buffer is None:
            raise RuntimeError("DCAM sequence has not started")
        return self._capture_buffer.popleft() if self._capture_buffer else None

    @command
    def StopLive(self):
        self._stop_live()

    @command
    def StopLiveKeepShutter(self):
        self._stop_live(keep_shutter=self.get_state() != DevState.FAULT)

    def _stop_live(self, keep_shutter=False):
        self._sweep_token = None
        if self._camera is not None:
            self._sdk(self._stop, keep_shutter)
            if self.get_state() == DevState.RUNNING:
                self.set_state(DevState.ON)
                self.set_status("DCAM connected. Sensor acquisition idle.")

    def _stop(self, keep_shutter=False):
        errors = []
        self._capture_buffer = None
        self._display_frames.clear()
        self._capture_remaining = 0
        self._software_period = None
        self._next_software_trigger = None
        self._sweep_readbacks = None
        synchronized = self._sweep_head is not None
        if synchronized:
            try:
                if self._sweep_shutter_requested and not keep_shutter:
                    self._close_streak_shutter()
            except Exception as exc:
                errors.append(exc)
            try:
                if self._mcp_reset_required:
                    self._sweep_mcp_gain = set_mcp_gain(self._sweep_head, 0)
                    self._mcp_reset_required = False
            except Exception as exc:
                errors.append(exc)
                if keep_shutter and self._sweep_shutter_requested:
                    try:
                        self._close_streak_shutter()
                    except Exception as shutter_error:
                        errors.append(shutter_error)
            if not self._mcp_reset_required and (keep_shutter or not self._sweep_shutter_requested):
                try:
                    self._sweep_head.close()
                    self._sweep_head = None
                    self._sweep_shutter_requested = False
                    self._sweep_mcp_gain = None
                except Exception as exc:
                    errors.append(exc)
        if self._prior_trigger is not None:
            try:
                if synchronized or self._prior_sweep_properties:
                    # Global exposure mode can only be changed with DCAM buffers released.
                    self._camera.clear_acquisition()
                else:
                    self._camera.stop_acquisition()
                if self._camera.acquisition_in_progress():
                    # Preserve the restoration data so CloseReadout can retry.
                    raise RuntimeError("Camera still acquiring")
                for name, value in self._prior_sweep_properties.items():
                    self._camera.set_attribute_value(name, value)
                    if self._camera.get_attribute_value(name) != value:
                        raise RuntimeError(f"DCAM could not restore {name}")
                self._prior_sweep_properties.clear()
                if self._camera.set_trigger_mode(self._prior_trigger) != self._prior_trigger:
                    raise RuntimeError("DCAM previous trigger mode did not verify")
                self._prior_trigger = None
            except Exception as exc:
                errors.append(exc)
        self._sweep_frame = None
        self._clear_frame_metadata()
        if errors:
            raise RuntimeError(". ".join(str(error) for error in errors))

    def _close_streak_shutter(self):
        self._sweep_head.write("SHT C")
        if self._sweep_head.read("SHT") != "SHT C":
            raise RuntimeError("C13410 shutter close did not verify")
        self._sweep_shutter_requested = False

    def _require_idle(self):
        if self.get_state() != DevState.ON:
            raise RuntimeError("Settings require an open, idle readout. StopLive first.")

    @command(dtype_in=(int,), dtype_out=(int,))
    def SetROI(self, bounds):
        """Set [x0, x1, y0, y1, bin] in unbinned pixels. Return applied ROI with both bin factors."""
        self._require_idle()
        if len(bounds) != 5:
            raise ValueError("SetROI requires [x0, x1, y0, y1, bin]")
        x0, x1, y0, y1, binning = bounds
        width, height = self._detector_size
        if not (0 <= x0 < x1 <= width and 0 <= y0 < y1 <= height and binning in (1, 2, 4)):
            raise ValueError(f"ROI must be within {width}×{height} with binning 1, 2, or 4")
        return self._sdk(self._apply_roi, x0, x1, y0, y1, binning)

    def _apply_roi(self, x0, x1, y0, y1, binning):
        desired = (x0, x1, y0, y1, binning, binning)
        actual = tuple(self._camera.get_roi())
        if actual != desired:
            self._camera.set_roi(*desired)
            actual = tuple(self._camera.get_roi())
        self._sensor_roi = actual
        self._exposure_ms = self._read_exposure_ms()
        self._clear_frame_metadata()
        return self._sensor_roi

    @attribute(name="DetectorSize", dtype=(int,), max_dim_x=2)
    def detector_size(self):
        """Width and height of the full detector in unbinned pixels."""
        return self._detector_size

    @attribute(name="SensorROI", dtype=(int,), max_dim_x=6)
    def sensor_roi(self):
        """DCAM readback [x0, x1, y0, y1, x bin, y bin], with exclusive ends."""
        return self._sensor_roi

    @attribute(name="ExposureMs", dtype=float, access=AttrWriteType.READ_WRITE,
               fset="write_exposure_ms", unit="ms")
    def exposure_ms(self):
        """Actual DCAM exposure, including SDK rounding."""
        if self._exposure_ms is None:
            raise RuntimeError("OpenReadout before reading exposure")
        return self._exposure_ms

    def write_exposure_ms(self, value):
        self._require_idle()
        if not math.isfinite(value) or value <= 0:
            raise ValueError("Exposure must be finite and positive")
        self._sdk(self._apply_exposure, value)

    def _apply_exposure(self, value):
        self._camera.set_exposure(value / 1000.0)
        self._exposure_ms = self._read_exposure_ms()

    def _read_exposure_ms(self):
        exposure = float(self._camera.get_exposure()) * 1000
        if not math.isfinite(exposure) or exposure <= 0:
            raise RuntimeError(f"Invalid exposure readback: {exposure} ms")
        return exposure

    @attribute(name="AcquisitionActive", dtype=bool)
    def acquisition_active(self):
        """Current SDK acquisition status. A fault can leave status unknown."""
        if self.get_state() == DevState.FAULT:
            raise RuntimeError("DCAM acquisition status is unverified after a fault")
        if self.get_state() == DevState.OFF:
            return False
        return self._sdk(self._camera.acquisition_in_progress)

    def _clear_frame_metadata(self):
        self._timestamp_us = -1
        self._frame_stamp = -1

    @attribute(name="Model", dtype=str)
    def model(self):
        return self._model

    @attribute(name="RawFrame", dtype=((DevUShort,),), max_dim_x=2048, max_dim_y=2048)
    def raw_frame(self):
        if self.get_state() != DevState.RUNNING:
            raise RuntimeError("StartLive before reading RawFrame")
        raw = self._sdk(self._latest_frame)
        if raw is None:
            raise RuntimeError("Waiting for a DCAM frame")
        return raw

    def _latest_frame(self):
        if self._sweep_head is not None:
            if self._sweep_frame is None:
                return None
            self._timestamp_us, self._frame_stamp, pixels = self._sweep_frame
            return pixels
        result = self._camera.read_newest_image(peek=True, return_info=True)
        if result is None:
            return None
        pixels, info = result
        self._validate_frame(pixels, info)
        result = pixels.copy(order="C")
        self._timestamp_us = int(info.timestamp_us)
        self._frame_stamp = int(info.framestamp)
        return result

    def _validate_frame(self, pixels, info):
        x0, x1, y0, y1, x_bin, y_bin = self._sensor_roi
        expected_shape = ((y1 - y0) // y_bin, (x1 - x0) // x_bin)
        if pixels.shape != expected_shape or pixels.dtype != np.dtype("uint16") or info is None:
            raise RuntimeError("Unexpected DCAM raw frame layout or metadata")

    @attribute(name="FrameTimestampUs", dtype=DevLong64)
    def frame_timestamp_us(self):
        """DCAM timestamp of the last successful RawFrame read, or -1."""
        return self._timestamp_us

    @attribute(name="FrameStamp", dtype=DevLong64)
    def frame_stamp(self):
        """DCAM stamp of the last successful RawFrame read, or -1."""
        return self._frame_stamp


if __name__ == "__main__":
    from DeviceServers.base.tango_startup import launch

    launch(DS_HAMAMATSU_DCAM.run_server)
