"""Observe the local VD2 status stream via Web or the read-only Arduino monitor.

The log contains transitions, not a row per poll. A missing reading is not LOW.
Run with --stop to request shutdown of the local watcher.
"""
from datetime import datetime, timezone
from http.client import HTTPConnection
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import sys
import time

FOLDER = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "Pyconlyse" / "logs"
LOG = FOLDER / "vd2-simmer.log"
STOP = FOLDER / "vd2-simmer.stop"
INTERVAL = 2.0


def read_status():
    connection = HTTPConnection("127.0.0.1", 5000, timeout=3)
    try:
        # Never pass refresh=1. Older Web versions can fall back to the control channel.
        connection.request("GET", "/api/pump-probe-vd2/arduino/status")
        reply = connection.getresponse()
        if reply.status != 200:
            return {"error": "Web HTTP %d" % reply.status}
        data = json.loads(reply.read(16384))
        if not isinstance(data, dict) or data.get("success") is not True:
            return {"error": "Invalid Web status"}
        return data
    finally:
        connection.close()


def observation(status, now):
    analog = status.get("simmer_input") == "A0"
    if not status.get("connected") or (not analog and type(status.get("input_d2")) is not bool):
        return ("UNKNOWN", None, status.get("error") or "No Arduino status")
    try:
        age = (now - datetime.fromisoformat(status["observed_at"])).total_seconds()
    except (KeyError, TypeError, ValueError):
        return ("UNKNOWN", None, "No reading timestamp")
    if age < -2 or age > 15:
        return ("UNKNOWN", None, "Stale reading")
    if analog:
        state = "A0 MONITOR ONLY"
        if status.get("a0_window_configured"):
            state = "A0 IN RANGE" if status.get("a0_in_range") else "A0 OUT OF RANGE"
        return (state, status.get("relay_requested"), None)
    return ("HIGH" if status["input_d2"] else "LOW", status.get("relay_requested"), None)


class Transitions:
    def __init__(self):
        self.previous = None
        self.last_fall = None
        self.diagnostic_code = None

    def update(self, status, now):
        current = observation(status, now)
        analog = status.get("simmer_input") == "A0"
        fall = status.get("last_a0_fall" if analog else "last_d2_fall")
        messages = []
        if fall and fall != self.last_fall:
            event = "A0 out of range" if analog else "D2 HIGH -> LOW"
            count = status.get("a0_falls" if analog else "d2_falls")
            messages.append(f"Web recorded {event} at {fall} (count {count})")
            self.last_fall = fall
        # 20 ADC counts (~0.10 V nominal) suppress duplicate diagnostic log lines.
        # This is not a threshold for relays. This program never controls them.
        if current[0] == "A0 MONITOR ONLY":
            code = status.get("a0_adc")
            if type(code) is int:
                if self.diagnostic_code is None:
                    self.diagnostic_code = code
                elif abs(code - self.diagnostic_code) >= 20:
                    messages.append(f"A0 diagnostic ADC {self.diagnostic_code} -> {code} | "
                                    f"min/max={status.get('a0_min_adc')}/{status.get('a0_max_adc')}")
                    self.diagnostic_code = code
        else:
            self.diagnostic_code = None
        if current != self.previous:
            level, permit, error = current
            previous = self.previous[0] if self.previous else "START"
            if error:
                message = f"{previous} -> UNKNOWN | {error}"
            else:
                message = f"{previous} -> {level} | relay permit={permit} | observed={status['observed_at']}"
            if analog and not error:
                message += " | ADC now/min/max={}/{}/{}".format(
                    status.get("a0_adc"), status.get("a0_min_adc"), status.get("a0_max_adc"))
            messages.append(message)
            self.previous = current
        return messages


def direct_monitor():
    # Bridge the pre-A0 Web process only. The new server owns the socket after restart.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from DeviceServers.control.vd2_lamp_gate.ethernet_gate import EthernetLampGate
    from DeviceServers.control.vd2_lamp_gate.status_monitor import EthernetLampMonitor
    return EthernetLampMonitor(EthernetLampGate("10.20.30.48", FOLDER.parent / "vd2-lamp-gate.key"))


def watch(legacy_pid=None):
    import msvcrt
    FOLDER.mkdir(parents=True, exist_ok=True)
    with (FOLDER / "vd2-simmer.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            return
        STOP.unlink(missing_ok=True)
        logger = logging.getLogger("vd2.simmer")
        logger.setLevel(logging.INFO)
        handler = RotatingFileHandler(LOG, maxBytes=256*1024, backupCount=2, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s | %(message)s"))
        logger.addHandler(handler)
        history = Transitions()
        monitor = None
        if legacy_pid:
            import psutil
            legacy = psutil.Process(legacy_pid)
            if legacy.cmdline()[-1] != "start_local.py":
                raise RuntimeError("Unexpected Web process")
            monitor = direct_monitor()
        logger.info("Started, PID %d | %s every 2 s | local time", os.getpid(),
                    "Arduino monitor 8649" if monitor else "Web status")
        try:
            while not STOP.exists():
                try:
                    if monitor is not None and not legacy.is_running():
                        monitor.close()
                        monitor = None
                        logger.info("Web restarted, returning monitor socket to Web")
                    if monitor is None:
                        status = read_status()
                    else:
                        state, stamp = monitor.status()
                        status = {**monitor.edges(), "observed_at": stamp, "connected":state is not None,
                                  "relay_requested": state.relay_requested if state else None}
                        if state and "simmer_input" not in status:
                            status["input_d2"] = state.glow_present
                except Exception as exc:
                    status = {"error": "Web unavailable: "+type(exc).__name__}
                for message in history.update(status, datetime.now(timezone.utc)):
                    logger.info(message)
                time.sleep(INTERVAL)
        finally:
            if monitor is not None:
                monitor.close()
            logger.info("Stopped")
            handler.close()
            STOP.unlink(missing_ok=True)


if __name__ == "__main__":
    if sys.argv[1:] == ["--stop"]:
        FOLDER.mkdir(parents=True, exist_ok=True)
        STOP.touch()
    elif len(sys.argv) == 3 and sys.argv[1] == "--monitor-until-web-exit":
        watch(int(sys.argv[2]))
    elif len(sys.argv) == 1:
        watch()
    else:
        raise SystemExit("Use vd2_simmer_watch.py [--stop]")
