"""Verify that multiple selections produce the corresponding labelled profiles."""

import os
import unittest
from unittest.mock import Mock

import numpy as np

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt5.QtCore import QEvent, QPointF, Qt
from PyQt5.QtGui import QMouseEvent
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication

from avantes_od_map import ODHeatmapWindow


class MapRegionsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])
        cls.application.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.window = ODHeatmapWindow()
        self.addCleanup(self.window.close)
        self.window.show()
        self.wavelength = 300 + 10 * np.arange(11, dtype=float)
        self.time = np.arange(6, dtype=float)
        self.od = np.outer(self.time, self.wavelength - 295)
        self.window.set_heatmap(self.wavelength, self.od, self.time, len(self.time))
        QTest.qWait(20)

    def plot_point(self, wavelength, elapsed):
        plot = self.window.plot
        scene_point = plot.getViewBox().mapViewToScene(QPointF(wavelength, elapsed))
        return plot.mapFromScene(scene_point)

    def right_click(self, wavelength, elapsed):
        self.send_mouse(QEvent.MouseMove, wavelength, elapsed, Qt.NoButton, Qt.NoButton)
        self.send_mouse(QEvent.MouseButtonPress, wavelength, elapsed, Qt.RightButton, Qt.RightButton)
        self.send_mouse(QEvent.MouseButtonRelease, wavelength, elapsed, Qt.RightButton, Qt.NoButton)
        self.assertTrue(self.window.region_menu.isVisible())
        return {action.text(): action for action in self.window.region_menu.actions()}

    def send_mouse(self, kind, wavelength, elapsed, button, buttons):
        viewport = self.window.plot.viewport()
        pos = self.plot_point(wavelength, elapsed)
        event = QMouseEvent(kind, QPointF(pos), QPointF(viewport.mapToGlobal(pos)), button, buttons, Qt.NoModifier)
        self.application.sendEvent(viewport, event)
        QTest.qWait(20)

    def drag_band(self, start, end, elapsed):
        for kind, wavelength, button, buttons in (
            (QEvent.MouseMove, start, Qt.NoButton, Qt.NoButton),
            (QEvent.MouseButtonPress, start, Qt.LeftButton, Qt.LeftButton),
            (QEvent.MouseMove, start + (end - start) / 3, Qt.NoButton, Qt.LeftButton),
            (QEvent.MouseMove, end, Qt.NoButton, Qt.LeftButton),
            (QEvent.MouseButtonRelease, end, Qt.LeftButton, Qt.NoButton),
        ):
            self.send_mouse(kind, wavelength, elapsed, button, buttons)

    def test_right_click_add_bands_and_compare_calculated_curves(self):
        window = self.window
        first = window.wavelength_region
        first.setRegion((310, 320))
        menu = self.right_click(313, 3)
        self.assertFalse(menu["Remove"].isEnabled())
        menu["Add"].trigger()
        window.region_menu.hide()
        second = window.profile_regions[0][1]
        np.testing.assert_allclose(second.getRegion(), [308, 318], atol=0.25)
        self.assertNotEqual(first.color, second.color)
        self.drag_band(313, 365, 3)
        np.testing.assert_allclose(second.getRegion(), [360, 370], atol=0.25)
        self.assertEqual(first.getRegion(), (310, 320))
        second.setRegion((360, 370))
        np.testing.assert_array_equal(window.kinetics_curve.getData()[1], self.od[:, 1:3].mean(axis=1))
        curve = window.profile_curves[second]
        np.testing.assert_array_equal(curve.getData()[1], self.od[:, 6:8].mean(axis=1))
        self.assertEqual(window.profile_legends[0].getLabel(curve).text, "Band 2: 360.0–370.0 nm")

        updated = self.od * 2
        window.close()
        window.set_heatmap(self.wavelength, updated, self.time, len(self.time))
        window.show()
        self.assertEqual(second.getRegion(), (360, 370))
        np.testing.assert_array_equal(curve.getData()[1], updated[:, 6:8].mean(axis=1))
        window.remove_profile_region(first)
        self.assertEqual(window.profile_regions[0], [second])
        self.assertEqual(len(window.profile_legends[0].items), 1)
        window.remove_profile_region(second)
        self.assertEqual(window.profile_regions[0], [second])

    def test_time_windows_produce_separate_spectra(self):
        window = self.window
        window.time_region.setRegion((0, 1))
        actions = self.right_click(385, 0.75)
        actions["Add"].trigger()
        window.region_menu.hide()
        second = window.profile_regions[1][1]
        np.testing.assert_allclose(second.getRegion(), [0.25, 1.25], atol=0.04)
        second.setRegion((4, 5))
        np.testing.assert_array_equal(window.spectrum_curve.getData()[1], self.od[:2].mean(axis=0))
        curve = window.profile_curves[second]
        np.testing.assert_array_equal(curve.getData()[1], self.od[-2:].mean(axis=0))
        self.assertEqual(window.profile_legends[1].getLabel(curve).text, "Window 2: 4.0–5.0 s")
        window.set_heatmap(self.wavelength, [], [], len(self.time))
        self.assertIsNone(curve.getData()[0])

    def test_many_bands_keep_independent_labels_and_colors(self):
        bands = [self.window.wavelength_region]
        for low in (310, 330, 350, 370):
            bands.append(self.window.add_profile_region(0, (low, low + 10)))
        self.assertEqual(len({band.color for band in bands}), len(bands))
        self.assertEqual([band.number for band in bands], [1, 2, 3, 4, 5])

    def test_right_click_at_band_edge_preserves_drag_cancellation(self):
        band = self.window.wavelength_region
        line = band.lines[0]
        event = Mock()
        event.button.return_value = Qt.RightButton
        event.screenPos.return_value = QPointF(100, 100)
        event.scenePos.return_value = self.window.plot.mapToScene(self.plot_point(350, 3))
        line.sigClicked.emit(line, event)
        event.accept.assert_called_once()
        self.assertTrue(self.window.region_menu.isVisible())
        self.window.region_menu.hide()

        initial = band.getRegion()
        band.startPositions = [edge.pos() for edge in band.lines]
        band.setRegion((310, 320))
        band.moving = True
        band.mouseClickEvent(event)
        self.assertFalse(band.moving)
        self.assertEqual(band.getRegion(), initial)
        self.assertFalse(self.window.region_menu.isVisible())
