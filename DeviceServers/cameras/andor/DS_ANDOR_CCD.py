#!/usr/bin/python3 -u
import ast
import json
import sys
from dataclasses import dataclass
from itertools import count
from pathlib import Path
from threading import Thread
from time import sleep, time, time_ns
from typing import Dict, Optional, Tuple, Union

import numpy as np
from tango import DevState
from tango.server import AttrWriteType, attribute, command, device_property

app_folder = Path(__file__).resolve().parents[3]
sys.path.append(str(app_folder))

from tango import DeviceProxy

from DeviceServers.andor.pylablib_backend import get_andor_module
from DeviceServers.andor.i2c_shamrock import I2CShamrockOwner, prepare_i2c_libraries
from DeviceServers.base.camera import DS_CAMERA_CCD, OrderInfo
from DeviceServers.base.hardware_lifecycle import HardwareConnectionState
from DeviceServers.cameras.andor.poweroff_safety import begin_safe_poweroff, read_poweroff_safety
from DeviceServers.cameras.andor.v0_orders import V0Orders, canonical_json, sdk_configuration_mutation
from DeviceServers.cameras.andor.v0_live_triplets import LIVE_TRIPLET_ATTR, MAX_PACKET_BYTES, LiveTriplets


@dataclass
class FrameOrderState(OrderInfo):
    frames_done: int = 0


class DS_ANDOR_CCD(DS_CAMERA_CCD):
    RULES = {**DS_CAMERA_CCD.RULES}

    _version_ = "0.2"
    _model_ = "ANDOR CCD (pylablib)"

    polling_main = 5000
    polling_infinite = 100000
    timeoutt = 5000

    dll_path = device_property(dtype=str, default_value="")
    ini_path = device_property(dtype=str, default_value="")
    width = device_property(dtype=int, default_value=1064)
    wavelengths = device_property(dtype=str, default_value="[]")
    wavelengths_file = device_property(dtype=str, default_value="")
    camera_index = device_property(dtype=int, default_value=0)
    fan_mode = device_property(dtype=str, default_value="full")
    default_temperature = device_property(dtype=int, default_value=-50)
    linked_spectrograph_ds = device_property(dtype=str, default_value="")
    i2c_shamrock_serial = device_property(dtype=str, default_value="")
    shamrock_dll_path = device_property(dtype=str, default_value="")
    start_grabbing_on_init = device_property(dtype=int, default_value=0)

    TRIGGER_MODE_MAP = {
        0: "int",
        1: "ext",
        6: "ext_start",
        7: "ext_exp",
        9: "ext_fvb_em",
        10: "software",
        12: "ext_charge_shift",
    }
    TRIGGER_MODE_MAP_INV = {value: key for key, value in TRIGGER_MODE_MAP.items()}
    READ_MODE_MAP = {
        0: "fvb",
        1: "multi_track",
        2: "random_track",
        3: "single_track",
        4: "image",
    }
    READ_MODE_MAP_INV = {value: key for key, value in READ_MODE_MAP.items()}
    ACQ_MODE_MAP = {
        1: "single",
        2: "accum",
        3: "kinetic",
        4: "fast_kinetic",
        5: "cont",
    }
    ACQ_MODE_MAP_INV = {value: key for key, value in ACQ_MODE_MAP.items()}

    @staticmethod
    def _coerce_int(value, default: int) -> int:
        try:
            if value is None or value == "":
                return int(default)
            return int(value)
        except (TypeError, ValueError):
            return int(default)

    @staticmethod
    def _coerce_float(value, default: float) -> float:
        try:
            if value is None or value == "":
                return float(default)
            return float(value)
        except (TypeError, ValueError):
            return float(default)

    @staticmethod
    def _coerce_str(value, default: str) -> str:
        if value is None:
            return str(default)
        text = str(value).strip()
        return text if text else str(default)

    def init_device(self):
        self._pdu_proxy = None
        self._power_gap = None
        self._power_samples = count(1)
        self._last_power_sample = 0
        self._configuration_error = None
        self._i2c_owner = None
        self._i2c_camera_dll = None
        self._i2c_wavelengths = None
        self._v0_orders = V0Orders()
        self._live_triplets = LiveTriplets()
        self._v0_armed_amplifier = None
        self._v0_wavelengths = np.array([], dtype=np.float64)
        self._v0_axis_source = "unavailable"
        default_width = self._coerce_int(self.width, 1064)
        default_temperature = self._coerce_float(self.default_temperature, -50.0)
        self.serial_number_real = -1
        self.head_name = ""
        self.status_real = 0
        self.exposure_time_local = 0.0
        self.accumulate_time_local = 0.0
        self.kinetic_time_local = 0.0
        self.n_gains_max = 0
        self.gain_value = 0
        self.height_value = 1
        self.current_width = default_width
        self.current_height = 1
        self.track_count_value = 1
        self.current_read_mode = "multi_track"
        self.current_acquisition_mode = "cont"
        self.temperature_value = default_temperature
        self.temperature_target_value = default_temperature
        self.temperature_status_value = "unknown"
        self.cooler_on_value = False
        self.vsspeed_value = 0
        self.ad_channel_value = 0
        self.oamp_value = 0
        self.hsspeed_value = 0
        self.binning_horizontal_value = 1
        self.binning_vertical_value = 1
        self.offsetX_value = 0
        self.offsetY_value = 0
        self.trigger_mode_value = 1
        self.trigger_source_value = 0
        self.trigger_type_value = 0
        self.grabbing_thread: Optional[Thread] = None
        self.abort = False
        self.n_kinetics = 1
        self.camera = None
        self._default_wavelengths = self._parse_wavelengths()
        self._v0_default_wavelengths = self._parse_wavelengths(dtype=np.float64)
        self.wavelengths_axis_value = np.array([], dtype=np.float32)

        super().init_device()
        self.set_change_event(LIVE_TRIPLET_ATTR, True, False)
        self.register_variables_for_archive()
        self._refresh_wavelengths_axis(expected_width=self.current_width)

        if bool(self._coerce_int(self.start_grabbing_on_init, 0)):
            try:
                self.start_grabbing()
            except Exception as exc:
                self.warn(f"Auto-start grabbing failed: {exc}", True)

    @attribute(label="number of kinetics", dtype=int, access=AttrWriteType.READ_WRITE)
    def number_kinetics(self):
        return self.n_kinetics

    @sdk_configuration_mutation
    def write_number_kinetics(self, value: int):
        self.n_kinetics = max(1, int(value))
        if self.camera:
            self._apply_acquisition_mode_settings()

    @attribute(label="track count", dtype=int, access=AttrWriteType.READ_WRITE)
    def track_count(self):
        return int(self.track_count_value)

    def write_track_count(self, value):
        with self._get_lifecycle_lock():
            camera = self._manual_settings_camera()
            if camera.acquisition_in_progress():
                raise RuntimeError("Stop Newton acquisition before changing tracks")
            if camera.get_read_mode() != "multi_track":
                raise RuntimeError("Track count is available in multi-track read mode")
            _, height, offset = camera.get_multi_track_mode_parameters()
            if not 1 <= value <= camera.get_detector_size()[1] // height:
                raise ValueError("Track count does not fit the detector")
            self._apply_read_mode(1, {"MultiTrack": (value, height, offset)})
            self._live_triplets.reset()
            self.last_image = None

    @attribute(
        label="wavelength axis",
        dtype=(float,),
        max_dim_x=4096,
        access=AttrWriteType.READ,
    )
    def wavelengths_axis(self):
        return np.asarray(self.wavelengths_axis_value, dtype=np.float32)

    @attribute(label="temperature current", dtype=float, access=AttrWriteType.READ)
    def temperature_current(self):
        self._update_temperature_status()
        return float(self.temperature_value)

    @attribute(label="temperature target", dtype=float, access=AttrWriteType.READ_WRITE)
    def temperature_target(self):
        self._update_temperature_status()
        return float(self.temperature_target_value)

    def write_temperature_target(self, value):
        with self._get_lifecycle_lock():
            camera = self._manual_settings_camera()
            lower, upper = camera.get_temperature_range()
            if not np.isfinite(value) or not lower <= value <= upper or not float(value).is_integer():
                raise ValueError(f"Setpoint must be a whole number from {lower} to {upper} °C")
            camera.set_temperature(int(value), enable_cooler=False)
            self._update_temperature_status(camera)

    @attribute(label="cooler on", dtype=bool, access=AttrWriteType.READ_WRITE)
    def cooler_on(self):
        self._update_temperature_status()
        return bool(self.cooler_on_value)

    def write_cooler_on(self, value):
        with self._get_lifecycle_lock():
            camera = self._manual_settings_camera()
            camera.set_cooler(bool(value))
            self._update_temperature_status(camera)

    def _manual_settings_camera(self):
        if self.camera is None:
            raise RuntimeError("Initialize Newton before changing its settings")
        self._require_verified_power()
        if self._v0_orders.has_active():
            raise RuntimeError("Stop V0 acquisition before changing Newton settings")
        return self.camera

    @attribute(label="temperature status", dtype=str, access=AttrWriteType.READ)
    def temperature_status(self):
        self._update_temperature_status()
        return str(self.temperature_status_value)

    @attribute(label="linked spectrograph ds", dtype=str, access=AttrWriteType.READ)
    def linked_spectrograph_device(self):
        return str(self.linked_spectrograph_ds or "")

    def _parse_array_property(self, raw_value, dtype=np.float32) -> np.ndarray:
        if isinstance(raw_value, np.ndarray):
            return raw_value.astype(dtype)

        text = str(raw_value or "").strip()
        if not text:
            return np.array([], dtype=dtype)

        try:
            parsed = ast.literal_eval(text)
        except Exception:
            return np.array([], dtype=dtype)

        try:
            return np.asarray(parsed, dtype=dtype).reshape(-1)
        except Exception:
            return np.array([], dtype=dtype)

    def _parse_wavelengths(self, dtype=np.float32) -> np.ndarray:
        calibration_path = self._coerce_str(self.wavelengths_file, "").strip()
        if calibration_path:
            try:
                return np.loadtxt(calibration_path, dtype=dtype).reshape(-1)
            except Exception as exc:
                self.warn(
                    f"Could not read wavelength calibration from {calibration_path}: {exc}"
                )
        return self._parse_array_property(self.wavelengths, dtype=dtype)

    def _create_camera(self):
        sdk_path, shamrock_path = self.dll_path, ""
        if str(getattr(self, 'i2c_shamrock_serial', '') or "").strip():
            import ctypes
            sdk_path, shamrock_path = prepare_i2c_libraries(sdk_path, self.shamrock_dll_path)
            # Preload the exact module name requested by atshamrock. Both
            # SDKs then share one initialized Newton driver in this process.
            self._i2c_camera_dll = ctypes.WinDLL(sdk_path)
        Andor = get_andor_module(sdk_path=sdk_path, shamrock_path=shamrock_path)
        self._i2c_andor_module = Andor
        self._andor_not_supported_errors = (Andor.AndorNotSupportedError,)
        ini_path = self._coerce_str(self.ini_path, "")
        return Andor.AndorSDK2Camera(
            idx=self._coerce_int(self.camera_index, 0),
            ini_path=ini_path,
            temperature=self._coerce_int(self.default_temperature, -50),
            fan_mode=self._coerce_str(self.fan_mode, "full"),
        )

    def _close_i2c_spectrograph(self):
        if self._i2c_owner is not None:
            self._i2c_owner.close()
            self._i2c_owner = None

    @command(dtype_in=str, dtype_out=str)
    def I2CSpectrograph(self, value):
        """Narrow optical RPC; camera SDK ownership never leaves this server."""
        with self._get_lifecycle_lock():
            serial = str(self.i2c_shamrock_serial or "").strip()
            if not serial or self.camera is None:
                raise RuntimeError("Prepare the configured Newton camera before its I2C spectrograph")
            if not self._power_dependency_allows_hardware_operation(force=True):
                raise RuntimeError("Newton/Shamrock power is not confirmed")
            if self._i2c_owner is None:
                self._i2c_owner = I2CShamrockOwner(self.camera, self._i2c_andor_module, serial)
            request = json.loads(value)
            method = request.get('method')
            if method in {'set_wavelength', 'set_grating', 'set_slit_width', 'goto_zero_order'}:
                if self.camera.acquisition_in_progress():
                    raise RuntimeError("Stop Newton acquisition before changing I2C optical settings")
                if self._v0_orders.has_active():
                    raise RuntimeError("Stop V0 acquisition before changing I2C optical settings")
                self._v0_orders.invalidate("CONFIG_CHANGED", "I2C optical settings changed")
            if method in {'set_wavelength', 'set_grating', 'goto_zero_order'}:
                self._i2c_wavelengths = np.array([], dtype=np.float64)
                self.last_image = None
                self._live_triplets.reset()
                self._refresh_wavelengths_axis(expected_width=self.current_width)
            result = self._i2c_owner.dispatch(request)
            if method == 'get_calibration' and self._i2c_wavelengths is not None:
                axis = np.asarray(result, dtype=np.float64) * 1e9
                if axis.shape != (self.current_width,) or not np.isfinite(axis).all():
                    raise RuntimeError("Shamrock calibration does not match the Newton detector")
                self._i2c_wavelengths = axis
                self._refresh_wavelengths_axis(expected_width=self.current_width)
            return json.dumps(result, allow_nan=False)

    def _with_temp_camera(self):
        camera = self._create_camera()
        try:
            yield camera
        finally:
            try:
                camera.close()
            except Exception:
                pass

    def _sync_from_camera(self, camera) -> None:
        info = camera.get_device_info()
        if hasattr(info, "serial_number") or hasattr(info, "head_model"):
            self.serial_number_real = getattr(info, "serial_number", -1)
            self.head_name = getattr(info, "head_model", "Andor")
        elif isinstance(info, tuple):
            if len(info) >= 3:
                self.serial_number_real = info[2]
            if len(info) >= 2:
                self.head_name = str(info[1])
            elif len(info) >= 1:
                self.head_name = str(info[0])
        detector_width, detector_height = camera.get_detector_size()
        self.current_width = int(detector_width)
        self.current_height = int(camera.get_data_dimensions()[0])
        self.height_value = int(detector_height)
        self.track_count_value = max(1, int(camera.get_data_dimensions()[0]))
        self.exposure_time_local = float(camera.get_exposure())
        timings = camera.get_cycle_timings()
        self.accumulate_time_local = float(getattr(timings, "accum_cycle_time", 0.0))
        self.kinetic_time_local = float(getattr(timings, "kinetic_cycle_time", 0.0))
        self.current_read_mode = str(camera.get_read_mode())
        self.current_acquisition_mode = str(camera.get_acquisition_mode())
        self.trigger_mode_value = self._read_trigger_mode(camera)
        self._update_amp_mode_state(camera)
        self._update_temperature_status(camera)
        self._update_image_geometry_from_mode(camera)

    def _update_image_geometry_from_mode(self, camera) -> None:
        try:
            dims = camera.get_data_dimensions()
            if len(dims) == 2:
                self.current_height = int(dims[0])
                self.current_width = int(dims[1])
                self.track_count_value = max(1, int(dims[0]))
        except Exception:
            pass

        if self.current_read_mode == "image":
            try:
                _, _, _, _, hbin, vbin = camera.get_image_mode_parameters()
                self.binning_horizontal_value = int(hbin)
                self.binning_vertical_value = int(vbin)
            except Exception:
                self.binning_horizontal_value = 1
                self.binning_vertical_value = 1
        else:
            self.binning_horizontal_value = 1
            self.binning_vertical_value = 1

    def _update_temperature_status(self, camera=None) -> None:
        cam = camera or self.camera
        if cam is None:
            return

        try:
            self.temperature_value = float(cam.get_temperature())
        except Exception:
            pass
        try:
            self.temperature_target_value = float(cam.get_temperature_setpoint())
        except Exception:
            pass
        try:
            self.temperature_status_value = str(cam.get_temperature_status())
        except Exception:
            pass
        try:
            self.cooler_on_value = bool(cam.is_cooler_on())
        except Exception:
            pass

    def _update_amp_mode_state(self, camera) -> None:
        try:
            amp_mode = camera.get_amp_mode(full=False)
            if len(amp_mode) >= 4:
                self.ad_channel_value = int(amp_mode[0])
                self.oamp_value = int(amp_mode[1])
                self.hsspeed_value = int(amp_mode[2])
                self.gain_value = int(amp_mode[3])
        except Exception:
            pass

        try:
            amp_modes = camera.get_all_amp_modes()
            if amp_modes:
                self.n_gains_max = max(int(mode[6]) for mode in amp_modes)
        except Exception:
            self.n_gains_max = max(self.n_gains_max, self.gain_value)

        try:
            self.vsspeed_value = int(camera.get_vsspeed())
        except Exception:
            pass

    def _refresh_wavelengths_axis(self, expected_width: Optional[int] = None) -> None:
        width = self._coerce_int(expected_width or self.current_width or self.width, 1064)
        if getattr(self, "_i2c_wavelengths", None) is not None:
            axis = self._i2c_wavelengths
            valid = axis.shape == (width,) and np.isfinite(axis).all()
            self.wavelengths_axis_value = (axis if valid else np.arange(width)).astype(np.float32)
            self._v0_wavelengths = axis.copy()
            self._v0_axis_source = "linked_spectrograph" if valid else "pixel_index"
            self.current_width = width
            return
        axis = np.array([], dtype=np.float32)
        axis64 = np.array([], dtype=np.float64)
        axis_source = "pixel_index"

        linked_device_name = self._coerce_str(self.linked_spectrograph_ds, "").strip()
        if linked_device_name:
            try:
                linked_ds = DeviceProxy(linked_device_name)
                linked_axis = linked_ds.read_attribute("calibration").value
                axis = np.asarray(linked_axis, dtype=np.float32).reshape(-1)
                axis64 = np.asarray(linked_axis, dtype=np.float64).reshape(-1)
                axis_source = "linked_spectrograph"
            except Exception as exc:
                self.warn(f"Could not read calibration from {linked_device_name}: {exc}")

        if axis.size == 0:
            axis = np.asarray(self._default_wavelengths, dtype=np.float32).reshape(-1)
            axis64 = np.asarray(self._v0_default_wavelengths, dtype=np.float64).reshape(-1)
            axis_source = "configured_calibration"
            if axis.size != width and self._coerce_str(self.wavelengths_file, "").strip():
                axis = self._parse_wavelengths()
                if axis.size:
                    self._default_wavelengths = axis
                    axis64 = self._parse_wavelengths(dtype=np.float64)
                    self._v0_default_wavelengths = axis64

        if axis.size != width:
            axis = np.arange(width, dtype=np.float32)
            axis64 = np.arange(width, dtype=np.float64)
            axis_source = "pixel_index"

        self.wavelengths_axis_value = axis
        self._v0_wavelengths = axis64
        self._v0_axis_source = axis_source
        self.current_width = int(axis.size)

    def _normalize_frame(self, frame) -> np.ndarray:
        frame_array = np.asarray(frame, dtype=np.float32)
        if frame_array.ndim == 1:
            frame_array = frame_array[np.newaxis, :]
        elif frame_array.ndim > 2:
            frame_array = frame_array.reshape(frame_array.shape[0], -1)

        self.current_height = int(frame_array.shape[0])
        self.current_width = int(frame_array.shape[1])
        self.track_count_value = max(1, int(frame_array.shape[0]))
        self._refresh_wavelengths_axis(expected_width=self.current_width)
        return frame_array

    def _consume_frame_for_orders(self, frame: np.ndarray) -> None:
        time_stamp = time_ns()
        self.time_stamp_deque.append(time_stamp)
        self.data_deque.append(frame.copy())

        if not self.orders:
            return

        orders_to_delete = []
        for order_name, order_info in list(self.orders.items()):
            if (time() - order_info.order_timestamp) >= 100:
                orders_to_delete.append(order_name)
                continue

            if order_info.order_done:
                continue

            order_info.order_array = np.vstack([order_info.order_array, frame])
            order_info.frames_done += 1
            if order_info.frames_done >= order_info.order_length:
                order_info.order_done = True

        for order_name in orders_to_delete:
            self.orders.pop(order_name, None)

    def find_device(self) -> Tuple[int, str]:
        # Do not open and immediately close the USB camera just to probe it.
        # ``turn_on_local`` performs the single SDK initialization and then
        # reads the camera identity, which avoids an extra USB re-enumeration.
        camera_index = self._coerce_int(self.camera_index, 0)
        self.info(f"Deferring Andor camera initialization for {self.device_name}", True)
        self._device_id_internal = camera_index
        self._uri = f"andor-sdk2://index/{camera_index}".encode("utf-8")
        return self._device_id_internal, self._uri

    def get_camera_friendly_name(self):
        return self.friendly_name

    def set_camera_friendly_name(self, value):
        self.friendly_name = str(value)

    def get_camera_serial_number(self) -> Union[str, int]:
        return self.serial_number_real

    def get_camera_model_name(self) -> str:
        return self.head_name

    def get_exposure_time(self) -> float:
        if self.camera:
            try:
                self.exposure_time_local = float(self.camera.get_exposure())
            except Exception:
                pass
        return self.exposure_time_local

    @sdk_configuration_mutation
    def set_exposure_time(self, value: float):
        self.exposure_time_local = float(value)
        if not self.camera:
            return

        restart = self.grabbing
        if restart:
            self.stop_grabbing_local()

        self.camera.set_exposure(float(value))
        self._apply_acquisition_mode_settings()

        if restart:
            self.start_grabbing_local()

    @sdk_configuration_mutation
    def set_trigger_delay(self, value: str):
        self.trigger_source_value = int(float(value))

    def get_trigger_delay(self) -> str:
        return float(self.trigger_source_value)

    def get_exposure_min(self):
        return 0.0

    def get_exposure_max(self):
        return 3600.0

    @sdk_configuration_mutation
    def set_gain(self, value: int):
        self.gain_value = int(value)
        if self.camera:
            self.camera.set_amp_mode(preamp=self.gain_value)

    def get_gain(self) -> int:
        return int(self.gain_value)

    def get_gain_min(self) -> int:
        return 0

    def get_gain_max(self) -> int:
        return int(max(self.n_gains_max, self.gain_value, 0))

    def get_width(self) -> int:
        return int(self.current_width)

    @sdk_configuration_mutation
    def set_width(self, value: int):
        self.current_width = max(1, int(value))

    def get_width_min(self):
        return 1

    def get_width_max(self):
        return int(self.current_width)

    @sdk_configuration_mutation
    def set_height(self, value: int):
        self.current_height = max(1, int(value))

    def get_height(self) -> int:
        return int(self.current_height)

    def get_height_min(self):
        return 1

    def get_height_max(self):
        return int(max(self.current_height, self.height_value))

    def get_offsetX(self) -> int:
        return int(self.offsetX_value)

    @sdk_configuration_mutation
    def set_offsetX(self, value: int):
        self.offsetX_value = int(value)

    def get_offsetY(self) -> int:
        return int(self.offsetY_value)

    @sdk_configuration_mutation
    def set_offsetY(self, value: int):
        self.offsetY_value = int(value)

    def set_format_pixel(self, value: str):
        return None

    def get_format_pixel(self) -> str:
        return "float32"

    def get_framerate(self):
        if not self.camera:
            return 0.0
        try:
            timings = self.camera.get_frame_timings()
            frame_period = float(getattr(timings, "frame_period", timings[1]))
            return 0.0 if frame_period <= 0 else 1.0 / frame_period
        except Exception:
            return 0.0

    @sdk_configuration_mutation
    def set_binning_horizontal(self, value: int):
        self.binning_horizontal_value = max(1, int(value))

    def get_binning_horizontal(self) -> int:
        return int(self.binning_horizontal_value)

    @sdk_configuration_mutation
    def set_binning_vertical(self, value: int):
        self.binning_vertical_value = max(1, int(value))

    def get_binning_vertical(self) -> int:
        return int(self.binning_vertical_value)

    def get_sensor_readout_mode(self) -> str:
        return str(self.current_read_mode)

    def turn_on_local(self) -> Union[int, str]:
        if self.camera is not None and not self._configuration_error:
            self.set_state(DevState.ON)
            return 0

        try:
            if self.camera is None:
                self.camera = self._create_camera()
            self.camera.setup_shutter("open")
            self._sync_from_camera(self.camera)
            result = self._apply_parameters(self.parameters.get("Acquisition_Controls", {}))
            if result != 0:
                raise RuntimeError(result)
            self._refresh_wavelengths_axis(expected_width=self.current_width)
            self._configuration_error = None
            self.set_state(DevState.ON)
            return 0
        except Exception as exc:
            # Keep ownership for a verified warm-up or an explicit retry.
            self._configuration_error = f"Could not turn on camera via pylablib: {exc}"
            self.set_state(DevState.FAULT)
            return self._configuration_error

    def turn_off_local(self) -> Union[int, str]:
        book = getattr(self, "_v0_orders", None)
        if book is not None:
            book.unavailable("Camera turned off")
        if self.grabbing:
            self.stop_grabbing_local()

        if self.camera is not None:
            try:
                self._close_i2c_spectrograph()
                self.camera.close()
            except Exception as exc:
                self.warn(f"Camera close reported: {exc}", True)
            finally:
                self.camera = None

        self.set_state(DevState.OFF)
        return 0

    def _power_dependency_proxy(self, device_name):
        # Reuse the connection, never a power reading. Re-import after a failed read.
        cached = getattr(self, "_pdu_proxy", None)
        if cached is None or cached[0] != device_name:
            cached = (device_name, super()._power_dependency_proxy(device_name))
            self._pdu_proxy = cached
        return cached[1]

    def _observe_power_dependency(self, *, force=False, initial=False):
        if not self._power_dependency_is_configured():
            return super()._observe_power_dependency(force=force, initial=initial)
        # A slow background poll must neither hold the SDK lock nor overwrite
        # a later command's power check. Discard samples from before Tango Init.
        samples = self._power_samples
        sequence = next(samples)
        state = self._read_power_dependency_state()
        with self._get_lifecycle_lock():
            if samples is not self._power_samples or sequence <= self._last_power_sample:
                return self._power_dependency_state
            self._last_power_sample = sequence
            self._apply_power_dependency_state(state, initial=initial)
            return state

    def _apply_power_dependency_state(self, state, *, initial=False):
        with self._get_lifecycle_lock():
            if state.powered is None:
                self._pdu_proxy = None
            gap = getattr(self, "_power_gap", None)
            if state.powered is None and not initial and (
                self.camera is not None or self.get_state() in (DevState.OFF, DevState.STANDBY)
            ):
                # Missing NETIO telemetry does not establish a loss of CCD power.
                # Retain the SDK, cooling, I2C owner and any running acquisition.
                if gap is None:
                    self._power_gap = (
                        self._power_dependency_state.powered, self._hardware_connection_state,
                        self._hardware_lifecycle_status,
                    )
                self._power_dependency_state = state
                self._power_probe_pending = False
                self._power_dependency_status = f"CCD power unverified: {state.detail}"
                self.set_hardware_lifecycle(HardwareConnectionState.POWER_STATUS_UNAVAILABLE,
                                            self._initialization_state, self._power_dependency_status)
                if gap is None:
                    self.warn(self._power_dependency_status, True)
                return
            self._power_gap = None
            if gap is not None and state.powered is True and gap[0] is True:
                # The operator may have closed a session while NETIO was unreachable.
                # An ON -> unknown -> ON sample is not a new power-on edge.
                self._power_dependency_state = state
                self._power_dependency_status = state.detail
                if self._hardware_connection_state == HardwareConnectionState.POWER_STATUS_UNAVAILABLE:
                    if self.camera is None and self.get_state() == DevState.OFF:
                        self.set_hardware_lifecycle(HardwareConnectionState.CONNECTED, "NOT_REQUESTED",
                                                    "Power available. Camera session closed.")
                    else:
                        self.set_hardware_lifecycle(gap[1], self._initialization_state, gap[2])
                return
            super()._apply_power_dependency_state(state, initial=initial)

    def _require_verified_power(self):
        if self._power_dependency_is_configured():
            state = getattr(self, "_power_dependency_state", None)
            if state is None or state.powered is not True or getattr(self, "_power_probe_pending", False):
                raise RuntimeError("Newton power is not confirmed")

    def _require_acquisition_ready(self):
        self._require_verified_power()
        if self._configuration_error:
            raise RuntimeError(self._configuration_error)

    def release_power_dependency_local(self) -> None:
        """Release a stale SDK handle without issuing camera configuration commands."""
        book = getattr(self, "_v0_orders", None)
        if book is not None:
            book.unavailable("Camera power dependency released")
        if self.grabbing:
            self.abort = True
        camera = self.camera
        self.camera = None
        if camera is not None:
            try:
                self._close_i2c_spectrograph()
                camera.close()
            except Exception:
                pass

    def probe_powered_hardware(self) -> Union[int, str]:
        """Verify an externally powered camera without opening its shutter or grabbing."""
        if self.camera is not None:
            return 0
        camera = None
        try:
            camera = self._create_camera()
            camera.get_device_info()
            camera_index = self._coerce_int(self.camera_index, 0)
            self._device_id_internal = camera_index
            self._uri = f"andor-sdk2://index/{camera_index}".encode("utf-8")
            return 0
        except Exception as exc:
            self._device_id_internal = -1
            self._uri = b""
            return f"Andor camera probe failed: {exc}"
        finally:
            if camera is not None:
                try:
                    camera.close()
                except Exception:
                    pass

    def set_param_after_init_local(self) -> Union[int, str]:
        if not self.camera:
            return "Camera is not opened"
        result = self._apply_parameters(self.parameters.get("Acquisition_Controls", {}))
        if result != 0:
            self._configuration_error = str(result)
            self.set_state(DevState.FAULT)
        return result

    @sdk_configuration_mutation
    def _apply_read_mode(self, read_mode_value, controls: Dict) -> None:
        read_mode = self.READ_MODE_MAP.get(int(read_mode_value), "multi_track")
        self.current_read_mode = read_mode

        if read_mode == "multi_track":
            number, height, offset = tuple(controls.get("MultiTrack", (2, 1, 0)))
            self.camera.setup_multi_track_mode(
                number=max(1, int(number)),
                height=max(1, int(height)),
                offset=max(0, int(offset)),
            )
        elif read_mode == "single_track":
            center, width = tuple(controls.get("SingleTrack", (0, 1)))
            self.camera.setup_single_track_mode(
                center=max(0, int(center)),
                width=max(1, int(width)),
            )
        elif read_mode == "image":
            self.camera.setup_image_mode(
                hstart=int(self.offsetX_value),
                hend=int(self.offsetX_value + self.current_width),
                vstart=int(self.offsetY_value),
                vend=int(self.offsetY_value + self.current_height),
                hbin=int(self.binning_horizontal_value),
                vbin=int(self.binning_vertical_value),
            )
        else:
            self.camera.set_read_mode(read_mode)

        self._update_image_geometry_from_mode(self.camera)

    @classmethod
    def _read_trigger_mode(cls, camera):
        # PyLabLib reports the last successful SDK2 setting, not a sensor measurement.
        mode = camera.get_trigger_mode()
        if mode not in cls.TRIGGER_MODE_MAP_INV:
            raise RuntimeError(f"Unverified Andor trigger mode: {mode!r}")
        return cls.TRIGGER_MODE_MAP_INV[mode]

    def _apply_trigger_mode(self, mode_value) -> None:
        if isinstance(mode_value, str) and mode_value.strip().isdigit():
            mode_value = int(mode_value)
        if (isinstance(mode_value, bool) or not isinstance(mode_value, (int, np.integer))
                or mode_value not in self.TRIGGER_MODE_MAP):
            raise ValueError(f"Unsupported Andor trigger mode: {mode_value!r}")
        if self.camera is None:
            raise RuntimeError("Initialize Newton before changing its trigger mode")
        self._write_verified_trigger(int(mode_value))

    @sdk_configuration_mutation
    def _write_verified_trigger(self, code):
        requested = self.TRIGGER_MODE_MAP[code]
        self.camera.set_trigger_mode(requested)
        self.trigger_mode_value = None
        actual = self._read_trigger_mode(self.camera)
        self.trigger_mode_value = actual
        if actual != code:
            raise RuntimeError(f"Andor trigger mode mismatch: requested {code}, got {actual}")

    @sdk_configuration_mutation
    def _apply_amp_mode_from_controls(self, controls: Dict) -> None:
        channel = controls.get("ADChannel", self.ad_channel_value)
        preamp = controls.get("PreAmpGain", self.gain_value)
        hsspeed_value = controls.get("HSSpeed", (self.oamp_value, self.hsspeed_value))
        if isinstance(hsspeed_value, (tuple, list)):
            oamp = hsspeed_value[0] if len(hsspeed_value) >= 1 else self.oamp_value
            hsspeed = (
                hsspeed_value[1] if len(hsspeed_value) >= 2 else self.hsspeed_value
            )
        else:
            oamp = self.oamp_value
            hsspeed = hsspeed_value

        self.camera.set_amp_mode(
            channel=int(channel),
            oamp=int(oamp),
            hsspeed=int(hsspeed),
            preamp=int(preamp),
        )
        self._update_amp_mode_state(self.camera)

    @sdk_configuration_mutation
    def _apply_acquisition_mode_settings(self) -> None:
        if not self.camera:
            return

        acq_mode = str(self.current_acquisition_mode)
        if acq_mode == "kinetic":
            self.camera.setup_kinetic_mode(
                num_cycle=max(1, int(self.n_kinetics)),
                cycle_time=float(self.kinetic_time_local or 0.0),
                num_acc=max(1, int(self.n_average)),
                cycle_time_acc=float(self.accumulate_time_local or 0.0),
            )
        elif acq_mode == "accum":
            self.camera.setup_accum_mode(
                num_acc=max(1, int(self.n_average)),
                cycle_time_acc=float(self.accumulate_time_local or 0.0),
            )
        elif acq_mode == "fast_kinetic":
            self.camera.setup_fast_kinetic_mode(
                num_acc=max(1, int(self.n_kinetics)),
                cycle_time_acc=float(self.accumulate_time_local or 0.0),
            )
        elif acq_mode == "cont":
            self.camera.setup_cont_mode(cycle_time=float(self.kinetic_time_local or 0.0))
        else:
            self.camera.set_acquisition_mode(acq_mode)

    @sdk_configuration_mutation
    def _apply_parameters(self, controls: Dict):
        if not self.camera:
            return "Camera is not opened"

        controls = dict(controls or {})
        try:
            if "ReadMode" in controls:
                self._apply_read_mode(controls.get("ReadMode"), controls)

            if "TriggerMode" in controls:
                self._apply_trigger_mode(controls.get("TriggerMode"))

            if "ExposureTime" in controls:
                self.camera.set_exposure(float(controls.get("ExposureTime")))
                self.exposure_time_local = float(self.camera.get_exposure())

            acq_mode_value = controls.get(
                "AcquisitionMode",
                self.ACQ_MODE_MAP_INV.get(self.current_acquisition_mode, 5),
            )
            self.current_acquisition_mode = self.ACQ_MODE_MAP.get(
                int(acq_mode_value), "cont"
            )

            if "VSSpeed" in controls:
                self.camera.set_vsspeed(int(controls.get("VSSpeed")))
                self.vsspeed_value = int(self.camera.get_vsspeed())

            self._apply_amp_mode_from_controls(controls)

            if "Temperature" in controls:
                enable_cooler = bool(controls.get("Cooler", True))
                self.camera.set_temperature(
                    int(controls.get("Temperature")),
                    enable_cooler=enable_cooler,
                )
            elif "Cooler" in controls:
                self.camera.set_cooler(bool(controls.get("Cooler")))

            self._apply_acquisition_mode_settings()
            self._update_temperature_status(self.camera)
            self._update_image_geometry_from_mode(self.camera)
            self._refresh_wavelengths_axis(expected_width=self.current_width)
            return 0
        except Exception as exc:
            return f"Could not apply camera parameters: {exc}"

    def get_image(self):
        if self.last_image is not None:
            return
        if not self.camera:
            return
        self._require_acquisition_ready()
        book = getattr(self, "_v0_orders", None)
        if book is not None and book.has_active():
            # A snap can restart/reconfigure acquisition and cannot share an
            # indexed order. The worker owns all reads until that order ends.
            return
        try:
            frame = self.camera.snap()
            self.last_image = self._normalize_frame(frame)
        except Exception as exc:
            self.warn(f"Single-frame snap failed: {exc}")

    def _v0_refresh_calibration(self, width):
        """V0 admits only a fresh explicit DBL calibration; no pixel fallback."""
        linked = self._coerce_str(self.linked_spectrograph_ds, "").strip()
        calibration_file = self._coerce_str(self.wavelengths_file, "").strip()
        if getattr(self, "_i2c_wavelengths", None) is not None:
            axis = self._i2c_wavelengths
            source = "linked_spectrograph"
        elif linked:
            axis = np.asarray(DeviceProxy(linked).read_attribute("calibration").value, dtype=np.float64).reshape(-1)
            source = "linked_spectrograph"
        elif calibration_file:
            # A missing/invalid configured file must not silently become a
            # property calibration or the legacy pixel-index display fallback.
            axis = np.loadtxt(calibration_file, dtype=np.float64).reshape(-1)
            source = "configured_calibration"
        else:
            axis = self._parse_array_property(self.wavelengths, dtype=np.float64)
            source = "configured_calibration"
        if axis.shape != (int(width),) or not np.all(np.isfinite(axis)):
            raise RuntimeError("V0 requires a finite explicit calibration matching fresh SDK width")
        self._v0_wavelengths = axis.copy()
        self._v0_axis_source = source

    def _v0_configuration(self):
        """Fresh SDK-wrapper readback under lifecycle guard, never guessed defaults."""
        camera = self.camera
        if camera is None:
            raise RuntimeError("Camera is not opened")
        active = bool(camera.acquisition_in_progress()) and not self.abort
        try:
            amplifier = list(camera.get_amp_mode())
        except Exception as exc:
            amplifier = getattr(self, "_v0_armed_amplifier", None)
            # SDK2 rejects GetPreAmpGain during acquisition. This snapshot is
            # captured immediately before arming, after applying the settings.
            if not active or amplifier is None or "DRV_ACQUIRING" not in str(exc):
                raise
        for method in ("get_frames_status", "get_new_images_range", "read_multiple_images"):
            if not callable(getattr(camera, method, None)):
                raise RuntimeError(f"SDK wrapper lacks indexed read API {method}")
        buffer_size = int(camera.get_frames_status().buffer_size)
        height, width = map(int, camera.get_data_dimensions())
        axis = np.asarray(self._v0_wavelengths, dtype=np.float64)
        if axis.shape != (width,):
            raise RuntimeError("V0 calibrated axis does not match fresh SDK width")
        def optional_read(method_name):
            method = getattr(camera, method_name, None)
            if not callable(method):
                return {"method_present": False, "value": None}
            try:
                return {"method_present": True, "value": method()}
            except getattr(self, "_andor_not_supported_errors", ()) as exc:
                # Non-EM models expose the SDK2 gain getter but reject this
                # capability. Preserve that distinction in the fingerprint.
                # Communication/SDK failures must still invalidate freshness.
                return {"method_present": True, "value": None,
                        "unsupported": True, "reason": str(exc)}
        configuration = {
            "trigger_mode": str(camera.get_trigger_mode()),
            "read_mode": str(camera.get_read_mode()),
            "acquisition_mode": str(camera.get_acquisition_mode()),
            "track_count": height, "width": width,
            "exposure_seconds": float(camera.get_exposure()),
            "multi_track": list(camera.get_multi_track_mode_parameters()),
            "amplifier": list(amplifier),
            "indexed_buffer_size": buffer_size,
            "wavelengths": axis.tolist(), "axis_source": self._v0_axis_source,
            # SDK2 get_roi exposes the stored image-mode ROI. Active multi-track
            # sampling is described by multi_track and data dimensions above.
            "image_mode_roi": optional_read("get_roi"),
            "emccd_gain": optional_read("get_EMCCD_gain"),
            "vertical_shift_speed": optional_read("get_vsspeed"),
            "horizontal_shift_speed": optional_read("get_hsspeed"),
            "image_indexing": optional_read("get_image_indexing"),
        }
        return configuration, active

    def _v0_worker_tick(self):
        # No blocking SDK wait while holding the lifecycle lock. A warm-up/stop
        # can retain this lock while joining: timed acquisition lets the worker
        # observe abort instead of deadlocking behind that join.
        lock = self._get_lifecycle_lock()
        if not lock.acquire(timeout=0.05):
            return
        try:
            if self.abort or self.camera is None:
                self._v0_orders.unavailable("Camera acquisition stopped")
                return
            if self._v0_orders.needs_arm():
                self._v0_refresh_calibration(int(self.camera.get_data_dimensions()[1]))
            configuration, active = self._v0_configuration()
            self._v0_orders.observe(configuration, active)
            frames = self._v0_orders.pump(self.camera)
            # Preserve legacy latest-frame display/order delivery; the V0 book
            # retains every indexed sample independently.
            if frames:
                self.last_image = np.asarray(frames[-1], dtype=np.float32).copy()
                self._consume_frame_for_orders(self.last_image)
        except Exception as exc:
            self._v0_orders.unavailable(str(exc))
        finally:
            lock.release()

    @command(dtype_out=str)
    def V0Capabilities(self):
        with self._get_lifecycle_lock():
            try:
                if self.camera is not None:
                    self._v0_refresh_calibration(int(self.camera.get_data_dimensions()[1]))
                configuration, active = self._v0_configuration()
                result = self._v0_orders.observe(configuration, active)
            except Exception as exc:
                result = self._v0_orders.unavailable(str(exc))
            return canonical_json(result)

    @command(dtype_in=str, dtype_out=str)
    def V0BeginOrder(self, value):
        """Queue only: armed=False until the worker establishes a watermark."""
        with self._get_lifecycle_lock():
            self._require_acquisition_ready()
            return canonical_json(self._v0_orders.begin(json.loads(value)))

    @command(dtype_in=str, dtype_out=str)
    def V0OrderStatus(self, order_id):
        return canonical_json(self._v0_orders.status(order_id))

    @command(dtype_in=str, dtype_out="bytes")
    def V0ReadOrder(self, order_id):
        """DevEncoded: JSON header and original <u2/<i4/<f4 samples, zlib C-order.

        Failed unsupported/mixed/geometry packets use typed diagnostic segments.
        """
        return self._v0_orders.read(order_id)

    @command(dtype_in=str, dtype_out=str)
    def V0CancelOrder(self, order_id):
        return canonical_json(self._v0_orders.cancel(order_id))

    @command(dtype_in=str, dtype_out=str)
    def V0ReleaseOrder(self, order_id):
        return canonical_json(self._v0_orders.release(order_id))

    @attribute(dtype=(np.uint8,), max_dim_x=MAX_PACKET_BYTES, access=AttrWriteType.READ)
    def v0_live_triplet(self):
        return self._live_triplets.packet

    def _read_live_triplets(self):
        available = self.camera.get_new_images_range()
        if available is None:
            return
        first, end = map(int, available)
        # Bound work after a busy period. Live follows the newest SDK frames.
        first = max(first, end - 12)
        frames, actual = self.camera.read_multiple_images(
            rng=(first, end), return_rng=True, missing_frame="skip"
        )
        if actual is None or frames is None or len(frames) != actual[1] - actual[0] or not len(frames):
            return
        normalized = [self._normalize_frame(frame) for frame in frames]
        for frame in normalized:
            self.last_image = frame
            self._consume_frame_for_orders(frame)
        packet = self._live_triplets.accept(int(actual[0]), normalized, self.wavelengths_axis_value)
        if packet is not None:
            self.push_change_event(LIVE_TRIPLET_ATTR, packet)

    def wait(self, timeout=0):
        while self.abort is not True and self.camera is not None:
            try:
                if self._v0_orders.has_active():
                    self._live_triplets.suspend()
                    self._v0_worker_tick()
                    sleep(0.005)
                    continue
                self.camera.wait_for_frame(timeout=1.0, error_on_stopped=False)
                if self.trigger_mode_value == 1 and self.current_read_mode == "multi_track" and self.current_height == 2:
                    self._read_live_triplets()
                    continue
                frame = self.camera.read_newest_image()
                if frame is None:
                    continue
                normalized = self._normalize_frame(frame)
                self.last_image = normalized
                self._consume_frame_for_orders(normalized)
            except Exception as exc:
                self.warn(f"Andor grabbing loop warning: {exc}")
                sleep(0.1)

    def get_controller_status_local(self) -> Union[int, str]:
        if self.camera is None:
            self.set_state(DevState.OFF)
            return 0
        if self._configuration_error:
            self.set_state(DevState.FAULT)
            return self._configuration_error
        if self.grabbing:
            self.set_state(DevState.RUNNING)
        else:
            self.set_state(DevState.ON)
        return 0

    def start_grabbing_local(self):
        if not self.camera:
            return "Camera is not opened"
        self._require_verified_power()
        if self._configuration_error:
            return self._configuration_error

        if self.grabbing_thread and self.grabbing_thread.is_alive():
            return 0

        self.abort = False
        self._live_triplets.reset()
        self._apply_acquisition_mode_settings()
        self._v0_armed_amplifier = list(self.camera.get_amp_mode())
        self.camera.setup_acquisition(mode="sequence")
        self.camera.start_acquisition()
        self._v0_orders.new_epoch()
        self.grabbing_thread = Thread(target=self.wait, args=[self.timeoutt], daemon=True)
        self.grabbing_thread.start()
        self.set_state(DevState.RUNNING)
        return 0

    def stop_grabbing_local(self):
        self.abort = True
        book = getattr(self, "_v0_orders", None)
        if book is not None:
            book.unavailable("Camera acquisition stopped")
        if self.camera:
            try:
                self.camera.stop_acquisition()
            except Exception:
                pass
        if self.grabbing_thread and self.grabbing_thread.is_alive():
            self.grabbing_thread.join(timeout=1.0)
        self._live_triplets.reset()
        self.set_state(DevState.ON if self.camera else DevState.OFF)
        return 0

    def grabbing_local(self):
        return bool(self.grabbing_thread and self.grabbing_thread.is_alive() and not self.abort)

    def set_trigger_mode(self, state):
        with self._get_lifecycle_lock():
            self._apply_trigger_mode(state)

    def get_trigger_mode(self) -> int:
        with self._get_lifecycle_lock():
            if self.camera is None:
                raise RuntimeError("Initialize Newton before reading its trigger mode")
            self.trigger_mode_value = self._read_trigger_mode(self.camera)
            return self.trigger_mode_value

    @sdk_configuration_mutation
    def set_trigger_source(self, value):
        self.trigger_source_value = int(value)

    def get_trigger_source(self) -> int:
        return int(self.trigger_source_value)

    @sdk_configuration_mutation
    def set_trigger_type(self, value):
        self.trigger_type_value = int(value)

    def get_trigger_type(self) -> int:
        return int(self.trigger_type_value)

    def register_variables_for_archive(self):
        super().register_variables_for_archive()
        self.archive_state["ExposureTime"] = (self.get_exposure_time, "float32")
        self.archive_state["Temperature"] = (
            lambda: float(self.temperature_value),
            "float32",
        )

    def register_order_local(self, name, value):
        self._require_acquisition_ready()
        requested_frames = max(1, int(value[0]))
        self._refresh_wavelengths_axis(expected_width=self.current_width)
        self.orders[name] = FrameOrderState(
            order_length=requested_frames,
            order_done=False,
            order_timestamp=time(),
            ready_to_delete=False,
            order_array=np.array([self.wavelengths_axis_value], dtype=np.float32),
            frames_done=0,
        )
        return 0

    def give_order_local(self, name):
        if name in self.orders:
            order = self.orders[name]
            order.ready_to_delete = True
            return np.asarray(order.order_array, dtype=np.float32)

        if self.last_image is None:
            self.get_image()
        if self.last_image is None:
            return np.array([self.wavelengths_axis_value], dtype=np.float32)
        return np.vstack([self.wavelengths_axis_value, self.last_image]).astype(
            np.float32
        )

    @command
    def RefreshCalibration(self):
        self._refresh_wavelengths_axis(expected_width=self.current_width)

    @command(dtype_out=str)
    def BeginSafePowerOff(self):
        """Stop acquisition and disable cooling, preserving power for warm-up."""
        with self._get_lifecycle_lock():
            book = getattr(self, "_v0_orders", None)
            if book is not None:
                book.unavailable("Camera warm-up started")
            self.abort = True
            result = begin_safe_poweroff(self.camera)
            if self.grabbing_thread and self.grabbing_thread.is_alive():
                self.grabbing_thread.join(timeout=2.0)
            if self.grabbing_thread and self.grabbing_thread.is_alive():
                raise RuntimeError("Andor grabbing worker did not stop; power retained")
            self.set_state(DevState.ON)
            return json.dumps(result)

    @command(dtype_out=str)
    def GetPowerOffSafety(self):
        """Read actual SDK acquisition/cooler/temperature, never cached defaults."""
        with self._get_lifecycle_lock():
            safety = read_poweroff_safety(self.camera)
            self.temperature_value = safety["temperature_c"]
            self.cooler_on_value = safety["cooler_on"]
            self.temperature_status_value = safety["temperature_status"]
            return json.dumps(safety)

    @command(dtype_out=str)
    def ReleaseAfterWarmup(self):
        """Release SDK only after fresh roomward warm-up and stopped acquisition."""
        with self._get_lifecycle_lock():
            safety = read_poweroff_safety(self.camera)
            # Conservative margin above SDK2 Classic/ICCD guidance (> -20 C).
            if safety["cooler_on"] or safety["acquisition_active"] or safety["temperature_c"] < 0:
                raise RuntimeError("Andor remains cold, cooling or acquiring; SDK and power retained")
            self.temperature_value = safety["temperature_c"]
            self.cooler_on_value = safety["cooler_on"]
            self.temperature_status_value = safety["temperature_status"]
            book = getattr(self, "_v0_orders", None)
            if book is not None:
                book.unavailable("Camera SDK released after warm-up")
            self._close_i2c_spectrograph()
            self.camera.close()  # Do not swallow a close failure or claim OFF.
            self.camera = None
            self.set_state(DevState.OFF)
            return "SDK released after verified warm-up"

    @command
    def TriggerSoftware(self):
        with self._get_lifecycle_lock():
            self._require_acquisition_ready()
            if not self.camera:
                raise RuntimeError("Camera is not opened")

            for method_name in ("send_software_trigger", "TriggerSoftware"):
                method = getattr(self.camera, method_name, None)
                if callable(method):
                    method()
                    return

        raise RuntimeError("Software trigger is not available for this camera")

    @command
    def Trigger(self):
        return self.TriggerSoftware()


if __name__ == "__main__":
    DS_ANDOR_CCD.run_server()
