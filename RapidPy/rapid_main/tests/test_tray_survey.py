"""Tray survey: contact detection, the touch on a simulated lift, results and the window."""
import csv
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6 import QtCore, QtTest, QtWidgets
from rapid_main.config import AppConfig
from rapid_main.diagnostic_services import DCMotorBackendAdapter, DCMotorNoCommBackend
from rapid_main.dialogs import tray_survey as dialog_module
from rapid_main.legacy_ini import import_vb6_ini
from rapid_main.tray_survey import (
    ContactDetector, CupFloor, CupReading, LiftSample, SurveyFiles, SurveySettings, Touch, TraySurvey,
    format_cups, parse_cups, read_survey, saved_floors, summarize, tray_bottom, trial_cups,
)
from rapidpy_common.hardware import HardwareError
from rapidpy_common.hardware_safety import HardwareSafetyStore
from tests.test_queue_table_motion import PositionSerial

INI = Path(__file__).resolve().parents[3] / 'VB6/settings/Paleomag_v3.INI'


class Clock:
    """Stands in for the time module. Every serial query takes 15 ms."""
    def __init__(self): self.now = 100.
    def monotonic(self): return self.now
    def perf_counter(self): return self.now
    def time(self): return self.now
    def sleep(self, seconds): self.now += seconds


class Bench:
    def __init__(self):
        self.clock = Clock()
        self.floor = lambda x, y: -5060
        self.torque_per_limit = 1.       # contact torque as a share of the limit
        self.reports_torque = True
        self.ports = {}
        self.deepest_press = 0
        self.lift_start = 0.
        self.short = 0           # counts a descent settles above its target
        self.after_write = lambda port, command: None

    def serial(self, **kwargs):
        made = (Lift if kwargs['port'] == 'COM5' else Table)(**kwargs)
        made.bench = self
        self.ports[kwargs['port']] = made
        return made


class Table(PositionSerial):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.status = 0x70  # clear of every limit switch

    def write(self, payload):
        self.bench.clock.now += .015
        super().write(payload)
        command = self.command
        if command.startswith('135 '):   # homing: run to the limit switch
            up = int(command.split()[1]) < 0
            bits = (4, 5) if self.port == 'COM3' else (5, 6)
            self.status = 1 << bits[1 if up else 0]
            self.position = -1000 if up else 1000
        elif command.startswith('134 '):
            self.status = 0x70
        self.bench.after_write(self.port, command)


class Lift(PositionSerial):
    """A lift that takes time to move, stops on the tray and reports torque."""
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.exact, self.target, self.speed, self.limit, self.since = 0., 0., 0., 12800, None

    def _advance(self):
        if self.since is None:
            self.exact = self.target = self.bench.lift_start
        now = self.bench.clock.now
        elapsed, self.since = now - (self.since if self.since is not None else now), now
        before = self.exact
        step = self.speed * elapsed
        goal = self.target + self.bench.short if self.target < self.exact else self.target
        self.exact += max(-step, min(step, goal - self.exact))
        x, y = (self.bench.ports[port].position if port in self.bench.ports else 0 for port in ('COM3', 'COM4'))
        floor = self.bench.floor(x, y)
        self.pressing = self.exact <= floor and self.target < floor
        if self.pressing:
            self.exact = floor
            self.bench.deepest_press = max(self.bench.deepest_press, self.limit)
        self.exact = min(self.exact, 0.)  # the top switch
        self.velocity = 0 if abs(self.exact - before) < .5 else 50
        self.position = round(self.exact)
        self.status = 16 if self.exact > -20 else 0

    def write(self, payload):
        self.bench.clock.now += .015
        self._advance()
        command = payload.decode().strip().split(' ', 1)[1]
        position = self.position
        super().write(payload)
        self.position = position
        words = command.split()
        if words[0] in ('134', '135'):
            self.target, self.speed = float(words[1]), int(words[3]) / 2000
        elif words[0] in ('3', '2', '146'):
            self.target = self.exact
        elif words[0] == '145':
            self.exact = self.target = 0.
            self.position = 0
        elif words[0] == '149':
            self.limit = int(words[2])
        self.bench.after_write(self.port, command)

    def read_until(self, terminator):
        if self.command == '12 9' and not self.bench.reports_torque:
            return b'! 10 000C 0002\r'
        if self.command.startswith('12 '):
            registers = self.command.split()[1:]
            torque = -round(self.limit * self.bench.torque_per_limit) if self.pressing else -900
            values = {'0': round(self.target), '1': self.position, '6': 0, '7': self.velocity, '9': torque & 0xffff}
            words = ' '.join(f'{values[r] & 0xffffffff:08X}'[:4] + ' ' + f'{values[r] & 0xffffffff:08X}'[4:]
                             for r in registers)
            return f'# 10 000C {words}\r'.encode()
        return super().read_until(terminator)


class SurveyOnBenchTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.config = AppConfig()
        import_vb6_ini(self.config, INI)
        self.config.general.operator, self.config.general.data_dir = 'Operator', str(self.folder)
        self.bench = Bench()
        for name in ('rapidpy_common.hardware.time', 'rapidpy_common.motor_diagnostic_safety.time',
                     'rapid_main.diagnostic_services.time'):
            self.enterContext(patch(name, self.bench.clock))
        from rapidpy_common import motor_diagnostic_safety as safety
        settle = safety.verify_stopped_in_place
        self.enterContext(patch.object(safety, 'verify_stopped_in_place',
            lambda motor, axis, sleep=None: settle(motor, axis, sleep=self.bench.clock.sleep)))
        self.enterContext(patch('rapidpy_common.hardware.serial.Serial', side_effect=self.bench.serial))
        self.backend = DCMotorBackendAdapter(port='COM3', baud=9600, config=self.config)
        self.store = self.backend._safety_store = HardwareSafetyStore(self.folder / 'safety.json')
        self.positions = self.backend.check_tray_survey()

    def survey(self, cups, **settings):
        self.files = SurveyFiles(self.folder, {'simulated': True})
        return TraySurvey(dialog_module._Station(self.backend), self.positions, cups, SurveySettings(**settings),
                          self.files, counts_per_cm=961)

    def lift_commands(self):
        return [payload.decode().strip().split(' ', 1)[1] for payload in self.bench.ports['COM5'].writes]

    def test_each_cup_floor_is_found_with_pickup_torque_and_the_lift_returns_to_top(self):
        self.bench.floor = lambda x, y: -5060 + x / 400
        survey = self.survey([1, 45, 100])
        self.assertEqual(survey.run(), 'complete')
        self.assertEqual([reading.cup for reading in survey.readings], [1, 45, 100, 1])
        for reading in survey.readings:
            self.assertTrue(reading.certain, reading)
            self.assertEqual(len(reading.touches), 2)
            self.assertAlmostEqual(reading.counts, -5060 + self.positions[reading.cup][0] / 400, delta=3)
        self.assertEqual(self.bench.deepest_press, 8960)          # 28% of 32000, never the 40% travel torque
        self.assertEqual(self.bench.ports['COM5'].limit, 12800)   # travel torque restored
        self.assertGreater(self.bench.ports['COM5'].position, -20)
        self.assertFalse(self.backend.is_connected())
        self.assertIsNone(self.store.pending())
        rows = list(csv.DictReader((self.files.folder / 'cups.csv').open(encoding='utf-8')))
        self.assertEqual([row['cup'] for row in rows], ['1', '45', '100', '1'])
        self.assertTrue(all(row['x_readback'] and row['y_readback'] and row['lift_top_counts'] for row in rows))
        touches = list(csv.DictReader((self.files.folder / 'touches.csv').open(encoding='utf-8')))
        self.assertEqual([(row['cup'], row['touch']) for row in touches],
                         [(cup, touch) for cup in ('1', '45', '100', '1') for touch in '12'])
        self.assertTrue(all(row['measured_at'] and row['torque_register'] for row in touches))
        trace = list(csv.DictReader((self.files.folder / 'lift_trace.csv').open(encoding='utf-8')))
        self.assertEqual({(row['cup'], row['pass'], row['touch']) for row in trace},
                         {(cup, again, touch) for cup, again in (('1', '1'), ('45', '1'), ('100', '1'), ('1', '2'))
                          for touch in ('approach', '1', '2')})
        saved = json.loads((self.files.folder / 'survey.json').read_text(encoding='utf-8'))
        self.assertEqual((saved['status'], saved['summary']['count']), ('complete', 3))

    def test_moves_stay_slow_and_never_pass_the_search_limit(self):
        self.survey([1], search_below=400).run()
        downs = [command.split() for command in self.lift_commands() if command.startswith('134 -')]
        self.assertTrue(downs)
        self.assertGreaterEqual(min(int(words[1]) for words in downs), -5400)
        self.assertLessEqual(max(int(words[3]) for words in downs), 9_610_000)
        creep = [words for words in downs if words[1] == '-5400']
        self.assertEqual({int(words[3]) for words in creep}, {1_922_000})

    def test_a_lowered_lift_is_raised_before_the_table_moves(self):
        self.bench.lift_start = -3000.
        table_moves = []
        def watch(port, command):
            if port in ('COM3', 'COM4') and command.startswith(('134 ', '135 ')):
                table_moves.append(self.bench.ports['COM5'].exact)
        self.bench.after_write = watch
        self.survey([1]).run()
        self.assertTrue(table_moves)
        self.assertGreater(min(table_moves), -20)

    def test_missing_floor_stops_at_the_limit_and_is_reported(self):
        self.bench.floor = lambda x, y: -9000
        survey = self.survey([1])
        survey.run()
        self.assertFalse(survey.readings[0].found)
        self.assertEqual(survey.readings[0].touches[-1].contact, 'limit')
        self.assertEqual(summarize(survey.readings, self.positions), None)
        self.assertEqual(self.bench.deepest_press, 0)

    def test_a_stop_without_torque_rise_is_kept_but_marked(self):
        self.bench.torque_per_limit = .1
        survey = self.survey([1])
        survey.run()
        self.assertTrue(survey.readings[0].found)
        self.assertFalse(survey.readings[0].certain)

    def test_a_tray_higher_than_planned_is_still_touched_slowly(self):
        self.bench.floor = lambda x, y: -3500
        survey = self.survey([1])
        survey.run()
        self.assertAlmostEqual(survey.readings[0].counts, -3500, delta=3)

    def test_something_above_the_cup_ends_the_survey_stopped(self):
        self.bench.floor = lambda x, y: -1500
        survey = self.survey([1, 2])
        with self.assertRaisesRegex(RuntimeError, 'met something above cup 1'):
            survey.run()
        self.assertEqual(survey.readings, [])
        self.assertIsNone(self.store.pending())
        self.assertFalse(self.backend.is_connected())

    def test_no_torque_readback_means_no_motion(self):
        self.bench.reports_torque = False
        with self.assertRaisesRegex(RuntimeError, 'did not report its torque'):
            self.survey([1]).run()
        for port in self.bench.ports.values():
            self.assertFalse([p for p in port.writes if b' 134 ' in p or b' 135 ' in p])

    def test_stop_now_holds_without_pressing_and_the_lift_can_be_raised(self):
        stop = []
        def watch(port, command):
            if port == 'COM5' and command.startswith('134 -5500'):
                stop.append(True)
        self.bench.after_write = watch
        self.backend.set_cancel_check(lambda: bool(stop))
        survey = self.survey([1, 2])
        with self.assertRaises(RuntimeError):
            survey.run(cancelled=lambda: bool(stop))
        lift = self.bench.ports['COM5']
        self.assertLess(lift.position, -1000)
        self.assertAlmostEqual(lift.target, lift.exact, delta=1)
        self.assertNotIn('2', self.lift_commands())  # HLT would let the lift drop
        self.assertIsNone(self.store.pending())
        self.backend.set_cancel_check(None)
        self.bench.after_write = lambda port, command: None
        held = lift.exact
        self.bench.lift_start = held
        dialog_module._Station(self.backend).raise_lift()
        self.assertGreater(self.bench.ports['COM5'].position, -20)
        self.assertFalse(self.backend.is_connected())

    def test_stop_after_this_cup_leaves_the_lift_up(self):
        survey = self.survey([1, 2, 3])
        def report(_reading):
            survey.finish_early = True
        self.assertEqual(survey.run(report=report), 'stopped')
        self.assertEqual(len(survey.readings), 1)
        self.assertGreater(self.bench.ports['COM5'].position, -20)


class SurveyLogicTests(unittest.TestCase):
    positions = {cup: (1000 * ((cup - 1) % 10), 1000 * ((cup - 1) // 10)) for cup in range(1, 101) if cup != 46}

    def reading(self, cup, counts, contact='torque'):
        return CupReading(cup, (Touch(contact, counts, -4000, -900.),))

    def test_morning_survey_uses_counts_and_ignores_the_drift_check(self):
        folder = Path(__file__).parent / 'fixtures' / 'tray-survey-20261218-094252'
        survey = read_survey(folder)
        floors = saved_floors(folder, include_touches=False)
        result = tray_bottom(floors)
        self.assertEqual((len(result.cups_used), result.n_found), (97, 99))
        self.assertEqual(result.cups_excluded, (1, 10))
        self.assertEqual([floors[c].counts for c in result.cups_excluded], [-4911, -4935.5])
        self.assertEqual(round(result.mean_counts, 2), -4950.42)
        self.assertEqual(round(result.sd_counts, 2), 2.63)
        self.assertEqual(result.counts, -4950)
        self.assertEqual(round(-result.counts * 10 / survey.counts_per_cm, 2), 51.51)
        manual = tray_bottom(floors, toggled={1, 3})
        self.assertEqual(manual.cups_excluded, (3, 10))
        self.assertEqual(manual.band_counts, result.band_counts)

    def test_selection_boundaries_rounding_and_empty_results(self):
        readings = [self.reading(1, -4950), self.reading(2, -4951), self.reading(3, -5500, 'limit')]
        floors = {r.cup: CupFloor.from_reading(r, (0, 0), .01) for r in readings}
        result = tray_bottom(floors, 1)
        self.assertEqual(result.cups_used, (1, 2))
        self.assertEqual((result.mean_counts, result.sd_counts, result.counts), (-4950.5, .5, -4950))
        self.assertIsNone(tray_bottom(floors, .5).counts)
        self.assertIsNone(tray_bottom({}).mean_counts)
        manual = tray_bottom(floors, .5, {2, 3})
        self.assertEqual((manual.cups_used, manual.cups_excluded, manual.sd_counts), ((2,), (1,), 0))
        floors[2] = CupFloor.from_reading(self.reading(2, -4950), (0, 0), .01)
        self.assertEqual(tray_bottom(floors, 5).cups_used, (1, 2))
        for k in (.49, 5.1):
            with self.assertRaises(ValueError):
                tray_bottom(floors, k)

    def test_detector_needs_both_a_stop_and_a_torque_change(self):
        detector = ContactDetector(-5500, 961, 8960)
        outcomes, position, t = [], -4000., 0.
        for index in range(60):
            t += .04
            position = max(-5060, position - 961 * .04)
            torque = -900 + (index % 3) * 20 if position > -5060 else -5000
            outcomes.append(detector.add(LiftSample(t, round(position), -5500, 1, torque)))
            if outcomes[-1]:
                break
        self.assertEqual(outcomes[-1], 'torque')
        self.assertFalse(any(outcomes[:-1]))

    def test_detector_reports_a_lift_that_never_moves(self):
        detector = ContactDetector(-5500, 961, 8960)
        outcome = ''
        for index in range(100):
            outcome = outcome or detector.add(LiftSample(index * .05, -4000, -5500, 0, -900))
        self.assertEqual(outcome, 'no motion')

    def test_tilt_is_separated_from_a_single_raised_cup(self):
        readings = [self.reading(cup, round(-5000 + x / 100)) for cup, (x, _y) in self.positions.items()]
        readings[20] = self.reading(readings[20].cup, readings[20].touches[0].position + 80)
        readings.append(self.reading(1, readings[0].touches[0].position + 7))
        summary = summarize(readings, self.positions)
        self.assertEqual(summary.count, 99)
        self.assertEqual(summary.outliers, (readings[20].cup,))
        self.assertAlmostEqual(summary.tilt_counts, 90, delta=5)
        self.assertEqual(summary.home_shift_counts, 7)

    def test_cup_lists(self):
        self.assertEqual(parse_cups('1-3, 45', self.positions), [1, 2, 3, 45])
        self.assertEqual(parse_cups('44-48', self.positions), [44, 45, 47, 48])
        self.assertEqual(format_cups(sorted(self.positions)), '1-45, 47-100')
        for bad in ('46', '', '0', '5-2', 'x', '101'):
            with self.subTest(bad), self.assertRaises(ValueError):
                parse_cups(bad, self.positions)
        self.assertEqual(len(trial_cups(self.positions)), 5)


class SurveyWindowTests(unittest.TestCase):
    def setUp(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.config = AppConfig()
        self.config.general.data_dir = temporary.name

    def wait(self, predicate):
        for _ in range(3000):
            if predicate():
                return
            QtTest.QTest.qWait(10)
        self.fail('timed out')

    def window(self, **kwargs):
        dialog = dialog_module.TraySurveyDialog(backend=DCMotorNoCommBackend(), config=self.config, **kwargs)
        self.addCleanup(dialog.deleteLater)
        return dialog

    def test_simulated_survey_fills_the_window_and_says_so(self):
        dialog = self.window()
        dialog.show()
        dialog.all_button.click()
        with patch.object(QtWidgets.QMessageBox, 'question') as ask:
            dialog.start_button.click()
            self.assertTrue(dialog.stop_button.isEnabled())
            self.wait(lambda: dialog._thread is None)
        ask.assert_not_called()
        self.assertEqual(len(dialog.map.heights), 99)
        self.assertNotIn(46, dialog.plot.heights)
        self.assertEqual(dialog.table.rowCount(), 100)
        self.assertTrue(dialog.status.text().startswith('Simulated'))
        self.assertTrue(dialog.summary.text().startswith('Simulated'))
        self.assertEqual(dialog.history.rowCount(), 1)
        self.assertEqual(dialog.history.item(0, 2).text(), '99 / 99')
        self.assertEqual(dialog.history.item(0, 5).text(), 'complete')
        self.assertIn('Practice', dialog.history.item(0, 1).text())
        self.assertTrue(dialog._files.folder.is_relative_to(Path(self.config.general.data_dir) / 'SIMULATED'))
        dialog.grab()

    def test_closing_mid_survey_stops_first_and_offers_nothing_unsafe(self):
        dialog = self.window()
        dialog.show()
        dialog.all_button.click()
        dialog.start_button.click()
        self.wait(lambda: dialog._readings)
        dialog.close()
        self.wait(lambda: not dialog.isVisible())
        self.assertIsNone(dialog._thread)
        self.assertLess(len(dialog._readings), 100)

    def test_stopping_after_a_cup_offers_the_rest(self):
        dialog = self.window()
        dialog.cups_edit.setText('1-20')
        dialog.start_button.click()
        self.wait(lambda: len(dialog._readings) >= 2)
        dialog.after_button.click()
        self.wait(lambda: dialog._thread is None)
        done = len(dialog._readings)
        self.assertEqual(dialog.cups_edit.text(), f'{done + 1}-20' if done < 19 else '20')

    def test_blocked_station_cannot_start(self):
        dialog = self.window(blocked='Calibration in progress.')
        self.assertFalse(dialog.start_button.isEnabled())
        self.assertIn('Calibration in progress', dialog.status.text())

    def test_open_option_goes_to_the_survey_once_after_sign_in(self):
        from types import SimpleNamespace
        from rapid_main.app import MainWindow
        opened = []
        window = SimpleNamespace(_open_after_login='tray_survey', _launch_login=lambda: opened.append('sign in'),
                                 _open_transition_destination=opened.append)
        MainWindow._start_session(window)
        MainWindow._start_session(window)
        self.assertEqual(opened, ['sign in', 'tray_survey', 'sign in'])


if __name__ == '__main__':
    unittest.main()
