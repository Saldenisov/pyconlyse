"""Freeze both ELYSE lines from a single read-only telemetry publication."""

import json
import math
from pathlib import Path

from acq_telemetry_api import present_snapshot, read_live_snapshot


_WORKSPACE = Path(__file__).resolve().parents[1] / "frontend" / "src" / "elyseSupervisionWorkspace.json"
_LABELS = {
    "Quadrupôle 1": "Quadrupole 1",
    "Quadrupôle 2": "Quadrupole 2",
    "Triplet 2-1": "Triplet 2-1",
    "Triplet 2-2": "Triplet 2-2",
    "Correcteur V4": "V4",
}


def _sample(publications, binding):
    bank, index = binding["bank"], binding["index"]
    record = publications.get(bank)
    if not record:
        return {"value": None, "quality": "MISSING"}
    # present_snapshot applies the same two-second age limit as the live view.
    if record.get("stale") is not False:
        return {"value": None, "quality": "STALE"}
    error = record.get("error", {})
    if error.get("status") is not False or error.get("code") != 0:
        return {"value": None, "quality": "ERROR"}
    values = record.get("data")
    schema = record.get("lv_type")
    if isinstance(schema, dict) and schema.get("type") == "LvVariant":
        schema = schema.get("contained_type")
    fields = schema.get("fields") if isinstance(schema, dict) else None
    size = 64 if bank == "C1NI6071E" else 10
    if (not isinstance(values, list) or len(values) != size or not 0 <= index < size
            or not isinstance(fields, list) or len(fields) != size
            or schema.get("type") != "Cluster" or schema.get("name") != bank
            or not isinstance(fields[index], dict) or fields[index].get("type") != "DBL"):
        return {"value": None, "quality": "INVALID"}
    value = values[index]
    if type(value) not in (int, float) or not math.isfinite(value):
        return {"value": None, "quality": "INVALID"}
    return {"value": value, "quality": "FRESH"}


def read_elyse_snapshot():
    lines = json.loads(_WORKSPACE.read_text(encoding="utf-8"))["lines"]
    telemetry = present_snapshot(*read_live_snapshot())
    if telemetry["server_state"] != "ON":
        raise ValueError("Elyse telemetry is unavailable")
    publications = telemetry["snapshot"]["publications"]
    channels = [
        {"line": line, "id": row["index"], "uid": row["uid"], "name": row["label"],
         "unit": row["unit"], "consigne": _sample(publications, row["consigne"]),
         "lecture": _sample(publications, row["lecture"])}
        for line in ("direct", "deviated") for row in lines[line]["rows"]
    ]
    # Preserve the original five-item contract. IDs overlap between lines.
    setpoints = []
    for channel in channels:
        name = _LABELS.get(channel["name"]) if channel["line"] == "deviated" else None
        if name is None:
            continue
        if channel["consigne"]["quality"] != "FRESH":
            raise ValueError(f"{name} Elyse setpoint is unavailable or stale")
        setpoints.append({"id": channel["id"], "name": name, "value": channel["consigne"]["value"]})
    if len(setpoints) != len(_LABELS):
        raise ValueError("Incomplete VD2 Elyse channel map")
    return setpoints, channels
