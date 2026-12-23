"""The sidebar's small twins and the XY and Z panes they open inside the window."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PySide6 import QtCore, QtTest, QtWidgets

from rapid_main.offline_profile import offline_profile
from rapid_main.panels.floating_pane import FloatingPane
from rapid_main.panels.stage_map import fit_stage
from rapid_main.twin.model import TraySlot
from rapidpy_common.sample_tray import tray_logical_position


class FloatingPaneTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.host = QtWidgets.QWidget()
        self.host.resize(900, 700)
        self.addCleanup(self.host.deleteLater)
        self.pane = FloatingPane(self.host, "View", QtWidgets.QWidget(), minimum=(300, 300))
        self.host.show()

    def test_stays_reachable_when_dragged_and_when_the_window_shrinks(self):
        self.pane.place(QtCore.QRect(100, 100, 400, 400))
        self.pane.show_pane()
        self.pane.move_within(QtCore.QPoint(5000, 5000))
        title = self.pane.header.mapTo(self.host, QtCore.QPoint(0, 0))
        self.assertLess(title.x(), self.host.width())
        self.assertLess(title.y(), self.host.height())
        self.host.resize(500, 420)
        self.app.processEvents()
        self.assertTrue(self.host.rect().intersects(self.pane.geometry()))
        self.assertLessEqual(self.pane.height(), self.host.height())

    def test_drag_resize_and_close(self):
        self.pane.place(QtCore.QRect(100, 100, 400, 400))
        self.pane.show_pane()
        seen = []
        self.pane.visibility_changed.connect(seen.append)
        corner = QtCore.QPoint(self.pane.width() - 3, self.pane.height() - 3)
        left = QtCore.Qt.MouseButton.LeftButton
        QtTest.QTest.mousePress(self.pane, left, pos=corner)
        QtTest.QTest.mouseMove(self.pane, corner + QtCore.QPoint(60, 40))
        QtTest.QTest.mouseRelease(self.pane, left, pos=corner + QtCore.QPoint(60, 40))
        self.assertGreater(self.pane.width(), 400)
        QtTest.QTest.keyClick(self.pane, QtCore.Qt.Key.Key_Escape)
        self.assertEqual(seen, [False])
        self.assertTrue(self.pane.isHidden())


class StageFitTests(unittest.TestCase):
    def test_motor_counts_map_to_the_tray_even_when_both_axes_are_flipped(self):
        def slot(number):
            x, y = tray_logical_position(number)
            return TraySlot(number, raw_xy=(round(20_000 - 3_200 * x), round(-5_000 - 3_200 * y)))

        planes = fit_stage([slot(number) for number in (1, 10, 47, 91, 100)])
        raw = slot(63).raw_xy
        point = [a * raw[0] + b * raw[1] + c for a, b, c in planes]
        for got, expected in zip(point, tray_logical_position(63)):
            self.assertAlmostEqual(got, expected, places=2)
        self.assertIsNone(fit_stage([slot(1), slot(2)]))
        self.assertIsNone(fit_stage([slot(1), slot(2), slot(3)]), "one row can't place Y")


class InstrumentDockTests(unittest.TestCase):
    def test_tiles_open_separate_panes_and_their_places_are_remembered(self):
        from rapid_main.app import MainWindow

        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(offline_profile(Path(folder)))

        def close(window):
            window._shutdown_cleanup_requested = True
            window.close()
            window.deleteLater()
            app.processEvents()

        window = MainWindow()
        window._set_show_startup_guide(False)
        window.show()
        app.processEvents()
        panel = window._instrument_panel
        try:
            self.assertTrue(window._sidebar.isAncestorOf(panel), "the dock must not take height from the pages")
            self.assertTrue(panel.xy_tile.isVisible() and panel.z_tile.isVisible())
            self.assertTrue(all(pane.isHidden() for pane in panel.panes.values()))
            panel.xy_tile.click()
            self.assertTrue(panel.panes["xy"].isVisible())
            self.assertTrue(panel.panes["z"].isHidden())
            panel.z_tile.click()
            self.assertIs(panel.panes["z"].parentWidget(), window.centralWidget())
            self.assertTrue(panel._record.isVisible() and panel.idle_watch.isVisible())
            twin, button = panel.panes["twin"], window._measurement._twin_button
            self.assertTrue(twin.isHidden())
            button.click()
            self.assertFalse(twin.isHidden())
            twin.close_pane()
            self.assertFalse(button.isChecked())
            panel.panes["xy"].close_pane()
            self.assertFalse(panel.xy_tile.isChecked())
            place = panel.panes["z"].geometry()
        finally:
            close(window)
        window = MainWindow()
        window.show()
        app.processEvents()
        try:
            panel = window._instrument_panel
            self.assertTrue(panel.panes["z"].isVisible() and panel.z_tile.isChecked())
            self.assertEqual(panel.panes["z"].geometry().topLeft(), place.topLeft())
            self.assertTrue(panel.panes["xy"].isHidden())
            with patch.object(QtWidgets.QMessageBox, "information"):
                window._reset_layout()
            self.assertTrue(panel.panes["z"].isHidden())
            self.assertEqual(panel.save_panes(), {})
        finally:
            close(window)


if __name__ == "__main__":
    unittest.main()
