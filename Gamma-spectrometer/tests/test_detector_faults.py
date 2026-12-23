"""Exercise real configuration paths with fake SDK devices and no hardware I/O."""

import logging
import os
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import numpy as np
from PyQt5.QtWidgets import QApplication

import avantes_dual_viewer as api
from avantes_emulator import EmulatedArduinoTriggerController, EmulatedAvantesSpectrometer, should_use_avantes_emulator
from avantes_parallel import parallel_full_measurement, parallel_measure, parallel_poll_and_get_data


class DetectorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])

    def test_emulator_signal_and_trigger_deadline(self):
        controller = EmulatedArduinoTriggerController()
        camera = EmulatedAvantesSpectrometer("test", 0)
        config = camera.MeasConfigType()
        config.m_NrAverages = 40
        camera.prepare_measure(config)
        previous_frequency = controller.get_frequency_hz()
        previous_mode = controller._last_mode
        self.addCleanup(controller.set_frequency_hz, previous_frequency)
        self.addCleanup(controller.set_mode, previous_mode)
        controller.set_frequency_hz(40)
        with patch("avantes_emulator.time.time", return_value=10) as clock:
            controller.start_spectrometers_only()
            self.assertIn("ONLY AVANTES", controller.get_status_string())
            camera.measure()
            clock.return_value = 10.9
            self.assertFalse(camera.poll_scan())
            with self.assertRaisesRegex(RuntimeError, "INVALID_MEAS_DATA"):
                camera.get_data()
            clock.return_value = 11
            _, dark = camera.get_data()
            controller.start_lamp_and_spectrometers()
            self.assertIn("LAMP AND AVANTES", controller.get_status_string())
            camera.measure()
            clock.return_value = 12
            _, lit = camera.get_data()
            self.assertGreater(float(lit.mean()), float(dark.mean()) * 10)
            camera.sample_optical_density = np.full(lit.shape, 1.)
            config.m_Trigger.m_Mode = 0
            camera.measure()
            clock.return_value = 12.04
            _, sample = camera.get_data()
            self.assertLess(float(sample.mean()), float(lit.mean()) / 3)
            camera.stop_measure()
            self.assertFalse(camera.poll_scan())
            controller.stop_all()
            self.assertIn("OFF", controller.get_status_string())
            self.assertFalse(controller.set_mode("invalid"))
            self.assertTrue(controller.is_connected())
        with patch.dict(os.environ):
            os.environ.pop("AVANTES_EMULATOR", None)
            self.assertIsInstance(should_use_avantes_emulator(), bool)

    def test_sdk_connection_configuration_and_disconnect(self):
        for interface in ("modern", "legacy"):
            with self.subTest(interface=interface):
                detector = api.SpectrometerWidget(1, emulate_hardware=False)
                device = Mock()
                device.get_lambda.return_value = np.array([300., 310., 320.])
                device.get_num_pixels.return_value = 3
                caps = SimpleNamespace(MeasConfigType=EmulatedAvantesSpectrometer.MeasConfigType,
                                       TriggerType=EmulatedAvantesSpectrometer.TriggerType)
                for name in ("MeasConfigType", "TriggerType"):
                    setattr(device, name, getattr(caps, name))
                connection = Mock()
                connection.connect.side_effect = [RuntimeError("No Avantes devices were found"), device]
                with patch.object(api, "MSL_EQUIPMENT_API", interface), patch.object(
                    api, "msl_avantes", caps if interface == "modern" else None,
                ), patch.object(api, "Connection", return_value=connection, create=True), patch.object(
                    api, "EquipmentRecord", return_value=connection, create=True,
                ), patch.object(api, "ConnectionRecord", create=True), patch.object(api.time, "sleep"):
                    with self.assertLogs(level=logging.WARNING):
                        detector.connect_spectrometer()
                    self.assertEqual(connection.connect.call_count, 2)
                    self.assertEqual(detector.status_label.text(), "Connected")
                    config = detector.get_measurement_config()
                    self.assertEqual(config.m_NrAverages, 40)
                    self.assertEqual(config.m_StopPixel, 2)
                    self.assertEqual(config.m_Trigger.m_Mode, 1)
                    self.assertAlmostEqual(config.m_IntegrationTime, 1)
                    device.disconnect.side_effect = RuntimeError("device unplugged")
                    detector.disconnect_spectrometer()
                    self.assertIsNone(detector.get_measurement_config())
                    self.assertEqual(detector.status_label.text(), "Disconnected")
                detector.close()

    def test_sdk_errors_are_reported_and_disconnect_stale_handle(self):
        detector = api.SpectrometerWidget(1, emulate_hardware=True)
        try:
            detector.serial_input.clear()
            with patch.object(api.QMessageBox, "warning") as warning:
                detector.connect_spectrometer()
                warning.assert_called_once()
            detector.serial_input.setText("bad-serial")
            with patch.object(api, "EmulatedAvantesSpectrometer", side_effect=RuntimeError("offline")), patch.object(
                api.QMessageBox, "critical",
            ) as critical, self.assertLogs(level=logging.ERROR):
                detector.connect_spectrometer()
                self.assertIsNone(detector.spec)
                critical.assert_called_once()
            with self.assertLogs(level=logging.WARNING):
                self.assertRaisesRegex(RuntimeError, "No Avantes", detector._connect_with_discovery_retry,
                                       Mock(connect=Mock(side_effect=RuntimeError("No Avantes devices were found"))),
                                       "test", attempts=1)
            with self.assertRaisesRegex(RuntimeError, "permission"):
                detector._connect_with_discovery_retry(Mock(connect=Mock(side_effect=RuntimeError("permission"))), "test")
            for device in (SimpleNamespace(), Mock(use_high_res_adc=Mock(side_effect=AttributeError("old SDK"))),
                           Mock(use_high_res_adc=Mock(side_effect=RuntimeError("disabled")))):
                detector.spec = device
                with self.assertLogs(level=logging.WARNING):
                    detector.enable_high_res_adc_if_supported()
            detector.spec = Mock(MeasConfigType=Mock(side_effect=RuntimeError("lost connection")))
            with self.assertLogs(level=logging.ERROR), self.assertRaisesRegex(RuntimeError, "lost connection"):
                detector.get_measurement_config()
            self.assertEqual(detector.status_label.text(), "Connection Lost")
            self.assertIsNone(detector.spec)
        finally:
            detector.close()

    def test_parallel_rejects_invalid_payload_and_keeps_good_channel(self):
        broken = Mock(poll_scan=Mock(return_value=True), get_data=Mock(return_value=(1, [[2, 3]])))
        good = Mock(poll_scan=Mock(return_value=True), get_data=Mock(return_value=(1, [2., 3.])),
                    get_saturated_pixels=Mock(return_value=[True, False]))
        diagnostics = {}
        result = parallel_poll_and_get_data([broken, good], diagnostics=diagnostics)
        self.assertEqual(result[0], (False, None))
        self.assertEqual(diagnostics[1]["saturated_pixels"], [0])
        np.testing.assert_array_equal(result[1][1], [2, 3])
        self.assertRaises(ValueError, parallel_measure, [broken], window_handles=[])
        broken.prepare_measure.side_effect = RuntimeError("bad settings")
        self.assertEqual(parallel_full_measurement([broken], [None]), {0: (False, None)})
        broken.prepare_measure.side_effect = None
        broken.stop_measure.side_effect = RuntimeError("unplugged")
        with patch("avantes_parallel.parallel_poll_and_get_data", side_effect=RuntimeError("transport")):
            with self.assertRaisesRegex(RuntimeError, "transport"):
                parallel_full_measurement([broken], [None], diagnostics=diagnostics)
        self.assertEqual(diagnostics[0]["cleanup_error"], "unplugged")
