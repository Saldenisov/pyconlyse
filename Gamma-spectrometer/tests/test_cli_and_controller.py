"""Exercise command entry points and the Arduino protocol without hardware."""

from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import h5py
import requests

from arduino_trigger_controller import create_arduino_controller, test_arduino_connection
from avantes_analysis import fit_mcr, read_mcr
from avantes_run import AvantesRun
from test_live_archive import make_archive


def reply(status=200, lamp=False, avantes=False, frequency="42.5"):
    return Mock(status_code=status, text=(
        f"Flash Lamp (Pin 7) <span class='{'on' if lamp else 'off'}'>{'ON' if lamp else 'OFF'}</span>"
        + " " * 200
        + f"Avantes (Pin 8) <span class='{'on' if avantes else 'off'}'>{'ON' if avantes else 'OFF'}</span>"
        + f" Frequency: {frequency} Hz"
    ))


class ControllerTests(unittest.TestCase):
    def test_protocol_and_cached_state_when_connection_fails(self):
        controller = create_arduino_controller("localhost")
        with patch("requests.get") as request, redirect_stdout(StringIO()):
            request.return_value = reply()
            self.assertTrue(test_arduino_connection("localhost"))
            self.assertFalse(controller.set_mode("invalid"))
            for operation, query, state in (
                (controller.start_lamp_and_spectrometers, "LAMP+AND+AVANTES", (True, True)),
                (controller.start_spectrometers_only, "ONLY+AVANTES", (False, True)),
                (controller.stop_all, "OFF", (False, False)),
            ):
                self.assertTrue(operation())
                self.assertTrue(request.call_args.args[0].endswith(query))
                self.assertEqual((controller.lamp_enabled, controller.avantes_enabled), state)
            for lamp, detector, status in ((True, True, "Sample"), (False, True, "Background"),
                                           (False, False, "Idle"), (True, False, "UNKNOWN")):
                request.return_value = reply(lamp=lamp, avantes=detector)
                self.assertIn(status, controller.get_status_string())
            self.assertEqual(controller.get_frequency_hz(), 42.5)
            request.return_value = reply(frequency="")
            self.assertTrue(controller.set_frequency_hz(200))
            self.assertTrue(request.call_args_list[-2].args[0].endswith("freq=100"))
            self.assertEqual(controller.get_frequency_hz(), 100)
            request.return_value = Mock(status_code=200, text="No frequency on this firmware")
            self.assertEqual(controller.get_frequency_hz(), 100)
            for response in (reply(status=500), Mock(status_code=200, text="Incomplete")):
                request.return_value = response
                self.assertEqual(controller.get_state(), (False, False))
            request.return_value = reply(status=500)
            self.assertFalse(controller.set_frequency_hz(1))
            self.assertFalse(controller.stop_all())
            request.side_effect = requests.Timeout("offline")
            self.assertFalse(controller.is_connected())
            self.assertFalse(controller.stop_all())
            self.assertFalse(controller.set_frequency_hz(1))
            self.assertEqual(controller.get_state(), (False, False))
            self.assertEqual(controller.get_frequency_hz(), 100)

    def test_diagnostic_keeps_all_requests_mocked(self):
        path = Path(__file__).resolve().parents[1] / "arduino_trigger_controller.py"
        output = StringIO()
        with patch("requests.get", return_value=reply()), patch("builtins.input", return_value=""), redirect_stdout(output):
            runpy.run_path(str(path), run_name="__main__")
        self.assertIn("Test complete!", output.getvalue())
        with patch("requests.get", side_effect=requests.Timeout()), redirect_stdout(StringIO()):
            with self.assertRaises(SystemExit) as error:
                runpy.run_path(str(path), run_name="__main__")
        self.assertEqual(error.exception.code, 1)


class AnalysisCLITests(unittest.TestCase):
    def cli(self, module, *args):
        output = StringIO()
        path = Path(__file__).resolve().parents[1] / (module + ".py")
        with patch("sys.argv", [str(path), *map(str, args)]), redirect_stdout(output):
            runpy.run_path(str(path), run_name="__main__")
        return output.getvalue()

    def test_demo_correction_beats_endpoint_only_and_cli_can_fit(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "demo.h5"
            self.assertIn("OD RMSE", self.cli("avantes_demo", path))
            with h5py.File(path, "r") as file:
                truth = file["entry/simulation_truth"]
                self.assertLess(truth["all_blanks_rmse"][()], truth["endpoints_only_rmse"][()])
            self.assertIn("241 committed rows", self.cli("avantes_analysis", "validate", path))
            self.assertIn("blank_correction", self.cli("avantes_analysis", "recalculate", path))
            self.assertIn("mcr_als", self.cli("avantes_analysis", "mcr", path, "--components", 2,
                                            "--iterations", 8, "--wavelength", 280, 500))
            with patch("avantes_analysis.fit_mcr", return_value="/entry/processing/demo-fit") as fit:
                with patch("avantes_demo.generate_demo", return_value=(AvantesRun(path), 0.1, 0.02)):
                    # Test the optional-fit dispatch without generating a duplicate file.
                    from avantes_demo import main as demo_main
                    with patch("avantes_demo.fit_mcr", fit), patch("sys.argv", ["demo", str(path), "--fit"]), redirect_stdout(
                        StringIO(),
                    ) as output:
                        demo_main()
                self.assertIn("demo-fit", output.getvalue())

    def test_fit_rejects_bad_ranges_and_preserves_dose_axis(self):
        with TemporaryDirectory() as directory:
            run = make_archive(Path(directory) / "archive.h5")
            for options, error in (({"components": 0}, "positive"),
                                   ({"wavelength_range": (400, 300)}, "below"),
                                   ({"wavelength_range": (600, 650)}, "valid time points")):
                with self.assertRaisesRegex(ValueError, error):
                    fit_mcr(run, **dict({"components": 1}, **options))
            with h5py.File(run.path, "r+") as file:
                file["entry/irradiation/dose_rate_set"][()] = 60
                file["entry/acquisition/dose"][:] = file["entry/acquisition/time"][:] / 60
            run.recalculate()
            result = read_mcr(run, fit_mcr(run, 1, wavelength_range=(280, 350)))
            self.assertAlmostEqual(result["dose"][-1], 110 / 60)
            self.assertEqual(len(result["anchor_dose"]), 2)
            self.assertIn("committed rows", self.cli("avantes_analysis", "validate", run.path))
