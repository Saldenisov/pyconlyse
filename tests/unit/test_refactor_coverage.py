import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from scripts.refactor import verify_coverage


def _file_summary(covered_lines, num_statements):
    return {
        "summary": {"covered_lines": covered_lines, "num_statements": num_statements}
    }


def _payload(percentages):
    files = {}
    total_covered = 0
    total_statements = 0
    for path, percentage in percentages.items():
        statements = 100
        covered = int(percentage)
        files[path] = _file_summary(covered, statements)
        total_covered += covered
        total_statements += statements
    return {
        "files": files,
        "totals": {"covered_lines": total_covered, "num_statements": total_statements},
    }


class TestCoverageGate(unittest.TestCase):
    def test_t10_security_modules_have_explicit_floors(self):
        self.assertEqual(
            {
                "web/backend/app.py": 50.0,
                "web/backend/auth.py": 80.0,
                "web/backend/mutation_auth.py": 90.0,
                "web/start_production.py": 50.0,
            },
            {
                path: verify_coverage.MINIMUM_MODULE_COVERAGE.get(path)
                for path in (
                    "web/backend/app.py",
                    "web/backend/auth.py",
                    "web/backend/mutation_auth.py",
                    "web/start_production.py",
                )
            },
        )

    def test_t11_hardware_authorization_has_statement_floor(self):
        self.assertEqual(
            verify_coverage.MINIMUM_MODULE_COVERAGE["web/backend/hardware_authorization.py"],
            60.0,
        )

    def test_b1_shared_dataio_modules_have_explicit_floors(self):
        self.assertEqual(
            {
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
            },
            {
                path: verify_coverage.MINIMUM_MODULE_COVERAGE.get(path)
                for path in verify_coverage._dataio_source_modules()
            },
        )

    def test_t13_tango_gateway_has_an_explicit_full_statement_floor(self):
        self.assertEqual(
            verify_coverage.MINIMUM_MODULE_COVERAGE[
                "web/backend/tango_gateway.py"
            ],
            100.0,
        )

    def test_t15_device_snapshot_service_has_an_explicit_statement_floor(self):
        self.assertEqual(
            verify_coverage.MINIMUM_MODULE_COVERAGE[
                "web/backend/device_snapshot_service.py"
            ],
            90.0,
        )

    def test_t16_device_catalog_service_has_an_explicit_full_statement_floor(self):
        self.assertEqual(
            verify_coverage.MINIMUM_MODULE_COVERAGE[
                "web/backend/device_catalog_service.py"
            ],
            100.0,
        )

    def test_accepts_all_focused_module_floors(self):
        payload = _payload(
            {
                path: max(90.0, minimum)
                for path, minimum in verify_coverage.MINIMUM_MODULE_COVERAGE.items()
            }
        )

        percentages = verify_coverage.check_coverage_payload(payload)

        self.assertEqual(set(percentages), set(verify_coverage.MINIMUM_MODULE_COVERAGE))

    def test_rejects_missing_focused_module(self):
        payload = _payload(
            {
                path: 90.0
                for path in tuple(verify_coverage.MINIMUM_MODULE_COVERAGE)[1:]
            }
        )

        with self.assertRaisesRegex(verify_coverage.CoverageGateError, "omitted"):
            verify_coverage.check_coverage_payload(payload)

    def test_rejects_missing_shared_dataio_module(self):
        missing_path = "utilities/dataio/opener.py"
        payload = _payload(
            {
                path: 90.0
                for path in verify_coverage.MINIMUM_MODULE_COVERAGE
                if path != missing_path
            }
        )

        with self.assertRaisesRegex(verify_coverage.CoverageGateError, missing_path):
            verify_coverage.check_coverage_payload(payload)

    def test_rejects_new_shared_dataio_module_without_a_coverage_floor(self):
        payload = _payload(
            {
                path: 90.0
                for path in verify_coverage.MINIMUM_MODULE_COVERAGE
            }
        )
        source_modules = verify_coverage._dataio_source_modules() | {
            "utilities/dataio/new_reader.py"
        }

        with patch.object(
            verify_coverage,
            "_dataio_source_modules",
            return_value=source_modules,
        ):
            with self.assertRaisesRegex(
                verify_coverage.CoverageGateError,
                "utilities/dataio/new_reader.py",
            ):
                verify_coverage.check_coverage_payload(payload)

    def test_rejects_a_module_regression_even_when_total_is_high(self):
        payload = _payload(
            {
                path: (0.0 if path.endswith("camera.py") else 100.0)
                for path in verify_coverage.MINIMUM_MODULE_COVERAGE
            }
        )

        with self.assertRaisesRegex(verify_coverage.CoverageGateError, "camera.py"):
            verify_coverage.check_coverage_payload(payload)


    def test_rejects_missing_or_invalid_statement_counts(self):
        path = "web/backend/tango_gateway.py"
        payload = _payload(
            dict.fromkeys(verify_coverage.MINIMUM_MODULE_COVERAGE, 100.0)
        )
        for counts in (
            {},
            {"covered_lines": 100},
            {"covered_lines": None, "num_statements": 100},
            {"covered_lines": "100", "num_statements": 100},
            {"covered_lines": True, "num_statements": 1},
            {"covered_lines": 100.5, "num_statements": 100},
            {"covered_lines": float("nan"), "num_statements": 100},
            {"covered_lines": -1, "num_statements": 100},
            {"covered_lines": 101, "num_statements": 100},
        ):
            with self.subTest(counts=counts):
                payload["files"][path]["summary"] = counts
                with self.assertRaisesRegex(verify_coverage.CoverageGateError, path):
                    verify_coverage.check_coverage_payload(payload)

    def test_rejects_zero_statements_in_a_required_module(self):
        path = "web/backend/tango_gateway.py"
        payload = _payload(
            dict.fromkeys(verify_coverage.MINIMUM_MODULE_COVERAGE, 100.0)
        )
        payload["files"][path] = _file_summary(0, 0)
        payload["totals"]["covered_lines"] -= 100
        payload["totals"]["num_statements"] -= 100

        with self.assertRaisesRegex(
            verify_coverage.CoverageGateError, f"no statements for {path}"
        ):
            verify_coverage.check_coverage_payload(payload)

    def test_rejects_totals_inconsistent_with_reported_files(self):
        payload = _payload(
            dict.fromkeys(verify_coverage.MINIMUM_MODULE_COVERAGE, 100.0)
        )
        for covered, statements in ((0, 0), (1, 1)):
            with self.subTest(covered=covered, statements=statements):
                payload["totals"] = {
                    "covered_lines": covered,
                    "num_statements": statements,
                }
                with self.assertRaisesRegex(
                    verify_coverage.CoverageGateError, "totals do not match"
                ):
                    verify_coverage.check_coverage_payload(payload)

    def test_cli_reports_missing_totals_as_a_gate_failure(self):
        payload = _payload(
            dict.fromkeys(verify_coverage.MINIMUM_MODULE_COVERAGE, 100.0)
        )
        with TemporaryDirectory() as directory:
            report = Path(directory) / "coverage.json"
            for totals in (None, {}):
                with self.subTest(totals=totals):
                    payload["totals"] = totals
                    report.write_text(json.dumps(payload), encoding="utf-8")
                    with patch("builtins.print") as print_message:
                        status = verify_coverage.main(["--json", str(report)])
                    self.assertEqual(status, 1)
                    self.assertIn("totals", print_message.call_args.args[0])

    def test_accepts_empty_ungated_files_and_uses_statement_counts(self):
        basler_path = "DeviceServers/cameras/basler/DS_Basler_camera.py"
        for basler, extra, passes in (
                ((1500, 5000), (50000, 50000), False),
            ((100, 100), (0, 2500), True),
        ):
            with self.subTest(basler=basler, extra=extra):
                payload = _payload(
                    dict.fromkeys(verify_coverage.MINIMUM_MODULE_COVERAGE, 100.0)
                )
                payload["files"][basler_path] = _file_summary(*basler)
                payload["files"]["empty.py"] = _file_summary(0, 0)
                payload["files"]["other.py"] = _file_summary(*extra)
                payload["totals"]["covered_lines"] += basler[0] + extra[0] - 100
                payload["totals"]["num_statements"] += basler[1] + extra[1] - 100

                if passes:
                    percentages = verify_coverage.check_coverage_payload(payload)
                    self.assertEqual(percentages["empty.py"], 100.0)
                    self.assertEqual(percentages["other.py"], 0.0)
                else:
                    with self.assertRaisesRegex(
                        verify_coverage.CoverageGateError, "total: 57.8% < 90.0%"
                    ):
                        verify_coverage.check_coverage_payload(payload)

    def test_exact_ninety_percent_and_rounding_boundary(self):
        self.assertEqual(verify_coverage.MINIMUM_TOTAL_COVERAGE, 90.0)
        path = "DeviceServers/cameras/basler/DS_Basler_camera.py"
        payload = _payload(dict.fromkeys(verify_coverage.MINIMUM_MODULE_COVERAGE, 100))
        # The other modules are fully covered. Keep Basler above its own floor.
        others = payload["totals"]["num_statements"] - 100
        statements = others // 5
        covered = (others + statements) * 9 // 10 - others
        payload["files"][path] = _file_summary(covered, statements)
        totals = payload["totals"]
        totals.update(covered_lines=others + covered, num_statements=others + statements)
        self.assertEqual(totals["covered_lines"] * 10, totals["num_statements"] * 9)
        verify_coverage.check_coverage_payload(payload)

        payload["files"][path]["summary"]["num_statements"] += 1
        totals["num_statements"] += 1
        self.assertEqual(round(100 * totals["covered_lines"] / totals["num_statements"], 1), 90.0)
        with self.assertRaisesRegex(verify_coverage.CoverageGateError, "statements < 90.0%"):
            verify_coverage.check_coverage_payload(payload)
