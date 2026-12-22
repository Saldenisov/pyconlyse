"""C13440 acquisition through LImA. All calls belong to the Tango SDK worker."""

import ctypes
import math
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace

from .dcam_readout_probe import READOUT_MODEL, require_exclusive_readout

_BIN = Path(sys.prefix) / "Library" / "bin"
_DLL_DIRECTORY = None


def _libraries():
    global _DLL_DIRECTORY
    if sys.platform == "win32" and _DLL_DIRECTORY is None:
        _DLL_DIRECTORY = os.add_dll_directory(str(_BIN))
    from lima import core, sip

    return core, sip


def _identity():
    """Query camera zero by index while LImA owns DCAM. Never open a second handle."""

    class DeviceString(ctypes.Structure):
        _fields_ = [
            ("size", ctypes.c_int32),
            ("key", ctypes.c_int32),
            ("text", ctypes.c_void_p),
            ("length", ctypes.c_int32),
        ]

    api = ctypes.WinDLL("dcamapi.dll")
    read = api.dcamdev_getstring
    read.argtypes = [ctypes.c_void_p, ctypes.POINTER(DeviceString)]
    read.restype = ctypes.c_int32

    def field(key):
        buf = ctypes.create_string_buffer(256)
        arg = DeviceString(
            ctypes.sizeof(DeviceString), key, ctypes.addressof(buf), len(buf)
        )
        code = read(None, ctypes.byref(arg))
        if code < 0:
            raise RuntimeError(f"DCAM identity {key:#x} failed ({code:#x})")
        return buf.value.decode("ascii").strip()

    return field(0x04000104), field(0x04000102)


def _text(value):
    return (
        value.decode("ascii").strip()
        if isinstance(value, bytes)
        else str(value).strip()
    )


class LimaReadout:
    """Adapt indexed LImA buffers to the VD2 readout contract without a second SDK."""

    def __init__(self, *, simulator=False, serial="303256"):
        self.simulated = simulator
        self.camera = self.interface = self.control = None
        self.core, self.sip = _libraries()
        self._running = False
        self._next = 0
        self._properties = {}
        self._native = None
        self._mode = "int"
        try:
            if simulator:
                from lima import simulator as plugin

                self.camera = plugin.Camera()
                self.model, self.serial = "LImA Simulator", "SIM"
            else:
                from lima import hamamatsu as plugin

                require_exclusive_readout()
                self._native = ctypes.CDLL(str(_BIN / "vd2_lima_properties.dll"))
                self._native.vd2_property.argtypes = [
                    ctypes.c_void_p,
                    ctypes.c_char_p,
                    ctypes.c_int,
                    ctypes.POINTER(ctypes.c_double),
                ]
                self._native.vd2_property.restype = ctypes.c_int
                self.camera = plugin.Camera("", 0, 16)
                self.model, self.serial = _identity()
                if (
                    self.model != READOUT_MODEL
                    or _text(self.camera.getDetectorModel()) != self.model
                    or self.serial.removeprefix("S/N:").strip() != serial
                ):
                    raise RuntimeError(
                        f"Unexpected LImA detector {self.model} / {self.serial}"
                    )
            self.interface = plugin.Interface(self.camera)
            self.control = self.core.CtControl(self.interface)
            image = self.control.image()
            maximum = image.getMaxImageSize()
            self._size = (maximum.getWidth(), maximum.getHeight())
            if not simulator and self._size != (2048, 2048):
                raise RuntimeError(f"Unexpected C13440 detector size {self._size}")
            if simulator:
                image.setImageType(self.core.ImageType.Bpp16)
            else:
                image.setMode(self.core.CtImage.ImageOpMode.HardOnly)
            self._roi = (0, self._size[0], 0, self._size[1], 1, 1)
            self._mode = self.get_trigger_mode()
            self._exposure = self.camera.getExpTime()
        except BaseException:
            self.close()
            raise

    def get_detector_size(self):
        return self._size

    def get_roi(self):
        return self._roi

    def set_roi(self, x0, x1, y0, y1, bx, by):
        if bx != by or any(n % bx for n in (x0, x1, y0, y1)):
            raise ValueError("ROI must align to the binning grid")
        if not self.simulated and any(n % 4 for n in (x0, x1, y0, y1)):
            raise ValueError("C13440 ROI must align to four detector pixels")
        image = self.control.image()
        image.resetRoi()
        image.setBin(self.core.Bin(bx, by))
        image.setRoi(
            self.core.Roi(x0 // bx, y0 // by, (x1 - x0) // bx, (y1 - y0) // by)
        )
        if not self.simulated:
            self.camera.setBin(image.getBin())
            self.camera.setRoi(image.getRoi())
        self._roi = self._read_roi()
        if self._roi != (x0, x1, y0, y1, bx, by):
            raise RuntimeError(f"LImA ROI mismatch {self._roi}")

    def _read_roi(self):
        source = self.control.image() if self.simulated else self.camera
        roi, binning = source.getRoi(), source.getBin()
        x, y = roi.getTopLeft().x, roi.getTopLeft().y
        w, h = roi.getSize().getWidth(), roi.getSize().getHeight()
        bx, by = binning.getX(), binning.getY()
        return x * bx, (x + w) * bx, y * by, (y + h) * by, bx, by

    def set_exposure(self, seconds):
        self.control.acquisition().setAcqExpoTime(seconds)
        if self.simulated:
            self._exposure = self.control.acquisition().getAcqExpoTime()
        else:
            self.camera.setExpTime(seconds)
            self._exposure = self.camera.getExpTime()

    def get_exposure(self):
        return self._exposure

    def _property(self, name, value=None):
        if self.simulated:
            raise RuntimeError("The LImA simulator has no DCAM properties")
        result = ctypes.c_double(0 if value is None else value)
        code = self._native.vd2_property(
            self.sip.unwrapinstance(self.camera),
            name.encode("ascii"),
            int(value is not None),
            ctypes.byref(result),
        )
        if code:
            raise RuntimeError(f"LImA Hamamatsu property {name} failed ({code})")
        return result.value

    def get_attribute_value(self, name):
        value = self._property(name)
        self._properties[name] = value
        return value

    def set_attribute_value(self, name, value):
        actual = self._property(name, value)
        if actual != value:
            raise RuntimeError(f"LImA {name} returned {actual}, expected {value}")
        self._properties[name] = actual

    def get_trigger_mode(self):
        if self.simulated:
            return self._mode
        source = self._property("TRIGGER SOURCE")
        if source not in (1, 2):
            raise RuntimeError(f"Unverified LImA trigger source {source}")
        return {1: "int", 2: "ext"}[source]

    def set_trigger_mode(self, mode):
        modes = self.core.TrigMode
        trigger = {"int": modes.IntTrig, "ext": modes.ExtTrigMult}[mode]
        acq = self.control.acquisition()
        if trigger not in acq.getTriggerModeList():
            raise RuntimeError(f"LImA does not support {trigger}")
        acq.setTriggerMode(trigger)
        if not self.simulated:
            self.camera.setTrigMode(trigger)
            if self.camera.getTrigMode() != trigger or self.get_trigger_mode() != mode:
                raise RuntimeError("LImA trigger did not verify")
        self._mode = mode
        return mode

    def start_acquisition(self, *, mode, nframes):
        if mode != "sequence" or self._running:
            raise RuntimeError("Expected an idle LImA sequence")
        self._next = 0
        acq = self.control.acquisition()
        acq.setAcqNbFrames(0)  # Continuous. The LImA ring, not an array of all frames.
        acq.setAcqExpoTime(self._exposure)
        self.control.prepareAcq()
        if self._read_roi() != self._roi:
            raise RuntimeError("Sensor ROI changed during LImA prepareAcq")
        if not self.simulated:
            if self.get_trigger_mode() != self._mode:
                raise RuntimeError("Sensor trigger changed during LImA prepareAcq")
            if self._mode == "ext":
                if self._property("TRIGGER MODE") != 1:
                    raise RuntimeError("One external trigger per frame required")
                for key, expected in self._properties.items():
                    if self._property(key) != expected:
                        raise RuntimeError(
                            f"Sensor {key} changed during LImA prepareAcq"
                        )
            if not math.isclose(
                self.camera.getExpTime(), self._exposure, rel_tol=0, abs_tol=0.00005
            ):
                raise RuntimeError("Exposure changed during LImA prepareAcq")
        self._running = True  # A failed start may already have armed the sensor.
        self.control.startAcq()
        if not self.acquisition_in_progress():
            raise RuntimeError("LImA did not start")

    def acquisition_in_progress(self):
        status = self.control.getStatus().AcquisitionStatus
        if status == self.core.AcqStatus.AcqFault:
            raise RuntimeError("LImA reports an acquisition fault")
        return status != self.core.AcqStatus.AcqReady

    def stop_acquisition(self):
        if not self._running:
            return
        self.control.stopAcq()
        deadline = time.monotonic() + 3
        while (
            self.acquisition_in_progress()
            or self.interface.getStatus().acq != self.core.AcqStatus.AcqReady
        ):
            if time.monotonic() >= deadline:
                raise RuntimeError("LImA stop did not verify")
            time.sleep(0.01)
        self._running = False

    clear_acquisition = stop_acquisition

    def _last(self):
        if not self._running or not self.acquisition_in_progress():
            raise RuntimeError("LImA stream stopped unexpectedly")
        if not self.simulated and self.camera.getLostFrames():
            raise RuntimeError("Hamamatsu reported lost frames")
        return self.control.getStatus().ImageCounters.LastImageReady

    def _frame(self, index):
        data = self.control.ReadImage(index)
        if (
            data.frameNumber != index
            or not math.isfinite(data.timestamp)
            or data.timestamp < 0
        ):
            raise RuntimeError("Invalid LImA buffer index or timestamp")
        # LImA buffers are reused after Data is released. Own the pixels first.
        pixels = data.buffer.copy(order="C")
        return pixels, SimpleNamespace(
            frame_index=index,
            framestamp=index,
            timestamp_us=round(data.timestamp * 1_000_000),
        )

    def read_newest_image(self, *, peek, return_info):
        last = self._last()
        return self._frame(last) if last >= 0 else None

    def read_oldest_image(self, *, peek, return_info):
        last = self._last()
        if last < self._next:
            return None
        if last - self._next >= self.control.buffer().getNumber():
            raise RuntimeError("LImA recording ring overrun")
        frame = self._frame(self._next)
        if not peek:
            self._next += 1
        return frame

    def get_frames_status(self):
        return SimpleNamespace(acquired=self._last() + 1)

    def read_multiple_images(self, bounds, *, peek, return_info):
        frames = [self._frame(index) for index in range(*bounds)]
        return tuple(zip(*frames)) if frames else ((), ())

    def close(self):
        if self.control is not None:
            self.stop_acquisition()
        # Destroy in reverse ownership order on the same thread that opened the SDK.
        for name in ("control", "interface", "camera"):
            obj = getattr(self, name)
            if obj is not None and not self.sip.isdeleted(obj):
                self.sip.delete(obj)
            setattr(self, name, None)
