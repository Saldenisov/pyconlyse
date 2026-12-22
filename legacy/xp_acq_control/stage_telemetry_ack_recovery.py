"""Stage the watchdog for the installed XP unified ControlWindow release."""
import argparse
from pathlib import Path
import shutil


def replace_once(source, before, after):
    if source.count(before) != 1:
        raise ValueError("Unexpected deployed source near: " + before.splitlines()[0])
    return source.replace(before, after, 1)


def stage(installed_package, destination):
    source = (installed_package / "acquisition_control_gui.py").read_text(encoding="utf-8")
    source = replace_once(source, "import getpass\n", "import getpass\nimport subprocess\nimport sys\n")
    source = replace_once(source, '\nBUTTON_LABELS =', """
from .telemetry_ack_recovery import AckRestartWatchdog, stalled_ack_count


class RestartableAcquisitionControlRuntime(AcquisitionControlRuntime):
    def request_telemetry_restart(self, expected_ack_count):
        with self._lock:
            if self._backend is not None or stalled_ack_count(self.snapshot()) != expected_ack_count:
                raise RuntimeError("Telemetry recovered or cold restart is no longer allowed")
            self.request_shutdown()


BUTTON_LABELS =""")
    source = replace_once(
        source, "focales_staged_start=False):", "focales_staged_start=False, recovering_telemetry=False):")
    source = replace_once(source, "        self.closing = False\n        self.operator_supervised_test", """
        self.closing = False
        self.ack_watchdog = AckRestartWatchdog(recovering_telemetry)
        self.restart_after_shutdown = False
        self.operator_supervised_test""".lstrip("\n"))
    source = replace_once(source, "    def refresh(self):", """    def check_telemetry_restart(self, state):
        if self.demo or self.closing:
            return ""
        count = self.ack_watchdog.take_request(state)
        if count is None:
            return ""
        try:
            self.runtime._submit("request_telemetry_restart", expected_ack_count=count)
        except RuntimeError as error:
            return str(error)
        self.closing = self.restart_after_shutdown = True
        return "Everest telemetry ACK stalled; restarting this server after clean shutdown"

    def refresh(self):""")
    source = replace_once(
        source, "        self.alarm.set(application_alarm_text(state))",
        "        recovery_notice = self.check_telemetry_restart(state)\n"
        "        self.alarm.set(application_alarm_text(state) or recovery_notice)")
    source = replace_once(source, """        if self.closing and state["state"] == "FAULT":
            self.closing = False
        if self.closing and state.get("local_request_error"):
            self.closing = False""", """        if self.closing and (state["state"] == "FAULT" or state.get("local_request_error")):
            self.closing = self.restart_after_shutdown = False""")
    source = replace_once(source, '    parser.add_argument("--demo", action="store_true")',
        '    parser.add_argument("--demo", action="store_true")\n'
        '    parser.add_argument("--telemetry-recovery", action="store_true", help=argparse.SUPPRESS)')
    source = replace_once(source, "        runtime = AcquisitionControlRuntime(",
        "        runtime = RestartableAcquisitionControlRuntime(")
    source = replace_once(source, """        ControlWindow(root, view, server, args.config, entrypoint, args.demo,
                      application_guard=application_guard,
                      operator_supervised_test=flags["operator_supervised_test"],
                      focales_power_only=flags["focales_power_only"],
                      focales_staged_start=flags["focales_staged_start"])""",
        """        window = ControlWindow(root, view, server, args.config, entrypoint, args.demo,
                               application_guard=application_guard,
                               operator_supervised_test=flags["operator_supervised_test"],
                               focales_power_only=flags["focales_power_only"],
                               focales_staged_start=flags["focales_staged_start"],
                               recovering_telemetry=args.telemetry_recovery)""")
    source = replace_once(source, "    root.mainloop()\n    return 0\n", """    root.mainloop()
    if window.restart_after_shutdown and window.shutdown.completed:
        entry = os.path.abspath(entrypoint)
        config = os.path.abspath(args.config)
        try:
            subprocess.Popen([sys.executable, "-B", entry, "--config", config, "--telemetry-recovery"],
                             cwd=os.path.dirname(entry), close_fds=True)
        except OSError as error:
            failed = tk.Tk()
            failed.withdraw()
            messagebox.showerror("Acquisition telemetry server restart failed", str(error), parent=failed)
            failed.destroy()
            return 1
    return 0
""")
    compile(source, "acquisition_control_gui.py", "exec")
    destination.mkdir(parents=True, exist_ok=True)
    (destination / "acquisition_control_gui.py").write_text(source, encoding="utf-8")
    shutil.copyfile(str(Path(__file__).parent / "elyse_agent" / "telemetry_ack_recovery.py"),
                    str(destination / "telemetry_ack_recovery.py"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("installed_package", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    stage(args.installed_package, args.destination)
