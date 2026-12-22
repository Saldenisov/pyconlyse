"""DG645 readbacks and preview clock decisions. No device writes or Tango imports."""

from dataclasses import dataclass
import math


LIVE_TRIGGER_SOURCES = {"Internal": 0, "Ext. rising": 1, "Ext. falling": 2, "Standby": 5}
LIVE_TRIGGER_NAMES = {source: name for name, source in LIVE_TRIGGER_SOURCES.items()}
DG_CHANNELS = dict(zip("abcdefgh", range(2, 10)))


def output_state(generator, query, *, accelerator_sync, live, manual, alignment, resume_source):
    source = query(generator, "TSRC?")
    if accelerator_sync and source != 0:
        supported = source in LIVE_TRIGGER_NAMES
        rate = 5
    else:
        rate = query(generator, "TRAT?")
        if not math.isfinite(rate) or rate <= 0:
            raise RuntimeError("DG645 did not return a valid internal trigger rate")
        supported = source in (LIVE_TRIGGER_NAMES if live or manual else {0, 5})
    burst = query(generator, "BURM?")
    if burst not in {0, 1}:
        raise RuntimeError("DG645 Burst readback is unavailable")
    if burst and source in {1, 2, 5}:
        rate = 10
    elif alignment and source != 0:
        rate = 5
    return {"enabled": source != 5 if supported else None, "rate_hz": rate,
            "trigger_source": LIVE_TRIGGER_NAMES.get(source), "burst_enabled": bool(burst),
            "selected_trigger_source": LIVE_TRIGGER_NAMES.get(source if source != 5 else resume_source)}


def delay_strings(generator):
    """Keep both the reference channel and exact SCPI text in recording metadata."""
    return {name: generator.command_inout("scpi_query", f"DLAY? {channel}").strip()
            for name, channel in DG_CHANNELS.items()}


def timing_values(generator, query, *, verified_delays=None, source=None, rate=None, burst=None):
    """Read only fields not already verified during preparation."""
    verified_delays = verified_delays or {}
    delays = {f"delay_{name}": (verified_delays[channel] if channel in verified_delays else
                               float(generator.command_inout("scpi_query", f"DLAY? {channel}").split(",")[1]))
              for name, channel in DG_CHANNELS.items()}
    source = int(query(generator, "TSRC?")) if source is None else source
    rate = query(generator, "TRAT?") if rate is None else rate
    burst = query(generator, "BURM?") if burst is None else burst
    return {**delays, "delay_repetition_rate": rate,
            "delay_trigger_mode": LIVE_TRIGGER_NAMES.get(source, f"Source {source}"),
            "dg_output": "Standby" if source == 5 else "On", "delay_burst_mode": "On" if burst else "Off"}


def needs_preview_burst(rate, source, *, resume_source, dark_checkout):
    external = resume_source if source == 5 else source
    return not dark_checkout and rate == 10 and external in {1, 2}


@dataclass(frozen=True)
class PreviewClock:
    external_running: bool
    retain_external: bool
    settle: bool


def preview_clock(source, actual_source, *, accelerator_sync, burst, previous_burst, first_frame):
    # A running external burst needs a known first CCD frame before it can be reused.
    external = accelerator_sync and actual_source == source and source in {1, 2}
    anchored = previous_burst and first_frame is not None
    retain = external and (not burst or anchored)
    return PreviewClock(external, retain, not retain and actual_source != 5)
