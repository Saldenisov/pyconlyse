"""Local sweep-specific DG645 delays for the VD2 Tango coordinator."""

from contextlib import closing
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from graphlib import TopologicalSorter
import json
from pathlib import Path
import sqlite3

from .vd2_timing import recall9_snapshot, timing_for_range


CHANNELS = tuple(range(2, 10))
DELAY_TOLERANCE_S = Decimal("5e-12")
CREATE_TIMING_TABLE = """
    CREATE TABLE IF NOT EXISTS sweep_timing (
        time_range TEXT PRIMARY KEY, delays TEXT NOT NULL, saved_at TEXT NOT NULL
    )
"""


def _parse_delay(raw):
    try:
        reference, value = raw.split(",")
        reference = int(reference)
        delay = Decimal(value)
        if 0 <= reference <= 9 and delay.is_finite() and 0 <= delay <= 2000:
            return reference, delay
    except (AttributeError, ValueError, InvalidOperation):
        pass
    raise ValueError(f"Invalid DG645 delay: {raw!r}")


def _delay_settings(values):
    if set(values) != {str(channel) for channel in CHANNELS}:
        raise ValueError("A VD2 timing profile requires DG645 channels A–H")
    settings = {channel: _parse_delay(values[str(channel)]) for channel in CHANNELS}
    if any(settings[channel][0] != 0 for channel in (2, 6)):
        raise ValueError("VD2 channels A and E must reference T0")
    order = tuple(TopologicalSorter({channel: (reference,) if reference in settings else ()
                                     for channel, (reference, _) in settings.items()}).static_order())
    return {channel: settings[channel] for channel in order}


def read_delays(generator):
    return {str(channel): generator.command_inout("scpi_query", f"DLAY? {channel}").strip()
            for channel in CHANNELS}


def default_delays(profile):
    defaults = recall9_snapshot()
    delays = {str(channel): defaults[f"DLAY?{channel}"] for channel in CHANNELS}
    delays["6"] = f"0,{profile.delay_e_ms / 1000:f}"
    if profile.time_range == "1 us":
        # Read back on the installed VD2 DG645 at 1 µs on 2026-12-03.
        delays["2"] = "0,0.0021887"
    return delays


def _matches(expected, actual):
    return expected[0] == actual[0] and abs(expected[1] - actual[1]) <= DELAY_TOLERANCE_S


def apply_delays(generator, values):
    expected = _delay_settings(values)
    previous = {int(channel): _parse_delay(raw) for channel, raw in read_delays(generator).items()}
    for channel, setting in expected.items():
        if not _matches(setting, previous[channel]):
            reference, delay = setting
            generator.command_inout("scpi_write", f"DLAY {channel},{reference},{delay:f}")
    if float(generator.command_inout("scpi_query", "*OPC?")) != 1:
        raise RuntimeError("DG645 did not confirm sweep timing completion")
    actual = _delay_settings(read_delays(generator))
    for channel in CHANNELS:
        if not _matches(expected[channel], actual[channel]):
            raise RuntimeError(f"DG645 delay {'ABCDEFGH'[channel - 2]} did not verify")
    return {channel: float(delay) for channel, (_, delay) in actual.items()}


class Vd2TimingStore:
    def __init__(self, path):
        self.path = Path(path)

    def _connect(self):
        return sqlite3.connect(str(self.path), timeout=5)

    def load(self, time_range):
        time_range = timing_for_range(time_range).time_range
        if not self.path.exists():
            return None
        with closing(self._connect()) as db:
            db.execute(CREATE_TIMING_TABLE)
            row = db.execute(
                "SELECT delays, saved_at FROM sweep_timing WHERE time_range = ?", (time_range,)
            ).fetchone()
        if row is None:
            return None
        delays = json.loads(row[0])
        _delay_settings(delays)
        return delays, row[1]

    def save(self, time_range, delays):
        time_range = timing_for_range(time_range).time_range
        _delay_settings(delays)
        saved_at = datetime.now(timezone.utc).isoformat()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as db, db:
            db.execute(CREATE_TIMING_TABLE)
            db.execute("""
                INSERT INTO sweep_timing VALUES (?, ?, ?)
                ON CONFLICT(time_range) DO UPDATE SET delays=excluded.delays, saved_at=excluded.saved_at
            """, (time_range, json.dumps(delays), saved_at))
        return saved_at
