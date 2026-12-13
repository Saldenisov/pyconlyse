#!/usr/bin/env python3
"""Enforce coverage floors for critical refactored Python modules."""

from __future__ import annotations

import argparse
import json
from collections.abc import Mapping, Sequence
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_COVERAGE_JSON = PROJECT_ROOT / ".coverage-refactor.json"
MINIMUM_MODULE_COVERAGE = {
    "DeviceServers/base/camera.py": 75.0,
    "DeviceServers/base/general.py": 70.0,
    "DeviceServers/base/motor.py": 70.0,
    "DeviceServers/motion/owis/DS_OWIS_delay_line.py": 65.0,
    "DeviceServers/cameras/avantes/DS_AVANTES_CCD.py": 40.0,
    "DeviceServers/cameras/basler/DS_Basler_camera.py": 30.0,
    "utilities/dataio/__init__.py": 75.0,
    "utilities/dataio/ascii_opener.py": 55.0,
    "utilities/dataio/h5_opener.py": 70.0,
    "utilities/dataio/hamamatsu_file_opener.py": 55.0,
    "utilities/dataio/hamamatsu_his_calibration.py": 85.0,
    "utilities/dataio/opener.py": 75.0,
    "utilities/dataio/laser_shot_correction.py": 80.0,
    "utilities/dataio/measurement_correction.py": 80.0,
    "utilities/dataio/temporal_outlier_correction.py": 80.0,
    "utilities/dataio/vd2_paired_integrity.py": 90.0,
    "utilities/dataio/vd2_paired_od.py": 85.0,
    "utilities/dataio/vd2_spectral_od.py": 75.0,
    "web/backend/device_api.py": 40.0,
    "web/backend/device_catalog_service.py": 100.0,
    "web/backend/device_snapshot_service.py": 90.0,
    "web/backend/folder_api.py": 75.0,
    "web/backend/treatment_api.py": 65.0,
    "web/backend/treatment_file_cache.py": 80.0,
    "web/backend/treatment_network_path.py": 55.0,
    "web/backend/treatment_service.py": 80.0,
    "web/backend/tango_gateway.py": 100.0,
    "web/backend/vd2_measurement_protocol.py": 80.0,
    "web/backend/websocket_handler.py": 45.0,
    "web/backend/app.py": 50.0,
    "web/backend/auth.py": 80.0,
    "web/backend/mutation_auth.py": 90.0,
    "web/backend/hardware_authorization.py": 60.0,
    "web/start_production.py": 50.0,
}
MINIMUM_TOTAL_COVERAGE = 90.0


class CoverageGateError(RuntimeError):
    """Raised when the focused coverage report is invalid or violates a floor."""


def _normalized_path(raw_path: str) -> str:
    path = Path(raw_path)
    if path.is_absolute():
        try:
            path = path.relative_to(PROJECT_ROOT)
        except ValueError:
            pass
    return path.as_posix()


def _statement_counts(summary: object, label: str) -> tuple[int, int]:
    if not isinstance(summary, dict):
        raise CoverageGateError(f"Coverage JSON omits the summary for {label}.")
    covered = summary.get("covered_lines")
    statements = summary.get("num_statements")
    if (
        type(covered) is not int
        or type(statements) is not int
        or not 0 <= covered <= statements
    ):
        raise CoverageGateError(
            f"Invalid statement counts for {label}. Expected integers with "
            "0 <= covered_lines <= num_statements."
        )
    return covered, statements


def _file_statement_counts(payload: Mapping[str, object]) -> dict[str, tuple[int, int]]:
    if not isinstance(payload, Mapping):
        raise CoverageGateError("Coverage JSON must be an object.")
    files = payload.get("files")
    if not isinstance(files, dict):
        raise CoverageGateError("Coverage JSON does not contain a files mapping.")
    counts = {}
    for raw_path, data in files.items():
        path = _normalized_path(str(raw_path))
        if path in counts:
            raise CoverageGateError(f"Coverage report repeats the file {path}.")
        summary = data.get("summary") if isinstance(data, dict) else None
        counts[path] = _statement_counts(summary, path)
    return counts


def _percent(covered: int, statements: int) -> float:
    return 100.0 if statements == 0 else 100 * covered / statements


def _percentages(counts: Mapping[str, tuple[int, int]]) -> dict[str, float]:
    return {
        path: _percent(*statement_counts) for path, statement_counts in counts.items()
    }


def coverage_percentages(payload: Mapping[str, object]) -> dict[str, float]:
    return _percentages(_file_statement_counts(payload))


def _dataio_source_modules() -> set[str]:
    dataio_root = PROJECT_ROOT / "utilities/dataio"
    return {
        path.relative_to(PROJECT_ROOT).as_posix()
        for path in dataio_root.glob("*.py")
    }


def check_coverage_payload(payload: Mapping[str, object]) -> dict[str, float]:
    unconfigured_dataio_modules = sorted(
        _dataio_source_modules() - set(MINIMUM_MODULE_COVERAGE)
    )
    if unconfigured_dataio_modules:
        raise CoverageGateError(
            "Coverage floors omitted for shared data I/O: "
            + ", ".join(unconfigured_dataio_modules)
        )

    counts = _file_statement_counts(payload)
    missing = sorted(set(MINIMUM_MODULE_COVERAGE) - set(counts))
    if missing:
        raise CoverageGateError("Coverage report omitted: " + ", ".join(missing))

    for path in MINIMUM_MODULE_COVERAGE:
        if counts[path][1] == 0:
            raise CoverageGateError(
                f"Coverage report contains no statements for {path}."
            )

    total = _statement_counts(payload.get("totals"), "totals")
    file_totals = (
        sum(covered for covered, _ in counts.values()),
        sum(statements for _, statements in counts.values()),
    )
    if total != file_totals:
        raise CoverageGateError(
            "Coverage totals do not match the reported file counts."
        )

    percentages = _percentages(counts)
    failures = [
        f"{path}: {percentages[path]:.1f}% < {minimum:.1f}%"
        for path, minimum in MINIMUM_MODULE_COVERAGE.items()
        if percentages[path] < minimum
    ]
    covered = sum(counts[path][0] for path in MINIMUM_MODULE_COVERAGE)
    statements = sum(counts[path][1] for path in MINIMUM_MODULE_COVERAGE)
    total_percent = _percent(covered, statements)
    if total_percent < MINIMUM_TOTAL_COVERAGE:
        # A near miss can round to the threshold at report precision.
        score = f"{total_percent:.1f}%"
        if round(total_percent, 1) == MINIMUM_TOTAL_COVERAGE:
            score = f"{covered}/{statements} statements"
        failures.append(
            f"total: {score} < {MINIMUM_TOTAL_COVERAGE:.1f}%"
        )
    if failures:
        raise CoverageGateError("Coverage floor failed: " + "; ".join(failures))
    return percentages


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", type=Path, default=DEFAULT_COVERAGE_JSON)
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        payload = json.loads(args.json.read_text(encoding="utf-8"))
        percentages = check_coverage_payload(payload)
    except (OSError, json.JSONDecodeError, CoverageGateError) as exc:
        print(f"Coverage gate failed: {exc}")
        return 1

    print(
        "Coverage gate passed: "
        + ", ".join(
            f"{path}={percentages[path]:.1f}%" for path in MINIMUM_MODULE_COVERAGE
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
