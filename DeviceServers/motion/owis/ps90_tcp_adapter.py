"""Translate the PS90 DLL-style interface to the direct TCP controller."""

import time
from threading import local
from typing import Optional

# Private TCP outcomes, separate from the DLL's retryable wrong-state code.
GO_UNCONFIRMED = -1001
GO_NOT_DISPATCHED = -1002
GO_CANCELLED = -1003


def run_synchronously(steps):
    """Keep the original blocking DLL-style API for ordinary commands."""
    while True:
        try:
            delay = next(steps)
        except StopIteration as result:
            return result.value
        if delay:
            time.sleep(delay)


class _Readback(local):
    # The vendor wrapper requests the error separately, after a delay.
    error = 0
    ready_axis = None
    status_vector = ""


class _PS90TcpAdapter:
    """Minimal DLL-like adapter for OWIS PS90 direct TCP access."""

    def __init__(
        self,
        host: str,
        port: int = 8777,
        timeout: float = 5.0,
        command_delay: float = 0.005,
        velocity_scale: float = 16.0,
        velocity_scale_map: Optional[dict[int, float]] = None,
        allow_high_current_level: bool = True,
        strict_ovis_init_profile: bool = True,
        ovis_init_current_level: int = 0,
        ovis_init_hold_current_percent: int = 38,
        ovis_init_drive_current_percent: int = 50,
        ovis_init_ready_timeout: float = 6.0,
        ovis_init_poll_interval: float = 0.05,
    ):
        from owis_ps90_tcp import OwisPS90TCP

        self._controller = OwisPS90TCP(ip=host, port=port, timeout=timeout, framed=True)
        self._controller.command_delay = max(0.0, float(command_delay))
        self._readback = _Readback()
        self._stage_attrs = {}
        self._limits = {}
        self._reset_session()
        self._velocity_scale = max(0.01, float(velocity_scale))
        self._velocity_scale_map = {}
        self._allow_high_current_level = bool(allow_high_current_level)
        self._strict_ovis_init_profile = bool(strict_ovis_init_profile)
        self._ovishnt_level = 0 if int(ovis_init_current_level) <= 0 else 1
        self._ovihold = max(0, min(100, int(round(ovis_init_hold_current_percent))))
        self._ovidrive = max(0, min(100, int(round(ovis_init_drive_current_percent))))
        self._ovi_ready_timeout = max(0.5, float(ovis_init_ready_timeout))
        self._ovi_poll_interval = max(0.01, float(ovis_init_poll_interval))
        if isinstance(velocity_scale_map, dict):
            for axis, scale in velocity_scale_map.items():
                try:
                    axis_i = int(axis)
                    scale_f = float(scale)
                except Exception:
                    continue
                if axis_i > 0 and scale_f > 0:
                    self._velocity_scale_map[axis_i] = scale_f

    def _velocity_scale_for_axis(self, axis: int) -> float:
        return float(self._velocity_scale_map.get(int(axis), self._velocity_scale))

    @staticmethod
    def _to_int(value) -> int:
        if hasattr(value, "value"):
            value = value.value
        return int(value)

    @staticmethod
    def _to_float(value) -> float:
        if hasattr(value, "value"):
            value = value.value
        return float(value)

    def _ok(self) -> int:
        self._readback.error = 0
        return 0

    def _fail(self, code: int = -2) -> int:
        self._readback.error = int(code)
        return int(code)

    def _reset_session(self):
        # Replace the maps so a late reply cannot populate a new session.
        # Stage calibration and configured limits belong to this adapter.
        self._microsteps = {}
        self._target_counts = {}
        self._target_modes = {}

    def _ensure_connected(self) -> None:
        # Only PS90_Connect may open a session. Retired adapters can still
        # be referenced by an in-flight poll after disconnect.
        if not self._controller.connected or not self._controller.synchronized:
            raise ConnectionError("PS90 requires a new connection")

    def _axis_params(self, axis: int) -> tuple[float, float, float]:
        pitch, inc_rev, gear_ratio = self._stage_attrs.get(axis, (1.0, 200.0, 1.0))
        pitch = float(pitch) if pitch else 1.0
        inc_rev = float(inc_rev) if inc_rev else 200.0
        gear_ratio = float(gear_ratio) if gear_ratio else 1.0
        return pitch, inc_rev, gear_ratio

    def _status_vector(self, *, deadline: Optional[float] = None) -> str:
        query = self._controller.query
        reply = query("?ASTAT") if deadline is None else query("?ASTAT", deadline=deadline)
        astat = (reply or "").strip().upper()
        # A diagnostic like TIMEOUT or ERROR is not an array of axis
        # states. U denotes an unused slot on the supported firmware.
        if any(ch not in "RTMOLUI" for ch in astat):
            return ""
        return astat

    def _astat_axis_char(self, axis: int, *, deadline: Optional[float] = None) -> str:
        astat = self._status_vector(deadline=deadline)
        idx = int(axis) - 1
        return astat[idx] if 0 <= idx < len(astat) else ""

    def ready_slots_for_poll(self):
        """Other ready slots from this thread's most recent axis-state read."""
        if not self._controller.synchronized:
            return ()
        ready = self._readback.ready_axis
        vector = self._readback.status_vector
        self._readback.status_vector = ""
        if ready is None or ready[0] is not self._controller._socket:
            return ()
        return tuple(i for i, ch in enumerate(vector, 1) if ch == "R")

    def _microstep_factor(self, axis: int) -> float:
        cache = self._microsteps
        cached = cache.get(axis)
        if cached is not None:
            return float(cached)

        # A scale of one is a real hardware setting, not a missing reply.
        reply = self._controller.query(f"?MCSTP{axis}").strip()
        digits = reply.removeprefix("+")
        value = int(digits) if digits.isascii() and digits.isdecimal() else 0
        if value <= 0:
            raise ValueError(f"Invalid microstep factor for axis {axis}")
        factor = float(value)
        if cache is not self._microsteps:
            raise ConnectionError("PS90 session changed during scale lookup")
        cache[axis] = value
        return factor

    def _units_per_mm(self, axis: int) -> float:
        pitch, inc_rev, gear_ratio = self._axis_params(axis)
        microstep = self._microstep_factor(axis)
        denom = pitch if pitch else 1.0
        units = (inc_rev * gear_ratio * microstep) / denom
        return units if units else 1.0

    def _mm_to_counts(self, axis: int, mm: float) -> int:
        units = self._units_per_mm(axis)
        return int(round(mm * units))

    def _counts_to_mm(self, axis: int, counts: float) -> float:
        units = self._units_per_mm(axis)
        return float(counts) / units if units else float(counts)

    def _get_current_level(self, axis: int) -> Optional[int]:
        """Return current level from controller (0=low, 1=high), or None if unknown."""
        try:
            resp = self._controller.query(f"?AMPSHNT{axis}")
            level = int(str(resp).strip())
            return level if level in (0, 1) else None
        except Exception:
            self._ensure_connected()
            return None

    def _set_current_level(self, axis: int, level: int) -> None:
        self._controller.send_command(f"AMPSHNT{axis}={int(level)}", expect_response=False)

    def _query_int(self, command: str) -> int:
        resp = self._controller.query(command)
        return int(str(resp).strip())

    def _set_and_verify_steps(
        self,
        set_command: str,
        query_command: str,
        expected: int,
        retries: int = 3,
    ):
        expected_i = int(expected)
        for _ in range(max(1, int(retries))):
            self._controller.send_command(set_command, expect_response=False)
            yield self._ovi_poll_interval
            try:
                if self._query_int(query_command) == expected_i:
                    return True
            except Exception:
                # A lost reply must not cause another current write.
                self._ensure_connected()
        return False

    def _wait_axis_ready(self, axis: int):
        deadline = time.monotonic() + self._ovi_ready_timeout
        while time.monotonic() < deadline:
            ch = self._astat_axis_char(axis)
            if ch == "R":
                return True
            yield self._ovi_poll_interval
        return False

    @property
    def strict_ovis_init_profile(self) -> bool:
        return bool(self._strict_ovis_init_profile)

    def apply_ovis_current_profile(self, axis: int) -> tuple[bool, str]:
        """Apply OVIS-like current sequence with readback verification."""
        return run_synchronously(self.current_profile_steps(axis))

    def current_profile_steps(self, axis: int):
        try:
            self._ensure_connected()
            axis_i = int(axis)
            for name, value in (
                ("AMPSHNT", self._ovishnt_level),
                ("HOLCUR", self._ovihold),
                ("DRICUR", self._ovidrive),
            ):
                register = f"{name}{axis_i}"
                verified = yield from self._set_and_verify_steps(
                    f"{register}={value}", f"?{register}", value
                )
                if not verified:
                    return False, f"{register} readback mismatch"
            return True, "ok"
        except Exception as e:
            return False, str(e)

    def _normalize_current_to_percent(self, axis: int, value) -> int:
        """Accept either percent (0-100) or amperes (~0-6A) and return controller percent."""
        v = abs(self._to_float(value))
        # Legacy/expected controller format
        if v > 10.0:
            return max(0, min(100, int(round(v))))

        # Ampere mode: convert using current level.
        level = self._get_current_level(axis)
        if level is None:
            # Fallback when level cannot be queried: treat as legacy percent-like value.
            return max(0, min(100, int(round(v))))

        # Switch to high range automatically when requested current exceeds low range.
        if self._allow_high_current_level and v > 2.4 and level == 0:
            self._set_current_level(axis, 1)
            level = 1

        # Conversion basis from SDK docs:
        # low level max = 2.4 A (100%), high level max = 5.45 A (capped at 66% ~= 3.6 A).
        if level == 0:
            pct = int(round((v / 2.4) * 100.0))
            return max(0, min(100, pct))

        pct = int(round((v / 5.45) * 100.0))
        return max(0, min(66, pct))

    # ---------- DLL-like methods ----------
    def PS90_Connect(self, *_args):
        try:
            if not self._controller.connected:
                self._reset_session()
                if not self._controller.connect():
                    raise ConnectionError("PS90 connection failed")
            self._ensure_connected()
            return self._ok()
        except Exception:
            # DLL convention: positive connection errors (caller flips sign)
            self._readback.error = -5
            return 5

    def PS90_Disconnect(self, *_args):
        try:
            self._controller.disconnect()
            self._reset_session()
            return self._ok()
        except Exception:
            return self._fail(-2)

    def PS90_GetReadError(self, *_args):
        return int(self._readback.error)

    def PS90_GetSerNumber(self, _control_unit, buf, length):
        try:
            self._ensure_connected()
            serial = (self._controller.get_serial_number() or "").strip()
            if not serial.isascii() or not serial.isdecimal() or len(serial) >= self._to_int(length):
                raise ValueError("Invalid or truncated PS90 serial number")
            encoded = serial.encode("ascii")
            buf.value = encoded
            self._ok()
            return len(encoded)
        except Exception:
            try:
                buf.value = b""
            except Exception:
                pass
            return self._fail(-1)

    def axis_ready_for_follow(self, axis: int) -> bool:
        """The DLL-compatible power state 3 also represents moving axes."""
        return (
            self._controller.connected and self._controller.synchronized
            and self._readback.ready_axis == (self._controller._socket, axis)
        )

    def PS90_GetAxisState(self, _control_unit, axis):
        self._readback.ready_axis = None
        self._readback.status_vector = ""
        try:
            self._ensure_connected()
            axis_i = self._to_int(axis)
            # On some PS90 TCP firmware, ?AXISx reports 1 even while the axis moves.
            # Use ASTAT first as the effective runtime indicator.
            connection = self._controller._socket
            vector = self._status_vector()
            ch = vector[axis_i - 1] if 1 <= axis_i <= len(vector) else ""
            if ch == "R":
                self._readback.status_vector = vector
                self._readback.ready_axis = (connection, axis_i)
            if ch in ("R", "T", "M"):
                self._ok()
                return 3
            if ch in ("O", "L"):
                self._ok()
                return 2
            if ch == "U":
                self._ok()
                return 1
            state = int(self._controller.get_axis_state(axis_i))
            self._ok()
            return state
        except Exception:
            return self._fail(-2)

    def PS90_GetPosition(self, _control_unit, axis):
        try:
            self._ensure_connected()
            axis_i = self._to_int(axis)
            counts = self._controller.get_position(axis_i, strict=True)
            mm = self._counts_to_mm(axis_i, counts)
            pitch, _inc_rev, _ratio = self._axis_params(axis_i)
            value = int(round((mm * 10000.0) / pitch))
            self._ok()
            return value
        except Exception:
            return self._fail(-2)

    def PS90_GetTargetEx(self, _control_unit, axis):
        try:
            self._ensure_connected()
            axis_i = self._to_int(axis)
            counts = self._controller.get_target(axis_i, strict=True)
            mm = self._counts_to_mm(axis_i, counts)
            value = int(round(mm * 10000.0))
            self._ok()
            return value
        except Exception:
            return self._fail(-2)

    def PS90_GetTargetMode(self, _control_unit, axis):
        try:
            axis_i = self._to_int(axis)
            self._ok()
            return int(self._target_modes.get(axis_i, 1))
        except Exception:
            return self._fail(-1)

    def PS90_GoTarget(self, _control_unit, axis, *, before_dispatch=None):
        from owis_ps90_tcp import DispatchCancelled

        try:
            self._ensure_connected()
            axis_i = self._to_int(axis)
            connection = self._controller._socket
            pos_before = self._controller.get_position(axis_i, strict=True)
        except Exception:
            return self._fail(GO_NOT_DISPATCHED)

        # A failed sendall can follow a partial write. Only the guard can
        # prove that PGO was not attempted after entry to go_target.
        def permitted():
            return self._controller._socket is connection and (
                before_dispatch is None or before_dispatch()
            )

        try:
            sent = self._controller.go_target(axis_i, before_dispatch=permitted)
        except DispatchCancelled:
            return self._fail(GO_CANCELLED)
        except Exception:
            return self._fail(GO_UNCONFIRMED)
        if not sent:
            return self._fail(GO_UNCONFIRMED)

        try:
            target = self._target_counts.get(axis_i)
            deadline = time.monotonic() + 1.5
            while time.monotonic() < deadline:
                ch = self._astat_axis_char(axis_i, deadline=deadline)
                if self._controller._socket is not connection or ch not in ("R", "T", "M"):
                    return self._fail(GO_UNCONFIRMED)
                pos_now = self._controller.get_position(axis_i, strict=True, deadline=deadline)
                left = deadline - time.monotonic()
                if self._controller._socket is not connection or left <= 0:
                    return self._fail(GO_UNCONFIRMED)
                if ch == "T":
                    return self._ok()
                if target is not None and abs(pos_now - float(target)) <= 2.0:
                    return self._ok()
                if abs(pos_now - pos_before) >= 2.0:
                    return self._ok()
                time.sleep(min(0.05, left))
        except Exception:
            return self._fail(GO_UNCONFIRMED)
        return self._fail(GO_UNCONFIRMED)

    def PS90_MotorInit(self, _control_unit, axis):
        return run_synchronously(self.motor_init_steps(axis))

    def motor_init_steps(self, axis):
        """Yield readiness waits so scheduled setup can release both server locks."""
        try:
            self._ensure_connected()
            axis_i = self._to_int(axis)
            self._controller.send_command(f"AXIS{axis_i}=1", expect_response=False)
            if self._strict_ovis_init_profile:
                ok_profile, _ = yield from self.current_profile_steps(axis_i)
                if not ok_profile:
                    return self._fail(-4)
                # Keep the final current readback separate from the first ASTAT.
                yield 0.0
            ok = self._controller.motor_init(axis_i)
            if not ok:
                return self._fail(-4)
            if self._strict_ovis_init_profile and not (yield from self._wait_axis_ready(axis_i)):
                return self._fail(-4)
            return self._ok()
        except Exception:
            return self._fail(-2)

    def PS90_MotorOn(self, _control_unit, axis):
        try:
            self._ensure_connected()
            axis_i = self._to_int(axis)
            ok = self._controller.motor_on(axis_i)
            return self._ok() if ok else self._fail(-4)
        except Exception:
            return self._fail(-2)

    def PS90_MotorOff(self, _control_unit, axis):
        try:
            self._ensure_connected()
            axis_i = self._to_int(axis)
            ok = self._controller.motor_off(axis_i)
            return self._ok() if ok else self._fail(-4)
        except Exception:
            return self._fail(-2)

    def PS90_Stop(self, _control_unit, axis):
        try:
            # Never open a new session to stop a move on a lost one.
            self._controller.stop(self._to_int(axis))
            return self._ok()
        except Exception:
            return self._fail(-2)

    def PS90_SetLimitMinEx(self, _control_unit, axis, value):
        try:
            axis_i = self._to_int(axis)
            self._limits.setdefault(axis_i, {})["min"] = self._to_float(value)
            return self._ok()
        except Exception:
            return self._fail(-1)

    def PS90_SetLimitMaxEx(self, _control_unit, axis, value):
        try:
            axis_i = self._to_int(axis)
            self._limits.setdefault(axis_i, {})["max"] = self._to_float(value)
            return self._ok()
        except Exception:
            return self._fail(-1)

    def PS90_SetPositionEx(self, _control_unit, axis, pos):
        try:
            self._ensure_connected()
            axis_i = self._to_int(axis)
            pos_mm = self._to_float(pos)
            counts = self._mm_to_counts(axis_i, pos_mm)
            self._controller.set_position(axis_i, counts)
            return self._ok()
        except Exception:
            return self._fail(-2)

    def PS90_SetPosMode(self, *_args):
        return self._ok()

    def PS90_SetPosFEx(self, _control_unit, axis, value):
        try:
            self._ensure_connected()
            axis_i = self._to_int(axis)
            speed_mm_s = self._to_float(value)
            axis_scale = self._velocity_scale_for_axis(axis_i)
            # On the tested PS90 TCP firmware, PVEL behaves as if values are
            # expected in ~1/16 increments/s units. Keep the factor configurable.
            speed_counts = max(
                1,
                int(
                    round(
                        abs(
                            self._mm_to_counts(axis_i, speed_mm_s)
                            * axis_scale
                        )
                    )
                ),
            )
            self._controller.set_velocity(axis_i, speed_counts)
            return self._ok()
        except Exception:
            return self._fail(-2)

    def PS90_SetStageAttributes(self, _control_unit, axis, pitch, inc_rev, gear_ratio):
        try:
            axis_i = self._to_int(axis)
            self._stage_attrs[axis_i] = (
                self._to_float(pitch),
                self._to_float(inc_rev),
                self._to_float(gear_ratio),
            )
            return self._ok()
        except Exception:
            return self._fail(-1)

    def PS90_SetTargetMode(self, _control_unit, axis, mode):
        try:
            self._ensure_connected()
            axis_i = self._to_int(axis)
            mode_i = self._to_int(mode)
            modes = self._target_modes
            self._controller.send_command(
                f"ABSOL{axis_i}={mode_i}", expect_response=False
            )
            modes[axis_i] = mode_i
            return self._ok()
        except Exception:
            return self._fail(-2)

    def PS90_SetTarget(self, _control_unit, axis, value):
        try:
            self._ensure_connected()
            axis_i = self._to_int(axis)
            target = self._to_int(value)
            targets = self._target_counts
            self._controller.set_target(axis_i, target)
            targets[axis_i] = target
            return self._ok()
        except Exception:
            return self._fail(-2)

    def PS90_SetTargetEx(self, _control_unit, axis, value):
        try:
            self._ensure_connected()
            axis_i = self._to_int(axis)
            targets = self._target_counts
            target_mm = self._to_float(value)
            counts = self._mm_to_counts(axis_i, target_mm)
            self._controller.set_target(axis_i, counts)
            targets[axis_i] = counts
            return self._ok()
        except Exception:
            return self._fail(-2)

    def PS90_SetDriveCurrent(self, *_args):
        try:
            self._ensure_connected()
            _control_unit, axis, value = _args[:3]
            axis_i = self._to_int(axis)
            pct = self._normalize_current_to_percent(axis_i, value)
            self._controller.send_command(f"DRICUR{axis_i}={pct}", expect_response=False)
            return self._ok()
        except Exception:
            return self._fail(-2)

    def PS90_SetHoldCurrent(self, *_args):
        try:
            self._ensure_connected()
            _control_unit, axis, value = _args[:3]
            axis_i = self._to_int(axis)
            pct = self._normalize_current_to_percent(axis_i, value)
            self._controller.send_command(f"HOLCUR{axis_i}={pct}", expect_response=False)
            return self._ok()
        except Exception:
            return self._fail(-2)
