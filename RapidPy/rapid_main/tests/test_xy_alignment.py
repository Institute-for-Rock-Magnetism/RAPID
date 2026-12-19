"""Offscreen XY alignment with a recording stage and the routed fake serial station."""
import csv
from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
from threading import Event
import time
from types import SimpleNamespace
import unittest
from unittest.mock import ANY, Mock, patch

from PySide6 import QtCore, QtWidgets

from rapid_main.app import MainWindow
from rapid_main.calibration_archive import new_run_folder, run_folders
from rapid_main.config import AppConfig
from rapid_main.diagnostic_services import DCMotorNoCommBackend
from rapid_main.dialogs.xy_alignment import XYAlignmentDialog
from rapid_main.legacy_ini import import_vb6_ini
from rapidpy_common.hardware import HardwareError
from rapidpy_common.motor_config import build_motor_controller_config
from rapidpy_common.queue_station import QueueStationGeometry
from rapidpy_common.sample_tray import tray_logical_position
from tests import test_dc_motor_station_diagnostics as station_tests
from tests import test_tray_survey as survey_tests


class RecordingStage(DCMotorNoCommBackend):
    def __init__(self, config):
        super().__init__()
        self._simulated = False
        self.calls = []
        self.reload_xy_positions(QueueStationGeometry.from_config(config, use_xy_table=True),
                                 build_motor_controller_config(config), config.motor_station.lift_counts_per_cm)

    def home_to_top(self):
        self.calls.append(('raise',))
        super().home_to_top()

    def lower_tube_to_view(self, depth_counts):
        self.calls.append(('lower', depth_counts))
        return super().lower_tube_to_view(depth_counts)

    def goto_hole(self, *, hole):
        self.read_xy_position()
        self.calls.append(('cup', hole))
        self._state.x_pos, self._state.y_pos = self._slot_geometry.xy_target(hole)
        return float(hole)

    def move_xy_to(self, x, y, **kwargs):
        self.calls.append(('xy', x, y))
        return super().move_xy_to(x, y, **kwargs)

    def home_xy_to_center(self, *, empty_rod_confirmed):
        self.read_xy_position()
        self.calls.append(('home', empty_rod_confirmed))
        self._state.x_pos, self._state.y_pos = self._slot_geometry.xy_home
        return self.read_xy_position()


class AlignmentTests(unittest.TestCase):
    def setUp(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.config = AppConfig()
        import_vb6_ini(self.config, Path(__file__).resolve().parents[3] / 'VB6/settings/Paleomag_v3.INI')
        self.config.general.operator = 'Ann'
        self.config.general.nocomm = False
        self.config.general.data_dir = temporary.name
        self.backend = RecordingStage(self.config)
        QtCore.QSettings('RAPID', 'RapidPy-rapid_main').remove('ui/xy_alignment_view_mm')
        self.path = self.root / 'app.json'
        self.enterContext(patch.object(AppConfig, 'default_path', return_value=self.path))
        self.ask = self.enterContext(patch.object(QtWidgets.QMessageBox, 'question',
                                     return_value=QtWidgets.QMessageBox.StandardButton.Yes))

    def window(self, **kwargs):
        dialog = XYAlignmentDialog(config=self.config, backend=self.backend, **kwargs)
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.close)
        return dialog

    def wait(self, condition):
        for _ in range(1500):
            self.app.processEvents()
            if condition():
                return
            time.sleep(.01)  # Let the worker finish the motor journal between Qt events.
        self.fail('Timed out waiting for alignment.')

    def click(self, dialog, button):
        button.click()
        self.wait(lambda: dialog._thread is None)

    def test_grid_hole_survey_offsets_and_pending_delta(self):
        folder = new_run_folder(self.root, 'tray_survey', datetime.now(timezone.utc))
        (folder / 'cups.csv').write_text('cup,x_counts,y_counts,x_readback,y_readback\n1,500,10,469,18\n')
        d = self.window()
        self.assertEqual(d.table.rowCount(), 100)
        self.assertIn('hole', d.table.item(45, 0).text())
        self.assertEqual(d.table.item(0, 5).text(), '-31, +8')
        self.assertFalse(d.table.item(0, 5).flags() & QtCore.Qt.ItemFlag.ItemIsEditable)
        d.table.item(0, 1).setText('9559')
        self.assertEqual(d.table.item(0, 3).text(), '-31')
        self.assertEqual(d.table.item(0, 4).text(), '+0')
        self.assertTrue(d.save_button.isEnabled())
        self.assertEqual(self.config.motor_station.xy_positions['1'][0], 9590)
        d.revert_button.click()
        self.assertEqual(d.table.item(0, 1).text(), '9590')
        self.assertFalse(d.save_button.isEnabled())
        d.table.item(0, 1).setText('1.5')
        self.assertEqual(d.table.item(0, 1).text(), '9590')
        self.assertFalse(d.save_button.isEnabled())

    def test_set_uses_stopped_readback_and_shifts_following_cups_only(self):
        d = self.window()
        self.assertFalse(d.row_shift.isChecked() or d.all_shift.isChecked())
        d.table.setCurrentCell(7, 1)
        x, y = d._saved[8]
        self.backend._state.x_pos, self.backend._state.y_pos = x-31, y+6
        d.row_shift.setChecked(True)
        self.click(d, d.set_button)
        self.assertEqual(d._how, {8: 'set from readback', 9: 'row shift', 10: 'row shift'})
        for cup in (8, 9, 10):
            a, b = d._saved[cup]
            self.assertEqual(d._positions[cup], (a-31, b+6))
        self.assertIn('Cup 8', d.live.text())
        self.assertFalse(self.backend.calls)

    def test_all_shift_includes_hole_once_and_does_not_change_home(self):
        d = self.window()
        d.row_shift.setChecked(True)
        d.all_shift.setChecked(True)
        d.table.item(0, 1).setText('9600')
        self.assertEqual(len(d._how), 100)
        self.assertEqual(d._how[46], 'all shift')
        self.assertEqual(d._validate().xy_home, (-3, -2))
        for cup, (x, y) in d._saved.items():
            self.assertEqual(d._positions[cup], (x+10, y))

    def test_move_uses_saved_slot_then_unsaved_counts_and_confirms_once(self):
        d = self.window()
        self.click(d, d.move_button)
        self.assertIn('Cup 1', d.live.text())
        d.table.item(0, 1).setText('9559')
        self.click(d, d.move_button)
        self.assertEqual(self.backend.calls, [('cup', 1), ('xy', 9559, -11916)])
        self.assertIn('9559', d.live.text())
        self.ask.assert_called_once()
        self.assertTrue(self.backend.is_connected())
        d.close()
        self.assertFalse(self.backend.is_connected())

    def test_tray_map_selects_moves_and_marks_cups(self):
        d = self.window()
        d.map.cup_clicked.emit(23)
        self.assertEqual(d._cups[d.table.currentRow()], 23)
        self.assertEqual(d.map._selected, 23)
        self.assertEqual(self.backend.calls, [])
        d.map.cup_activated.emit(12)
        self.wait(lambda: d._thread is None)
        self.assertEqual(self.backend.calls, [('cup', 12)])
        self.assertEqual(d.map._selected, 12)
        # The stage marker sits on cup 12's place in the drawing.
        x, y = tray_logical_position(12)
        self.assertAlmostEqual(d.map._reading[0], x, delta=.25)
        self.assertAlmostEqual(d.map._reading[1], y, delta=.25)
        row = d._cups.index(12)
        d.table.item(row, 2).setText(str(d._saved[12][1] + 40))
        self.assertEqual(d.map._marked, {12})
        self.assertIn('changed +0, +40', d.map._cup_text(12))
        d.revert_button.click()
        self.assertEqual(d.map._marked, set())

    def test_raise_before_home_and_move(self):
        d = self.window()
        self.backend._state.updown_pos = -400
        self.click(d, d.home_button)
        self.assertEqual(self.backend.calls, [('raise',), ('home', True)])
        self.assertEqual(d.tube.text(), 'Tube: at top')

    def test_unreferenced_station_checks_lift_before_automatic_home(self):
        self.backend.can_address_slots = False
        d = self.window()
        self.backend._state.updown_pos = -100
        self.click(d, d.move_button)
        self.assertIn('home X and Y', self.ask.call_args.args[2])
        self.assertEqual(self.backend.calls, [('raise',), ('home', True), ('cup', 1), ('lower', -3037)])

    def test_refused_lower_is_shown_in_a_box(self):
        self.backend.can_address_slots = False
        d = self.window()
        d.lower_button.click()
        self.assertTrue(d._notice.isVisible())
        self.assertIn('Use Move Home or Move To Cup first.', d._notice.text())
        self.assertEqual(d.status.text(), d._notice.text())
        self.assertEqual(self.backend.calls, [])

    def test_view_height_and_raise_to_top(self):
        d = self.window()
        self.assertEqual(d.view_height.decimals(), 1)
        self.assertEqual((d.view_height.minimum(), d.view_height.maximum(), d.view_height.value()), (0, 41.6, 31.6))
        self.assertTrue(d.lower_again.isChecked())
        d.view_height.setValue(31.)
        self.click(d, d.move_button)
        self.click(d, d.lower_button)
        self.assertEqual(d.tube.text(), 'Tube: 31.0 mm below top')
        self.click(d, d.raise_button)
        self.assertEqual(self.backend.calls, [('cup', 1), ('lower', -2979), ('raise',)])
        self.assertEqual(d.tube.text(), 'Tube: at top')
        d.close()
        self.assertEqual(self.window().view_height.value(), 31.)

    def test_jog_keeps_the_tube_down_and_set_cup_reads_while_down(self):
        d = self.window()
        self.click(d, d.move_button)
        self.click(d, d.lower_button)
        plus_x = next(b for b in d.findChildren(QtWidgets.QPushButton) if b.text() == '+X')
        self.click(d, plus_x)
        self.assertEqual(self.backend.calls, [('cup', 1), ('lower', -3037), ('xy', 9565, -11916)])
        self.click(d, d.set_button)
        self.assertEqual(d._positions[1], (9565, -11916))
        self.assertEqual(d.tube.text(), 'Tube: 31.6 mm below top')
        self.click(d, plus_x)
        self.assertEqual(self.backend.calls[-1], ('xy', 9540, -11916))
        self.assertEqual(d.tube.text(), 'Tube: 31.6 mm below top')

    def test_tube_at_the_tray_bottom_refuses_xy_with_a_warning(self):
        d = self.window()
        self.click(d, d.move_button)
        self.backend._state.updown_pos = self.backend._controller.sample_bottom
        before = (self.backend._state.x_pos, self.backend._state.y_pos)
        plus_x = next(b for b in d.findChildren(QtWidgets.QPushButton) if b.text() == '+X')
        self.click(d, plus_x)
        self.assertEqual((self.backend._state.x_pos, self.backend._state.y_pos), before)
        self.assertTrue(d._notice.isVisible())
        self.assertIn('at or below the tray bottom', d._notice.text())

    def test_map_and_test_lower_at_each_cup_but_skip_the_hole_and_between_cups(self):
        d = self.window()
        self.click(d, d.move_button)
        self.click(d, d.lower_button)
        self.backend.calls.clear()
        d.map.cup_activated.emit(23)
        self.wait(lambda: d._thread is None)
        d.cups_edit.setText('45-47')
        d.dwell.setValue(0)
        d.return_home.setChecked(True)
        self.click(d, d.test_button)
        self.assertEqual(self.backend.calls, [
            ('xy', *d._positions[23]),
            ('raise',), ('cup', 45), ('lower', -3037),
            ('raise',), ('home', True), ('cup', 46),
            ('home', True), ('cup', 47), ('lower', -3037)])
        d.counts.setValue(500)
        d._jog(-1, 0)
        self.wait(lambda: d._thread is None)
        self.assertIn('between cups', d.live.text())
        self.assertEqual(d.tube.text(), 'Tube: 31.6 mm below top')

    def test_no_comm_refuses_unsafe_view_and_xy_while_lowered(self):
        self.config.general.nocomm = True
        self.backend = stage = DCMotorNoCommBackend()
        d = self.window()
        self.click(d, d.home_button)
        stage.jog_xy(500, 0)
        with self.assertRaisesRegex(HardwareError, 'between cups'):
            stage.lower_tube_to_view(-500)
        stage.goto_hole(hole=46)
        with self.assertRaisesRegex(HardwareError, 'hole 46'):
            stage.lower_tube_to_view(-500)
        stage.goto_hole(hole=1)
        with self.assertRaisesRegex(HardwareError, 'limit'):
            stage.lower_tube_to_view(-4001)
        self.assertEqual(stage.lower_tube_to_view(-4000), -4000)
        for move in (lambda: stage.jog_xy(1, 0), lambda: stage.goto_hole(hole=2), stage.home_xy_to_center,
                     stage.move_xy_to_corner, lambda: stage.move_motor('Changer (Y)', target=1, speed=100)):
            with self.assertRaisesRegex(HardwareError, 'Raise'):
                move()

    def test_unsigned_busy_blocked_and_cancelled(self):
        busy = Mock(return_value=False)
        d = self.window(busy=busy)
        self.config.general.operator = ' '
        self.click(d, d.move_button)
        self.assertIn('Sign in', d.status.text())
        self.config.general.operator = 'Ann'
        busy.return_value = True
        self.click(d, d.lower_button)
        self.assertIn('Wait', d.status.text())
        self.click(d, d.test_button)
        self.assertIn('Wait', d.status.text())
        busy.return_value = False
        self.ask.return_value = QtWidgets.QMessageBox.StandardButton.No
        self.click(d, d.move_button)
        self.assertFalse(self.backend.calls)
        self.assertFalse(self.backend.is_connected())
        self.assertFalse(self.window(blocked='Calibration running.').move_button.isEnabled())

    def test_save_updates_station_archive_and_next_move(self):
        d = self.window()
        d.table.item(0, 1).setText('9559')
        d.reason.setText('Centre the holder')
        d.save_button.click()
        self.assertEqual(AppConfig.load(self.path).motor_station.xy_positions['1'], [9559, -11916])
        self.assertEqual(self.config.motor_station.xy_positions['1'], [9559, -11916])
        self.assertFalse(d.save_button.isEnabled())
        folder, = run_folders(self.root, 'xy_alignment')
        self.assertEqual({f.name for f in folder.iterdir()},
                         {'session.json', 'changes.csv', 'positions_before.csv', 'positions_after.csv'})
        details = json.loads((folder / 'session.json').read_text())
        self.assertEqual(details['operator'], 'Ann')
        self.assertEqual(details['reason'], 'Centre the holder')
        self.assertEqual(details['cups_changed'], [1])
        self.assertFalse(details['simulated'])
        self.assertTrue(details['saved_at'].endswith('+00:00'))
        for kind, expected in (('before', '9590'), ('after', '9559')):
            with (folder / f'positions_{kind}.csv').open() as stream:
                rows = list(csv.DictReader(stream))
            self.assertEqual(len(rows), 100)
            self.assertEqual(rows[0]['x'], expected)
        with (folder / 'changes.csv').open() as stream:
            change, = csv.DictReader(stream)
        self.assertEqual((change['cup'], change['dx'], change['how']), ('1', '-31', 'typed'))
        self.click(d, d.move_button)
        self.assertEqual(self.backend.calls, [('cup', 1)])
        self.assertIn('9559', d.live.text())

    def test_save_refuses_ambiguous_and_outside_positions(self):
        d = self.window()
        x, y = d._saved[2]
        for xy in ((x, y), (x-50, y+20), (x-150, y), (50000, y), (x, -50000)):
            with self.subTest(xy=xy):
                d._edit(1, xy, 'typed')
                d.save_button.click()
                self.assertIn('Could not save', d.status.text())
                self.assertTrue(d.save_button.isEnabled())
                self.assertFalse(self.path.exists())
                self.assertEqual(run_folders(self.root, 'xy_alignment'), [])

    def test_failed_save_keeps_edits_and_unchanged_settings(self):
        d = self.window()
        d.table.item(0, 1).setText('9559')
        with patch.object(AppConfig, 'save', side_effect=OSError('disk full')):
            d.save_button.click()
        self.assertIn('disk full', d.status.text())
        self.assertEqual(self.config.motor_station.xy_positions['1'][0], 9590)
        self.assertTrue(d.save_button.isEnabled())
        self.assertEqual(run_folders(self.root, 'xy_alignment'), [])
        with patch.object(QtWidgets.QMessageBox, 'question', return_value=QtWidgets.QMessageBox.StandardButton.No):
            self.assertFalse(d.close())

    def test_visits_in_order_and_returns_home_only_between_cups(self):
        d = self.window()
        self.assertEqual(d.cups_edit.text(), '1-100')
        self.assertEqual(d.dwell.value(), 5)
        self.assertFalse(d.return_home.isChecked())
        d.cups_edit.setText('4, 1-2')
        d.return_home.setChecked(True)
        d.dwell.setValue(0)
        self.click(d, d.test_button)
        self.assertEqual(self.backend.calls, [('cup', 4), ('home', True), ('cup', 1), ('home', True), ('cup', 2)])

    def test_stop_after_this_cup_and_stop_now(self):
        d = self.window()
        for button, dwell in ((d.after_button, .2), (d.stop_button, 60)):
            self.backend.calls.clear()
            d.dwell.setValue(dwell)
            d.test_button.click()
            self.wait(lambda: bool(self.backend.calls))
            self.assertTrue(button.isEnabled())
            self.click(d, button)
            self.assertEqual(self.backend.calls, [('cup', 1)])
            self.assertIn('stopped', d.status.text().lower())
        self.assertFalse(self.backend.is_connected())

    def test_close_during_dwell_stops_and_frees_ports(self):
        d = self.window()
        d.show()
        d.dwell.setValue(60)
        d.test_button.click()
        self.wait(lambda: bool(self.backend.calls))
        d.close()
        self.wait(lambda: not d.isVisible())
        self.assertIsNone(d._thread)
        self.assertFalse(self.backend.is_connected())
        self.assertEqual(self.backend.calls, [('cup', 1)])

    def test_no_comm_practice_and_vb6_jog_direction(self):
        self.config.general.nocomm = True
        self.config.general.operator = ''
        self.backend = DCMotorNoCommBackend()
        d = self.window()
        self.click(d, d.move_button)
        self.assertEqual(d.counts.value(), 25)
        self.assertEqual(d.speed.value(), self.config.motor_station.controller['changer_speed'])
        d.counts.setValue(31)
        plus_x = next(b for b in d.findChildren(QtWidgets.QPushButton) if b.text() == '+X')
        self.click(d, plus_x)
        self.assertIn('9559', d.live.text())
        self.click(d, d.set_button)
        self.ask.assert_not_called()
        d.save_button.click()
        folder, = run_folders(self.root / 'SIMULATED', 'xy_alignment')
        self.assertTrue(json.loads((folder / 'session.json').read_text())['simulated'])
        self.assertFalse(self.path.exists())

    def test_open_after_sign_in_once_and_owns_changer(self):
        opened = []
        window = SimpleNamespace(_open_after_login='xy_alignment', _launch_login=lambda: opened.append('sign in'),
                                 _open_transition_destination=opened.append)
        MainWindow._start_session(window)
        MainWindow._start_session(window)
        self.assertEqual(opened, ['sign in', 'xy_alignment', 'sign in'])
        window = Mock()
        window.config = self.config
        window._signed_in_operator = 'Ann'
        window._dc_motor_backend = self.backend
        window._calibration_admission_reason.return_value = ''
        window._has_active_automation.return_value = False
        window._launch_xy_alignment = lambda: MainWindow._launch_xy_alignment(window)
        MainWindow._open_transition_destination(window, 'xy_alignment')
        window._run_owned_dialog.assert_called_once_with('changer', 'xy_alignment_panel', ANY, modal=False)
        d = window._run_owned_dialog.call_args.args[2](None)
        self.addCleanup(d.deleteLater)
        self.assertIsInstance(d, XYAlignmentDialog)
        next(b for b in d.findChildren(QtWidgets.QPushButton) if b.text() == 'Webcam').click()
        window._launch_webcam.assert_called_once()
        window._has_active_automation.return_value = True
        MainWindow._launch_xy_alignment(window)
        window._run_owned_dialog.assert_called_once()

    def test_previous_operator_in_settings_cannot_replace_sign_in(self):
        window = SimpleNamespace(config=self.config, set_status=Mock(), _has_active_automation=lambda: False)
        MainWindow._launch_xy_alignment(window)
        self.assertIn('Sign in', window.set_status.call_args.args[0])


class AlignmentMotorTests(unittest.TestCase):
    fixture = station_tests.StationDiagnosticsTests
    setUp = fixture.setUp
    connect = fixture.connect
    home_xy = fixture.home_xy
    serial = fixture.serial
    axes_movements = fixture.axes_movements

    def test_position_read_does_not_issue_stop_or_move_commands(self):
        backend = self.connect(xy=True)
        self.home_xy()
        x = self.serial('COM3')
        start = len(x.writes)
        self.assertEqual(backend.read_xy_position(), (0, 0))
        self.assertEqual(len(x.writes) - start, 1)
        self.assertIn(b' 12 1 7', x.writes[-1])
        x.velocity = 100
        with self.assertRaisesRegex(HardwareError, 'stop'):
            backend.read_xy_position()

    def test_alignment_read_accepts_a_holding_drive_that_reports_velocity(self):
        backend = self.connect(xy=True)
        self.home_xy()
        x = self.serial('COM3')
        start = len(x.writes)
        x.velocity = 100  # the position does not change, so the axis is stopped
        self.assertEqual(backend.read_alignment_position()[:2], (0, 0))
        self.assertTrue(all(b' 12 1 7' in write for write in x.writes[start:]))

    def test_reference_speed_and_limits(self):
        backend = self.connect(xy=True)
        with self.assertRaisesRegex(HardwareError, 'reference'):
            backend.move_xy_to(500, 500)
        self.home_xy()
        self.assertEqual(backend.move_xy_to(500, 500), (500, 500))
        self.assertEqual(backend.jog_xy(-31, 0, speed=100_000_000), (469, 500))
        self.assertIn(b' 10000000 ', self.axes_movements('COM3')[-1])
        before = self.axes_movements('COM3')
        with self.assertRaisesRegex(HardwareError, 'counts'):
            backend.move_xy_to(-50000, 0)
        with self.assertRaisesRegex(HardwareError, 'counts'):
            backend.jog_xy(50000, 0, speed=100)
        self.assertEqual(self.axes_movements('COM3'), before)
        backend.move_xy_to(*backend._slot_geometry.xy_target(1))
        before = self.axes_movements('COM3')
        with self.assertRaisesRegex(HardwareError, 'counts'):
            backend.jog_xy(500, 0)
        self.assertEqual(self.axes_movements('COM3'), before)
        self.assertTrue(backend.can_address_slots)  # a refused jog keeps the reference

    def test_stopped_too_far_from_target_invalidates_reference(self):
        backend = self.connect(xy=True)
        self.home_xy()
        self.serial('COM4').slop = 500
        with self.assertRaisesRegex(HardwareError, 'too far'):
            backend.move_xy_to(200, 700)
        self.assertFalse(backend.can_address_slots)

    def test_lowered_lift_prevents_motion(self):
        backend = self.connect(xy=True)
        self.home_xy()
        self.serial('COM5').position = -2000
        before = self.axes_movements('COM3')
        with self.assertRaisesRegex(HardwareError, 'lift clearance'):
            backend.move_xy_to(500, 500)
        self.assertEqual(self.axes_movements('COM3'), before)

    def test_lost_top_switch_after_jog_fails_verification(self):
        backend = self.connect(xy=True)
        self.home_xy()

        def lose_top(command):
            if command.startswith('134 '):
                self.serial('COM5').status = 0
        self.serial('COM3').on_write = lose_top
        with self.assertRaisesRegex(HardwareError, 'lift clearance'):
            backend.jog_xy(30, 0, speed=800)
        self.assertFalse(backend.can_address_slots)


class AlignmentBenchTests(unittest.TestCase):
    setUp = survey_tests.SurveyOnBenchTests.setUp
    click = AlignmentTests.click
    wait = AlignmentTests.wait
    lift_commands = survey_tests.SurveyOnBenchTests.lift_commands

    def window(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        self.config.general.nocomm = False
        self.enterContext(patch.object(AppConfig, 'default_path', return_value=self.folder / 'app.json'))
        self.enterContext(patch.object(QtWidgets.QMessageBox, 'question',
                                       return_value=QtWidgets.QMessageBox.StandardButton.Yes))
        d = XYAlignmentDialog(config=self.config, backend=self.backend)
        self.addCleanup(d.deleteLater)
        self.addCleanup(d.close)
        return d

    def test_refuse_lower_between_cups_over_hole_past_limit_or_while_busy(self):
        stage = self.backend
        stage.start_tray_survey(empty_rod_confirmed=True)
        self.addCleanup(stage.finish_tray_survey)
        stage.goto_hole(hole=23)
        self.assertEqual(stage.view_depth_limit(), -4000)
        for value in (-4001, 1, -100.5, False):
            with self.assertRaisesRegex(HardwareError, 'limit'):
                stage.lower_tube_to_view(value)
        with patch.object(stage, '_operation_active', True), self.assertRaisesRegex(HardwareError, 'owns'):
            stage.lower_tube_to_view(-3000)
        for port in ('COM3', 'COM4'):
            axis = self.bench.ports[port]
            axis.position += 500
            with self.assertRaisesRegex(HardwareError, 'between cups'):
                stage.lower_tube_to_view(-3000)
            axis.position -= 500
        stage.goto_hole(hole=46)
        with self.assertRaisesRegex(HardwareError, 'hole 46'):
            stage.lower_tube_to_view(-3000)
        self.assertFalse(any(command.startswith('134 -') for command in self.lift_commands()))
        self.assertIsNone(self.store.pending())

    def test_view_at_limit_is_journalled_and_jog_keeps_the_tube_down(self):
        d = self.window()
        self.click(d, d.move_button)
        self.assertEqual(self.backend.lower_tube_to_view(-4000), -4000)
        record = self.store.read()['record']
        self.assertEqual(record['operation']['action'], 'lower_tube_to_view')
        self.assertEqual(record['operation']['axes'], ['Changer (X)', 'Changer (Y)', 'Up/Down'])
        heights = []

        def watch(port, command):
            if port in ('COM3', 'COM4') and command.startswith(('134 ', '135 ')):
                heights.append(self.bench.ports['COM5'].position)
        self.bench.after_write = watch
        d._jog(-1, 0)
        self.wait(lambda: d._thread is None)
        self.assertEqual(heights, [-4000], d.status.text())
        self.assertEqual(self.bench.ports['COM5'].position, -4000)
        self.assertEqual(d.tube.text(), 'Tube: 41.6 mm below top')
        record = self.store.read()['record']
        self.assertEqual(record['operation']['action'], 'jog_xy')
        self.assertEqual(record['operation']['parameters']['tube_down'], True)
        self.click(d, d.set_button)
        self.assertEqual(d._positions[1][0], self.positions[1][0] - 25)
        self.click(d, d.raise_button)
        self.assertIn('145', self.lift_commands())
        self.assertEqual(self.bench.ports['COM5'].position, 0)
        self.assertIsNone(self.store.pending())

    def test_contact_stops_at_reduced_torque_reports_height_and_restores_hold(self):
        d = self.window()
        d.map.cup_activated.emit(23)
        self.wait(lambda: d._thread is None)
        self.bench.floor = lambda x, y: -3671
        d.view_height.setValue(41.6)
        self.click(d, d.lower_button)
        self.assertIn('The tube touched something 38.2 mm below the top over cup 23. '
                      'Raise it and check the cup.', d.status.text())
        self.assertEqual(d.tube.text(), 'Tube: 38.2 mm below top')
        lift = self.bench.ports['COM5']
        self.assertEqual((lift.position, lift.target, lift.limit), (-3671, -3671, 12800))
        self.assertEqual(self.bench.deepest_press, 8960)
        down, = [c for c in self.lift_commands() if c.startswith('134 -')]
        self.assertLessEqual(int(down.split()[3]), 9_610_000)
        self.assertIsNone(self.store.pending())

    def test_shallow_view_stays_down_for_move_to_cup(self):
        d = self.window()
        self.click(d, d.move_button)
        d.view_height.setValue(.1)
        self.click(d, d.lower_button)
        lift = self.bench.ports['COM5']
        self.assertEqual((lift.position, lift.status), (-10, 16))
        before = len(self.lift_commands())
        d.table.setCurrentCell(1, 1)
        self.click(d, d.move_button)
        self.assertNotIn('145', self.lift_commands()[before:])
        self.assertEqual(lift.position, -10)
        self.assertEqual(d._position, self.positions[2])
        self.assertEqual(d.tube.text(), 'Tube: 0.1 mm below top')

    def test_tube_below_the_tray_bottom_never_moves_xy(self):
        from dataclasses import replace
        self.backend.start_tray_survey(empty_rod_confirmed=True)
        self.addCleanup(self.backend.finish_tray_survey)
        self.backend.goto_hole(hole=23)
        self.backend.lower_tube_to_view(-3000)
        client = self.backend._client
        client.config = replace(client.config, sample_bottom=-2900)
        moved = []
        self.bench.after_write = lambda port, command: moved.append(command) if port in ('COM3', 'COM4') and command.startswith('134 ') else None
        with self.assertRaisesRegex(HardwareError, 'at or below the tray bottom'):
            self.backend.jog_xy(100, 0, tube_down=True)
        with self.assertRaisesRegex(HardwareError, 'lift clearance'):
            self.backend.jog_xy(100, 0)
        self.assertEqual(moved, [])
        self.assertEqual(self.bench.ports['COM5'].position, -3000)

    def test_contact_close_to_view_height_still_stops_the_run(self):
        self.backend.start_tray_survey(empty_rod_confirmed=True)
        self.addCleanup(self.backend.finish_tray_survey)
        self.backend.goto_hole(hole=23)
        self.bench.floor = lambda x, y: -3671
        with self.assertRaisesRegex(HardwareError, '38.2 mm below the top over cup 23'):
            self.backend.lower_tube_to_view(-3700)
        self.assertEqual(self.bench.deepest_press, 8960)
        self.assertEqual(self.bench.ports['COM5'].limit, 12800)

    def test_settling_just_short_of_the_view_height_is_arrival(self):
        # 18 December: the lift stopped 23 counts short with its torque falling, and RAPID called it a touch.
        self.backend.start_tray_survey(empty_rod_confirmed=True)
        self.addCleanup(self.backend.finish_tray_survey)
        self.backend.goto_hole(hole=1)
        self.bench.short = 23
        self.assertEqual(self.backend.lower_tube_to_view(-2402), -2379)
        self.assertEqual(self.bench.deepest_press, 0)
        self.assertEqual(self.bench.ports['COM5'].limit, 12800)

    def test_lower_again_deeper_or_higher_from_a_view(self):
        d = self.window()
        d.map.cup_activated.emit(23)
        self.wait(lambda: d._thread is None)
        lift = self.bench.ports['COM5']
        for mm, counts in ((20.0, -1922), (35.0, -3364), (15.0, -1442)):
            d.view_height.setValue(mm)
            self.click(d, d.lower_button)
            self.assertEqual(d.status.text(), 'Done.')
            self.assertEqual(lift.position, counts)
            self.assertEqual(d.tube.text(), f'Tube: {mm:.1f} mm below top')
        self.assertEqual(self.bench.deepest_press, 0)
        self.assertEqual(lift.limit, 12800)
        with self.assertRaisesRegex(HardwareError, 'Raise to top'):
            self.backend.lower_tube_to_view(0)
        self.click(d, d.raise_button)
        self.assertEqual((lift.position, d.tube.text()), (0, 'Tube: at top'))
        self.click(d, d.lower_button)
        self.assertEqual(lift.position, -1442)
        self.assertIsNone(self.store.pending())

    def test_no_torque_reading_keeps_tube_up(self):
        self.bench.reports_torque = False
        d = self.window()
        self.click(d, d.move_button)
        self.click(d, d.lower_button)
        self.assertIn('did not report its torque', d.status.text())
        self.assertFalse(any(command.startswith('134 -') for command in self.lift_commands()))
        self.assertEqual(d.tube.text(), 'Tube: at top')

    def test_tray_must_still_be_on_the_same_cup(self):
        self.backend.start_tray_survey(empty_rod_confirmed=True)
        self.addCleanup(self.backend.finish_tray_survey)
        self.backend.goto_hole(hole=1)

        def shift(port, command):
            if port == 'COM5' and command.startswith('134 -'):
                self.bench.ports['COM3'].position, self.bench.ports['COM4'].position = self.positions[2]
        self.bench.after_write = shift
        with self.assertRaisesRegex(HardwareError, 'moved away from cup 1'):
            self.backend.lower_tube_to_view(-3000)
        self.assertEqual(self.bench.ports['COM5'].limit, 12800)
        self.assertIsNone(self.store.pending())

    def test_stop_now_during_lower_holds_and_ends_the_cup_test(self):
        d = self.window()
        self.click(d, d.move_button)
        d.view_height.setValue(31.)
        self.click(d, d.lower_button)
        lowering, resume = Event(), Event()

        def pause(port, command):
            if port == 'COM5' and command.startswith('134 -'):
                lowering.set()
                resume.wait(5)
        self.bench.after_write = pause
        d.cups_edit.setText('2-3')
        d.dwell.setValue(0)
        d.test_button.click()
        try:
            self.wait(lowering.is_set)
            d.stop_button.click()
        finally:
            resume.set()
            self.wait(lambda: d._thread is None)
        self.assertIn('stopped', d.status.text().lower())
        lift = self.bench.ports['COM5']
        self.assertAlmostEqual(lift.exact, lift.target, delta=1)
        self.assertEqual(lift.limit, 12800)
        self.assertNotIn('2', self.lift_commands())
        self.assertEqual(tuple(self.bench.ports[p].position for p in ('COM3', 'COM4')), self.positions[2])
        self.assertIsNone(self.store.pending())
        self.assertFalse(self.backend.is_connected())

    def test_home_move_jog_set_save_and_revisit_on_routed_fake(self):
        d = self.window()
        self.click(d, d.move_button)
        self.assertEqual(d._position, self.positions[1], d.status.text())
        d.counts.setValue(31)
        d._jog(-1, 0)
        self.wait(lambda: d._thread is None)
        self.click(d, d.set_button)
        x, y = self.positions[1]
        self.assertEqual(d._positions[1], (x-31, y))
        d.save_button.click()
        self.assertEqual(self.backend._slot_geometry.xy_target(1), (x-31, y))
        self.click(d, d.move_button)
        self.assertEqual(d._position, (x-31, y))
        d.close()
        self.assertFalse(self.backend.is_connected())
