import base64
import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional
from unittest.mock import patch

from scripts.refactor import deploy_everest, restart_tango_servers, verify_refactor


class TestRefactorTooling(unittest.TestCase):
    def test_verification_checks_unstaged_and_staged_tracked_diffs(self):
        commands = verify_refactor.build_verification_commands()
        argv = [command.argv for command in commands]
        self.assertIn(("git", "diff", "--check"), argv)
        self.assertIn(("git", "diff", "--cached", "--check"), argv)
        self.assertTrue(all(command.cwd == verify_refactor.PROJECT_ROOT for command in commands))

    def test_quick_verification_lints_only_changed_python_files(self):
        changed_files = (
            "DeviceServers/base/general.py",
            "tests/device_servers/base/test_base_behaviors.py",
        )
        commands = verify_refactor.build_verification_commands(changed_files=changed_files)
        argv = [command.argv for command in commands]
        compileall = next(command for command in argv if "compileall" in command)
        ruff = next(command for command in argv if "ruff" in command)
        self.assertIn("tests", compileall)
        self.assertIn("gui/controllers/openers", compileall)
        self.assertIn("utilities", compileall)
        self.assertEqual(
            ruff,
            (
                "conda",
                "run",
                "-n",
                "pyconlyse312",
                "ruff",
                "check",
                "--select",
                "F",
                *changed_files,
            ),
        )

    def test_quick_verification_omits_ruff_when_no_python_files_changed(self):
        commands = verify_refactor.build_verification_commands()
        self.assertFalse(any("ruff" in command.argv for command in commands))

    def test_changed_python_files_combines_git_sources_and_filters_scope(self):
        outputs = iter(
            (
                "DeviceServers/base/general.py\nREADME.md\n",
                "tests/unit/test_refactor_tooling.py\n",
                "web/frontend/src/App.js\nscripts/refactor/new_check.py\n",
            )
        )

        def runner(argv, **kwargs):
            self.assertEqual(kwargs["cwd"], verify_refactor.PROJECT_ROOT)
            self.assertTrue(kwargs["check"])
            self.assertTrue(kwargs["capture_output"])
            self.assertTrue(kwargs["text"])
            return subprocess.CompletedProcess(argv, 0, next(outputs), "")

        self.assertEqual(
            verify_refactor.changed_python_files(runner),
            (
                "DeviceServers/base/general.py",
                "scripts/refactor/new_check.py",
                "tests/unit/test_refactor_tooling.py",
            ),
        )

    def test_changed_python_files_uses_head_parent_in_clean_checkout(self):
        calls = []
        outputs = iter(("", "", "", "DeviceServers/base/general.py\nREADME.md\n"))

        def runner(argv, **_kwargs):
            calls.append(tuple(argv))
            return subprocess.CompletedProcess(argv, 0, next(outputs), "")

        self.assertEqual(
            verify_refactor.changed_python_files(runner),
            ("DeviceServers/base/general.py",),
        )
        self.assertEqual(
            calls[-1],
            ("git", "diff", "--name-only", "--diff-filter=ACMR", "HEAD^", "HEAD"),
        )

    def test_non_python_dirty_files_do_not_disable_head_parent_fallback(self):
        outputs = iter(
            (
                "",
                "",
                "tmp/pdfs/manual.pdf\nREADME.md\n",
                "DeviceServers/base/general.py\n",
            )
        )

        def runner(argv, **_kwargs):
            return subprocess.CompletedProcess(argv, 0, next(outputs), "")

        self.assertEqual(
            verify_refactor.changed_python_files(runner),
            ("DeviceServers/base/general.py",),
        )

    def test_changed_python_files_excludes_non_software_test_lanes(self):
        outputs = iter(
            (
                "tests/manual/netio/netio_state_probe.py\n",
                "tests/integration/test_main_app_integration.py\n",
                "tests/legacy/test_simple.py\ntests/unit/test_refactor_tooling.py\n",
            )
        )

        def runner(argv, **_kwargs):
            return subprocess.CompletedProcess(argv, 0, next(outputs), "")

        self.assertEqual(
            verify_refactor.changed_python_files(runner),
            ("tests/unit/test_refactor_tooling.py",),
        )

    def test_shared_dataio_changes_are_compiled_and_linted_in_quick_and_full_gates(self):
        changed_files = ("utilities/dataio/ascii_opener.py",)
        expected_ruff = (
            "conda",
            "run",
            "-n",
            "pyconlyse312",
            "ruff",
            "check",
            "--select",
            "F",
            *changed_files,
        )
        for full in (False, True):
            commands = verify_refactor.build_verification_commands(
                full=full,
                changed_files=changed_files,
            )
            argv = [command.argv for command in commands]
            compileall = next(command for command in argv if "compileall" in command)
            ruff = next(command for command in argv if "ruff" in command)
            self.assertIn("utilities", compileall)
            self.assertEqual(ruff, expected_ruff)

    def test_changed_python_files_includes_shared_dataio_not_utility_scratch_scripts(self):
        outputs = iter(
            (
                "utilities/dataio/ascii_opener.py\nutilities/mytests/socket_CLIENT.py\n",
                "",
                "utilities/prev_projects/old_reader.py\n",
            )
        )

        def runner(argv, **_kwargs):
            return subprocess.CompletedProcess(argv, 0, next(outputs), "")

        self.assertEqual(
            verify_refactor.changed_python_files(runner),
            ("utilities/dataio/ascii_opener.py",),
        )

    def test_full_verification_is_software_only_and_includes_frontend(self):
        changed_files = ("DeviceServers/base/general.py",)
        commands = verify_refactor.build_verification_commands(
            full=True,
            include_frontend=True,
            changed_files=changed_files,
        )
        argv = [command.argv for command in commands]
        tooling = next(
            command
            for command in argv
            if "tests/unit/test_refactor_tooling.py" in command
        )
        self.assertIn("--deny-network", tooling)
        self.assertIn("tests/unit/test_network_isolation.py", tooling)
        coverage_report = next(args for args in argv if "coverage" in args and "report" in args)
        self.assertEqual(coverage_report[-2:], ("--fail-under", "90"))
        ruff = next(command for command in argv if "ruff" in command)
        self.assertEqual(
            ruff,
            (
                "conda",
                "run",
                "-n",
                "pyconlyse312",
                "ruff",
                "check",
                "--select",
                "F",
                *changed_files,
            ),
        )
        self.assertIn(
            (
                "conda",
                "run",
                "-n",
                "pyconlyse312",
                "python",
                "-m",
                "coverage",
                "run",
                "--rcfile",
                ".coveragerc",
                "-m",
                "pytest",
                "--strict-config",
                "--deny-network",
            ),
            argv,
        )
        self.assertIn(
            (
                "conda",
                "run",
                "-n",
                "pyconlyse312",
                "python",
                "scripts/refactor/verify_coverage.py",
                "--json",
                ".coverage-refactor.json",
            ),
            argv,
        )
        npm = verify_refactor.npm_executable()
        self.assertIn((npm, "ci", "--legacy-peer-deps"), argv)
        self.assertIn(
            "--collectCoverageFrom=src/**/*.{js,jsx}",
            verify_refactor.FRONTEND_COVERAGE_ARGS,
        )
        self.assertIn(
            (
                npm,
                "test",
                "--",
                "--watchAll=false",
                *verify_refactor.FRONTEND_COVERAGE_ARGS,
            ),
            argv,
        )
        self.assertIn((npm, "run", "build"), argv)

    def test_frontend_gate_keeps_the_three_original_modules_independent(self):
        args = verify_refactor.FRONTEND_COVERAGE_ARGS
        pattern_args = [arg.split("=", 1)[1] for arg in args if arg.startswith("--collectCoverageFrom=")]
        self.assertEqual(pattern_args, [
            "src/**/*.{js,jsx}", "!src/**/__tests__/**", "!src/**/__mocks__/**",
            "!src/**/*.{test,spec}.{js,jsx}", "!src/setupTests.js",
        ])
        (threshold,) = (arg.split("=", 1)[1] for arg in args if arg.startswith("--coverageThreshold="))
        groups = json.loads(threshold)
        self.assertEqual(groups.pop("global"), {
            "branches": 70, "functions": 70, "lines": 75, "statements": 75,
        })
        self.assertEqual({name: row["branches"] for name, row in groups.items()}, {
            "src/api/csrfRequest.js": -1, "src/api/treatmentClient.js": -2,
            "src/utils/deviceFamily.js": 100,
        })
        for row in groups.values():
            for metric in ("functions", "lines", "statements"):
                self.assertEqual(row[metric], 100)

    def test_frontend_commands_use_platform_specific_npm_executable(self):
        with patch.object(verify_refactor.sys, "platform", "win32"):
            windows_commands = verify_refactor.build_verification_commands(include_frontend=True)
        with patch.object(verify_refactor.sys, "platform", "linux"):
            posix_commands = verify_refactor.build_verification_commands(include_frontend=True)

        windows_argv = [
            command.argv for command in windows_commands if command.cwd.name == "frontend"
        ]
        posix_argv = [command.argv for command in posix_commands if command.cwd.name == "frontend"]
        self.assertEqual([command[0] for command in windows_argv], ["npm.cmd"] * 3)
        self.assertEqual([command[0] for command in posix_argv], ["npm"] * 3)

    def test_deploy_tests_exact_sha_in_detached_worktree_before_fast_forward(self):
        commit = "a" * 40
        script = deploy_everest.build_deploy_powershell("develop", commit)
        self.assertIn("function Invoke-Native", script)
        self.assertIn("$LASTEXITCODE", script)
        self.assertIn(f"git worktree add --detach -- $testWorktree {commit}", script)
        self.assertIn("python scripts/refactor/verify_refactor.py --apply --full", script)
        self.assertIn("git worktree remove --force -- $testWorktree", script)
        self.assertIn(f"git merge --ff-only {commit}", script)
        self.assertLess(
            script.index("python scripts/refactor/verify_refactor.py --apply --full"),
            script.index(f"git merge --ff-only {commit}"),
        )
        self.assertNotIn("reset --hard", script)
        self.assertNotIn("taskkill", script)
        self.assertNotIn("DevStart", script)

    def test_ssh_command_encodes_powershell_without_shell_interpolation(self):
        command = deploy_everest.build_ssh_command("elyse@10.20.30.202", "Write-Output 'ok'")
        self.assertEqual(command[:2], ("ssh", "elyse@10.20.30.202"))
        self.assertIn("-EncodedCommand", command)
        encoded = command[-1]
        self.assertEqual(base64.b64decode(encoded).decode("utf-16le"), "Write-Output 'ok'")

    def test_deploy_refuses_dirty_local_tree(self):
        def runner(argv, **_kwargs):
            if tuple(argv[:3]) == ("git", "status", "--porcelain"):
                return subprocess.CompletedProcess(argv, 0, " M web/frontend/src/PumpProbeV0.js\n", "")
            raise AssertionError(f"Unexpected command: {argv}")

        with self.assertRaisesRegex(verify_refactor.RefactorToolError, "worktree is dirty"):
            deploy_everest.assert_clean_local_tree(runner)

    def test_deploy_refuses_when_local_head_differs_from_origin(self):
        def runner(argv, **_kwargs):
            self.assertEqual(tuple(argv), ("git", "rev-parse", "HEAD"))
            return subprocess.CompletedProcess(argv, 0, "a" * 40 + "\n", "")

        with self.assertRaisesRegex(verify_refactor.RefactorToolError, "local HEAD"):
            deploy_everest.assert_local_head("b" * 40, runner)

    def _write_approval(
        self,
        directory: Path,
        *,
        commit: str,
        servers: list[str],
        expires_at: datetime,
        hardware_safe: bool = True,
        target: Optional[str] = None,
    ) -> Path:
        lines = [
            f'commit = "{commit}"',
            "servers = [" + ", ".join(f'\"{server}\"' for server in servers) + "]",
        ]
        if target is not None:
            lines.append(f'target = "{target}"')
        lines.extend(
            [
                'approver = "Lab operator"',
                f"hardware_safe = {'true' if hardware_safe else 'false'}",
                f'expires_at_utc = "{expires_at.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")}"',
                "",
            ]
        )
        approval = directory / "restart-approval.toml"
        approval.write_text("\n".join(lines), encoding="utf-8")
        return approval

    def test_restart_accepts_external_approval_bound_to_commit_and_ordered_servers(self):
        commit = "b" * 40
        servers = ["DS_DG645/main", "DS_HAMAMATSU_STREAK/main"]
        with tempfile.TemporaryDirectory() as temp_dir:
            approval_path = self._write_approval(
                Path(temp_dir),
                commit=commit,
                servers=servers,
                expires_at=datetime.now(timezone.utc) + timedelta(minutes=10),
            )
            approval = restart_tango_servers.load_restart_approval(approval_path, commit, servers)
        self.assertEqual(approval.servers, tuple(servers))
        self.assertEqual(approval.approver, "Lab operator")

    def test_restart_rejects_approval_with_wrong_server_order_or_expiry(self):
        commit = "c" * 40
        servers = ["DS_DG645/main", "DS_HAMAMATSU_STREAK/main"]
        with tempfile.TemporaryDirectory() as temp_dir:
            temp_path = Path(temp_dir)
            approval_path = self._write_approval(
                temp_path,
                commit=commit,
                servers=list(reversed(servers)),
                expires_at=datetime.now(timezone.utc) + timedelta(minutes=10),
            )
            with self.assertRaisesRegex(verify_refactor.RefactorToolError, "ordered servers"):
                restart_tango_servers.load_restart_approval(approval_path, commit, servers)
            approval_path = self._write_approval(
                temp_path,
                commit=commit,
                servers=servers,
                expires_at=datetime.now(timezone.utc) - timedelta(seconds=1),
            )
            with self.assertRaisesRegex(verify_refactor.RefactorToolError, "expired"):
                restart_tango_servers.load_restart_approval(approval_path, commit, servers)

    def test_restart_rejects_repository_approval_and_missing_apply_approval_file(self):
        commit = "d" * 40
        repository_approval = verify_refactor.PROJECT_ROOT / "restart-approval.toml"
        with self.assertRaisesRegex(verify_refactor.RefactorToolError, "outside the repository"):
            restart_tango_servers.load_restart_approval(
                repository_approval, commit, ["DS_DG645/main"]
            )
        with self.assertRaisesRegex(verify_refactor.RefactorToolError, "approval-file"):
            restart_tango_servers.main(
                ["--apply", "--server", "DS_DG645/main", "--expected-commit", commit]
            )

    def test_restart_script_is_sequential_polls_both_lists_and_never_hard_kills(self):
        commit = "e" * 40
        script = restart_tango_servers.build_restart_powershell(
            ["DS_DG645/main", "DS_HAMAMATSU_STREAK/main"], commit
        )
        self.assertIn("starter.command_inout('DevGetRunningServers', True)", script)
        self.assertIn("starter.command_inout('DevGetStopServers', True)", script)
        self.assertIn("for server in servers:\n    restart_one(server)", script)
        self.assertIn("DEVSTART_RETRY_OK", script)
        self.assertIn("$LASTEXITCODE", script)
        self.assertNotIn("HardKillServer", script)
        self.assertNotIn("taskkill", script)
        self.assertNotIn("PDU", script)

    def test_restart_supports_approved_elysium2_target_and_emits_timing(self):
        commit = "9" * 40
        servers = ["DS_DG645/main"]
        with tempfile.TemporaryDirectory() as temp_dir:
            approval_path = self._write_approval(
                Path(temp_dir),
                commit=commit,
                servers=servers,
                target="elysium2",
                expires_at=datetime.now(timezone.utc) + timedelta(minutes=10),
            )
            approval = restart_tango_servers.load_restart_approval(
                approval_path,
                commit,
                servers,
                target="elysium2",
            )
        self.assertEqual(approval.target, "elysium2")

        target = restart_tango_servers.resolve_tango_restart_target("elysium2")
        self.assertEqual(target.ssh_host, "elysium2")
        self.assertEqual(target.starter_device, "tango/admin/elysium2")
        script = restart_tango_servers.build_restart_powershell(
            servers,
            commit,
            repository=target.repository,
            environment=target.environment,
            starter_device=target.starter_device,
            target_name=target.name,
        )
        self.assertIn("TANGO_RESTART_TIMING", script)
        self.assertIn("poll_interval_s = 0.2", script)
        self.assertIn("timeout_s = 30.0", script)
        self.assertIn("tango/admin/elysium2", script)

    def test_restart_rejects_approval_for_another_target(self):
        commit = "8" * 40
        servers = ["DS_DG645/main"]
        with tempfile.TemporaryDirectory() as temp_dir:
            approval_path = self._write_approval(
                Path(temp_dir),
                commit=commit,
                servers=servers,
                target="everest",
                expires_at=datetime.now(timezone.utc) + timedelta(minutes=10),
            )
            with self.assertRaisesRegex(verify_refactor.RefactorToolError, "target"):
                restart_tango_servers.load_restart_approval(
                    approval_path,
                    commit,
                    servers,
                    target="elysium2",
                )

    def test_windows_startup_launchers_wait_for_readiness_and_log_timing(self):
        startup_root = verify_refactor.PROJECT_ROOT / "bin" / "windows_startup"
        everest = (startup_root / "tango_windows_startup.cmd").read_text(encoding="utf-8")
        elysium2 = (startup_root / "start_elysium2.bat").read_text(encoding="utf-8")

        self.assertIn(":wait_for_port", everest)
        self.assertIn("DATABASE_READY", everest)
        self.assertIn("TANGO_STARTUP_COMPLETE", everest)
        self.assertIn("probe_tango_readiness.py", everest)
        self.assertIn("starter_for_host_running", everest)
        self.assertNotIn("Waiting for database to initialize (10 seconds)", everest)
        self.assertIn(":wait_for_starter", elysium2)
        self.assertIn("ELYSIUM2_STARTER_READY", elysium2)
        self.assertIn("ELYSIUM2_STARTER_COMPLETE", elysium2)

    def test_startup_setup_persists_validated_python_for_the_system_task(self):
        setup = (
            verify_refactor.PROJECT_ROOT
            / "bin"
            / "windows_startup"
            / "setup_tango_windows_startup.ps1"
        ).read_text(encoding="utf-8")

        self.assertIn('SetEnvironmentVariable("PYCONLYSE_PYTHON", $PythonExecutable, "Machine")', setup)
        self.assertIn("$previousPythonExecutable", setup)
        self.assertIn("Restored previous machine PYCONLYSE_PYTHON", setup)

    def test_invalid_server_names_are_rejected(self):
        with self.assertRaisesRegex(verify_refactor.RefactorToolError, "Unsafe Tango server"):
            verify_refactor.validate_servers(["DS/main; taskkill /f"])

    def test_scripts_run_directly_in_dry_run_mode(self):
        commands = [
            [sys.executable, "scripts/refactor/verify_refactor.py"],
            [sys.executable, "scripts/refactor/deploy_everest.py", "--branch", "develop"],
            [
                sys.executable,
                "scripts/refactor/restart_tango_servers.py",
                "--server",
                "DS_DG645/main",
                "--expected-commit",
                "f" * 40,
            ],
        ]
        for command in commands:
            completed = subprocess.run(command, capture_output=True, text=True, check=False)
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertIn("Dry run", completed.stdout)


if __name__ == "__main__":
    unittest.main()
