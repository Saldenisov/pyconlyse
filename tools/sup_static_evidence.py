"""Locate and authenticate pinned Supervision evidence."""
import hashlib
import json
import os
from pathlib import Path, PureWindowsPath


REPO = Path(__file__).resolve().parents[1]
HISTORICAL_REPO = PureWindowsPath("C:/dev/pyconlyse")
HISTORICAL_DEV = HISTORICAL_REPO.parent
HISTORICAL_NI = PureWindowsPath("C:/Program Files (x86)/National Instruments")


def evidence_path(path):
    """Prefer a checkout copy; relocate external receipts using explicit roots."""
    candidate = Path(path)
    dev_root = os.environ.get("PYCONLYSE_SUP_EVIDENCE_ROOT")
    try:
        relative = candidate.relative_to(REPO)
    except ValueError:
        pass
    else:
        if dev_root and relative.parts[:1] == ("Supervision",) and not candidate.is_file():
            return Path(dev_root, "pyconlyse", *relative.parts)
        return candidate

    historical = PureWindowsPath(path)
    if not historical.is_absolute():
        return candidate
    try:
        relative = historical.relative_to(HISTORICAL_DEV)
    except ValueError:
        pass
    else:
        if relative.parts[:1] == ("pyconlyse",):
            checkout = checkout_path(historical)
            if checkout.is_file():
                return checkout
        return Path(dev_root or HISTORICAL_DEV).joinpath(*relative.parts)

    ni_root = os.environ.get("PYCONLYSE_SUP_NI_EVIDENCE_ROOT")
    if ni_root:
        try:
            relative = historical.relative_to(HISTORICAL_NI)
        except ValueError:
            pass
        else:
            return Path(ni_root).joinpath(*relative.parts)
    return candidate


def checkout_path(path):
    """Translate a recorded path for evidence required in this checkout."""
    relative = PureWindowsPath(path).relative_to(HISTORICAL_REPO)
    return REPO.joinpath(*relative.parts)


def read_pinned_bytes(path, expected_sha, mismatch):
    """Read exactly the bytes that will be authenticated and consumed."""
    data = Path(path).read_bytes()
    if hashlib.sha256(data).hexdigest().upper() != expected_sha:
        raise AssertionError(mismatch)
    return data


def read_pinned_json(path, expected_sha, mismatch):
    return json.loads(read_pinned_bytes(path, expected_sha, mismatch).decode("utf-8"))


def recorded_path(path):
    """Retain the archived checkout path for source reports."""
    relative = Path(path).relative_to(REPO)
    return str(HISTORICAL_REPO.joinpath(*relative.parts))


def recorded_relative_path(path):
    """Keep archived report paths independent of the current platform."""
    relative = Path(path).relative_to(REPO)
    return str(PureWindowsPath(*relative.parts))
