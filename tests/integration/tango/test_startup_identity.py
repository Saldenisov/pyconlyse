"""Compare a Windows file-backed Tango server with and without the host hint."""

import json
import os
from pathlib import Path
import subprocess
import sys
import time

import pytest

pytestmark = [pytest.mark.integration, pytest.mark.native_tango]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Winsock startup")
def test_local_startup_preserves_identity(tmp_path):
    pytest.importorskip("tango.test_context")
    config = tmp_path / "omni.cfg"
    config.touch()

    def sample(fqdn=""):
        result = subprocess.run(
            [sys.executable, "-B", "-m", "tests.integration.tango.test_startup_identity", fqdn],
            cwd=Path(__file__).resolve().parents[3],
            env=dict(os.environ, TANGO_HOST="127.0.0.1:1", OMNIORB_CONFIG=str(config), PYTHONOPTIMIZE="0"),
            capture_output=True, text=True, timeout=35,
        )
        assert result.returncode == 0, (result.stdout, result.stderr)
        line = next(s for s in result.stdout.splitlines() if s.startswith("IDENTITY "))
        return json.loads(line[len("IDENTITY "):])

    baseline = sample()
    if "." not in baseline["host"] or "_CLUSTER_NETWORK_NAME_" in os.environ:
        pytest.skip("This machine has no applicable canonical name")
    fast = sample(baseline["host"])
    print("Default and hinted pre-device times (s)", baseline.pop("elapsed"), fast.pop("elapsed"))
    assert baseline == fast


def _probe(hint):
    import ctypes
    from functools import partial

    import tango
    from tango.server import Device, attribute
    from tango.test_context import DeviceTestContext

    from DeviceServers.base.tango_startup import _run_with_name

    def winsock_name():
        buf = ctypes.create_string_buffer(512)
        assert ctypes.windll.ws2_32.gethostname(buf, len(buf)) == 0
        return buf.value.decode("ascii")

    original = winsock_name()
    result = {}

    class Probe(Device):
        @classmethod
        def run_server(cls, *args, **kwargs):
            original_callback = kwargs.pop("pre_init_callback")
            start = partial(super().run_server, *args, **kwargs)
            if not hint:
                return start(pre_init_callback=original_callback)

            def launch(*, pre_init_callback):
                def before_devices():
                    pre_init_callback()
                    original_callback()

                return start(pre_init_callback=before_devices)

            return _run_with_name(launch, hint)

        def init_device(self):
            result["elapsed"] = time.monotonic() - started
            super().init_device()
            assert winsock_name() == original
            result["host"] = tango.Util.instance().get_host_name()
            self.set_state(tango.DevState.ON)
            self.set_change_event("sample", True, False)

        @attribute(dtype=int)
        def sample(self):
            return 7

        @tango.server.command
        def publish(self):
            self.push_change_event("sample", 9)

    started = time.monotonic()
    context = DeviceTestContext(Probe, host="127.0.0.1", timeout=15)
    with context as proxy:
        assert winsock_name() == original
        assert proxy.state() == tango.DevState.ON
        result["server_host"] = proxy.info().server_host
        result["server_id"] = proxy.info().server_id
        assert proxy.sample == 7
        # Use a separate client, as deployed. The Windows wheel can crash
        # on in-process event subscriptions to its own file-backed server.
        address = context.get_device_access()
        assert address.startswith("tango://127.0.0.1:")
        subprocess.run(
            [sys.executable, "-B", "-m", "tests.integration.tango.test_startup_identity",
             "--subscriber", address],
            timeout=14, check=True,
        )
    assert winsock_name() == original
    print("IDENTITY", json.dumps(result))


def _subscribe(address):
    import threading
    import tango

    assert address.startswith("tango://127.0.0.1:") and address.endswith("#dbase=no")
    proxy = tango.DeviceProxy(address)
    received = threading.Event()

    def receive(event):
        if not event.err and event.attr_value.value == 9:
            received.set()

    token = proxy.subscribe_event("sample", tango.EventType.CHANGE_EVENT, receive)
    try:
        proxy.publish()
        assert received.wait(3)
    finally:
        proxy.unsubscribe_event(token)


if __name__ == "__main__":
    assert os.environ["TANGO_HOST"] == "127.0.0.1:1"
    assert Path(os.environ["OMNIORB_CONFIG"]).read_bytes() == b""
    if sys.argv[1] == "--subscriber":
        _subscribe(sys.argv[2])
    else:
        _probe(sys.argv[1])
