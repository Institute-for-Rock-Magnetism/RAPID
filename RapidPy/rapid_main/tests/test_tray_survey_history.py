"""Read saved tray surveys and exercise the offscreen chart without a station."""
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6 import QtCore, QtGui, QtTest, QtWidgets

from rapid_main.calibration_archive import new_run_folder, run_folders
from rapid_main.config import AppConfig
from rapid_main.diagnostic_services import DCMotorNoCommBackend
from rapid_main.dialogs.tray_survey import TraySurveyDialog, blend
from rapid_main.tray_survey import CupReading, SimulatedTray, SurveyFiles, SurveySettings, Touch, TraySurvey


CUPS = """cup,x_counts,y_counts,x_readback,y_readback,floor_counts,floor_mm_below_top,repeat_counts,contact,lift_top_counts
1,9590,-11916,9559,-11912,-4911.0,51.103,0,torque/torque,34
3,9590,-7159,9560,-7164,-4944.5,51.452,1,torque/torque,0
100,-11910,10778,-11878,10763,-4948.0,51.488,0,torque/torque,0
1,9590,-11916,9561,-11914,-4948.5,51.493,1,torque/torque,-2
"""
TOUCHES = """measured_at,cup,touch,floor_counts,contact,torque_register,free_torque_register
2026-12-18T15:43:26.413+00:00,1,1,-4911,torque,-8961,-4080
2026-12-18T15:43:30.997+00:00,1,2,-4911,torque,-8961,-3990
2026-12-18T15:44:26.413+00:00,3,1,-4944,torque,-8961,-4080
2026-12-18T15:44:30.997+00:00,3,2,-4945,torque,-8961,-3990
2026-12-18T15:48:26.413+00:00,1,1,-4948,torque,-8961,-4080
2026-12-18T15:48:30.997+00:00,1,2,-4949,torque,-8961,-3990
"""


class TrayArchiveTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))

    def test_simulated_layout_and_log(self):
        positions = {3: (1200, -100)}
        with self.assertLogs('rapid_main.tray_survey', 'INFO') as log:
            files = SurveyFiles(self.root / 'SIMULATED', dict(operator='Test', cups=[3], simulated=True,
                                                             counts_per_cm=961))
            survey = TraySurvey(SimulatedTray(positions, -5000), positions, [3], SurveySettings(), files,
                                counts_per_cm=961)
            self.assertEqual(survey.run(), 'complete')
        date = datetime.fromisoformat(files.details['started_at']).astimezone()
        base = self.root / 'SIMULATED' / 'calibration' / 'tray_survey'
        self.assertEqual(files.folder, base / date.strftime('%Y-%m/tray-survey-%Y%m%d-%H%M%S'))
        self.assertEqual(run_folders(self.root, 'tray_survey'), [])
        self.assertEqual({p.name for p in files.folder.iterdir()},
                         {'cups.csv', 'touches.csv', 'lift_trace.csv', 'survey.json'})
        self.assertIn('operator=Test cups=[3]', log.output[0])
        self.assertIn('simulated=True', log.output[0])
        self.assertIn(str(files.folder), log.output[0])
        self.assertIn('cup 3', log.output[1])
        self.assertIn('mm below top repeat=', log.output[1])
        self.assertIn('contact=torque/torque', log.output[1])
        self.assertIn('status=complete summary=', log.output[-1])
        self.assertIn(str(files.folder), log.output[-1])

    def test_failure_is_logged(self):
        positions = {1: (0, 0)}
        files = SurveyFiles(self.root, dict(cups=[1], simulated=True))
        survey = TraySurvey(SimulatedTray(positions, -5000), positions, [1], SurveySettings(), files,
                            counts_per_cm=961)
        with self.assertLogs('rapid_main.tray_survey', 'WARNING') as log, self.assertRaises(RuntimeError):
            survey.run(cancelled=lambda: True)
        self.assertIn('The survey was stopped.', log.output[0])


class TrayHistoryTests(unittest.TestCase):
    def setUp(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.config = AppConfig()
        self.config.general.data_dir = str(self.root)

    def window(self):
        dialog = TraySurveyDialog(backend=DCMotorNoCommBackend(), config=self.config)
        self.addCleanup(dialog.deleteLater)
        dialog.show()
        self.app.processEvents()
        return dialog

    def save(self):
        folder = new_run_folder(self.root, 'tray_survey', datetime(2026, 12, 18, 9, 42, 52))
        data = dict(schema='rapidpy.tray_survey.v1', started_at='2026-12-18T15:42:52.873173+00:00',
                    operator='Operator', simulated=False, cups=[1, 3, 100], counts_per_cm=961, status='complete',
                    summary=dict(count=3, median_counts=-4944.5, sd_counts=16.68))
        (folder / 'survey.json').write_text(json.dumps(data), encoding='utf-8')
        (folder / 'cups.csv').write_text(CUPS, encoding='utf-8')
        (folder / 'touches.csv').write_text(TOUCHES, encoding='utf-8')
        return folder

    def test_history_combines_practice_legacy_and_partial_runs(self):
        real = self.save()
        old = self.root / 'tray_surveys' / 'tray-survey-20261217-120000'
        old.mkdir(parents=True)
        (old / 'cups.csv').write_text(CUPS + '4,9590,-4724,9560,-4730,-49', encoding='utf-8')
        practice = new_run_folder(self.root / 'SIMULATED', 'tray_survey', datetime(2026, 12, 19))
        (practice / 'survey.json').write_text('{"status":"running","cups":[1,3]}', encoding='utf-8')
        (practice / 'cups.csv').write_text('\n'.join(CUPS.splitlines()[:2]), encoding='utf-8')
        broken = new_run_folder(self.root, 'tray_survey', datetime(2026, 12, 16))
        (broken / 'survey.json').write_text('{"status":', encoding='utf-8')
        with self.assertLogs('rapid_main.tray_survey', 'WARNING'):
            dialog = self.window()
            dialog.tabs.setCurrentIndex(1)
            self.assertEqual(dialog.history.rowCount(), 4)
            self.assertIn('Practice', dialog.history.item(0, 1).text())
            self.assertEqual(dialog.history.item(0, 2).text(), '1 / 2')
            self.assertEqual(dialog.history.item(0, 5).text(), 'running')
            self.assertEqual(set(dialog.map.heights), {1})
            dialog.history.selectRow(1)
            self.assertEqual([dialog.history.item(1, i).text() for i in range(6)],
                             ['2026-12-18\n09:42:52', 'Operator', '3 / 3', '51.452', '0.174', 'complete'])
            self.assertIn('Viewing 2026-12-18', dialog.viewing.text())
            self.assertFalse(dialog.start_button.isEnabled())
            self.assertEqual(set(dialog.map.heights), {1, 3, 100})
            self.assertEqual(list(dialog.plot.spots.getData()[1]), [51.103, 51.452, 51.488])
            with patch.object(QtGui.QDesktopServices, 'openUrl') as opened:
                dialog.folder_button.click()
                opened.assert_called_once_with(QtCore.QUrl.fromLocalFile(str(real)))
            dialog.history.selectRow(2)
            self.assertEqual(dialog.history.item(2, 2).text(), '3 / –')
            self.assertEqual(dialog.history.item(2, 3).text(), '51.452')
            self.assertEqual(set(dialog.plot.heights), {1, 3, 100})
            dialog.history.selectRow(3)
            self.assertEqual(dialog.plot.heights, {})
            self.assertEqual(dialog.history.item(3, 5).text(), 'unknown')
        dialog.tabs.setCurrentIndex(0)
        self.assertTrue(dialog.start_button.isEnabled())
        self.assertFalse(dialog.folder_button.isEnabled())
        self.assertEqual(dialog.map.heights, {})

    def test_tooltip_uses_saved_first_pass_and_signed_offsets(self):
        self.save()
        dialog = self.window()
        dialog.tabs.setCurrentIndex(1)
        note = dialog.plot.spots.opts['tip'](x=1, y=0, data=1)
        self.assertEqual(note, dialog.map.notes[1])
        for part in ('Cup 1', '51.103 mm below top', '+0.349 mm from median', '-4911, -4911',
                     '0 counts', 'torque/torque', 'X -31, Y +4'):
            self.assertIn(part, note)
        self.assertIn('-4944, -4945', dialog.map.notes[3])
        self.assertIn('1 count', dialog.map.notes[3])
        self.assertNotIn('-4948', note)

    def test_missing_readbacks_and_failed_contact_are_not_plotted_as_zero(self):
        folder = self.save()
        (folder / 'survey.json').write_text('{"status":"failed","cups":[1,2,3]}', encoding='utf-8')
        (folder / 'cups.csv').write_text(CUPS.splitlines()[0] + '\n'
            '1,9590,-11916,9559,-11912,-4911.0,51.103,0,torque/torque,34\n'
            '2,9568,-9542,,,,,,limit,\n'
            '3,9590,-7159,,,NaN,NaN,,stall,\n', encoding='utf-8')
        dialog = self.window()
        dialog._readings = [CupReading(5, (Touch('torque', -4900, -4000, -900),))]
        dialog._redraw()
        dialog.tabs.setCurrentIndex(1)
        self.assertEqual(dialog.history.item(0, 2).text(), '1 / 3')
        self.assertEqual(dialog.history.item(0, 5).text(), 'failed')
        self.assertEqual(list(dialog.plot.spots.getData()[0]), [1])
        self.assertIn('limit', dialog.map.notes[2])
        self.assertNotIn('From target', dialog.map.notes[2])
        dialog.tabs.setCurrentIndex(0)
        self.assertEqual(set(dialog.map.heights), {5})
        self.assertEqual(set(dialog.plot.heights), {5})

    def test_a_hundred_summaries_load_in_batches_without_opening_cup_files(self):
        data = (self.save() / 'survey.json').read_bytes()
        for index in range(99):
            date = datetime(2026, 12, 19) + timedelta(seconds=index)
            folder = new_run_folder(self.root, 'tray_survey', date)
            (folder / 'survey.json').write_bytes(data)
        with patch('rapid_main.tray_survey.saved_floors') as read:
            dialog = self.window()
            self.assertLess(dialog.history.rowCount(), 100)
            for _ in range(100):
                if dialog.history.rowCount() == 100:
                    break
                QtTest.QTest.qWait(10)
            self.assertEqual(dialog.history.rowCount(), 100)
            read.assert_not_called()

    def test_right_drag_zooms_to_box_and_left_drag_pans(self):
        dialog = self.window()
        plot = dialog.plot
        viewport = plot.viewport()
        center = viewport.rect().center()
        delta = QtCore.QPoint(55, 24)

        def drag(button):
            QtTest.QTest.mousePress(viewport, button, pos=center - delta)
            QtTest.QTest.qWait(25)  # pyqtgraph limits the rate of mouse moves.
            QtTest.QTest.mouseMove(viewport, center)
            QtTest.QTest.qWait(25)
            QtTest.QTest.mouseMove(viewport, center + delta)
            QtTest.QTest.mouseRelease(viewport, button, pos=center + delta)
            self.app.processEvents()

        drag(QtCore.Qt.MouseButton.RightButton)
        low, high = plot.viewRange()[0]
        self.assertTrue(0 < low < high < 100)
        self.assertFalse(plot.auto_fit)
        drag(QtCore.Qt.MouseButton.LeftButton)
        left, right = plot.viewRange()[0]
        self.assertLess(left, low)
        self.assertAlmostEqual(right - left, high - low)

    def test_chart_map_clicks_and_height_mode(self):
        self.save()
        dialog = self.window()
        dialog.tabs.setCurrentIndex(1)
        plot = dialog.plot
        self.app.processEvents()
        point = plot.getViewBox().mapViewToScene(QtCore.QPointF(100, 51.488))
        left = QtCore.Qt.MouseButton.LeftButton
        QtTest.QTest.mouseClick(plot.viewport(), left, pos=plot.mapFromScene(point))
        self.assertEqual(dialog.map.current, 100)
        QtTest.QTest.mouseClick(dialog.map, left, pos=dialog.map.points()[1].toPoint())
        self.assertEqual(plot.current, 1)
        self.assertEqual(plot.spots.points()[0].brush().color(), blend(1))
        dialog.difference.click()
        self.assertAlmostEqual(plot.spots.getData()[1][0], dialog.map.heights[1])
        self.assertEqual(plot.line.value(), 0)
        QtTest.QTest.keyClick(plot, QtCore.Qt.Key.Key_Right)
        self.assertEqual(dialog.map.current, 3)

    def test_wheel_zoom_survives_live_reading_until_fit(self):
        dialog = self.window()
        dialog._readings = [CupReading(1, (Touch('torque', -4900, -4000, -900),))]
        dialog._redraw()
        self.app.processEvents()
        plot = dialog.plot
        pos = plot.viewport().rect().center()
        wheel = QtGui.QWheelEvent(pos, plot.viewport().mapToGlobal(pos), QtCore.QPoint(), QtCore.QPoint(0, 120),
                                  QtCore.Qt.MouseButton.NoButton, QtCore.Qt.KeyboardModifier.NoModifier,
                                  QtCore.Qt.ScrollPhase.ScrollUpdate, False)
        before = plot.viewRange()
        self.app.sendEvent(plot.viewport(), wheel)
        zoomed = plot.viewRange()
        self.assertNotEqual(before, zoomed)
        dialog._readings.append(CupReading(100, (Touch('torque', -5000, -4000, -900),)))
        dialog._redraw()
        self.app.processEvents()
        self.assertEqual(plot.viewRange(), zoomed)
        dialog.fit_button.click()
        self.assertEqual(plot.viewRange()[0], before[0])
        self.assertTrue(plot.auto_fit)
