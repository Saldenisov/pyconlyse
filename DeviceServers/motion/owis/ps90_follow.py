"""Position evidence for a PS90 follow timer. No polling or motor commands."""

from contextlib import contextmanager
from dataclasses import dataclass, field
from threading import Thread
from typing import Optional


@dataclass
class PositionWindow:
    """Compare fresh readbacks at most once per timer interval."""

    stable: int = 0
    baseline: Optional[float] = None
    latest: Optional[float] = None
    max_change: Optional[float] = None

    def reset(self):
        self.stable = 0
        self.baseline = self.latest = self.max_change = None

    def observe(self, position: float):
        if self.baseline is None:
            self.baseline = position
        else:
            # A return to the last tick's position cannot conceal movement
            # observed in between. More viewers must not speed up the timer.
            previous = self.baseline if self.latest is None else self.latest
            self.max_change = max(
                self.max_change or 0.0,
                abs(position - previous),
                abs(position - self.baseline),
            )
        self.latest = position

    def advance(self, eps: float) -> int:
        if self.latest is None:
            self.reset()
        else:
            if self.max_change is not None and self.max_change <= eps:
                self.stable += 1
            else:
                self.stable = 0
            self.baseline = self.latest
            self.latest = self.max_change = None
        return self.stable


@dataclass
class Follow:
    worker: Thread
    operation_id: Optional[int]
    parameters: dict
    transport: object
    # DLL power status cannot identify motion. For TCP keep the last
    # observed ASTAT separately from whether a fresh R arrived this tick.
    tcp_ready: Optional[bool] = None
    window: PositionWindow = field(default_factory=PositionWindow)
    pending: int = 0
    ready: bool = False
    overlapping: bool = False


def retire_followers(device):
    # Replacing the map also invalidates a move still inside go_target.
    with device._get_lifecycle_lock():
        device.follow = {}


@dataclass
class _AxisUpdate:
    superseded: bool = False
    valid: bool = False
    position: Optional[float] = None


@contextmanager
def track_axis_update(device, axis):
    """Only credit reads started and completed under the same move."""
    with device._get_lifecycle_lock():
        owner = getattr(device, "follow", {}).get(axis)
        if owner is not None:
            owner.pending += 1
            owner.overlapping = owner.pending > 1
    if owner is None:
        yield None
        return
    sample = _AxisUpdate()
    try:
        # Direct reads must not block stop_axis behind vendor I/O.
        yield sample
    finally:
        with device._get_lifecycle_lock():
            owner.pending -= 1
            if sample.superseded and device.follow.get(axis) is owner:
                device.follow.pop(axis)
            elif not sample.valid or owner.overlapping:
                owner.window.reset()
                owner.ready = False
                if owner.tcp_ready is not None:
                    owner.tcp_ready = False
            elif sample.position is None:
                owner.ready = True
                if owner.tcp_ready is not None:
                    owner.tcp_ready = True
            elif owner.tcp_ready is not False:
                owner.window.observe(sample.position)
