import json
from types import SimpleNamespace

from DeviceServers.motion.standa.discovery_cache import (
    discover_windows_usb_devices,
    load_cached_uri,
    load_discovery_map,
    load_discovery_snapshot,
    store_discovery_map,
)


def test_windows_usb_serial_maps_to_exact_sdk_uri_without_opening_transport():
    ports = [SimpleNamespace(vid=0x1CBE, pid=7, serial_number="00003D98", device="COM14"),
             SimpleNamespace(vid=0x1CBE, pid=7, serial_number="00003d8f", device="COM15")]
    assert discover_windows_usb_devices(ports) == {
        "15768": "xi-com:\\\\.\\COM14", "15759": "xi-com:\\\\.\\COM15"}


def test_windows_discovery_rejects_unknown_identity_and_ambiguous_serial():
    ports = [SimpleNamespace(vid=0x1CBE, pid=7, serial_number="00003D98", device="COM14"),
             SimpleNamespace(vid=0x1CBE, pid=7, serial_number="00003D98", device="COM15"),
             SimpleNamespace(vid=0x0403, pid=7, serial_number="000043F3", device="COM11"),
             SimpleNamespace(vid=0x1CBE, pid=7, serial_number=None, device="COM12")]
    assert discover_windows_usb_devices(ports) == {}


def test_discovery_cache_round_trip(tmp_path):
    path = tmp_path / "standa.json"

    store_discovery_map({15731: b"xi-com:\\\\.\\COM8"}, path=path)

    assert load_cached_uri(15731, 30.0, path=path) == b"xi-com:\\\\.\\COM8"


def test_discovery_cache_rejects_stale_file(tmp_path):
    path = tmp_path / "standa.json"
    path.write_text(
        json.dumps({"version": 1, "devices": {"15731": "xi-com:test"}}),
        encoding="utf-8",
    )

    assert (
        load_discovery_snapshot(
            30.0, path=path, now=path.stat().st_mtime + 31.0
        )
        is None
    )


def test_discovery_cache_ignores_malformed_content(tmp_path):
    path = tmp_path / "standa.json"
    path.write_text("not json", encoding="utf-8")

    assert load_discovery_map(30.0, path=path) == {}
    assert load_discovery_snapshot(30.0, path=path) is None
