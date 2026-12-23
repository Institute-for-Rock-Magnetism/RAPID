"""VB6's startup order: sign in, homing question, lift, XY, then the sample files."""
import os
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6 import QtTest, QtWidgets
from PySide6.QtCore import QPoint, Qt
from rapid_main import app as app_module
from rapid_main.app import MainWindow
from rapid_main.diagnostic_services import DCMotorBackendAdapter, DCMotorNoCommBackend
from rapid_main.dialogs.startup_homing import StartupHomingDialog, ask_to_home
from rapid_main.dialogs.homing_scene import HomingLayout, HomingScene, HomingState
from rapidpy_common.hardware import HardwareError
from rapidpy_common.sample_tray import tray_logical_position
from tests import test_tray_survey

Yes, No = QtWidgets.QMessageBox.StandardButton.Yes, QtWidgets.QMessageBox.StandardButton.No


class HomingOnBenchTests(unittest.TestCase):
    """The real motor code against simulated serial ports."""
    setUp = test_tray_survey.SurveyOnBenchTests.setUp

    def motions(self):
        log = []
        self.bench.after_write = lambda port, command: log.append((port, command, self.bench.ports['COM5'].exact)) \
            if command.startswith(('134 ', '135 ')) else None
        return log

    def test_the_lift_reaches_the_top_before_xy_moves_and_the_ports_are_freed(self):
        self.bench.lift_start = -3000.
        log, phases = self.motions(), []
        self.backend.home_station(phases.append, empty_rod_confirmed=True)
        self.assertEqual(phases, ['Homing vertical motor…', 'Homing XY table…'])
        self.assertEqual(log[0][0], 'COM5')
        table = [lift for port, _command, lift in log if port in ('COM3', 'COM4')]
        self.assertEqual(len(table), 4)  # each axis to its negative, then its positive switch
        self.assertGreater(min(table), -20)
        self.assertFalse(self.backend.is_connected())
        self.assertIsNone(self.store.pending())

    def test_the_picture_gets_the_real_readings_in_order(self):
        self.bench.lift_start = -3000.
        state = HomingState(self.backend.homing_layout())
        seen = []
        def track(what, value):
            state.track(what, value)
            seen.append((what, value, state.stage))
        self.backend.home_station(lambda _text: None, empty_rod_confirmed=True, track=track)
        lift = [value for what, value, _stage in seen if what == 'lift']
        self.assertGreater(len(lift), 3)
        self.assertLess(lift[0], -2000)
        self.assertGreater(lift[-1], -20)
        self.assertEqual([stage for i, (*_r, stage) in enumerate(seen) if i == 0 or stage != seen[i - 1][2]],
                         ['lift', 'corner'])
        self.assertEqual(state.values, {'lift': 0, 'x': -1000, 'y': -1000})  # the bench table jumps to its switch
        self.assertIsNone(self.backend._client._position_observer)

    def test_a_failed_picture_reading_does_not_stop_homing(self):
        client, read = self.backend._client, self.backend._client.read_position
        def flaky(axis):
            if client.sharing:
                raise HardwareError('No reply.')
            return read(axis)
        share = type(client)._share_positions
        def sharing(*axes):
            client.sharing = True
            share(client, *axes)
            client.sharing = False
        client.sharing = False
        with patch.object(client, 'read_position', flaky), patch.object(client, '_share_positions', sharing):
            self.backend.home_station(lambda _text: None, empty_rod_confirmed=True, track=lambda *_reading: None)
        self.assertIsNone(self.store.pending())

    def test_the_layout_puts_the_center_hole_under_the_tube_at_home(self):
        layout = self.backend.homing_layout()
        for slot in (1, 10, 46, 100):
            counts = self.backend._slot_geometry.xy_home if slot == 46 else self.positions[slot]
            for got, wanted in zip(layout.under_tube(*counts), tray_logical_position(slot)):
                self.assertAlmostEqual(got, wanted, delta=.15)

    def test_nothing_moves_without_the_empty_tube_answer(self):
        with self.assertRaisesRegex(HardwareError, 'empty glass tube'):
            self.backend.home_station(lambda _text: None, empty_rod_confirmed=False)
        self.assertEqual(self.bench.ports, {})

    def test_xy_stays_put_when_the_lift_cannot_be_homed(self):
        log = self.motions()
        with patch.object(self.backend._client, 'home_to_top', side_effect=HardwareError('No top switch.')), \
                self.assertRaisesRegex(HardwareError, 'No top switch'):
            self.backend.home_station(lambda _text: None, empty_rod_confirmed=True)
        self.assertEqual([port for port, *_rest in log if port != 'COM5'], [])
        self.assertFalse(self.backend.is_connected())

    def test_a_station_without_an_xy_table_homes_only_the_lift(self):
        self.backend.use_xy_table = False
        log, phases = self.motions(), []
        self.bench.lift_start = -3000.
        self.backend.home_station(phases.append, empty_rod_confirmed=True)
        self.assertEqual(phases, ['Homing vertical motor…'])
        self.assertEqual({port for port, *_rest in log}, {'COM5'})


class HomingWindowTests(unittest.TestCase):
    def setUp(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def window(self, home):
        backend = SimpleNamespace(home_station=home, request_stop=Mock(), set_cancel_check=self.remember)
        dialog = StartupHomingDialog(backend=backend)
        self.addCleanup(dialog.deleteLater)
        return dialog, backend

    def remember(self, check):
        self.cancelled = check or (lambda: False)

    def wait(self, predicate):
        for _ in range(500):
            if predicate():
                return
            QtTest.QTest.qWait(10)
        self.fail('timed out')

    def test_it_closes_itself_once_homed(self):
        dialog, _backend = self.window(lambda report, empty_rod_confirmed, track: report('Homing XY table…'))
        self.assertEqual(dialog.exec(), QtWidgets.QDialog.DialogCode.Accepted)
        self.assertTrue(dialog.homed)
        self.assertEqual(dialog.outcome, 'The motors are homed.')

    def test_a_problem_stays_on_screen(self):
        def home(report, empty_rod_confirmed, track):
            raise HardwareError('Homed to top but did not hit switch.')
        dialog, _backend = self.window(home)
        dialog.show()
        self.wait(lambda: dialog.button.text() == 'Close')
        self.assertTrue(dialog.isVisible())
        self.assertIn('did not hit switch', dialog.status.text())
        self.assertFalse(dialog.homed or dialog.stopped)
        dialog.button.click()
        self.assertFalse(dialog.isVisible())

    def test_the_steps_follow_the_readings_and_freeze_when_stopped(self):
        state = HomingState(HomingLayout(tray=((0., .0004, 5.), (-.0004, 0., 4.))))
        state.track('stage', 'lift')
        state.track('lift', -4875)
        self.assertEqual((state.progress('lift'), state.progress('corner')), ('active', 'waiting'))
        self.assertEqual(state.detail('lift'), '5.1 cm below the top')
        state.track('stage', 'xy')
        for x in (500, -8000, -8020, -7990):
            state.track('x', x)
        self.assertEqual((state.progress('lift'), state.progress('corner')), ('done', 'active'))
        state.track('x', -7000)
        self.assertEqual((state.progress('corner'), state.progress('center')), ('done', 'active'))
        state.end('stopped')
        state.track('x', 0)
        self.assertEqual((state.values['x'], state.progress('center')), (-7000, 'stopped'))

    def test_the_drawn_tube_only_rises_as_the_lift_does(self):
        scene = HomingScene(HomingState(HomingLayout()))
        self.addCleanup(scene.deleteLater)
        heights = [scene.state.layout.tip(counts) for counts in (0, -2500, -5000, -60000, -120000)]
        self.assertEqual(heights, sorted(heights, reverse=True))
        self.assertAlmostEqual(heights[0] - heights[2], 5000 / 96.1)        # to scale
        for counts in (0, -5000, -60000, -120000):      # the tip always stays in the picture
            scene._shown['lift'] = counts
            _x, y = scene.camera().project([(0, 0, scene.tip())])[0]
            self.assertTrue(0 < y < scene.height(), (counts, y))

    def test_the_picture_moves_evenly_from_reading_to_reading(self):
        now = [0.]
        state = HomingState(HomingLayout())
        state.clock = lambda: now[0]
        scene = HomingScene(state)
        self.addCleanup(scene.deleteLater)
        scene.still = False
        seen = []
        for tick in range(60):
            now[0] = tick / 30
            if tick % 6 == 0:
                state.track('lift', -6000 + 100 * tick)
            scene.advance(1 / 30)
            seen.append(scene._shown['lift'])
        steps = [after - before for before, after in zip(seen[20:], seen[21:])]
        self.assertLess(max(steps) - min(steps), 1)     # 100 counts a frame, no jumps
        self.assertLessEqual(seen[-1], state.values['lift'])    # never ahead of the motor
        for _ in range(60):
            now[0] += 1 / 30
            scene.advance(1 / 30)
        self.assertEqual(scene._shown['lift'], state.values['lift'])

    def test_the_path_ends_at_the_tube_once_homed(self):
        state = HomingState(HomingLayout(tray=((0., .0004, 5.), (-.0004, 0., 4.)), home=(-3, -2)))
        for x, y in ((500, 400), (-8000, -7000), (-700, -900)):
            state.track('x', x)
            state.track('y', y)
        self.assertEqual(len(state.trail), 3)
        state.finish()
        self.assertEqual(state.trail[-1], (-3, -2))
        self.assertEqual(state.trail[0], (1197, 1298))

    def test_the_view_can_be_turned_and_reset(self):
        scene = HomingScene(HomingState(HomingLayout(tray=((0., .0004, 5.), (-.0004, 0., 4.)))))
        self.addCleanup(scene.deleteLater)
        scene.show()
        QtTest.QTest.mousePress(scene, Qt.MouseButton.LeftButton, pos=QPoint(200, 200))
        QtTest.QTest.mouseMove(scene, QPoint(260, 240))
        QtTest.QTest.mouseRelease(scene, Qt.MouseButton.LeftButton, pos=QPoint(260, 240))
        self.assertNotEqual((scene.azimuth, scene.elevation), scene.VIEWS['3D'])
        for name in scene.VIEWS:
            scene.look(name)
            scene.grab()
            self.assertEqual(scene.fault, '')
        QtTest.QTest.mouseDClick(scene, Qt.MouseButton.LeftButton)
        self.assertEqual((scene.azimuth, scene.elevation), scene.VIEWS['3D'])

    def test_row_one_is_at_the_back_as_on_the_tray_map(self):
        first, last = HomingScene.place([(.5, .5), (.5, 8.4)], (5., 4.))
        self.assertGreater(first[1], last[1])

    def test_every_stage_is_drawn(self):
        layout = HomingLayout(tray=((0., .0004, 5.), (-.0004, 0., 4.)))
        for layout in (layout, HomingLayout()):
            for events in ((), (('stage', 'lift'), ('lift', -60000)), (('stage', 'xy'), ('x', 9)), None):
                scene = HomingScene(HomingState(layout))
                for event in events or ():
                    scene.state.track(*event)
                if events is None:
                    scene.state.finish()
                scene.advance(1.)
                self.assertFalse(scene.grab().isNull())
                self.assertEqual(scene.fault, '')
                scene.deleteLater()

    def test_closing_the_window_stops_the_motors_first(self):
        def home(report, empty_rod_confirmed, track):
            while not self.cancelled():
                time.sleep(.005)
            raise HardwareError('Stopped.')
        dialog, backend = self.window(home)
        dialog.show()
        self.wait(lambda: dialog._worker is not None)
        for leave in (dialog.close, dialog.reject):
            leave()
            self.assertTrue(dialog.isVisible())
        backend.request_stop.assert_called()
        self.wait(lambda: dialog.button.text() == 'Close')
        self.assertTrue(dialog.stopped)

    def test_the_question_says_what_moves_and_defaults_to_no(self):
        for xy_table, phrase in ((True, 'XY stage should NOT be homed'), (False, 'vertical motor')):
            with patch.object(QtWidgets.QMessageBox, 'warning', return_value=No) as ask:
                self.assertFalse(ask_to_home(None, xy_table))
            _parent, _title, text, _buttons, default = ask.call_args.args
            self.assertIn(phrase, text)
            self.assertIn('glass tube is empty', text)
            self.assertEqual(default, No)


class StartupOrderTests(unittest.TestCase):
    def station(self, **changes):
        self.calls = []
        backend = Mock(spec=DCMotorBackendAdapter)
        backend.check_station_homing.return_value = True
        values = dict(
            config=SimpleNamespace(general=SimpleNamespace(nocomm=False)), _shutdown_cleanup_requested=False,
            _startup_safety_running=False, _dc_motor_backend=backend,
            _pending_hardware_status=lambda: SimpleNamespace(kind='none'), _run_to_shut_down=lambda: None,
            _calibration_admission_reason=lambda: '', set_status=lambda text: self.calls.append(('status', text)),
            log_event=lambda text: None, notify=lambda *args: self.calls.append(('mail', args[0])),
            _run_owned_dialog=lambda resource, owner, factory: self.calls.append((resource, owner)))
        values.update(changes)
        return SimpleNamespace(**values)

    def offer(self, window, answer=True):
        with patch.object(app_module, 'ask_to_home', return_value=answer) as self.ask:
            MainWindow._offer_startup_homing(window)
        return self.calls

    def test_yes_homes_with_the_motors_reserved(self):
        self.assertEqual(self.offer(self.station()), [('changer', 'startup_homing')])

    def test_no_moves_nothing_and_says_so(self):
        calls = self.offer(self.station(), answer=False)
        self.assertEqual([kind for kind, _text in calls], ['status'])
        self.assertIn('were not homed', calls[0][1])

    def test_no_question_when_homing_is_not_possible(self):
        unready = Mock(spec=DCMotorBackendAdapter)
        unready.check_station_homing.side_effect = HardwareError('Import the station INI.')
        for changes in (dict(config=SimpleNamespace(general=SimpleNamespace(nocomm=True))),
                        dict(_pending_hardware_status=lambda: SimpleNamespace(kind='own')),
                        dict(_pending_hardware_status=lambda: SimpleNamespace(kind='live')),
                        dict(_calibration_admission_reason=lambda: 'Calibration in progress.'),
                        dict(_dc_motor_backend=DCMotorNoCommBackend()), dict(_dc_motor_backend=unready),
                        dict(_shutdown_cleanup_requested=True), dict(_startup_safety_running=True)):
            with self.subTest(list(changes)):
                calls = self.offer(self.station(**changes))
                self.ask.assert_not_called()
                self.assertNotIn(('changer', 'startup_homing'), calls)

    def test_the_question_waits_for_the_startup_safety_check(self):
        window = self.station(_startup_safety_running=True)
        self.offer(window)
        self.assertTrue(window._homing_after_safety_check)
        later = []
        window._show_pending_recovery = lambda *_args: None
        window._offer_startup_homing = 'offer'
        window._defer_window_callback = lambda _delay, callback: later.append(callback)
        MainWindow._startup_safety_finished(window, (SimpleNamespace(kind='none'), SimpleNamespace(ok=True, message='')))
        self.assertEqual(later, ['offer'])

    def test_only_a_real_failure_sends_the_homing_error_mail(self):
        for homed, stopped, mailed in ((True, False, False), (False, True, False), (False, False, True)):
            dialog = SimpleNamespace(homed=homed, stopped=stopped, outcome='text', deleteLater=lambda: None)
            window = self.station(_run_owned_dialog=lambda _resource, _owner, factory: factory(None))
            with patch.object(app_module, 'StartupHomingDialog', return_value=dialog):
                self.assertEqual(('mail', 'Homing error!') in self.offer(window), mailed)

    def test_every_later_sign_in_asks_again(self):
        for signed_in in (True, False):
            window = SimpleNamespace(_launch_login=lambda: signed_in, _offer_startup_homing=Mock())
            MainWindow._change_operator(window)
            self.assertEqual(window._offer_startup_homing.called, signed_in)

    def test_the_question_put_off_by_an_error_is_asked_once_recovery_is_done(self):
        pending, later = ['own'], []
        window = self.station(_pending_hardware_status=lambda: SimpleNamespace(kind=pending[0]),
                              _queue_command_thread=None, _queue_native_session=None, _offer_startup_homing='offer',
                              _defer_window_callback=lambda _delay, callback: later.append(callback))
        self.offer(window)
        self.ask.assert_not_called()
        MainWindow._offer_homing_after_recovery(window)
        self.assertEqual(later, [])
        pending[0] = 'none'
        MainWindow._offer_homing_after_recovery(window)
        MainWindow._offer_homing_after_recovery(window)
        self.assertEqual(later, ['offer'])

    def test_sign_in_then_homing_then_the_sample_files(self):
        for signed_in, expected in ((True, ['sign in', 'homing', 'queue']), (False, ['sign in'])):
            order = []
            window = SimpleNamespace(_launch_login=lambda: order.append('sign in') or signed_in,
                                     _offer_startup_homing=lambda: order.append('homing'), navigate_to=order.append)
            MainWindow._start_session(window)
            self.assertEqual(order, expected)


if __name__ == '__main__':
    unittest.main()
