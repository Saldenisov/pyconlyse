#!/usr/bin/python3 -u
import json
import math
import re
import sys
from pathlib import Path
from typing import Union
from uuid import uuid4

import numpy as np
from tango import AttrWriteType, DevState, DeviceProxy
from tango.server import attribute, command, device_property

app_folder = Path(__file__).resolve().parents[3]
sys.path.append(str(app_folder))

from DeviceServers.andor.pylablib_backend import get_andor_module
from DeviceServers.andor.i2c_shamrock import CameraI2CSpectrograph
from DeviceServers.base.general import DS_General
from DeviceServers.base.hardware_lifecycle import HardwareConnectionState, InitializationState


class DS_ANDOR_SPECTROGRAPH(DS_General):
    RULES = {**DS_General.RULES}

    _version_ = "0.1"
    _model_ = "ANDOR Shamrock/Kymera (pylablib)"

    dll_path = device_property(dtype=str, default_value="")
    shamrock_dll_path = device_property(dtype=str, default_value="")
    spectrograph_index = device_property(dtype=int, default_value=0)
    spectrograph_serial = device_property(dtype=str, default_value="")
    pixel_number = device_property(dtype=int, default_value=1064)
    pixel_width_um = device_property(dtype=float, default_value=13.5)
    linked_camera_ds = device_property(dtype=str, default_value="")
    i2c_camera_ds = device_property(dtype=str, default_value="")
    # Discovery is passive. Opening/configuring the spectrograph requires an
    # explicit turn_on after its externally switched supply is confirmed.
    start_on_init = device_property(dtype=int, default_value=0)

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

    def init_device(self):
        self._spectral_revision = uuid4().hex
        self.spectrograph = None
        self.serial_number_value = ""
        self.current_wavelength_nm = 0.0
        self.current_grating = 1
        self.gratings_number_value = 0
        self.input_side_slit_um_value = 0.0
        self.output_side_slit_um_value = 0.0
        self.input_direct_slit_um_value = 0.0
        self.output_direct_slit_um_value = 0.0
        self.calibration_axis_nm = np.array([], dtype=np.float32)
        self.lines_per_mm_value = 0.0
        self.blaze_wavelength_nm_value = 0.0
        super().init_device()
        self.register_variables_for_archive()
        if bool(self._coerce_int(self.start_on_init, 0)):
            try:
                self.turn_on()
            except Exception as exc:
                self.warn(f"Auto-start spectrograph failed: {exc}", True)

    @attribute(dtype=str)
    def spectral_revision(self):
        """Change identity whenever the optical wavelength geometry may change."""
        return self._spectral_revision

    @attribute(label="serial number", dtype=str, access=AttrWriteType.READ)
    def serial_number(self):
        return str(self.serial_number_value)

    @attribute(
        label="center wavelength nm",
        dtype=float,
        access=AttrWriteType.READ_WRITE,
    )
    def wavelength_nm(self):
        return float(self.current_wavelength_nm)

    def write_wavelength_nm(self, value: float):
        self.set_wavelength_nm(value)

    @attribute(label="grating", dtype=int, access=AttrWriteType.READ_WRITE)
    def grating(self):
        return int(self.current_grating)

    def write_grating(self, value: int):
        self.set_grating_index(value)

    @attribute(label="gratings number", dtype=int, access=AttrWriteType.READ)
    def gratings_number(self):
        return int(self.gratings_number_value)

    @attribute(label="pixel number", dtype=int, access=AttrWriteType.READ_WRITE)
    def pixel_number_attr(self):
        return int(self.pixel_number)

    def write_pixel_number_attr(self, value: int):
        self.pixel_number = int(value)
        self.refresh_calibration_axis()

    @attribute(label="pixel width um", dtype=float, access=AttrWriteType.READ_WRITE)
    def pixel_width_um_attr(self):
        return float(self.pixel_width_um)

    def write_pixel_width_um_attr(self, value: float):
        self.pixel_width_um = float(value)
        self.refresh_calibration_axis()

    @attribute(
        label="input side slit um",
        dtype=float,
        access=AttrWriteType.READ_WRITE,
    )
    def input_side_slit_um(self):
        return float(self.input_side_slit_um_value)

    def write_input_side_slit_um(self, value: float):
        self._set_slit_width("input_side", value)

    @attribute(
        label="output side slit um",
        dtype=float,
        access=AttrWriteType.READ_WRITE,
    )
    def output_side_slit_um(self):
        return float(self.output_side_slit_um_value)

    def write_output_side_slit_um(self, value: float):
        self._set_slit_width("output_side", value)

    @attribute(
        label="input direct slit um",
        dtype=float,
        access=AttrWriteType.READ_WRITE,
    )
    def input_direct_slit_um(self):
        return float(self.input_direct_slit_um_value)

    def write_input_direct_slit_um(self, value: float):
        self._set_slit_width("input_direct", value)

    @attribute(
        label="output direct slit um",
        dtype=float,
        access=AttrWriteType.READ_WRITE,
    )
    def output_direct_slit_um(self):
        return float(self.output_direct_slit_um_value)

    def write_output_direct_slit_um(self, value: float):
        self._set_slit_width("output_direct", value)

    @attribute(
        label="calibration axis",
        dtype=(float,),
        max_dim_x=4096,
        access=AttrWriteType.READ,
    )
    def calibration(self):
        self.refresh_calibration_axis()
        return np.asarray(self.calibration_axis_nm, dtype=np.float32)

    @attribute(label="lines per mm", dtype=float, access=AttrWriteType.READ)
    def lines_per_mm(self):
        return float(self.lines_per_mm_value)

    @attribute(label="blaze wavelength nm", dtype=float, access=AttrWriteType.READ)
    def blaze_wavelength_nm(self):
        return float(self.blaze_wavelength_nm_value)

    def _create_spectrograph(self):
        i2c_camera = str(getattr(self, "i2c_camera_ds", "") or "").strip()
        if i2c_camera:
            proxy = DeviceProxy(i2c_camera)
            proxy.set_timeout_millis(30000)
            return CameraI2CSpectrograph(proxy, self.spectrograph_serial)
        Andor = get_andor_module(
            sdk_path=self.dll_path,
            shamrock_path=self.shamrock_dll_path,
        )
        index = self._coerce_int(self.spectrograph_index, 0)
        serial = str(self.spectrograph_serial or "").strip()
        if serial:
            serials = list(Andor.list_shamrock_spectrographs())
            if serials.count(serial) != 1:
                raise RuntimeError(f"Spectrograph {serial} is not uniquely available: {serials}")
            index = serials.index(serial)
        spectrograph = Andor.ShamrockSpectrograph(idx=index)
        if serial:
            try:
                if str(spectrograph.get_device_info().serial_number) != serial:
                    raise RuntimeError(f"Spectrograph identity changed while opening {serial}")
            except Exception:
                spectrograph.close()
                raise
        return spectrograph

    @staticmethod
    def _parse_blaze_nm(value):
        # Shamrock returns a string (e.g. "800nm"), not metres or a float.
        match = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*(?:nm)?\s*", str(value), re.IGNORECASE)
        if match is None:
            raise ValueError(f"Unsupported grating blaze wavelength: {value!r}")
        return float(match.group(1))

    def _setup_calibration_geometry(self):
        if self.spectrograph is None:
            return

        geometry = getattr(self.spectrograph, 'detector_geometry', None)
        if geometry:
            self.pixel_number = geometry['pixel_number']
            self.pixel_width_um = geometry['pixel_width_um']

        try:
            self.spectrograph.set_number_pixels(self._coerce_int(self.pixel_number, 1064))
        except Exception:
            pass

        try:
            self.spectrograph.set_pixel_width(
                self._coerce_float(self.pixel_width_um, 13.5) * 1e-6
            )
        except Exception:
            pass

    def _sync_from_spectrograph(self, spectrograph) -> None:
        self._setup_calibration_geometry()
        try:
            info = spectrograph.get_device_info()
            self.serial_number_value = str(getattr(info, 'serial_number', info))
        except Exception:
            self.serial_number_value = f"index-{self._coerce_int(self.spectrograph_index, 0)}"

        try:
            self.current_wavelength_nm = float(spectrograph.get_wavelength()) * 1e9
        except Exception:
            pass

        try:
            self.current_grating = int(spectrograph.get_grating())
        except Exception:
            pass

        try:
            self.gratings_number_value = int(spectrograph.get_gratings_number())
        except Exception:
            pass

        self._read_slit_widths(spectrograph)
        self._read_grating_info(spectrograph)
        self.refresh_calibration_axis()

    def _read_grating_info(self, spectrograph) -> None:
        try:
            info = spectrograph.get_grating_info(self.current_grating)
        except Exception:
            return

        try:
            self.lines_per_mm_value = float(getattr(info, "lines", info[0]))
        except Exception:
            pass
        try:
            blaze_raw = getattr(info, "blaze_wavelength", info[1])
            # pylablib returns the SDK blaze string in nm, unlike wavelength.
            self.blaze_wavelength_nm_value = self._parse_blaze_nm(blaze_raw)
        except Exception:
            pass

    def _read_slit_widths(self, spectrograph=None) -> None:
        spec = spectrograph or self.spectrograph
        if spec is None:
            return

        slit_map = {
            "input_side": "input_side_slit_um_value",
            "output_side": "output_side_slit_um_value",
            "input_direct": "input_direct_slit_um_value",
            "output_direct": "output_direct_slit_um_value",
        }
        for slit_name, attr_name in slit_map.items():
            try:
                value_um = float(spec.get_slit_width(slit_name)) * 1e6
                setattr(self, attr_name, value_um)
            except Exception:
                continue

    def register_variables_for_archive(self):
        super().register_variables_for_archive()
        self.archive_state["WavelengthNm"] = (
            lambda: float(self.current_wavelength_nm),
            "float32",
        )
        self.archive_state["Grating"] = (lambda: int(self.current_grating), "uint8")

    def find_device(self):
        self.info(f"Searching for Andor spectrograph {self.device_name}", True)
        arg_return = -1, b""
        try:
            spectrograph = self._create_spectrograph()
            try:
                self.spectrograph = spectrograph
                self._setup_calibration_geometry()
                self._sync_from_spectrograph(spectrograph)
                uri = (
                    f"andor-shamrock://index/{self._coerce_int(self.spectrograph_index, 0)}"
                ).encode("utf-8")
                arg_return = self._coerce_int(self.spectrograph_index, 0), uri
            finally:
                try:
                    spectrograph.close()
                except Exception:
                    pass
                self.spectrograph = None
        except Exception as exc:
            self.error(f"Could not initialize spectrograph via pylablib: {exc}")

        self._device_id_internal, self._uri = arg_return

    def get_controller_status_local(self) -> Union[int, str]:
        if self.spectrograph is None:
            self.set_state(DevState.OFF)
            return 0
        if self._is_usb_kymera():
            try:
                self._verify_kymera()
            except Exception as exc:
                return self._disconnect_kymera(exc)
        self.set_state(DevState.ON)
        return 0

    def _is_usb_kymera(self):
        return not self.i2c_camera_ds and str(self.spectrograph_serial).upper().startswith("KY-")

    def _verify_kymera(self):
        # A cached wavelength or an existing SDK object survives USB removal.
        if self.spectrograph.get_shutter() not in {"closed", "opened", "bnc"}:
            raise RuntimeError("Unknown Kymera shutter state")
        power = getattr(self, "_power_dependency_state", None)
        if power is not None and power.powered is True:
            self._power_dependency_status = power.detail
        self.set_hardware_lifecycle(HardwareConnectionState.READY, InitializationState.SUCCEEDED,
                                    "Kymera USB shutter readback verified")

    def _disconnect_kymera(self, exc):
        self.release_power_dependency_local()
        message = f"Kymera USB read failed. Reconnect USB and select Reconnect. {exc}"
        self.set_hardware_lifecycle(HardwareConnectionState.DISCONNECTED, InitializationState.FAILED, message)
        self.set_state(DevState.FAULT)
        return message

    def turn_on_local(self) -> Union[int, str]:
        self._spectral_revision = uuid4().hex
        if self.spectrograph is not None and not self._is_usb_kymera():
            self.set_state(DevState.ON)
            return 0

        try:
            if self.spectrograph is None:
                self.spectrograph = self._create_spectrograph()
            if self._is_usb_kymera():
                self._verify_kymera()
            self._setup_calibration_geometry()
            self._sync_from_spectrograph(self.spectrograph)
            self.set_state(DevState.ON)
            return 0
        except Exception as exc:
            if self._is_usb_kymera():
                return self._disconnect_kymera(exc)
            self.spectrograph = None
            self.set_state(DevState.FAULT)
            return f"Could not turn on spectrograph via pylablib: {exc}"

    def turn_off_local(self) -> Union[int, str]:
        self._spectral_revision = uuid4().hex
        if self.spectrograph is not None:
            try:
                self.spectrograph.close()
            except Exception as exc:
                self.warn(f"Spectrograph close reported: {exc}", True)
            finally:
                self.spectrograph = None
        self.set_state(DevState.OFF)
        return 0

    def release_power_dependency_local(self) -> None:
        """Release the local SDK handle after external supply loss."""
        self._spectral_revision = uuid4().hex
        spectrograph = self.spectrograph
        self.spectrograph = None
        if spectrograph is not None:
            try:
                spectrograph.close()
            except Exception:
                pass

    def refresh_calibration_axis(self):
        if self.spectrograph is None:
            return
        try:
            self._setup_calibration_geometry()
            calibration = np.asarray(self.spectrograph.get_calibration(), dtype=np.float32)
            self.calibration_axis_nm = calibration * 1e9
        except Exception as exc:
            self.warn(f"Calibration update failed: {exc}")

    def set_wavelength_nm(self, value: float):
        self._spectral_revision = uuid4().hex
        self.current_wavelength_nm = float(value)
        if self.spectrograph:
            self.spectrograph.set_wavelength(float(value) * 1e-9)
            self.current_wavelength_nm = float(self.spectrograph.get_wavelength()) * 1e9
            self.refresh_calibration_axis()

    def set_grating_index(self, value: int):
        self._spectral_revision = uuid4().hex
        self.current_grating = int(value)
        if self.spectrograph:
            self.spectrograph.set_grating(int(value))
            self.current_grating = int(self.spectrograph.get_grating())
            self._read_grating_info(self.spectrograph)
            self.refresh_calibration_axis()

    def _connected_kymera(self):
        if self.spectrograph is None or not self._power_dependency_allows_hardware_operation(force=True):
            raise RuntimeError("Kymera must be powered and initialized through Tango")
        return self.spectrograph

    @attribute(dtype=str, access=AttrWriteType.READ_WRITE)
    def shutter(self):
        with self._get_lifecycle_lock():
            mode = self._connected_kymera().get_shutter()
            return {"closed": "Closed", "opened": "Open", "bnc": "External BNC"}[mode]

    def write_shutter(self, value):
        mode = {"closed": "closed", "open": "opened", "external bnc": "bnc"}[value.lower()]
        with self._get_lifecycle_lock():
            device = self._connected_kymera()
            device.set_shutter(mode)
            if device.get_shutter() != mode:
                raise RuntimeError("Kymera shutter readback differs from the requested mode")

    @attribute(dtype=str, access=AttrWriteType.READ_WRITE)
    def exit_mirror(self):
        return {"direct": "Front", "side": "Side"}[self._connected_kymera().get_flipper_port("output")]

    def write_exit_mirror(self, value):
        self._spectral_revision = uuid4().hex
        port = {"front": "direct", "side": "side"}[value.lower()]
        self._connected_kymera().set_flipper_port("output", port)
        self.refresh_calibration_axis()

    @attribute(dtype=int, access=AttrWriteType.READ_WRITE)
    def turret(self):
        return self._connected_kymera().get_turret()

    def write_turret(self, value):
        self._spectral_revision = uuid4().hex
        self._connected_kymera().set_turret(value)
        self._sync_from_spectrograph(self.spectrograph)

    @attribute(dtype=int, access=AttrWriteType.READ_WRITE)
    def focus_mirror(self):
        return self._connected_kymera().get_focus_mirror_position()

    def write_focus_mirror(self, value):
        self._spectral_revision = uuid4().hex
        self._connected_kymera().set_focus_mirror_position(value)

    @attribute(dtype=int, access=AttrWriteType.READ_WRITE)
    def side_entry_iris(self):
        return self._connected_kymera().get_iris_width("side")

    def write_side_entry_iris(self, value):
        self._spectral_revision = uuid4().hex
        if not 0 <= value <= 100:
            raise ValueError("Kymera iris width must be between 0 and 100")
        self._connected_kymera().set_iris_width("side", value)

    def _vd2_input_slit(self, device):
        if device.is_flipper_present("input"):
            return "input_" + device.get_flipper_port("input")
        present = [name for name in ("input_direct", "input_side") if device.is_slit_present(name)]
        if len(present) != 1:
            raise RuntimeError("Cannot identify the active Kymera input slit")
        return present[0]

    @attribute(dtype=float, access=AttrWriteType.READ_WRITE)
    def active_input_slit_um(self):
        device = self._connected_kymera()
        return device.get_slit_width(self._vd2_input_slit(device)) * 1e6

    def write_active_input_slit_um(self, value):
        if not math.isfinite(value) or value < 0:
            raise ValueError("Kymera slit width must be finite and nonnegative")
        device = self._connected_kymera()
        self._set_slit_width(self._vd2_input_slit(device), value)

    @command(dtype_in=float)
    def SelectGratingRuling(self, ruling):
        if not math.isfinite(ruling) or ruling <= 0:
            raise ValueError("Grating ruling must be finite and positive")
        with self._get_lifecycle_lock():
            device = self._connected_kymera()
            matches = [index for index in range(1, int(device.get_gratings_number()) + 1)
                       if abs(float(device.get_grating_info(index)[0]) - ruling) <= 0.01]
            if len(matches) != 1:
                raise ValueError(f"Kymera has no unique grating with ruling {ruling:g} g/mm")
            self.set_grating_index(matches[0])
            if int(device.get_grating()) != matches[0]:
                raise RuntimeError("Kymera grating selection did not verify")

    @command(dtype_out=str)
    def PrepareVD2Grating(self):
        """Select physical grating 2 and verify SDK metadata, never a UI label."""
        with self._get_lifecycle_lock():
            if not self._power_dependency_allows_hardware_operation(force=True):
                raise RuntimeError("Kymera power has not been confirmed")
            spectrograph = self.spectrograph
            if spectrograph is None:
                raise RuntimeError("Kymera must be initialized before VD2 preparation")

            def verified_info(index):
                info = spectrograph.get_grating_info(index)
                lines = float(info[0])
                blaze = self._parse_blaze_nm(info[1])
                if not (
                    math.isfinite(lines) and math.isfinite(blaze)
                    and abs(lines - 150.0) <= 0.01
                    and abs(blaze - 800.0) <= 0.01
                ):
                    raise RuntimeError(
                        f"Kymera grating {index} is not VD2 150 g/mm / Blaze 800 "
                        f"(ruling={lines}, blaze={blaze})"
                    )
                return lines, blaze

            # Validate the target before moving; a changed turret must fail closed.
            verified_info(2)
            if int(spectrograph.get_grating()) != 2:
                self._spectral_revision = uuid4().hex
                spectrograph.set_grating(2)
            actual = int(spectrograph.get_grating())
            if actual != 2:
                raise RuntimeError(f"Kymera selected grating {actual}, expected 2")
            lines, blaze = verified_info(actual)
            self.current_grating = actual
            self.lines_per_mm_value = lines
            self.blaze_wavelength_nm_value = blaze
            self.refresh_calibration_axis()
            return json.dumps({"grating": actual, "ruling": lines, "blaze": blaze})

    def _set_slit_width(self, slit_name: str, value_um: float):
        attr_name = f"{slit_name}_slit_um_value"
        setattr(self, attr_name, float(value_um))
        if self.spectrograph:
            self.spectrograph.set_slit_width(slit_name, float(value_um) * 1e-6)
            self._read_slit_widths()

    @command
    def RefreshCalibration(self):
        self.refresh_calibration_axis()

    @command
    def GoToZeroOrder(self):
        self._spectral_revision = uuid4().hex
        if not self.spectrograph:
            raise RuntimeError("Spectrograph is not opened")
        self.spectrograph.goto_zero_order()
        self._sync_from_spectrograph(self.spectrograph)


if __name__ == "__main__":
    DS_ANDOR_SPECTROGRAPH.run_server()
