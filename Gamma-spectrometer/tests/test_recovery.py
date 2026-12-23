"""Verify that an interrupted viewer can resume with its recorded calibration."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import numpy as np

from avantes_recovery import CollectionRecovery, supervise
from avantes_run import AvantesRun


class CollectionRecoveryTests(unittest.TestCase):
    def test_rearm_and_fallback_preserve_calibration(self):
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            wavelengths = np.arange(3.) + 300
            block = dict(ch1=np.arange(3.), ch2=np.arange(3.), metadata={"utc_s": 100.})
            run = AvantesRun.create(folder / "data.h5", (wavelengths, wavelengths), ("one", "two"), 100., {},
                                    {"background": [block], "reference": [block]})
            with patch.dict("os.environ", AVANTES_RECOVERY_DIRECTORY=str(folder / "recovery")):
                recovery = CollectionRecovery()
                self.assertIsNone(recovery.load())
                recovery.arm(run, {"sample_name": "demo"}, True)
                original = recovery.load()
                self.assertTrue(Path(original["checkpoint"]).exists())
                recovery.arm(run, {"sample_name": "demo"}, True)
                latest = recovery.load()
                self.assertNotEqual(latest["checkpoint"], original["checkpoint"])
                self.assertFalse(Path(original["checkpoint"]).exists())
                continuation = recovery.continue_in_new_file(latest, run, run.path)
                self.assertNotEqual(continuation.path, run.path)
                for role in ("background", "reference"):
                    counts = continuation.calibration_blocks()[role][0]["ch1"]
                    np.testing.assert_array_equal(counts, block["ch1"])
                recovery.disarm()
                self.assertIsNone(recovery.load())
                self.assertFalse(Path(latest["checkpoint"]).exists())

    def test_supervisor_retries_only_an_active_failed_viewer(self):
        with TemporaryDirectory() as directory, patch.dict("os.environ", AVANTES_RECOVERY_DIRECTORY=directory):
            recovery = CollectionRecovery()
            with patch("sys.argv", ["recovery", "--recover-only"]), patch("avantes_recovery.subprocess.Popen") as launch:
                self.assertEqual(supervise(), 0)
                launch.assert_not_called()
            recovery.write({"path": "archive.h5"})
            with patch("sys.argv", ["recovery"]), patch("avantes_recovery.subprocess.Popen", side_effect=[
                Mock(pid=100, **{"wait.return_value": 75}), Mock(pid=101, **{"wait.return_value": 0}),
            ]) as launch, patch("avantes_recovery.time.sleep") as wait:
                self.assertEqual(supervise(), 0)
                self.assertEqual(launch.call_count, 2)
                wait.assert_called_once_with(2)
            log = (Path(directory) / "supervisor.log").read_text()
            self.assertIn("Viewer exit 75", log)
            self.assertIn("Viewer exit 0", log)

    def test_supervisor_interrupt_terminates_child_without_restart(self):
        with TemporaryDirectory() as directory, patch.dict("os.environ", AVANTES_RECOVERY_DIRECTORY=directory):
            process = Mock(pid=105, **{"wait.side_effect": [KeyboardInterrupt(), 0]})
            with patch("sys.argv", ["recovery"]), patch("avantes_recovery.subprocess.Popen", return_value=process) as launch:
                self.assertEqual(supervise(), 130)
                process.terminate.assert_called_once()
                self.assertEqual(process.wait.call_count, 2)
                launch.assert_called_once()

    def test_checkpoint_failure_does_not_replace_existing_record(self):
        with TemporaryDirectory() as directory, patch.dict("os.environ", AVANTES_RECOVERY_DIRECTORY=directory):
            recovery = CollectionRecovery()
            saved = {"path": "original.h5"}
            recovery.write(saved)
            run = Mock()

            def fail(path):
                path.write_bytes(b"partial")
                raise OSError("disk full")

            run.create_continuation_checkpoint.side_effect = fail
            with self.assertRaisesRegex(OSError, "disk full"):
                recovery.arm(run, {}, False)
            self.assertEqual(recovery.load(), saved)
            self.assertFalse(list(Path(directory).glob("calibration-*.h5")))
