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


@lru_cache(maxsize=4)
def _half_frame(width, height, data):
    """Share one full-field reduction across the browser views of a frame."""
    size = ((width + 1) // 2, (height + 1) // 2)
    image = Image.frombytes('L', (width, height), base64.b64decode(data, validate=True))
    pixels = image.resize(size, Image.Resampling.BOX).tobytes()
    return size[0], size[1], base64.b64encode(pixels).decode('ascii')


def video_preview(value):
    """Replace only the serialized pixels; keep the raw geometry for diagnostics."""
    frame = value.get('frame')
    if not value.get('available') or not frame:
        return value
    frame = dict(frame)
    width, height, data = _half_frame(frame['width'], frame['height'], frame.pop('data'))
    frame['preview'] = dict(width=width, height=height, data=data)
    return dict(value, frame=frame)


def camera_identity(value):
    frame = value.get('frame') or {}
    if not frame:
        return None
    return (value.get('session_id'), frame.get('source_session_id'), frame.get('capture_session_id'),
            frame.get('source'), frame.get('channel'), frame.get('sequence'))


def unavailable(reason='Camera source unavailable'):
    return dict(schema_version=1, owner='supervision', available=False, stale=True,
                frame=None, age_seconds=None, hardware_acknowledged=False, error=reason)


class CameraFeedShutdownError(RuntimeError):
    def __init__(self, worker):
        super().__init__('Local camera feed reader did not stop')
        self.worker = worker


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
        self.progress = {}
        self.metadata = dict(schema_version=1, owner='supervision', channel_ids=[], channels={}, selected_channel=None)
        self.metadata_at = None
        self.metadata_attempt_at, self.metadata_error, self.metadata_demand_until = None, False, 0.
        self.decorate = None
        self.frame_events = frame_events
        self.pending_events = deque(maxlen=8)
        self.event_reads = self.event_drops = self.event_errors = 0
        self.event_enqueued = self.event_queue_peak = 0
        self.event_queue_age_max = 0.
        self.feed_stats = {}
        self.push_attempts = self.push_failures = self.push_attachments = 0
        self.push_error = ''
        self.source_mode = 'tango_poll'
        self.stop = threading.Event()
        self.thread = None
        self.retained_feed_worker = None
        self.worker_error = ''
        self.source_reads = self.source_errors = self.changed_frames = 0
        self.duplicate_frames = self.replayed_frames = self.published_sequence_gaps = 0
        self.sse_frames = self.sse_skipped = 0
        self.analysis_calls = 0
        self.analysis_seconds = 0.

    def start(self):
        with self.condition:
            if self.stop.is_set() or self._worker_running():
                return False
            try:
                thread = threading.Thread(target=self._worker, name='supervision-camera-web', daemon=True)
                thread.start()
            except Exception as error:
                self.worker_error = f'{type(error).__name__}: {error}'
                raise
            self.thread = thread
            self.worker_error = ''
            return True

    def _worker(self):
        try:
            self._run()
        except Exception as error:
            with self.condition:
                if isinstance(error, CameraFeedShutdownError):
                    self.retained_feed_worker = error.worker
                self.worker_error = f'{type(error).__name__}: {error}'
                self.event_drops += len(self.pending_events)
                self.pending_events.clear()
        finally:
            with self.condition:
                self.condition.notify_all()

    def _worker_running(self):
        return any(worker is not None and worker.is_alive()
                   for worker in (self.thread, self.retained_feed_worker))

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
                    # Keep last identity evidence until its cache slot is reused.
            if channel not in self.demand and len(self.demand) >= self.max_channels:
                raise ValueError('Camera view capacity reached')
            self.demand[channel] = self.clock() + 2.
            self.condition.notify_all()
        self.start()

    @contextmanager
    def subscribe(self, channel):
        with self.condition:
            if self.stop.is_set():
                raise RuntimeError('Camera broker is closed')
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

    def publish(self, channel, value, *, alias=False):
        """Worker-only publication. No source or database I/O under cache lock."""
        stamp = self.clock()
        value = copy.deepcopy(value)
        identity = camera_identity(value)
        with self.condition:
            if self.stop.is_set():
                return False
            if (channel is not None and channel not in self.entries
                    and sum(key is not None for key in self.entries) >= self.max_channels):
                victims = [key for key in self.entries if not self.subscribers.get(key)
                           and key is not None and self.demand.get(key, 0) < stamp]
                if victims:
                    oldest = min(victims, key=lambda key: self.entries[key]['at'])
                    removed = self.entries.pop(oldest)
                    if self.entries.get(None) is removed:
                        self.entries.pop(None)
                    self.progress.pop(oldest, None)
                else:
                    raise ValueError('Camera cache capacity reached')
            prior = self.entries.get(channel)
            if identity is not None and not self._observe_identity(channel, identity, value, stamp):
                return False
            # A local publication fence lets each subscriber count skipped
            # broker frames independently of gaps in the source sequence.
            frame_index = self.progress.get(channel, {}).get('index')
            entry = dict(value=value, identity=identity, at=stamp, frame_index=frame_index)
            self.entries[channel] = entry
            if alias and channel is not None:
                self.entries[None] = entry
            self.condition.notify_all()
            return value.get('available') is True

    def _observe_identity(self, channel, identity, value, stamp):
        epoch, sequence = identity[:-1], identity[-1]
        previous = self.progress.get(channel)
        retired = previous['retired'] if previous else set()
        if previous and epoch == previous['epoch']:
            if sequence < previous['sequence']:
                self.replayed_frames += 1
                return False
            if sequence == previous['sequence']:
                self.duplicate_frames += 1
                age = value.get('age_seconds')
                if type(age) in (int, float) and previous['observed_at'] is not None:
                    previous['observed_at'] = min(previous['observed_at'], stamp - age)
                    value['age_seconds'] = max(age, stamp - previous['observed_at'])
                return True
            self.published_sequence_gaps += max(0, sequence - previous['sequence'] - 1)
        elif previous:
            if epoch in retired or len(retired) >= 64:
                self.replayed_frames += 1
                return False
            retired.add(previous['epoch'])
        age = value.get('age_seconds')
        self.progress[channel] = dict(epoch=epoch, sequence=sequence, retired=retired,
            observed_at=stamp - age if type(age) in (int, float) else None,
            index=1 if previous is None else previous['index'] + 1)
        self.changed_frames += 1
        return True

    def snapshot(self, channel=None, *, wait=.25):
        self._touch(channel)
        deadline = time.monotonic() + wait
        with self.condition:
            while channel not in self.entries and wait > 0 and not self.stop.is_set():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                self.condition.wait(remaining)
            entry = self.entries.get(channel)
            if self.stop.is_set():
                return unavailable('Camera broker is closed')
            if entry is None:
                return unavailable('Waiting for camera observation')
            value = copy.deepcopy(entry['value'])
            value['broker_frame_index'] = entry['frame_index']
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
            current = elapsed is not None and elapsed < 2 and not self.metadata_error and not self.stop.is_set()
            for row in value.get('channels', {}).values():
                age = row.get('age_seconds')
                if type(age) in (int, float) and elapsed is not None:
                    row['age_seconds'] = age + elapsed
                    if row['age_seconds'] >= 2:
                        row.update(available=False, stale=True)
                if not current:
                    row.update(available=False, stale=True)
            return dict(value, metadata_current=current, metadata_age_seconds=elapsed, broker=self.statistics())

    def statistics(self):
        with self.condition:
            running = self._worker_running()
            lifecycle = ('stopping' if running else 'closed') if self.stop.is_set() else (
                'running' if running else 'failed' if self.worker_error else 'idle')
            return dict(source_reads=self.source_reads,
                source_errors=self.source_errors, changed_frames=self.changed_frames,
                lifecycle=lifecycle, worker_error=self.worker_error,
                source_mode=self.source_mode, event_reads=self.event_reads,
                event_drops=self.event_drops, event_errors=self.event_errors,
                event_enqueued=self.event_enqueued, event_queue_depth=len(self.pending_events),
                event_queue_peak=self.event_queue_peak, event_queue_age_max_seconds=self.event_queue_age_max,
                push_attempts=self.push_attempts, push_failures=self.push_failures,
                push_attachments=self.push_attachments, push_error=self.push_error,
                feed=dict(self.feed_stats), duplicate_frames=self.duplicate_frames,
                replayed_frames=self.replayed_frames, published_sequence_gaps=self.published_sequence_gaps,
                sse_frames=self.sse_frames, sse_skipped=self.sse_skipped,
                analysis_enabled=self.decorate is not None,
                analysis_calls=self.analysis_calls, analysis_seconds=self.analysis_seconds,
                target_fps=self.fps, subscribers=sum(self.subscribers.values()),
                buffering='latest_per_channel', archive_images=False)

    def _run(self):
        retry_at, delay = self.clock(), .25
        while not self.stop.is_set():
            if self.frame_events is not None and self.clock() >= retry_at:
                self.push_attempts += 1
                attached = False
                try:
                    with ExitStack() as events:
                        events.enter_context(self.frame_events(self._queue_event, stop=self.stop, report=self._feed_event))
                        attached = True
                        if self.stop.is_set():
                            return
                        with self.condition:
                            self.source_mode = 'local_tcp_push'
                            self.push_error = ''
                            self.push_attachments += 1
                            self.condition.notify_all()
                        self._run_events()
                        return
                except Exception as error:
                    if attached:
                        raise
                    if self.stop.is_set():
                        return
                    self.push_failures += 1
                    self.push_error = f'{type(error).__name__}: {error}'
                    retry_at = self.clock() + delay
                    delay = min(2., delay * 2)
            self.source_mode = 'tango_poll'
            self._poll_once(retry_at if self.frame_events is not None else math.inf)

    def _feed_event(self, name):
        with self.condition:
            self.feed_stats[name] = self.feed_stats.get(name, 0) + 1

    def _queue_event(self, read):
        with self.condition:
            if self.stop.is_set():
                return
            if len(self.pending_events) == self.pending_events.maxlen:
                self.event_drops += 1
            self.pending_events.append((self.clock(), read))
            self.event_enqueued += 1
            self.event_queue_peak = max(self.event_queue_peak, len(self.pending_events))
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
        if channel is None and value.get('frame') and type(actual) is int:
            channel, alias = actual, True
        analysis_started = self.clock()
        if self.decorate and type(actual) is int:
            try:
                value = dict(value, diagnostics=self.decorate('ni1409:' + str(actual), value))
            except Exception:
                # Analysis/storage failures cannot erase a healthy image.
                value = dict(value, diagnostics_error='Camera analysis unavailable')
            finally:
                self.analysis_calls += 1
                self.analysis_seconds += max(0., self.clock() - analysis_started)
        if type(value.get('age_seconds')) in (int, float):
            value['age_seconds'] += max(0., self.clock() - analysis_started)
        return self.publish(channel, value, alias=alias)

    def _run_events(self):
        while not self.stop.is_set():
            self._update_metadata(self.clock())
            with self.condition:
                self.condition.wait_for(lambda: self.pending_events or self.stop.is_set(), timeout=.25)
                if self.stop.is_set():
                    return
                if not self.pending_events:
                    continue
                received, read = self.pending_events.popleft()
                self.event_queue_age_max = max(self.event_queue_age_max, self.clock() - received)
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

    def _poll_once(self, retry_at):
        started = self.clock()
        with self.condition:
            channels = [key for key, until in self.demand.items()
                        if until >= started or self.subscribers.get(key)]
            if self.monitor_all:
                channels = list(dict.fromkeys(channels + (self.metadata.get('channel_ids') or [None])))
        if not channels and self.metadata_demand_until < started:
            self.stop.wait(max(0., min(.1, retry_at - self.clock())))
            return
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
                self.publish(channel, unavailable(type(error).__name__ + ': camera read failed'),
                             alias=alias and channel == selected)
        period = 1. / self.fps if any_current else .25
        self.stop.wait(max(0., min(started + period, retry_at) - self.clock()))

    def events(self, channel=None, *, fps=25., duration=300., reserved=False, preview=False):
        if fps not in (25., 12.5):
            raise ValueError('Camera display rate must be 25 or 12.5 Hz')
        with (nullcontext() if reserved else self.subscribe(channel)):
            deadline = self.clock() + duration
            period = 1. / fps
            next_frame = self.clock()
            previous, last_event, observed = None, None, None
            previous_index, previous_channel = None, None
            while not self.stop.is_set() and self.clock() < deadline:
                with self.condition:
                    if last_event is not None:
                        # A publisher may arrive just after the rate limit ends.
                        # Wake on that publication instead of skipping another period.
                        self.condition.wait_for(
                            lambda: self.stop.is_set() or self.entries.get(channel) is not observed,
                            timeout=max(0., min(deadline, last_event + 1.) - self.clock()),
                        )
                    observed = self.entries.get(channel)
                started = self.clock()
                if self.stop.is_set() or started >= deadline:
                    break
                value = self.snapshot(channel, wait=.25)
                identity = camera_identity(value)
                marker = (identity, value.get('available'), value.get('stale'), value.get('error'))
                # No repeated pixel copies on owner heartbeats. Status refreshes
                # keep unavailable clients informed without faking fresh frames.
                if marker != previous or last_event is None:
                    event = 'frame' if value.get('available') else 'status'
                    if preview:
                        value = video_preview(value)
                    encoded = ('event: ' + event + '\ndata: '
                               + json.dumps(value, allow_nan=False, separators=(',', ':')) + '\n\n').encode()
                    if event == 'frame':
                        index = value['broker_frame_index']
                        current_channel = value['frame']['channel']
                        with self.condition:
                            self.sse_frames += 1
                            if previous_channel == current_channel and previous_index is not None and index is not None:
                                self.sse_skipped += max(0, index - previous_index - 1)
                        previous_index, previous_channel = index, current_channel
                    previous, last_event = marker, started
                    yield encoded
                    if self.source_mode == 'local_tcp_push' and fps == 25. and event == 'frame':
                        # Allow one early arrival without exceeding the long-term display rate.
                        next_frame = max(next_frame, started - period) + period
                    else:
                        next_frame = started + period
                    self.stop.wait(max(0., min(deadline, next_frame) - self.clock()))
                elif started - last_event >= 1:
                    last_event = started
                    yield b': keepalive\n\n'

    def close(self, timeout=4.):
        if not math.isfinite(timeout) or timeout < 0:
            raise ValueError('Nonnegative camera shutdown timeout required')
        self.stop.set()
        deadline = time.monotonic() + timeout
        with self.condition:
            self.event_drops += len(self.pending_events)
            self.pending_events.clear()
            self.entries.clear()
            self.condition.notify_all()
            thread = self.thread
        if thread is not None:
            thread.join(max(0., deadline - time.monotonic()))
        with self.condition:
            feed = self.retained_feed_worker
        if feed is not None:
            feed.join(max(0., deadline - time.monotonic()))
        return not self._worker_running()


def gzip_events(events):
    """Flush each SSE event immediately; compression adds no frame batching."""
    compressor = zlib.compressobj(1, zlib.DEFLATED, 31)
    try:
        for event in events:
            yield compressor.compress(event) + compressor.flush(zlib.Z_SYNC_FLUSH)
    finally:
        close = getattr(events, 'close', None)
        if close:
            close()
