"""
OWIS PS90 Controller - Direct TCP/IP Communication (No DLL required)

This module provides direct Ethernet communication with OWIS PS90 controllers
via raw TCP socket on port 8777. No USB connection or ps90.dll required.

The PS90 accepts ASCII commands terminated with CR (\\r).
Commands are automatically converted to uppercase by the controller.

Example:
    controller = OwisPS90TCP(ip="10.20.30.134")
    controller.connect()
    print(controller.get_version())
    controller.motor_init(axis=1)
    controller.move_to(axis=1, position=10.0)
    controller.disconnect()
"""
import logging
import socket
import time
from contextlib import nullcontext
from functools import wraps
from math import isfinite
from threading import Lock
from typing import Callable, Optional


_log = logging.getLogger(__name__)
_STOP_COMMANDS = frozenset(f"STOP{axis}" for axis in range(1, 10))


class DispatchCancelled(Exception):
    """A guard or deadline prevented a command before any bytes were sent."""


def _serialized(function):
    @wraps(function)
    def exchange(self, *args, **kwargs):
        deadline = kwargs.get("deadline")
        if deadline is None:
            with self.exchange_lock:
                return function(self, *args, **kwargs)
        if self._replies is None:
            raise ValueError("A PS90 query deadline requires framed transport")
        left = self._replies.time_left(deadline)
        if not left or not self.exchange_lock.acquire(timeout=left):
            raise socket.timeout("PS90 exchange lock deadline expired")
        try:
            return function(self, *args, **kwargs)
        finally:
            self.exchange_lock.release()
    return exchange


class OwisPS90TCP:
    """Direct TCP/IP interface to OWIS PS90 controller on port 8777."""
    
    DEFAULT_PORT = 8777
    DEFAULT_TIMEOUT = 5.0
    COMMAND_DELAY = 0.02  # Delay between commands (SDK uses 0.01-0.05s)
    
    def __init__(
        self, ip: str, port: int = DEFAULT_PORT, timeout: float = DEFAULT_TIMEOUT,
        *, framed: bool = False,
    ):
        """
        Initialize connection parameters.
        
        Args:
            ip: IP address of the controller (e.g., "10.20.30.134")
            port: TCP port (default: 8777)
            timeout: Socket timeout in seconds
            framed: Use the Tango line protocol and quarantine ambiguous sessions.
        """
        self.ip = ip
        self.port = port
        self.timeout = timeout
        self.command_delay = float(self.COMMAND_DELAY)
        # Shared Tango clients opt in. Standalone callers keep their own policy.
        self._replies = None
        if framed:
            from DeviceServers.motion.owis.ps90_stream import ReplyStream
            self._replies = ReplyStream()
        self.exchange_lock = Lock() if framed else nullcontext()
        self._socket: Optional[socket.socket] = None
        
    @property
    def connected(self) -> bool:
        return self._socket is not None
    
    @property
    def synchronized(self) -> bool:
        return self._replies is None or self._replies.synchronized

    @_serialized
    def connect(self) -> bool:
        """
        Connect to the controller.
        
        Returns:
            True if connection successful
        """
        if self.connected:
            return self.synchronized

        sock = None
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(self.timeout)
            sock.connect((self.ip, self.port))
            if self._replies is not None:
                self._replies = type(self._replies)()
            self._socket = sock
            print(f"Connected to OWIS PS90 at {self.ip}:{self.port}")
            return True
        except Exception as e:
            if sock is not None:
                sock.close()
            self._socket = None
            print(f"Connection failed: {e}")
            return False
    
    @_serialized
    def disconnect(self):
        """Disconnect from the controller."""
        if self._socket:
            try:
                self._socket.close()
            except:
                pass
            self._socket = None
            print("Disconnected.")

    def _drain_socket(self, max_reads: int = 8):
        """Only optional action acknowledgements may precede a framed query."""
        if not self.connected:
            return
        sock = self._socket
        prev_timeout = sock.gettimeout()
        try:
            sock.setblocking(False)
            for _ in range(max_reads):
                try:
                    chunk = sock.recv(4096)
                except (BlockingIOError, InterruptedError, socket.timeout):
                    break
                except OSError:
                    if self._replies is not None:
                        raise
                    break
                if self._replies is not None:
                    self._replies.feed(chunk, waiting=False)
                if not chunk:
                    break
        finally:
            sock.settimeout(prev_timeout)
    
    @_serialized
    def send_command(
        self, command: str, expect_response: bool = True, *,
        before_dispatch: Optional[Callable[[], bool]] = None,
        deadline: Optional[float] = None,
    ) -> str:
        """
        Send ASCII command and receive response.
        
        Args:
            command: Command string (CR will be appended)
            expect_response: Whether to wait for response
            before_dispatch: Lock-free permission check inside the exchange lock
            deadline: Absolute monotonic deadline for a framed query
            
        Returns:
            Response string (stripped of whitespace)
        """
        if not self.connected:
            raise RuntimeError("Not connected. Call connect() first.")
            
        if self._replies is None:
            return self._exchange(command, expect_response, before_dispatch)
        if "\r" in command or "\n" in command:
            raise ValueError("Only one PS90 command per exchange")
        if not self.synchronized:
            # Late replies carry no query id. Never pair them with a new read.
            # Retain exactly this socket for an attempted stop, without a query.
            if not expect_response and command in _STOP_COMMANDS:
                self._socket.sendall((command + "\r").encode("ascii"))
                return ""
            raise ConnectionError("PS90 stream lost synchronization, reconnect required")
        started = time.monotonic()
        try:
            reply = self._exchange(command, expect_response, before_dispatch, deadline)
        except OSError as error:
            self._replies.synchronized = False
            _log.warning(
                "PS90 %s:%s %s failed after %.1f ms (%s). Reconnect required.",
                self.ip, self.port, command.partition("=")[0],
                (time.monotonic() - started) * 1000, error,
            )
            raise
        if _log.isEnabledFor(logging.DEBUG):
            _log.debug(
                "PS90 %s:%s %s %s %.1f ms", self.ip, self.port,
                command.partition("=")[0], "reply" if expect_response else "write",
                (time.monotonic() - started) * 1000,
            )
        return reply

    def _exchange(self, command, expect_response, before_dispatch, deadline=None):
        # Consume pending action acknowledgements before sending the query.
        if expect_response:
            self._drain_socket()

        # Send command with CR terminator
        cmd_bytes = (command + "\r").encode("ascii")
        if before_dispatch is not None:
            try:
                allowed = before_dispatch()
            except Exception as error:
                raise DispatchCancelled("Dispatch guard failed") from error
            if not allowed:
                raise DispatchCancelled("Dispatch cancelled")
        delay = self.command_delay
        if deadline is None:
            self._socket.sendall(cmd_bytes)
        else:
            left = self._replies.time_left(deadline)
            if left <= delay:
                # The query has not gone out. No untagged reply can be pending.
                raise DispatchCancelled("PS90 query deadline exhausted")
            self._socket.settimeout(min(self.timeout, left))
            try:
                self._socket.sendall(cmd_bytes)
            finally:
                self._socket.settimeout(self.timeout)
            delay = min(delay, self._replies.time_left(deadline))

        if delay > 0:
            time.sleep(delay)
        
        if not expect_response:
            if self._replies is not None:
                self._replies.action_sent()
            self._drain_socket()
            return ""
            
        if self._replies is not None:
            return self._replies.read(self._socket, self.timeout, deadline=deadline)

        # Legacy standalone callers expect a single receive and "" on timeout.
        try:
            response = self._socket.recv(1024).decode("ascii", errors="replace")
            return response.strip()
        except socket.timeout:
            return ""
    
    def query(self, command: str, *, deadline: Optional[float] = None) -> str:
        """Send query command and return response."""
        return self.send_command(command, expect_response=True, deadline=deadline)
    
    # ==================== System Commands ====================
    
    def get_serial_number(self) -> str:
        """Get controller serial number."""
        return self.query("?SERNUM")
    
    def get_version(self) -> str:
        """Get firmware version."""
        return self.query("?VERSION")
    
    def get_error(self) -> int:
        """Get error code (0 = no error)."""
        resp = self.query("?ERR")
        try:
            return int(resp)
        except:
            return -1
    
    def clear_error(self):
        """Clear error state."""
        self.send_command("CLERR", expect_response=False)
    
    # ==================== Axis Commands ====================
    
    def motor_init(self, axis: int) -> bool:
        """
        Initialize axis motor.

        Args:
            axis: Axis number (1-9)
        """
        self.send_command(f"INIT{axis}", expect_response=False)
        return True
    
    def motor_on(self, axis: int) -> bool:
        """Switch axis motor on."""
        self.send_command(f"MON{axis}", expect_response=False)
        return True
    
    def motor_off(self, axis: int) -> bool:
        """Switch axis motor off."""
        self.send_command(f"MOFF{axis}", expect_response=False)
        return True
    
    def get_axis_state(self, axis: int) -> int:
        """
        Get axis state.
        
        Returns:
            0: not active, 1: not initialized, 2: off, 3: on
        """
        resp = self.query(f"?AXIS{axis}")
        try:
            return int(resp)
        except:
            return -1
    
    def get_position(
        self, axis: int, *, strict: bool = False, deadline: Optional[float] = None,
    ) -> float:
        """Get increments. Strict readback distinguishes lost telemetry from zero."""
        return self._read_counts(f"?CNT{axis}", axis, strict, deadline)

    def _read_counts(
        self, command: str, axis: int, strict: bool, deadline: Optional[float] = None,
    ) -> float:
        resp = self.query(command) if deadline is None else self.query(command, deadline=deadline)
        if strict:
            if "_" in resp:  # Python numeric separators are not PS90 wire syntax.
                raise ValueError(f"Malformed count for axis {axis}")
            value = float(resp)
            if not isfinite(value):
                raise ValueError(f"Nonfinite count for axis {axis}")
            return value
        try:
            return float(resp)
        except:
            return 0.0
    
    def set_position(self, axis: int, position: int):
        """Set position counter value."""
        self.send_command(f"CNT{axis}={position}", expect_response=False)
    
    def get_target(self, axis: int, *, strict: bool = False) -> float:
        """Get target position."""
        return self._read_counts(f"?PSET{axis}", axis, strict)
    
    def set_target(self, axis: int, position: float):
        """Set target position."""
        self.send_command(f"PSET{axis}={int(position)}", expect_response=False)
    
    def set_target_mode(self, axis: int, absolute: bool = True):
        """
        Set target mode.
        
        Args:
            axis: Axis number (1-9)
            absolute: True for absolute, False for relative
        """
        mode = 1 if absolute else 0
        self.send_command(f"ABSOL{axis}={mode}", expect_response=False)
    
    def go_target(
        self, axis: int, *, before_dispatch: Optional[Callable[[], bool]] = None,
    ) -> bool:
        """Start movement to target.

        Some PS90 TCP firmware variants execute PGO without sending a reply.
        Using fire-and-forget avoids waiting for full socket timeout per move.
        """
        if before_dispatch is None:
            self.send_command(f"PGO{axis}", expect_response=False)
        else:
            self.send_command(f"PGO{axis}", expect_response=False, before_dispatch=before_dispatch)
        return True
    
    def stop(self, axis: int):
        """Stop axis movement."""
        self.send_command(f"STOP{axis}", expect_response=False)
    
    def is_moving(self, axis: int) -> bool:
        """Check if axis is moving.

        Primary path uses ?ASTAT because some firmware variants do not answer
        ?MPTSx and cause long socket timeouts.
        """
        # Preferred: parse axis character from global ASTAT string.
        # Observed mapping: 'T' => moving/transition, 'R' => ready.
        try:
            astat = (self.query("?ASTAT") or "").strip()
            idx = int(axis) - 1
            if idx >= 0 and idx < len(astat):
                return astat[idx].upper() == "T"
        except Exception:
            pass

        # Fallback for controllers that support MPTS.
        resp = self.query(f"?MPTS{axis}")
        try:
            return int(resp) > 0
        except Exception:
            return False
    
    def go_reference(self, axis: int, mode: int = 4):
        """Start reference run (homing)."""
        self.send_command(f"REF{axis}={mode}", expect_response=False)
    
    # ==================== Velocity/Acceleration ====================
    
    def set_velocity(self, axis: int, velocity: int):
        """Set positioning velocity in Hz."""
        self.send_command(f"PVEL{axis}={velocity}", expect_response=False)
    
    def get_velocity(self, axis: int) -> int:
        """Get positioning velocity in Hz."""
        resp = self.query(f"?PVEL{axis}")
        try:
            return int(resp)
        except:
            return 0
    
    def set_acceleration(self, axis: int, accel: int):
        """Set acceleration."""
        self.send_command(f"ACC{axis}={accel}", expect_response=False)
    
    # ==================== High-Level Methods ====================
    
    def move_to(self, axis: int, position: float, wait: bool = False) -> bool:
        """
        Move axis to position.
        
        Args:
            axis: Axis number (1-9)
            position: Target position
            wait: If True, block until movement completes
        """
        self.set_target_mode(axis, absolute=True)
        self.set_target(axis, position)
        success = self.go_target(axis)
        
        if wait and success:
            while self.is_moving(axis):
                time.sleep(0.1)
                
        return success
    
    def move_relative(self, axis: int, distance: float, wait: bool = False) -> bool:
        """
        Move axis by relative distance.
        
        Args:
            axis: Axis number (1-9)
            distance: Distance to move (+ or -)
            wait: If True, block until movement completes
        """
        self.set_target_mode(axis, absolute=False)
        self.set_target(axis, distance)
        success = self.go_target(axis)
        
        if wait and success:
            while self.is_moving(axis):
                time.sleep(0.1)
                
        return success
    
    def __enter__(self):
        self.connect()
        return self
    
    def __exit__(self, exc_type, exc_val, exc_tb):
        self.disconnect()


# Example usage
if __name__ == "__main__":
    # Connect to controller at 10.20.30.134:8777 (direct Ethernet, no USB)
    with OwisPS90TCP(ip="10.20.30.134") as ctrl:
        print(f"\nSerial: {ctrl.get_serial_number()}")
        print(f"Firmware: {ctrl.get_version()}")
        print(f"Error: {ctrl.get_error()}")
        
        for axis in range(1, 5):
            state = ctrl.get_axis_state(axis)
            pos = ctrl.get_position(axis)
            state_names = {0: "not active", 1: "not initialized", 2: "off", 3: "on", -1: "error"}
            print(f"Axis {axis}: state={state_names.get(state, state)}, position={pos}")
