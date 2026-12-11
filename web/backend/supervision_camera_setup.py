"""Explicit web camera/diagnostics assembly. No XP or motion client."""
import atexit
import os
import threading

from acq_camera_broker import CameraFrameBroker
from acq_telemetry_api import (create_observer_proxy, read_camera_source, read_camera_channels,
                               subscribe_camera_frames)
from supervision_diagnostics import DiagnosticsService, PostgresDiagnosticsStore, UnavailableDiagnosticsStore
from supervision_diagnostics_api import create_diagnostics_api


def configure_supervision_camera(app):
    """Build inert services; launcher explicitly begins headless observation.

    Monitoring then belongs to the web process and continues when the browser
    closes. SQL is handled by its independent bounded numeric writer.
    """
    # Both callbacks run on the broker's sole worker. Reuse its observer
    # connection and rebuild it on the next read if Tango reports a failure.
    camera_proxy = None

    def read_camera(operation, *args):
        nonlocal camera_proxy
        try:
            if camera_proxy is None:
                camera_proxy = create_observer_proxy()
            return operation(*args, proxy=camera_proxy)
        except Exception:
            camera_proxy = None
            raise

    broker = CameraFrameBroker(lambda channel: read_camera(read_camera_source, channel),
                               lambda: read_camera(read_camera_channels), monitor_all=True,
                               frame_events=subscribe_camera_frames)
    config = app.config.get('ELYSE_TELEMETRY_ARCHIVE_CONFIG') or os.environ.get('ELYSE_TELEMETRY_ARCHIVE_CONFIG')
    try:
        store = PostgresDiagnosticsStore(config) if config else UnavailableDiagnosticsStore()
    except Exception:
        store = UnavailableDiagnosticsStore('Configured PostgreSQL diagnostics unavailable')

    def read_video(camera_id):
        from supervision_diagnostics import camera_channel
        return broker.snapshot(camera_channel(camera_id))

    service = DiagnosticsService(read_video, store)
    if os.environ.get('ELYSE_SUPERVISION_CAMERA_ANALYSIS', '1') == '1':
        broker.decorate = service.observe
    app.extensions['supervision_camera_broker'] = broker
    app.extensions['supervision_diagnostics'] = service
    app.register_blueprint(create_diagnostics_api(service))
    lock, started, closing = threading.Lock(), False, False

    def start_services():
        nonlocal started
        with lock:
            if closing:
                return
            # The broker can serve raw video while the numeric writer is down.
            try:
                broker.start()
            except Exception as error:
                app.logger.warning('SuperVision image worker could not start: %s', type(error).__name__)
                return
            if not started:
                try:
                    service.start(poll=False)
                except Exception as error:
                    app.logger.warning('SuperVision numeric writer could not start: %s', type(error).__name__)
                else:
                    started = True
    app.extensions['start_supervision_monitor'] = start_services

    @app.before_request
    def start_camera_observer():
        from flask import request
        if (request.path.startswith('/api/elyse/acquisition/telemetry/video')
                or request.path.startswith('/api/elyse/supervision/diagnostics')):
            start_services()

    def close():
        nonlocal closing
        with lock:
            closing = True
        image_closed, diagnostics_closed = broker.close(), service.close()
        if not image_closed or not diagnostics_closed:
            app.logger.warning('SuperVision camera shutdown incomplete: image=%s diagnostics=%s',
                               image_closed, diagnostics_closed)
        return image_closed and diagnostics_closed
    app.extensions['close_supervision_monitor'] = close
    atexit.register(close)
    return broker, service
