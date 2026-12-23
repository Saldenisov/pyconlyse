"""Optional, machine-local shortcut for cppTango's interface name lookup."""

import json
import os
from pathlib import Path
import re
import socket
import sys
import time

# Winsock gethostname reads this process variable. Never overwrite a value
# supplied by Windows clustering, or leave it set during device operation.
_WINSOCK_NAME = "_CLUSTER_NETWORK_NAME_"
_CONFIG = Path(__file__).resolve().parents[1] / "tango_startup.local.json"
_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")


def _configured_name(path, argv, environ, hostname):
    """Use only the site's verified server identity on its original machine."""
    # Some Starter wrappers append Tango verbosity. Never substitute the
    # hostname when callers specify an ORB endpoint or other launch modes.
    if len(argv) < 2 or not argv[1] or argv[1].startswith("-"):
        return None
    if len(argv) > 2 and not (len(argv) == 3 and re.fullmatch(r"-v[0-5]", argv[2])):
        return None
    if _WINSOCK_NAME in environ or not environ.get("TANGO_HOST"):
        return None
    try:
        config = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    if not isinstance(config, dict) or config.get("tango_host") != environ["TANGO_HOST"]:
        return None
    servers = config.get("servers")
    if not isinstance(servers, list) or f"{Path(argv[0]).stem}/{argv[1]}" not in servers:
        return None
    name = config.get("fqdn")
    if not isinstance(name, str) or not name.isascii() or not 3 <= len(name) <= 253:
        return None
    labels = name.lower().split(".")
    if len(labels) < 2 or labels[-1].isdigit() or not all(_LABEL.fullmatch(s) for s in labels):
        return None
    try:
        if labels[0] != hostname().lower():
            return None
    except OSError:
        return None
    return name.lower()


def _run_with_name(start, name):
    """Restore Winsock before Tango creates device classes or calls init_device."""
    started = time.monotonic()
    restored = False

    def restore():
        nonlocal restored
        if not restored:
            if os.environ.get(_WINSOCK_NAME) == name:
                del os.environ[_WINSOCK_NAME]
            restored = True

    def before_devices():
        restore()
        print(f"Tango startup to pre-init: {time.monotonic() - started:.3f}s ({name})")

    try:
        os.environ[_WINSOCK_NAME] = name
        return start(pre_init_callback=before_devices)
    finally:
        restore()


def launch(start):
    """Run an unchanged PyTango entry point except for approved Windows starts."""
    if os.name == "nt":
        import tango

        if getattr(getattr(tango, "Release", None), "version", None) == "10.0.4":
            name = _configured_name(_CONFIG, sys.argv, os.environ, socket.gethostname)
            if name:
                return _run_with_name(start, name)
    return start()
