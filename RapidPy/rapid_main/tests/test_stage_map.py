"""Offscreen checks of the shared XY tray in RAPID Main."""
from dataclasses import replace
from types import SimpleNamespace
import unittest

from PySide6 import QtCore, QtTest, QtWidgets

from rapid_main.panels.stage_map import LEGEND, SELECTED, StageMap
from rapid_main.panels.twin_presenter import TwinPresenter
from rapid_main.twin.model import Axis
from rapid_main.twin.simulation import make_twin_view
from rapidpy_common.glass import GLASS
from rapidpy_common.sample_tray import tray_logical_position
from rapidpy_common.stage_scene import StageScene


class StageMapTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.presenter = TwinPresenter(None)
        self.addCleanup(self.presenter.deleteLater)
        view = make_twin_view("simulated")
        reading = replace(view.snapshot.changer, observed_slot=23, requested_slot=37)
        self.presenter.set_fixture_view(replace(view, snapshot=replace(view.snapshot, changer=reading)))

    def tray(self, **kwargs):
        tray = StageMap(self.presenter, **kwargs)
        self.addCleanup(tray.deleteLater)
        self.addCleanup(tray.close)
        return tray

    def test_queue_fills_match_legend_and_active_cup_overrides_pending(self):
        tray = self.tray(compact=True)
        self.assertIsInstance(tray, StageScene)
        tray.set_cups({11: ("A", "Pending"), 12: ("B", "Pending"), 13: ("C", "Done"), 14: ("D", "Error")})
        station = SimpleNamespace(use_xy_table=True, hole_slot=46, controller={})
        tray.show_state((12, "B"), "measuring", station)
        image = tray.grab().toImage()
        for hole, (label, color) in enumerate(LEGEND, 11):
            center = (tray._centers[hole] * image.devicePixelRatio()).toPoint()
            self.assertEqual(image.pixelColor(center), color, label)
        self.assertIn("B · Measuring", tray.accessibleDescription())
        self.assertIn("C · Done", tray._cup_text(13))
        self.assertIn("always empty", tray._cup_text(46))

    def test_tile_pane_and_alignment_render(self):
        for width, height, options in ((94, 78, dict(compact=True)), (280, 250, {}),
                                       (540, 650, dict(interactive=True))):
            with self.subTest(size=(width, height)):
                tray = self.tray(**options)
                tray.resize(width, height)
                tray.set_selected(23)
                tray.set_marked({23, 24, 46}, {24: "Unsaved"})
                tray.set_reading(tray_logical_position(63))
                image = tray.grab().toImage()
                self.assertFalse(image.isNull())
                self.assertEqual(tray.size(), QtCore.QSize(width, height))
                self.assertFalse(tray.hasHeightForWidth())
                self.assertTrue(all(tray.rect().contains(p.toPoint()) for p in tray._centers.values()))
                self.assertEqual(tray._current_marker_point(), tray._centers[63])
                self.assertEqual(tray._cup_text(24), "Unsaved")
                self.assertFalse(tray._loading_position_active)
                self.assertEqual((tray._current_hole, tray._target_hole), (23, 37))
                self.assertIn(23, tray._calibrations)
                if options.get("interactive"):
                    scale = image.devicePixelRatio()
                    center = (tray._centers[23] * scale).toPoint()
                    reach = round((tray._cup_radius() + 10) * scale)
                    colors = {image.pixelColor(center.x() + dx, center.y() + dy).name()
                              for dx in range(-reach, reach) for dy in range(-reach, reach)}
                    self.assertIn(SELECTED.name(), colors)
                    self.assertIn(GLASS.maroon.lower(), colors)
                    self.assertIn(GLASS.teal.lower(), colors)
                    marker = (tray._centers[63] * scale).toPoint()
                    self.assertEqual(image.pixelColor(marker).name(), GLASS.gold.lower())

    def test_calibration_rings_refresh_without_motion(self):
        tray = self.tray()
        tray.show()
        view = make_twin_view("no_data")
        self.presenter.set_fixture_view(view)
        self.app.processEvents()
        self.assertIn(1, tray._calibrations)
        geometry = view.snapshot.geometry
        changer = replace(geometry.changer, slots=geometry.changer.slots[1:])
        updated = replace(geometry, revision=geometry.revision + 1, changer=changer)
        self.presenter.set_fixture_view(replace(view, snapshot=replace(view.snapshot, geometry=updated)))
        self.app.processEvents()
        self.assertNotIn(1, tray._calibrations)
        self.assertIn(2, tray._calibrations)
        self.presenter.set_fixture_view(None)
        self.app.processEvents()
        self.assertFalse(tray._calibrations)

    def test_live_position_overrides_fallback_between_cups(self):
        tray = self.tray()
        tray.set_reading(tray_logical_position(23))
        view = self.presenter.view
        raw = {Axis.X: 200, Axis.Y: 50}
        axes = tuple(replace(axis, last_readback_raw=raw[axis.axis]) if axis.axis in raw else axis
                     for axis in view.axes)
        self.presenter.set_fixture_view(replace(view, axes=axes))
        tray.grab()
        midpoint = (tray._centers[2] + tray._centers[3]) / 2
        self.assertLess((tray._current_marker_point() - midpoint).manhattanLength(), .01)

    def test_only_alignment_emits_cup_clicks(self):
        for interactive in (False, True):
            tray = self.tray(interactive=interactive)
            tray.show()
            clicks, moves, other = [], [], []
            tray.cup_clicked.connect(clicks.append)
            tray.cup_activated.connect(moves.append)
            for signal in (tray.holeSelected, tray.holeActivated,
                           tray.specialTargetSelected, tray.specialTargetActivated):
                signal.connect(other.append)
            left = QtCore.Qt.LeftButton
            QtTest.QTest.mouseClick(tray, left, pos=tray._centers[17].toPoint())
            QtTest.QTest.mouseDClick(tray, left, pos=tray._centers[46].toPoint())
            QtTest.QTest.mouseDClick(tray, left, pos=tray._loading_cup_center().toPoint())
            self.assertEqual(clicks, [17] if interactive else [])
            self.assertEqual(moves, [46] if interactive else [])
            self.assertFalse(other)
