"""One camera read worker per web process; bounded latest-frame fan-out.

No device writes or image archive. Slow browsers never build a frame backlog.
The source is the fixed Everest telemetry DS, not XP or a camera directly.
"""
import base64
from collections import deque
from contextlib import contextmanager, ExitStack, nullcontext
import copy
from functools import lru_cache
import json
import math
import threading
import time
import zlib

from PIL import Image


def _half_frame(width, height, data):
    """Share one full-field reduction across the browser views of a frame."""
    size = ((width + 1) // 2, (height + 1) // 2)
    image = Image.frombytes('L', (width, height), base64.b64decode(data, validate=True))
    pixels = image.resize(size, Image.Resampling.BOX).tobytes()
    return size[0], size[1], base64.b64encode(pixels).decode('ascii')


def video_preview(value, *, reduce_frame=_half_frame):
    """Replace only the serialized pixels; keep the raw geometry for diagnostics."""
    frame = value.get('frame')
    if not value.get('available') or not frame:
        return value
    frame = dict(frame)
    width, height, data = reduce_frame(frame['width'], frame['height'], frame.pop('data'))
    frame['preview'] = dict(width=width, height=height, data=data)
    return dict(value, frame=frame)


def _encode_event(event, snapshot):
    """Consume a private snapshot before the stream can suspend on a slow client."""
    data = json.dumps(snapshot, allow_nan=False, separators=(',', ':'))
    snapshot.clear()
    return ('event: ' + event + '\ndata: ' + data + '\n\n').encode()


def camera_identity(value):
    frame = value.get('frame') or {}
    if not frame:
        return None
    return (frame.get('source_session_id') or value.get('session_id'),
            frame.get('capture_session_id'), frame.get('sequence'), frame.get('channel'))


def unavailable(reason='Camera source unavailable'):
    return dict(schema_version=1, owner='supervision', available=False, stale=True,
                frame=None, age_seconds=None, hardware_acknowledged=False, error=reason)


class CameraFrameBroker:
    def __init__(self, read_frame, read_channels, *, fps=25., clock=time.perf_counter,
                 max_channels=8, max_subscribers=16, monitor_all=False, frame_events=None):
        if fps not in (25., 12.5):
            raise ValueError('Camera display rate must be 25 or 12.5 Hz')
        self.read_frame, self.read_channels, self.fps, self.clock = read_frame, read_channels, fps, clock
        self.max_channels, self.max_subscribers = max_channels, max_subscribers
        self.monitor_all = monitor_all
        self.condition = threading.Condition()
        self.entries, self.demand, self.subscribers = {}, {}, {}
        self.metadata = dict(schema_version=1, owner='supervision', channel_ids=[], channels={}, selected_channel=None)
        self.metadata_at = None
        self.metadata_attempt_at, self.metadata_error, self.metadata_demand_until = None, False, 0.
        self.decorate = None
        self.frame_events = frame_events
        self.pending_events = deque(maxlen=8)
        # Unscoped preview calls have no publication lifetime. Camera
        # streams cache reductions on the current publication instead.
        self._reduce_frame = lru_cache(maxsize=1)(_half_frame)
        self.event_reads = self.event_drops = self.event_errors = 0
        self.source_mode = 'tango_poll'
        self.stop = threading.Event()
        self.thread = None
        self.source_reads = self.source_errors = self.changed_frames = 0

    def start(self):
        with self.condition:
            if self.thread is None and not self.stop.is_set():
                self.thread = threading.Thread(target=self._run, name='supervision-camera-web', daemon=True)
                self.thread.start()

    def _touch(self, channel):
        if channel is not None and (type(channel) is not int or not 0 <= channel <= 4294967295):
            raise ValueError('Actual unsigned camera channel required')
        with self.condition:
            if self.stop.is_set():
                return
            if channel not in self.demand and len(self.demand) >= self.max_channels:
                expired = [key for key, until in self.demand.items()
                           if until < self.clock() and not self.subscribers.get(key)]
                for key in expired:
                    self.demand.pop(key, None)
                    self.entries.pop(key, None)
            if channel not in self.demand and len(self.demand) >= self.max_channels:
                raise ValueError('Camera view capacity reached')
            self.demand[channel] = self.clock() + 2.
            self.condition.notify_all()
        self.start()

    @contextmanager
    def subscribe(self, channel):
        with self.condition:
            if sum(self.subscribers.values()) >= self.max_subscribers:
                raise ValueError('Camera subscriber capacity reached')
            self.subscribers[channel] = self.subscribers.get(channel, 0) + 1
        try:
            self._touch(channel)
            yield
        finally:
            with self.condition:
                self.subscribers[channel] -= 1
                if not self.subscribers[channel]:
                    self.subscribers.pop(channel, None)

    def publish(self, channel, value):
        """Worker-only publication. No source or database I/O under cache lock."""
        stamp = self.clock()
        value = copy.deepcopy(value)
        identity = camera_identity(value)
        with self.condition:
            if self.stop.is_set():
                return
            if channel not in self.entries and len(self.entries) >= self.max_channels:
                victims = [key for key in self.entries if not self.subscribers.get(key)
                           and self.demand.get(key, 0) < stamp]
                if victims:
                    oldest = min(victims, key=lambda key: self.entries[key]['at'])
                    self.entries.pop(oldest)
                else:
                    raise ValueError('Camera cache capacity reached')
            prior = self.entries.get(channel)
            if prior and prior['identity'] == identity and identity is not None:
                prior_age = prior['value'].get('age_seconds')
                age = value.get('age_seconds')
                if type(prior_age) in (int, float) and type(age) in (int, float):
                    value['age_seconds'] = max(age, prior_age + max(0., stamp - prior['at']))
            version = (prior['version'] + 1 if prior else 1)
            changed = not prior or prior['identity'] != identity
            self.entries[channel] = dict(value=value, identity=identity, at=stamp, version=version,
                                         publication=object())
            if changed and identity is not None:
                self.changed_frames += 1
            self.condition.notify_all()

    def _expire_pixels(self, now):
        """Under condition, drop expired images but keep identity and diagnostic age."""
        for entry in self.entries.values():
            value = entry['value']
            age = value.get('age_seconds')
            if (value.get('frame') and type(age) in (int, float)
                    and age + max(0., now - entry['at']) >= 2.):
                value.update(available=False, stale=True, frame=None)
                entry.pop('reduce', None)

    def snapshot(self, channel=None, *, wait=.25):
        self._touch(channel)
        deadline = time.monotonic() + wait
        with self.condition:
            while channel not in self.entries and wait > 0 and not self.stop.is_set():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self.condition.wait(remaining)
            if self.stop.is_set():
                return unavailable('Camera observer stopped')
            entry = self.entries.get(channel)
            if entry is None:
                return unavailable('Waiting for camera observation')
            self._expire_pixels(self.clock())
            value = copy.deepcopy(entry['value'])
            age = value.get('age_seconds')
            if type(age) in (int, float):
                value['age_seconds'] = age + max(0., self.clock() - entry['at'])
                diagnostics = value.get('diagnostics') or {}
                current = diagnostics.get('current') or {}
                if current:
                    current['age_seconds'] = value['age_seconds']
                    if value['age_seconds'] >= 2:
                        current.update(valid=False, quality='STALE', x=None, y=None)
                        diagnostics['offset'] = None
                        diagnostics['planner'] = dict(execution_allowed=False, state='BLOCKED',
                            reason='Camera observation expired', proposal=None)
                if value['age_seconds'] >= 2:
                    value.update(available=False, stale=True, frame=None)
            return value

    def channels(self):
        with self.condition:
            self.metadata_demand_until = self.clock() + 2.
        self.start()
        with self.condition:
            value = copy.deepcopy(self.metadata)
            elapsed = None if self.metadata_at is None else max(0., self.clock() - self.metadata_at)
            current = elapsed is not None and elapsed < 2 and not self.metadata_error
            for row in value.get('channels', {}).values():
                age = row.get('age_seconds')
                if type(age) in (int, float) and elapsed is not None:
                    row['age_seconds'] = age + elapsed
                    if row['age_seconds'] >= 2:
                        row.update(available=False, stale=True)
                if not current:
                    row.update(available=False, stale=True)
            return dict(value, metadata_current=current, metadata_age_seconds=elapsed,
                broker=dict(source_reads=self.source_reads,
                source_errors=self.source_errors, changed_frames=self.changed_frames,
                source_mode=self.source_mode, event_reads=self.event_reads,
                event_drops=self.event_drops, event_errors=self.event_errors,
                analysis_enabled=self.decorate is not None,
                target_fps=self.fps, subscribers=sum(self.subscribers.values()),
                buffering='latest_per_channel', archive_images=False))

    def _run(self):
        if self.frame_events is not None:
            with ExitStack() as events:
                try:
                    events.enter_context(self.frame_events(self._queue_event))
                except Exception:
                    self.event_errors += 1
                else:
                    self.source_mode = 'local_tcp_push'
                    self._run_events()
                    return
        self._run_poll()

    def _queue_event(self, read):
        with self.condition:
            if self.stop.is_set():
                return
            if len(self.pending_events) == self.pending_events.maxlen:
                self.event_drops += 1
            self.pending_events.append((self.clock(), read))
            self.condition.notify_all()

    def _update_metadata(self, now):
        if self.metadata_attempt_at is not None and now - self.metadata_attempt_at < 1.:
            return
        self.metadata_attempt_at = now
        try:
            metadata = self.read_channels()
            with self.condition:
                self.metadata, self.metadata_at = metadata, self.clock()
                self.metadata_error = False
        except Exception:
            self.metadata_error = True

    def _publish_observation(self, channel, value, read_started, *, alias=False):
        if self.stop.is_set():
            return False
        elapsed = max(0., self.clock() - read_started)
        if type(value.get('age_seconds')) in (int, float):
            value = copy.deepcopy(value)
            value['age_seconds'] += elapsed
            if value.get('frame'):
                value['frame']['source_age_seconds'] = max(
                    value['frame'].get('source_age_seconds', 0.), value['age_seconds'])
        actual = (value.get('frame') or {}).get('channel', value.get('channel', channel))
        analysis_started = self.clock()
        if self.decorate and type(actual) is int:
            try:
                value = dict(value, diagnostics=self.decorate('ni1409:' + str(actual), value))
            except Exception:
                # Analysis/storage failures cannot erase a healthy image.
                value = dict(value, diagnostics_error='Camera analysis unavailable')
        if type(value.get('age_seconds')) in (int, float):
            value['age_seconds'] += max(0., self.clock() - analysis_started)
        self.publish(channel, value)
        if alias and channel is not None:
            self.publish(None, value)
        return value.get('available') is True

    def _run_events(self):
        while not self.stop.is_set():
            self._update_metadata(self.clock())
            with self.condition:
                self.condition.wait_for(lambda: self.pending_events or self.stop.is_set(), timeout=.25)
                self._expire_pixels(self.clock())
                if self.stop.is_set():
                    return
                if not self.pending_events:
                    continue
                received, read = self.pending_events.popleft()
            try:
                value = read()
                channel = value.get('channel')
                if type(channel) is not int or not 0 <= channel <= 4294967295:
                    if value.get('available'):
                        raise ValueError('Actual event channel required')
                    channel = None
                self._publish_observation(channel, value, received, alias=True)
                self.event_reads += 1
            except Exception:
                self.event_errors += 1
            finally:
                # The read closure owns the original wire record. A stalled
                # feed must not pin it or the decoded frame between events.
                read = value = None

    def _run_poll(self):
        while not self.stop.is_set():
            started = self.clock()
            with self.condition:
                self._expire_pixels(started)
                channels = [key for key, until in self.demand.items()
                            if until >= started or self.subscribers.get(key)]
                if self.monitor_all:
                    channels = list(dict.fromkeys(channels + (self.metadata.get('channel_ids') or [None])))
            if not channels and self.metadata_demand_until < started:
                self.stop.wait(.1)
                continue
            self._update_metadata(started)
            selected = self.metadata.get('selected_channel')
            alias = None in channels and type(selected) is int
            if alias:
                channels = list(dict.fromkeys(selected if key is None else key for key in channels))
            any_current = False
            for channel in channels:
                if self.stop.is_set():
                    break
                try:
                    read_started = self.clock()
                    value = self.read_frame(channel)
                    self.source_reads += 1
                    current = self._publish_observation(channel, value, read_started,
                                                        alias=alias and channel == selected)
                    any_current = any_current or current
                except Exception as error:
                    self.source_errors += 1
                    self.publish(channel, unavailable(type(error).__name__ + ': camera read failed'))
                    if alias and channel == selected:
                        self.publish(None, unavailable(type(error).__name__ + ': camera read failed'))
                finally:
                    value = None
            # An unavailable source needs no25Hz busy poll. The250ms backoff
            # excludes bounded source I/O; successful images have no1s limiter.
            period = 1. / self.fps if any_current else .25
            self.stop.wait(max(0., period - (self.clock() - started)))

    def preview(self, value):
        frame = value.get('frame')
        if not frame or not value.get('available'):
            return value
        channel = frame.get('channel')
        with self.condition:
            reduce = self._reduce_frame if channel is None else _half_frame
            # The immutable base64 string is shared by snapshot() and its
            # source entry. Don't cache a late resize on a newer publication.
            for key in (channel, None):
                entry = self.entries.get(key)
                current = entry and entry['value'].get('frame')
                if current and current.get('data') is frame.get('data'):
                    if 'reduce' not in entry:
                        entry['reduce'] = lru_cache(maxsize=1)(_half_frame)
                    reduce = entry['reduce']
                    break
        return video_preview(value, reduce_frame=reduce)

    def _publication(self, channel):
        # Wait on a token rather than keeping an obsolete entry and its
        # full-size pixels alive for each backpressured browser.
        entry = self.entries.get(channel)
        return entry['publication'] if entry else None

    def events(self, channel=None, *, fps=25., duration=300., reserved=False, preview=False):
        if fps not in (25., 12.5):
            raise ValueError('Camera display rate must be 25 or 12.5 Hz')
        with (nullcontext() if reserved else self.subscribe(channel)):
            deadline = self.clock() + duration
            period = 1. / fps
            next_frame = self.clock()
            previous, last_event, observed = None, None, None
            while not self.stop.is_set() and self.clock() < deadline:
                with self.condition:
                    if last_event is not None:
                        # A publisher may arrive just after the rate limit ends.
                        # Wake on that publication instead of skipping another period.
                        self.condition.wait_for(
                            lambda: self.stop.is_set() or self._publication(channel) is not observed,
                            timeout=max(0., min(deadline, last_event + 1.) - self.clock()),
                        )
                    observed = self._publication(channel)
                started = self.clock()
                if self.stop.is_set() or started >= deadline:
                    break
                value = self.snapshot(channel, wait=.25)
                if self.stop.is_set():
                    break
                identity = camera_identity(value)
                marker = (identity, value.get('available'), value.get('stale'), value.get('error'))
                # No repeated pixel copies on owner heartbeats. Status refreshes
                # keep unavailable clients informed without faking fresh frames.
                if marker != previous or last_event is None or started - last_event >= 1:
                    event = 'frame' if value.get('available') else 'status'
                    if preview:
                        value = self.preview(value)
                    yield _encode_event(event, value)
                    previous, last_event = marker, started
                    if self.source_mode == 'local_tcp_push' and fps == 25. and event == 'frame':
                        # Allow one early arrival without exceeding the long-term display rate.
                        next_frame = max(next_frame, started - period) + period
                    else:
                        next_frame = started + period
                    self.stop.wait(max(0., min(deadline, next_frame) - self.clock()))
                del value

    def close(self):
        self.stop.set()
        with self.condition:
            # A stalled source can outlive join(). Release stored frames now.
            # publish() and _queue_event() reject late reads under this lock.
            self.pending_events.clear()
            self.entries.clear()
            self.demand.clear()
            # Detach the cache. A concurrent resize can finish after close()
            # and repopulate an LRU if it is only cleared in place.
            self._reduce_frame = _half_frame
            self.condition.notify_all()
        if self.thread:
            self.thread.join(4 if self.frame_events is not None else 2)
        return self.thread is None or not self.thread.is_alive()


def gzip_events(events):
    """Flush each SSE event immediately; compression adds no frame batching."""
    compressor = zlib.compressobj(1, zlib.DEFLATED, 31)
    try:
        for event in events:
            compressed = compressor.compress(event) + compressor.flush(zlib.Z_SYNC_FLUSH)
            del event
            yield compressed
            del compressed
    finally:
        close = getattr(events, 'close', None)
        if close:
            close()
