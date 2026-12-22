from datetime import datetime, timedelta, timezone

from DeviceServers.control.vd2_lamp_gate import status_monitor
from scripts.vd2_simmer_watch import Transitions


def test_simmer_monitor_periodic_status_only(monkeypatch):
    clock = [0.]
    monkeypatch.setattr(status_monitor, 'monotonic', lambda: clock[0])
    monitor = status_monitor.EthernetLampMonitor(None)
    writes = []

    class Channel:
        def write(self, payload):
            writes.append((clock[0], payload))

        def read_until(self, size, allow_timeout):
            clock[0] += .25
            if clock[0] == .25:
                return b'VD2-LAMP/1 EVENT 1 0\r\n'
            if clock[0] == 3.25:
                return b'VD2-LAMP/1 EVENT 0 0\r\n'
            if clock[0] >= 6.25:
                monitor._stop.set()
            return None

    monitor._listen(Channel())
    assert writes == [(t, b'VD2-LAMP/1 STATUS\n') for t in (2., 4., 6.)]
    assert monitor.edges()['d2_falls'] == 1


def test_missing_or_stale_sample_is_unknown_and_repeats_are_not_logged():
    history = Transitions()
    now = datetime.now(timezone.utc)
    high = dict(connected=True, input_d2=True, observed_at=now.isoformat(), relay_requested=False)
    low = dict(high, input_d2=False)
    assert 'START -> HIGH' in history.update(high, now)[0]
    assert history.update(high, now) == []
    assert 'HIGH -> LOW' in history.update(low, now)[0]
    assert 'LOW -> HIGH' in history.update(high, now)[0]
    assert 'HIGH -> UNKNOWN' in history.update(high, now + timedelta(seconds=16))[0]
    assert 'UNKNOWN -> LOW' in history.update(low, now)[0]
    assert 'LOW -> UNKNOWN' in history.update({}, now)[0]
    assert history.update({}, now) == []


def test_web_catches_drop_between_polls_even_after_immediate_recovery():
    history = Transitions()
    now = datetime.now(timezone.utc)
    high = dict(connected=True, input_d2=True, observed_at=now.isoformat(), relay_requested=False)
    history.update(high, now)
    updated = dict(high, last_d2_fall=now.isoformat(), d2_falls=1)
    assert 'Web recorded D2 HIGH -> LOW' in history.update(updated, now)[0]
    assert history.update(updated, now) == []



def test_a0_frame_records_min_max_loss_without_d2_transition():
    monitor = status_monitor.EthernetLampMonitor(None)
    frames = iter([b'VD2-LAMP/1 EVENT 1 0 A0 524 521 526 1\r\n',
                   b'VD2-LAMP/1 EVENT 0 0 A0 10 5 526 1\r\n'])

    class Channel:
        def read_until(self, size, allow_timeout):
            frame = next(frames)
            if b'A0 10 ' in frame:
                monitor._stop.set()
            return frame

    monitor._listen(Channel())
    edges = monitor.edges()
    assert edges['a0_falls'] == 1 and edges['last_a0_fall']
    assert edges['a0_in_range'] is False
    assert edges['a0_min_adc'] == 5 and edges['a0_max_adc'] == 526
    assert 'last_d2_fall' not in edges
    now = datetime.now(timezone.utc)
    messages = Transitions().update(dict(edges, connected=True, observed_at=now.isoformat()), now)
    assert 'A0 out of range' in messages[0]
    assert 'ADC now/min/max=10/5/526' in messages[1]


def test_a0_rejects_bad_range_or_unconfigured_permit():
    import pytest
    for data in [b'0 0 A0 524 525 530 1', b'0 0 A0 10 0 1024 1',
                 b'1 1 A0 524 522 528 0', b'0 1 A0 524 522 528 0']:
        class Channel:
            def read_until(self, size, allow_timeout):
                return b'VD2-LAMP/1 STATUS ' + data + b'\r\n'
        with pytest.raises(status_monitor.LampGateTransportError):
            status_monitor.EthernetLampMonitor(None)._listen(Channel())
