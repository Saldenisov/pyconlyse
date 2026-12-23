import base64
import io
import json
import subprocess
import sys
import tempfile
import types
import unittest
from contextlib import nullcontext, redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from scripts.refactor import benchmark_tango_restarts as benchmark
from scripts.refactor.verify_refactor import RefactorToolError


class TestTangoRestartBenchmark(unittest.TestCase):
    COMMIT = "a" * 40
    SERVERS = ("DS_DG645/main", "DS_HAMAMATSU_STREAK/main")

    def _write_approval(self, directory: Path, target: str = "everest") -> Path:
        path = directory / "restart-benchmark-approval.toml"
        expiry = (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat().replace(
            "+00:00", "Z"
        )
        path.write_text(
            "\n".join(
                (
                    f'commit = "{self.COMMIT}"',
                    'servers = ["DS_DG645/main", "DS_HAMAMATSU_STREAK/main"]',
                    'approver = "Lab operator"',
                    "hardware_safe = true",
                    f'expires_at_utc = "{expiry}"',
                    f'target = "{target}"',
                    "",
                )
            ),
            encoding="utf-8",
        )
        return path

    def test_targets_are_fixed_for_everest_and_elysium2(self):
        everest = benchmark.TANGO_RESTART_TARGETS["everest"]
        elysium2 = benchmark.TANGO_RESTART_TARGETS["elysium2"]
        self.assertEqual(everest.ssh_host, "elyse@10.20.30.202")
        self.assertEqual(everest.starter_device, "tango/admin/everest")
        self.assertEqual(elysium2.ssh_host, "elysium2")
        self.assertEqual(elysium2.repository, r"C:\dev\pyconlyse")
        self.assertEqual(elysium2.starter_device, "tango/admin/elysium2")

    def test_readiness_device_parser_binds_only_requested_servers(self):
        devices = benchmark.parse_readiness_devices(
            ["DS_DG645/main=sys/dg645/1"], self.SERVERS
        )
        self.assertEqual(devices, {"DS_DG645/main": "sys/dg645/1"})
        with self.assertRaisesRegex(RefactorToolError, "unrequested server"):
            benchmark.parse_readiness_devices(["DS_OTHER/main=sys/dg645/1"], self.SERVERS)
        with self.assertRaisesRegex(RefactorToolError, "Unsafe Tango readiness device"):
            benchmark.parse_readiness_devices(["DS_DG645/main=sys/dg645/1;whoami"], self.SERVERS)
        with self.assertRaisesRegex(RefactorToolError, "repeated"):
            benchmark.parse_readiness_devices(
                ["DS_DG645/main=sys/dg645/1", "DS_DG645/main=sys/dg645/2"], self.SERVERS
            )

    def test_duration_bounds_reject_polling_that_can_overload_starter(self):
        self.assertEqual(
            benchmark.validate_duration(0.10, name="poll interval", minimum=0.05, maximum=1.0),
            0.10,
        )
        with self.assertRaisesRegex(RefactorToolError, "poll interval"):
            benchmark.validate_duration(0.01, name="poll interval", minimum=0.05, maximum=1.0)

    def test_powershell_instruments_stop_launch_registration_readiness_and_failure(self):
        script = benchmark.build_benchmark_powershell(
            self.SERVERS,
            self.COMMIT,
            benchmark.TANGO_RESTART_TARGETS["everest"],
            readiness_devices={"DS_DG645/main": "sys/dg645/1"},
        )
        self.assertIn("time.monotonic_ns()", script)
        self.assertIn("'stop_request'", script)
        self.assertIn("'stop_confirmation'", script)
        self.assertIn("phase_prefix + '_request'", script)
        self.assertIn("phase_prefix + '_registration'", script)
        self.assertIn("'admin_readiness'", script)
        self.assertIn("'device_readiness'", script)
        self.assertIn("'recovery_start'", script)
        self.assertIn("starter.command_inout('DevGetRunningServers', True)", script)
        self.assertIn("starter.command_inout('DevGetStopServers', True)", script)
        self.assertIn("DeviceProxy(device).ping()", script)
        self.assertTrue(script.isascii())  # Windows PowerShell 5.1 native stdin.
        self.assertIn(
            "$code | conda run --no-capture-output -n pyconlyse39 python -", script
        )
        self.assertIn(benchmark.MEASUREMENT_PREFIX, script)
        self.assertIn("poll_interval_s = 0.1", script)
        self.assertIn("remote worktree is dirty", script)
        self.assertNotIn("HardKillServer", script)
        self.assertNotIn("taskkill", script)
        self.assertNotIn("PDU", script)

    def test_ssh_command_keeps_remote_payload_encoded(self):
        script = benchmark.build_benchmark_powershell(
            [self.SERVERS[0]], self.COMMIT, benchmark.TANGO_RESTART_TARGETS["elysium2"]
        )
        command = benchmark.build_ssh_command(
            benchmark.TANGO_RESTART_TARGETS["elysium2"].ssh_host, script
        )
        self.assertEqual(command[:2], ("ssh", "elysium2"))
        self.assertEqual(base64.b64decode(command[-1]).decode("utf-16le"), script)

    def test_parser_retains_remote_failure_measurement(self):
        line = benchmark.MEASUREMENT_PREFIX + json.dumps(
            {
                "schema_version": 1,
                "server": "DS_DG645/main",
                "outcome": "failed",
                "total_duration_ms": 701.2,
                "phases": {"start_registration": {"status": "timeout"}},
            }
        )
        records = benchmark.parse_measurements("status\n" + line + "\n")
        self.assertEqual(records[0]["outcome"], "failed")
        with self.assertRaisesRegex(RefactorToolError, "invalid measurement JSON"):
            benchmark.parse_measurements(benchmark.MEASUREMENT_PREFIX + "{")

    # (Starter running, Starter stopped, Tango exported, Tango PID)
    OLD = (True, False, True, 101)
    STOPPED = (False, True, False, 101)
    NEW = (True, False, True, 202)

    def _probe(
        self, samples, *, fail=False, start_error=False, stop_error=False, stamps=None
    ):
        server = self.SERVERS[0]
        device = "sys/dg645/1"
        script = benchmark.build_benchmark_powershell(
            self.SERVERS if stop_error else [server],
            self.COMMIT,
            benchmark.TANGO_RESTART_TARGETS["everest"],
            readiness_devices={server: device} if stamps is not None else {},
            timeout_s=1.0,
            poll_interval_s=0.25,
        )
        remote_code = script.split("$code = @'\n", 1)[1].split("\n'@\n", 1)[0]
        actions = []
        pings = []
        samples = list(samples)
        timestamps = iter(stamps or ())
        now_ns = 0

        def sleep(interval):
            nonlocal now_ns
            now_ns += int(interval * 1_000_000_000)

        def command_inout(command, value):
            if command in ("DevGetRunningServers", "DevGetStopServers"):
                self.assertIs(value, True)
                up, down = samples[0][:2]
                present = up if command == "DevGetRunningServers" else down
                return [server] if present else []
            actions.append((command, value))
            self.assertEqual(value, server)
            self.assertIn(command, ("DevStop", "DevStart"))
            if command == "DevStop" and stop_error:
                raise RuntimeError("simulated stop failure")
            if command == "DevStart" and start_error:
                raise RuntimeError("ALREADY_RUNNING")

        def get_device_info(name):
            self.assertEqual(name, "dserver/" + server)
            _, _, exported, pid = samples[0]
            if len(samples) > 1:
                samples.pop(0)
            return types.SimpleNamespace(
                exported=exported, pid=pid, started_date=f"export-{pid}"
            )

        def read_attributes(fields):
            if not stamps:
                raise RuntimeError("legacy device")
            values = {
                "process_started_at_utc": next(timestamps),
                "initialization_started_at_utc": "2026-12-22T00:00:30+00:00",
                "initialization_completed_at_utc": "2026-12-22T00:00:41+00:00",
                "initialization_state": "NOT_INITIALIZED",
            }
            return [
                types.SimpleNamespace(value=values[key], has_failed=False)
                for key in fields
            ]

        def proxy(name):
            if name == "tango/admin/everest":
                return types.SimpleNamespace(command_inout=command_inout)
            self.assertIn(name, ("dserver/" + server, device))
            return types.SimpleNamespace(
                ping=lambda: pings.append(name), read_attributes=read_attributes
            )

        database = types.SimpleNamespace(get_device_info=get_device_info)
        tango = types.SimpleNamespace(DeviceProxy=proxy, Database=lambda: database)
        clock = types.SimpleNamespace(monotonic_ns=lambda: now_ns, sleep=sleep)
        output = io.StringIO()
        failure = self.assertRaisesRegex(RuntimeError, "benchmark failed")
        with patch.dict(sys.modules, {"tango": tango, "time": clock}):
            with redirect_stdout(output), failure if fail else nullcontext():
                exec(remote_code, {"__name__": "__benchmark_test__"})
        records = benchmark.parse_measurements(output.getvalue())
        self.assertEqual([item["server"] for item in records], [server])
        self.assertEqual(records[0]["outcome"], "failed" if fail else "ok")
        self.assertTrue(all(value == server for _, value in actions))
        return records[0], [name for name, _ in actions], pings

    def test_probe_separates_starter_list_and_database_transition_times(self):
        record, actions, pings = self._probe([
            self.OLD,
            (False, True, True, 101), self.STOPPED,
            (True, True, True, 202), self.NEW,
        ])
        self.assertEqual(actions, ["DevStop", "DevStart"])
        self.assertEqual(pings, ["dserver/" + self.SERVERS[0]])
        phases = record["phases"]
        self.assertEqual(phases["precheck"]["pid"], 101)
        self.assertEqual(phases["stop_confirmation"]["first_list_match_ms"], 0)
        self.assertEqual(phases["stop_confirmation"]["first_export_match_ms"], 250)
        self.assertEqual(phases["start_registration"]["first_export_match_ms"], 0)
        self.assertEqual(phases["start_registration"]["first_list_match_ms"], 250)
        self.assertEqual(phases["start_registration"]["pid"], 202)
        self.assertEqual(record["total_duration_ms"], 500)

    def test_start_error_waits_for_new_export_before_accepting_late_registration(self):
        record, actions, _ = self._probe(
            [self.OLD, self.STOPPED, self.OLD, self.NEW], start_error=True
        )
        self.assertEqual(actions, ["DevStop", "DevStart"])
        self.assertEqual(record["phases"]["start_request"]["status"], "error")
        self.assertEqual(record["phases"]["start_registration"]["polls"], 2)

    def test_old_export_after_start_error_never_passes_or_triggers_another_start(self):
        record, actions, pings = self._probe(
            [self.OLD, self.STOPPED, self.OLD], fail=True, start_error=True
        )
        self.assertEqual(actions, ["DevStop", "DevStart"])
        self.assertEqual(pings, [])
        self.assertEqual(record["phases"]["start_registration"]["status"], "timeout")
        self.assertEqual(record["phases"]["start_registration"]["pid"], 101)
        self.assertEqual(record["recovery"], "skipped")

    def test_stop_timeout_and_inconsistent_precheck_do_not_start_server(self):
        for samples, expected in (
            ([self.OLD, (False, True, True, 101)], ["DevStop"]),
            ([(True, True, True, 101)], []),
            ([(False, False, False, 0)], []),
            ([(False, True, True, 101)], []),
        ):
            with self.subTest(samples=samples):
                _, actions, _ = self._probe(samples, fail=True)
                self.assertEqual(actions, expected)

    def test_acknowledged_slow_launch_is_not_replayed_on_timeout(self):
        _, actions, _ = self._probe([self.OLD, self.STOPPED], fail=True)
        self.assertEqual(actions, ["DevStop", "DevStart"])

    def test_recovery_requires_confirmed_stopped_and_preserves_failed_result(self):
        record, actions, _ = self._probe(
            [self.OLD] + [self.STOPPED] * 6 + [self.NEW],
            start_error=True, fail=True,
        )
        self.assertEqual(actions, ["DevStop", "DevStart", "DevStart"])
        self.assertEqual(record["recovery"], "ok")

    def test_optional_device_lifecycle_is_observed_independently_of_ping(self):
        old = "2026-12-21T11:00:00+00:00"
        new = "2026-12-22T00:00:25+00:00"
        for stamps, failed in (
            ([old, new], False), ([old, old], True), ([new, old], True),
            ([old, ""], True), ([], False),
        ):
            with self.subTest(stamps=stamps):
                record, actions, pings = self._probe(
                    [self.OLD, self.STOPPED, self.NEW], stamps=stamps, fail=failed
                )
                self.assertEqual(actions, ["DevStop", "DevStart"])
                self.assertEqual(pings[-1], "sys/dg645/1")
                after = record["phases"]["device_after"]
                if stamps:
                    self.assertEqual(
                        after.get("process_started_at_utc", ""), stamps[-1]
                    )
                    self.assertEqual(after["initialization_state"], "NOT_INITIALIZED")
                    self.assertEqual(
                        after["initialization_completed_at_utc"],
                        "2026-12-22T00:00:41+00:00",
                    )
                else:
                    self.assertEqual(after["status"], "unavailable")

    def test_probe_aborts_after_first_failure_and_preserves_later_server(self):
        record, actions, _ = self._probe([self.OLD], stop_error=True, fail=True)
        self.assertEqual(actions, ["DevStop"])
        self.assertIn("simulated stop failure", record["error"])

    def test_cli_fails_on_incomplete_or_failed_measurements_even_with_exit_zero(self):
        first, second = self.SERVERS
        ok = {"server": first, "outcome": "ok"}
        failed = {"server": second, "outcome": "failed"}
        argv = [
            "--target", "everest", "--expected-commit", self.COMMIT,
            "--server", first, "--server", second, "--apply",
            "--approval-file", "mock.toml", "--output", "mock.json",
        ]
        for records in ((ok,), (ok, ok), (ok, failed)):
            run = benchmark.BenchmarkRun("everest", self.COMMIT, records, 0, "")
            with patch.object(benchmark, "run_benchmark", return_value=run):
                with patch.object(benchmark, "write_report") as write:
                    with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                        self.assertEqual(benchmark.main(argv), 1)
                    write.assert_called_once()

    def test_report_has_success_failure_and_duration_summary(self):
        run = benchmark.BenchmarkRun(
            target="everest",
            expected_commit=self.COMMIT,
            returncode=1,
            stderr="remote failure",
            requested_servers=("a/b", "c/d"),
            measurements=(
                {"server": "a/b", "outcome": "ok", "total_duration_ms": 100.0},
                {"server": "c/d", "outcome": "failed", "total_duration_ms": 300.0},
            ),
        )
        report = benchmark.build_report(run)
        self.assertEqual(report["successful_servers"], 1)
        self.assertEqual(report["failed_servers"], 1)
        self.assertEqual(report["requested_server_count"], 2)
        self.assertEqual(report["total_duration_ms"], {"min": 100.0, "median": 200.0, "max": 300.0})
        self.assertEqual(report["transport_returncode"], 1)

    def test_report_keeps_requested_count_when_transport_fails_before_a_record(self):
        report = benchmark.build_report(
            benchmark.BenchmarkRun(
                target="elysium2",
                expected_commit=self.COMMIT,
                returncode=255,
                stderr="ssh: connect to host elysium2 failed",
                requested_servers=self.SERVERS,
                measurements=(),
            )
        )
        self.assertEqual(report["requested_server_count"], 2)
        self.assertEqual(report["server_count"], 0)
        self.assertEqual(report["failed_servers"], 0)
        self.assertEqual(report["transport_returncode"], 255)

    def test_output_must_be_external_json_and_is_parseable(self):
        report = {"schema_version": 1, "measurements": []}
        with tempfile.TemporaryDirectory() as temp_dir:
            output = Path(temp_dir) / "results.json"
            written = benchmark.write_report(output, report)
            self.assertEqual(json.loads(written.read_text(encoding="utf-8")), report)
            with self.assertRaisesRegex(RefactorToolError, "suffix"):
                benchmark.write_report(Path(temp_dir) / "results.txt", report)
        with self.assertRaisesRegex(RefactorToolError, "absolute"):
            benchmark.write_report("relative.json", report)

    def test_approval_requires_matching_target_binding(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = self._write_approval(Path(temp_dir), target="elysium2")
            with self.assertRaisesRegex(RefactorToolError, "Approval target"):
                benchmark.load_benchmark_approval(
                    path,
                    self.COMMIT,
                    self.SERVERS,
                    benchmark.TANGO_RESTART_TARGETS["everest"],
                )

    def test_run_benchmark_parses_output_without_contacting_a_remote_host(self):
        measurement = {
            "schema_version": 1,
            "server": self.SERVERS[0],
            "outcome": "ok",
            "total_duration_ms": 123.4,
            "phases": {},
        }
        captured = {}

        def runner(argv, **kwargs):
            captured["argv"] = argv
            captured["kwargs"] = kwargs
            return subprocess.CompletedProcess(
                argv,
                0,
                benchmark.MEASUREMENT_PREFIX + json.dumps(measurement) + "\n",
                "",
            )

        with tempfile.TemporaryDirectory() as temp_dir:
            approval = self._write_approval(Path(temp_dir))
            with redirect_stdout(io.StringIO()):
                run = benchmark.run_benchmark(
                    benchmark.TANGO_RESTART_TARGETS["everest"],
                    self.SERVERS,
                    self.COMMIT,
                    approval,
                    runner=runner,
                )
        self.assertEqual(run.returncode, 0)
        self.assertEqual(run.measurements, (measurement,))
        self.assertEqual(captured["argv"][:2], ("ssh", "elyse@10.20.30.202"))
        self.assertFalse(captured["kwargs"]["check"])
        self.assertTrue(captured["kwargs"]["capture_output"])

    def test_dry_run_never_calls_remote_runner(self):
        output = io.StringIO()
        with redirect_stdout(output):
            result = benchmark.main(
                [
                    "--target",
                    "everest",
                    "--server",
                    self.SERVERS[0],
                    "--expected-commit",
                    self.COMMIT,
                ]
            )
        self.assertEqual(result, 0)
        self.assertIn("Dry run", output.getvalue())
        self.assertIn("No Tango, SSH, or remote commands executed.", output.getvalue())

    def test_apply_requires_external_approval_and_report_path(self):
        with self.assertRaisesRegex(RefactorToolError, "approval-file"):
            benchmark.main(
                [
                    "--apply",
                    "--target",
                    "everest",
                    "--server",
                    self.SERVERS[0],
                    "--expected-commit",
                    self.COMMIT,
                ]
            )
        with self.assertRaisesRegex(RefactorToolError, "--output"):
            benchmark.main(
                [
                    "--apply",
                    "--target",
                    "everest",
                    "--server",
                    self.SERVERS[0],
                    "--expected-commit",
                    self.COMMIT,
                    "--approval-file",
                    "/tmp/unused.toml",
                ]
            )


if __name__ == "__main__":
    unittest.main()
