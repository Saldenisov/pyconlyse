"""OWIS controller transport selection, connection, and recovery."""

import ast
import ctypes
import os
import sys
import time
from numbers import Integral
from pathlib import Path
from time import sleep
from typing import Union

from tango import DevState

from DeviceServers.base.hardware_lifecycle import HardwareConnectionState, InitializationState
from .ps90_follow import retire_followers
from .ps90_tcp_adapter import _PS90TcpAdapter


def retire_tcp_session(controller) -> bool:
    """Release the serial bridge before replacing a TCP adapter."""
    adapter = getattr(controller, "lib", None)
    if isinstance(adapter, _PS90TcpAdapter) and adapter._controller.connected:
        return adapter.PS90_Disconnect() == 0
    return True


def discover_controller(controller, *, verify_tcp=False):
    """Probe the controller transport and publish its connection state."""
    state_ok = controller.check_func_allowance(controller.find_device)
    argreturn = -1, b""
    if state_ok == 1:
        retire_followers(controller)
        power_is_on, power_detail = controller._read_power_dependency_state()
        if power_is_on is False:
            controller._set_off_for_unpowered_controller(power_detail)
            return
        transport = str(getattr(controller, "transport", "tcp")).strip().lower()
        ip = str(getattr(controller, "controller_ip", "")).strip()
        port = int(getattr(controller, "controller_port", 8777))
        use_tcp_backend = _select_tcp_backend(controller, transport, ip)
        if use_tcp_backend is None:
            return
        if use_tcp_backend:
            if verify_tcp and power_is_on is not True:
                connection = False, "controller supply not confirmed"
            else:
                connection = _connect_tcp_backend(controller, ip, port, verify_tcp=verify_tcp)
        elif not retire_tcp_session(controller):
            connection = False, "could not release previous TCP session"
        else:
            connection = _connect_dll_backend(controller)
        if connection is None:
            return
        res, comments = connection
        if res:
            controller.set_state(DevState.STANDBY)
            argreturn = controller.control_unit_id, f"{controller.serial_number}".encode()
            controller._controller_connection_status = "OWIS controller transport connected"
            controller.set_hardware_lifecycle(
                HardwareConnectionState.CONNECTED,
                InitializationState.NOT_REQUESTED,
                "OWIS controller transport connected; axis initialisation has not been requested",
            )
        else:
            controller.set_state(DevState.FAULT)
            controller._controller_connection_status = (
                f"OWIS controller connection failed ({comments}); {power_detail}"
            )
            controller.set_hardware_lifecycle(
                HardwareConnectionState.DISCONNECTED,
                InitializationState.NOT_REQUESTED,
                controller._controller_connection_status,
            )
            controller.comment = controller._controller_connection_status
    else:
        # A denied probe must not retire an active session or erase its ID.
        return False
    controller._device_id_internal, controller._uri = argreturn


def _select_tcp_backend(controller, transport, ip):
    tcp_aliases = {"tcp", "ip", "ethernet", "socket"}
    dll_aliases = {"dll", "windll"}

    if transport in tcp_aliases:
        use_tcp_backend = True
    elif transport in dll_aliases:
        use_tcp_backend = False
    else:
        use_tcp_backend = bool(ip)
        fallback = "TCP" if use_tcp_backend else "DLL"
        controller.info(
            f"Unknown transport '{transport}', fallback to {fallback}.", True
        )

    if not hasattr(ctypes, "WinDLL") and not use_tcp_backend:
        if ip:
            controller.info(
                "ctypes.WinDLL is unavailable on this platform; forcing TCP backend.",
                True,
            )
            use_tcp_backend = True
        else:
            controller.error(
                "DLL transport requested on non-Windows platform without controller_ip."
            )
            controller.set_state(DevState.FAULT)
            controller._device_id_internal, controller._uri = -1, b""
            return
    return use_tcp_backend


def _connect_tcp_backend(controller, ip, port, *, verify_tcp=False):
    if not ip:
        controller.error(
            "OWIS TCP backend requires 'controller_ip' device property."
        )
        controller.set_state(DevState.FAULT)
        controller._device_id_internal, controller._uri = -1, b""
        return
    timeout = float(getattr(controller, "tcp_timeout", 5.0))
    command_delay = float(getattr(controller, "tcp_command_delay", 0.005))
    velocity_scale = float(getattr(controller, "tcp_velocity_scale", 16.0))
    velocity_scale_map_raw = str(
        getattr(controller, "tcp_velocity_scale_map", "")
    ).strip()
    velocity_scale_map = {}
    if velocity_scale_map_raw:
        try:
            parsed = ast.literal_eval(velocity_scale_map_raw)
            if isinstance(parsed, dict):
                for axis, scale in parsed.items():
                    axis_i = int(axis)
                    scale_f = float(scale)
                    if axis_i > 0 and scale_f > 0:
                        velocity_scale_map[axis_i] = scale_f
            else:
                controller.error(
                    "tcp_velocity_scale_map must be a dict, "
                    f"got {type(parsed).__name__}"
                )
        except Exception as e:
            controller.error(
                f"Invalid tcp_velocity_scale_map '{velocity_scale_map_raw}': {e}"
            )
    controller.info(
        f"Using OWIS TCP backend: {ip}:{port} "
        f"(timeout={timeout}s, command_delay={command_delay}s, "
        f"velocity_scale={velocity_scale}, "
        f"strict_ovis_init={bool(getattr(controller, 'ovis_tcp_strict_init_profile', True))})",
        True,
    )
    if velocity_scale_map:
        controller.info(
            f"TCP velocity scale overrides by axis: {velocity_scale_map}",
            True,
        )
    options = dict(
        host=ip,
        port=port,
        timeout=timeout,
        command_delay=command_delay,
        velocity_scale=velocity_scale,
        velocity_scale_map=velocity_scale_map,
        allow_high_current_level=bool(
            getattr(controller, "allow_high_current_level", False)
        ),
        strict_ovis_init_profile=bool(
            getattr(controller, "ovis_tcp_strict_init_profile", True)
        ),
        ovis_init_current_level=int(
            getattr(controller, "ovis_tcp_current_level", 0)
        ),
        ovis_init_hold_current_percent=int(
            getattr(controller, "ovis_tcp_hold_current_percent", 38)
        ),
        ovis_init_drive_current_percent=int(
            getattr(controller, "ovis_tcp_drive_current_percent", 50)
        ),
        ovis_init_ready_timeout=float(
            getattr(controller, "ovis_tcp_init_ready_timeout", 6.0)
        ),
        ovis_init_poll_interval=float(
            getattr(controller, "ovis_tcp_init_poll_interval", 0.05)
        ),
    )
    expected = controller.serial_number
    if verify_tcp and (
        not isinstance(expected, Integral) or isinstance(expected, bool) or expected < 0
    ):
        retire_tcp_session(controller)
        return False, "invalid configured PS90 serial number"

    # Only the post-settle probe may retain the passive startup session.
    # A power transition invalidates the device ID before the probe runs.
    adapter = getattr(controller, "lib", None)
    reuse = (
        verify_tcp
        and isinstance(adapter, _PS90TcpAdapter)
        and controller.get_state() == DevState.STANDBY
        and controller._device_id_internal != -1
        and controller._device_id_internal == controller.control_unit_id
        and controller._uri == str(expected).encode()
        and getattr(adapter, "_discovery_options", None) == options
        and adapter._controller.connected
        and adapter._controller.synchronized
    )
    if not reuse:
        if not retire_tcp_session(controller):
            return False, "could not release previous TCP session"
        controller.lib = _PS90TcpAdapter(**options)
        controller.lib._discovery_options = options
        result = controller._connect_ps90(
            controller.control_unit_id,
            interface=controller.interface,
            port=controller.com_port,
            baudrate=controller.baudrate,
        )
        if not result[0] or not verify_tcp:
            return result

    # A locally open socket does not prove that the controller is responding.
    # Leave retries to the power monitor, including after a lost reply.
    serial = controller._get_serial_number_ps90(controller.control_unit_id)
    if serial != expected:
        retire_tcp_session(controller)
        if serial < 0:
            return False, "PS90 serial number unavailable"
        return False, f"PS90 serial number mismatch: expected {expected}, received {serial}"
    return True, ""


def _connect_dll_backend(controller):
    # Resolve DLL path robustly: prefer valid device property, else fall back to local drivers dir
    dll_candidate = None
    try:
        cfg_path = str(controller.dll_path).strip()
    except Exception:
        cfg_path = ""
    if cfg_path:
        p = Path(cfg_path)
        if p.exists():
            dll_candidate = p

    if dll_candidate is None:
        drivers_dir = Path(__file__).resolve().parent / "drivers"
        # Prefer arch-specific DLL name; fall back to generic
        arch_name = "ps90_64.dll" if sys.maxsize > 2**32 else "ps90_32.dll"
        for name in (arch_name, "ps90.dll"):
            cand = drivers_dir / name
            if cand.exists():
                dll_candidate = cand
                break

    if dll_candidate is None:
        controller.error(
            f"OWIS DLL not found. Checked property path '{cfg_path}' and drivers dir '{drivers_dir}'."
        )
        controller.set_state(DevState.FAULT)
        controller._device_id_internal, controller._uri = -1, b""
        return

    # Ensure Windows can locate any adjacent DLL dependencies (Python 3.8+)
    try:
        if hasattr(os, "add_dll_directory"):
            os.add_dll_directory(str(dll_candidate.parent))
    except Exception as e:
        controller.info(f"add_dll_directory failed: {e}", True)

    controller.dll_path = dll_candidate
    controller.info(f"Using OWIS DLL: {controller.dll_path}", True)
    controller.lib = ctypes.WinDLL(str(controller.dll_path))

    # DLL: use Ethernet (PS90_SimpleConnect) if controller_ip is set, else COM/USB
    _eth_ip = str(getattr(controller, "controller_ip", "")).strip()
    if _eth_ip:
        _eth_port = int(getattr(controller, "controller_port", 8777))
        controller.info(
            f"Using OWIS DLL over Ethernet: {_eth_ip}:{_eth_port}", True
        )
        return controller._connect_simple_ps90(
            controller.control_unit_id,
            ser_num=f"net:{_eth_ip}:{_eth_port}".encode("ascii"),
        )
    else:
        return controller._connect_ps90(
            controller.control_unit_id,
            interface=controller.interface,
            port=controller.com_port,
            baudrate=controller.baudrate,
        )


def recover_controller_connection(controller) -> bool:
    """Reconnect the transport and leave axis preparation to turn_on."""
    power_is_on, power_detail = controller._read_power_dependency_state()
    if power_is_on is False:
        controller._set_off_for_unpowered_controller(power_detail)
        return False
    attempts = max(1, int(getattr(controller, "recovery_connect_attempts", 3)))
    retry_delay = max(
        0.1, float(getattr(controller, "recovery_attempt_delay_seconds", 1.0))
    )
    controller.info(
        f"Attempting OWIS transport recovery for {controller.device_name} "
        f"(attempts={attempts}, delay={retry_delay}s; no axis initialisation).",
        True,
    )
    controller.set_state(DevState.FAULT)
    controller._device_id_internal = -1
    controller._uri = b""

    for attempt in range(1, attempts + 1):
        try:
            # Best effort cleanup of stale session before reconnecting.
            controller._disconnect_ps90(controller.control_unit_id)
        except Exception:
            pass

        try:
            # find_device performs only the controller connection probe.
            # Calling turn_on_local here would initialise axes and can
            # alter motor state merely because a status poll failed.
            controller.find_device()
            res = 0 if controller._device_id_internal != -1 else "controller unavailable"
        except Exception as e:
            controller.error(
                f"Recovery attempt {attempt}/{attempts} failed for "
                f"{controller.device_name}: {e}"
            )
            res = None

        if res == 0:
            controller._status_check_fault = 0
            controller._next_recovery_attempt_ts = 0.0
            controller._last_recovery_wait_log_ts = 0.0
            controller.set_state(DevState.STANDBY)
            controller.set_hardware_lifecycle(
                HardwareConnectionState.CONNECTED,
                InitializationState.NOT_REQUESTED,
                "OWIS transport recovery succeeded; axis initialisation has not been requested",
            )
            controller.info(
                f"OWIS transport recovery succeeded for {controller.device_name}; "
                "awaiting explicit turn_on for axis initialisation.",
                True,
            )
            return True

        controller.error(
            f"Recovery attempt {attempt}/{attempts} did not recover "
            f"{controller.device_name}: {res}"
        )
        if attempt < attempts:
            sleep(retry_delay)

    return False


def check_controller_connection(controller) -> tuple[Union[int, str], bool]:
    """Return the public status result and whether to read back the axes."""
    power_is_on, power_detail = controller._read_power_dependency_state()
    if power_is_on is False:
        return controller._set_off_for_unpowered_controller(power_detail), False

    now = time.monotonic()
    next_recovery_attempt_ts = float(
        getattr(controller, "_next_recovery_attempt_ts", 0.0)
    )
    last_recovery_wait_log_ts = float(
        getattr(controller, "_last_recovery_wait_log_ts", 0.0)
    )
    ser_num = controller._get_serial_number_ps90(controller.control_unit_id)
    if ser_num < 0:
        controller._status_check_fault += 1
        controller.set_state(DevState.FAULT)
        if controller._status_check_fault <= controller.recovery_fault_threshold:
            return "Connection with PS90 is lost", False

        if now < next_recovery_attempt_ts:
            remaining = max(0.0, next_recovery_attempt_ts - now)
            # Throttle repetitive logs while status is polled frequently.
            if now - last_recovery_wait_log_ts >= 1.0:
                controller.info(
                    f"Recovery cooldown for {controller.device_name}: "
                    f"next attempt in {remaining:.1f}s.",
                    True,
                )
                controller._last_recovery_wait_log_ts = now
            return (
                "Connection with PS90 is lost; "
                f"waiting {remaining:.1f}s before next reconnect attempt"
            ), False

        if controller._attempt_recover_connection():
            # Keep the status command correct even when a backend supplies
            # a lightweight recovery implementation without resetting its
            # own counters.
            controller._status_check_fault = 0
            controller._next_recovery_attempt_ts = 0.0
            controller._last_recovery_wait_log_ts = 0.0
            return 0, False

        pause = max(1.0, float(getattr(controller, "recovery_pause_seconds", 8.0)))
        controller._next_recovery_attempt_ts = time.monotonic() + pause
        controller.info(
            f"Recovery paused for {pause:.1f}s for {controller.device_name}. "
            "Will retry automatically.",
            True,
        )
        return (
            "Connection with PS90 is lost; "
            f"recovery will retry in {pause:.1f}s"
        ), False

    controller._status_check_fault = 0
    controller._next_recovery_attempt_ts = 0.0
    controller._last_recovery_wait_log_ts = 0.0
    return 0, True
