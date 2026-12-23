import json
import math
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PySide6 import QtCore, QtWidgets

from rapid_main import gentle_pickup
from rapid_main.app import MainWindow
from rapid_main.config import AppConfig
from rapid_main.hardware_contracts import config_fingerprint
from rapid_main.panels.calibration import CalibrationCenterPanel
from rapid_main.panels.height_survey import HeightSurveyPanel
from rapid_main.queue_field_outputs import require_nrm_plan
from rapid_main.signal_zone import fit_peak
from rapid_main.squid_height_survey import (
    MAX_PAST_MM, HeightReading, HeightSurveyJob, HeightSurveyRequest, LiftBlocked, analyse, creep_down, describe,
    plan_from_config, plan_height_survey, scan_height_survey, surveyed_cup_floor,
)
from rapid_main.tray_rod import TrayRodScan
from rapidpy_common.hardware_safety import HardwareSafetyError
from rapidpy_common.adwin_af import AdwinBoardConfig
from rapidpy_common.relay_wiring import RelayWiring
from tests.test_queue_nrm_tray import NativeTrayFixture, offline_main_window
from tests.test_queue_instruments import ScientificSerial
from tests.test_queue_lift_transfer import LiftSerial
from tests.test_queue_startup import QueueStartupFixture


def make_plan(floor=-4953.5, **changes):
    station = dict(zero_pos=-50000, meas_pos=-97500, counts_per_cm=961., axis_factors_emu=(1e-5, -1e-5, 1e-5),
                   settle_s=1., sample_bottom=-5000, carriage_limit=-120000, cup_floor=floor)
    station.update({key: changes.pop(key) for key in list(changes) if key in station})
    return plan_height_survey(HeightSurveyRequest('Chip', 45, **changes), **station)


def readings_for(plan, center=0., width=30., strength=1., noise=0., thickness=192.):
    def raw(position):
        offset = (position - thickness / 2 - plan.meas_pos) / plan.counts_per_mm
        signal = strength * math.exp(-.5 * ((offset - center) / width) ** 2)
        return .1 + .4 * signal, -.2 - .3 * signal, .3 + .6 * signal
    rows = [HeightReading('baseline', plan.zero_pos, plan.zero_pos, (.1 + n * noise, -.2, .3)) for n in range(3)]
    rows += [HeightReading('scan', p, p + 12, raw(p + 12)) for p in plan.positions]
    return rows + [HeightReading('baseline_end', plan.zero_pos, plan.zero_pos, (.1 + n * noise, -.2, .3)) for n in range(3)]


class CupFloorTests(unittest.TestCase):
    def test_newest_real_survey_supplies_the_cup_floor(self):
        with tempfile.TemporaryDirectory() as directory:
            self.assertIsNone(surveyed_cup_floor(directory, 45))
            header = 'cup,x_counts,y_counts,x_readback,y_readback,floor_counts,floor_mm_below_top,repeat_counts,contact\n'
            for name, rows in (('20261218-094252', '45,50,-2362,83,-2367,-4950.0,51.5,1,torque/torque\n'),
                               ('20261221-154458', '45,50,-2362,83,-2367,-4953.5,51.5,1,torque/torque\n'
                                                   '44,50,-4724,83,-4729,,,,limit\n')):
                folder = Path(directory, 'calibration', 'tray_survey', '2026-12', 'tray-survey-' + name)
                folder.mkdir(parents=True)
                (folder / 'cups.csv').write_text(header + rows)
            self.assertEqual(surveyed_cup_floor(directory, 45), -4953.5)
            self.assertIsNone(surveyed_cup_floor(directory, 44))


class PlanTests(unittest.TestCase):
    def test_chip_middle_passes_the_set_position_and_goes_only_the_asked_distance_past_it(self):
        plan = make_plan()
        self.assertEqual(plan.center_target, -97404)            # half of 192 counts above MeasPos
        self.assertIn(plan.center_target, plan.positions)
        self.assertEqual(plan.deepest_target, -97404 - 961)
        self.assertEqual(list(plan.positions), sorted(plan.positions, reverse=True))
        self.assertAlmostEqual(plan.loaded_height[0], 238.7, delta=.1)

    def test_limits_cannot_be_exceeded(self):
        with self.assertRaisesRegex(ValueError, f'at most {MAX_PAST_MM:g} mm'):
            make_plan(past_mm=MAX_PAST_MM + .1)
        with self.assertRaisesRegex(ValueError, 'carriage limit'):
            make_plan(carriage_limit=-98400)
        for bad in (None, 0, 120000):
            with self.assertRaisesRegex(ValueError, 'MinUpDownPos'):
                make_plan(carriage_limit=bad)
        with self.assertRaisesRegex(ValueError, 'empty cup'):
            make_plan(thickness_mm=1.)

    def test_every_allowed_setting_stays_inside_the_hard_limit(self):
        for past in (0, .3, 1, 2.5, 7.3, 10, 19.9, 20):
            for step in (1, 1.5, 2, 3.7, 10):
                plan = make_plan(past_mm=float(past), step_mm=float(step))
                self.assertGreaterEqual(plan.deepest_target, plan.center_target - math.ceil(past * 96.1))
                self.assertIn(plan.center_target, plan.positions)

    def test_empty_cup_is_outside_the_expected_pickup_height(self):
        expected, tolerance = make_plan().loaded_height
        self.assertGreater(abs(46 - expected), tolerance)       # what an empty tube reads at this station
        self.assertLess(abs(238 - expected), tolerance)


class FitTests(unittest.TestCase):
    def test_finds_an_off_centre_peak_and_suggests_its_position(self):
        plan = make_plan()
        fit = analyse(plan, readings_for(plan, center=5, width=30), 192)
        self.assertEqual(fit.verdict, 'move')
        self.assertAlmostEqual(fit.peak.offset_mm, 5, delta=.2)
        self.assertAlmostEqual(fit.suggested_meas_pos, -97500 + 5 * 96.1, delta=25)
        self.assertAlmostEqual(fit.peak.loss_at_set_percent, 1.38, delta=.2)

    def test_a_peak_near_the_set_position_is_good(self):
        plan = make_plan()
        fit = analyse(plan, readings_for(plan, center=-1), 192)
        self.assertEqual(fit.verdict, 'good')
        self.assertEqual(set(fit.axis_peaks), {'X', 'Y', 'Z'})

    def test_the_optimal_zone_is_where_the_signal_stays_within_one_percent(self):
        plan = make_plan()
        peak = analyse(plan, readings_for(plan, center=3, width=30), 192).peak
        half = 30 * math.sqrt(2 * math.log(1 / .99))            # 4.25 mm
        self.assertAlmostEqual(peak.width_mm, 30, delta=.2)
        self.assertAlmostEqual(peak.zone_low_mm, 3 - half, delta=.15)
        self.assertAlmostEqual(peak.zone_high_mm, 3 + half, delta=.15)
        self.assertAlmostEqual(peak.signal(peak.zone_low_mm) / peak.signal_emu, .99, delta=1e-6)
        self.assertFalse(peak.zone_cut)
        self.assertLess(peak.misfit_percent, .1)

    def test_the_zone_never_extends_below_the_lowest_reading(self):
        plan = make_plan(past_mm=6.)
        fit = analyse(plan, readings_for(plan, center=-2, width=40), 192)
        self.assertTrue(fit.peak.zone_cut)
        self.assertAlmostEqual(fit.peak.zone_low_mm, fit.deepest_offset_mm)
        self.assertIn('may continue', ' '.join(describe(fit, plan)))

    def test_a_double_humped_top_takes_its_zone_from_the_readings(self):
        # Two pickup coils 30 mm apart: humps at -5 and +25 mm, a slight dip between.
        x = [60. - n for n in range(76)]
        y = [math.exp(-.5 * ((v + 7) / 17) ** 2) + math.exp(-.5 * ((v - 27) / 17) ** 2) for v in x]
        peak, place = fit_peak(x, y)
        near = [v for v, value in zip(x, y) if value >= .99 * max(y)]
        self.assertEqual(place, 'inside')
        self.assertTrue(peak.curve)
        self.assertAlmostEqual(peak.offset_mm, 10, delta=.6)
        self.assertAlmostEqual(peak.zone_low_mm, min(near), delta=1.5)
        self.assertAlmostEqual(peak.zone_high_mm, max(near), delta=1.5)
        self.assertLess(peak.misfit_percent, .5)

    def test_a_survey_that_ends_on_the_flat_top_offers_no_center(self):
        # As on the station on 22 December 2026: 5 mm past was still on the plateau.
        plan = make_plan(above_mm=100., past_mm=5., step_mm=1.)
        def raw(position):
            at = (position - 96 - plan.meas_pos) / plan.counts_per_mm
            return (0., 0., math.exp(-.5 * ((at + 17) / 17) ** 2) + math.exp(-.5 * ((at - 17) / 17) ** 2))
        rows = [HeightReading('baseline', plan.zero_pos, plan.zero_pos, (0., 0., 0.)) for _ in range(3)]
        rows += [HeightReading('scan', p, p, raw(p)) for p in plan.positions]
        fit = analyse(plan, rows, 192)
        self.assertTrue(fit.peak.curve and fit.peak.zone_cut)
        self.assertIsNone(fit.suggested_meas_pos)
        text = ' '.join(describe(fit, plan))
        self.assertIn('still on its flat top', text)
        self.assertNotIn('Its middle is', text)
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        panel = HeightSurveyPanel()
        self.addCleanup(panel.deleteLater)
        panel.show_fit(plan, rows, fit)
        panel.center.offer(plan, fit, 'x')
        self.assertEqual(panel.center.counts.value(), plan.meas_pos)
        self.assertFalse(panel.center.fit_button.isEnabled())
        self.assertFalse(panel.plot.peak_line.isVisible())
        app.processEvents()

    def test_a_core_that_stops_near_its_top_gets_no_guessed_edge(self):
        # The station's core run: one smooth peak, but still above 99 % at the lowest reading.
        x = [2. * n - 2 for n in range(40)]
        y = [math.exp(-.5 * ((v - 1) / 26) ** 2) for v in x]
        peak, place = fit_peak(x, y)
        self.assertEqual(place, 'inside')
        self.assertTrue(peak.zone_cut)
        self.assertFalse(peak.center_known)

    def test_hover_reads_the_nearest_point_and_lines_can_be_switched_off(self):
        from PySide6 import QtCore, QtWidgets
        from rapid_main.panels.height_plot import HINT, HeightPlot
        from rapid_main.squid_height_survey import height_points
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        plan = make_plan()
        rows = readings_for(plan, center=5, width=30)
        plot = HeightPlot()
        self.addCleanup(plot.deleteLater)
        plot.set_data(height_points(plan, rows, 192), analyse(plan, rows, 192).peak)
        plot.show_point(4.9)
        self.assertIn('Lift', plot.readout.text())
        self.assertIn('100.0 % of the peak', plot.readout.text())
        self.assertEqual(len(plot.marks.points()), 4)
        plot.resize(800, 600)
        plot.show()
        app.processEvents()
        point = plot.points[5]
        plot._hover(plot._dot(point, 'Y'))
        self.assertTrue(plot.tip.isVisible())
        self.assertIn(f'{point.position:,d} counts', plot.tip.text())
        self.assertIn(f'<b>{point.moment_emu[1]:.4e} emu</b>', plot.tip.text())
        dot = plot._dot(point, 'Y')
        plot._hover(dot + QtCore.QPointF(0, -60) if abs(plot._dot(point, 'Total').y() - dot.y() + 60) > 20
                    else dot + QtCore.QPointF(0, 60))
        self.assertIn('Lift', plot.readout.text())
        self.assertTrue(plot.curves['X'].opts['antialias'])
        plot.switches['X'].setChecked(False)
        self.assertFalse(plot.curves['X'].isVisible())
        self.assertEqual(plot.readout.text(), HINT)
        plot.percent.setChecked(True)
        self.assertAlmostEqual(max(plot.curves['Total'].getData()[1]), 100, delta=.5)
        plot.zoom_to_top()
        (_, _), (low, high) = plot.plot.viewRange()
        self.assertGreater(low, 90)
        self.assertLess(high, 102)
        plot.clear()
        self.assertFalse(plot.zone.isVisible())
        app.processEvents()

    def test_the_baseline_is_subtracted_and_reported(self):
        from rapid_main.squid_height_survey import HeightReading, baseline_axes, baseline_lines, height_points
        plan = make_plan()
        self.assertEqual((baseline_axes(plan, []), baseline_lines(plan, [])), ({}, []))
        rows = [HeightReading('baseline', 0, plan.baseline_position, (1., 2., 15. + d)) for d in (-.01, 0, .01)]
        rows.append(HeightReading('scan', 0, plan.meas_pos, (1., 2., 16.)))
        self.assertAlmostEqual(height_points(plan, rows, 0)[0].moment_emu[2], plan.axis_factors_emu[2])
        z = baseline_axes(plan, rows)['Z']
        self.assertAlmostEqual(z.start, 15)
        self.assertAlmostEqual(z.scatter, .01)
        self.assertIsNone(z.change)
        self.assertEqual(len(baseline_lines(plan, rows)), 1)
        rows.append(HeightReading('baseline_end', 0, plan.baseline_position, (1., 2., 15.5)))
        self.assertAlmostEqual(baseline_axes(plan, rows)['Z'].change, .5)
        self.assertIn('Z +0.50000', baseline_lines(plan, rows)[1])

    def test_the_survey_can_start_well_above_the_sensors(self):
        plan = make_plan(above_mm=200., thickness_mm=25.4, step_mm=2.)
        self.assertEqual(plan.positions[0], plan.center_target + 19220)
        self.assertLess(plan.positions[0], plan.zero_pos)
        make_plan(above_mm=400.)
        for change in (dict(above_mm=401.), dict(above_mm=400., zero_pos=-60000)):
            with self.assertRaises(ValueError):
                make_plan(**change)

    def test_a_one_inch_core_is_planned_with_its_lower_end(self):
        plan = make_plan(thickness_mm=25.4, past_mm=10.)
        self.assertAlmostEqual(plan.lowest_end_mm, 22.7, delta=.05)
        self.assertAlmostEqual(make_plan(thickness_mm=2., past_mm=10.).lowest_end_mm, 11, delta=.05)
        rows = readings_for(plan, center=5, width=30, thickness=25.4 * 96.1)
        fit = analyse(plan, rows, 25.4 * 96.1)
        self.assertAlmostEqual(fit.peak.offset_mm, 5, delta=.2)
        text = ' '.join(describe(fit, plan))
        self.assertIn('the flat peak is 8.5 mm long', text)
        self.assertNotIn('A sample longer', text)
        with self.assertRaises(ValueError):
            make_plan(thickness_mm=31.)

    def test_a_poor_fit_is_pointed_out(self):
        x = [2. * n for n in range(-8, 9)]
        y = [math.exp(-.5 * (v / 20) ** 2) * (1.05 if n % 2 else .95) for n, v in enumerate(x)]
        self.assertGreater(fit_peak(x, y)[0].misfit_percent, 2)

    def test_a_peak_below_the_survey_is_not_guessed(self):
        plan = make_plan()
        fit = analyse(plan, readings_for(plan, center=-25), 192)
        self.assertEqual((fit.verdict, fit.peak, fit.suggested_meas_pos), ('deeper', None, None))
        self.assertIn('lower than this survey went', describe(fit, plan)[0])

    def test_a_lost_squid_count_is_reported(self):
        plan = make_plan()
        rows = readings_for(plan)
        self.assertLess(analyse(plan, rows, 192).zero_shift_percent, .01)
        shifted = rows[:-3] + [HeightReading(r.phase, r.target, r.position, (r.raw_xyz[0] + .1, *r.raw_xyz[1:]))
                               for r in rows[-3:]]
        self.assertIn('lost count', ' '.join(describe(analyse(plan, shifted, 192), plan)))

    def test_noise_is_not_a_peak(self):
        plan = make_plan()
        self.assertEqual(analyse(plan, readings_for(plan, strength=.01, noise=.01), 192).verdict, 'weak')
        self.assertEqual(fit_peak([1, 2], [1, 2]), (None, 'incomplete'))


class FakeLift:
    """Moves a fixed distance per reading and can't pass ``floor``."""

    def __init__(self, position, floor=-10**9):
        self.position, self.floor, self.target, self.log = position, floor, position, []
        self.config = SimpleNamespace(pickup_torque_throttle=.7, updown_torque_factor=40., lift_speed_slow=25000000,
                                      turning_motor_full_rotation=-8000, turning_motor_1rps=16000000,
                                      updown_max_torque=32000)
        self.cancel, self.lag, self.reports_torque = False, 0, True

    def read_telemetry(self, axis):
        position = self.read_position(axis)
        torque = -8961 if self.position <= self.floor and self.target < self.floor else -3800
        return SimpleNamespace(actual_position=position, actual_torque=torque if self.reports_torque else None)

    def read_position(self, _axis):
        if self.position > self.target:
            self.position = min(self.position, max(self.target + self.lag, self.floor, self.position - 48))
        return self.position

    def move_motor(self, _axis, target, speed, wait_for_stop=True):
        self.log.append(('move', target, speed))
        self.target = target

    def set_torques(self, _axis, *values):
        self.log.append(('torque', values[0]))

    def stop_holding(self, _axis):
        self.log.append(('stop',))
        self.target = self.position

    def enable_driver(self, _axis):
        self.log.append(('hold',))

    def _notify_position(self, *_args):
        pass

    def _check_motion_cancel(self, _axis=None):
        if self.cancel:
            raise RuntimeError('cancelled')


class CreepTests(unittest.TestCase):
    def creep(self, lift, target):
        return creep_down(lift, 'lift', target, counts_per_cm=961., sleep=lambda _s: None)

    def test_step_arrives_slowly_at_reduced_torque_then_holds(self):
        lift = FakeLift(-97000)
        self.assertEqual(self.creep(lift, -97192), -97192)
        self.assertEqual(lift.log, [('torque', 28), ('move', -97192, 1922000), ('stop',), ('hold',), ('torque', 40)])

    def test_resistance_stops_once_without_a_retry(self):
        lift = FakeLift(-97000, floor=-97050)
        with self.assertRaises(LiftBlocked) as stopped:
            self.creep(lift, -97192)
        self.assertEqual(stopped.exception.position, -97050)
        self.assertEqual(sum(entry[0] == 'move' for entry in lift.log), 1)
        self.assertLess(lift.log.index(('stop',)), lift.log.index(('torque', 40)))
        self.assertEqual(lift.target, -97050)

    def test_normal_lag_at_reduced_torque_is_not_resistance(self):
        # The first live survey stopped here: steps ended 56, 60 and 63 counts short in free travel.
        for lag in (56, 63, 120):
            for reports_torque in (True, False):
                lift = FakeLift(-91770)
                lift.lag, lift.reports_torque = lag, reports_torque
                self.assertEqual(self.creep(lift, -91926), -91926 + lag)

    def test_without_torque_readings_a_large_shortfall_still_stops(self):
        lift = FakeLift(-97000, floor=-97030)
        lift.reports_torque = False
        with self.assertRaises(LiftBlocked):
            self.creep(lift, -97192)

    def test_a_lift_already_at_its_end_is_blocked(self):
        with self.assertRaises(LiftBlocked):
            self.creep(FakeLift(-97000, floor=-97000), -97192)

    def test_cancel_and_upward_requests(self):
        lift = FakeLift(-97000)
        lift.cancel = True
        with self.assertRaisesRegex(RuntimeError, 'cancelled'):
            self.creep(lift, -97192)
        self.assertEqual(lift.log[-3:], [('stop',), ('hold',), ('torque', 40)])
        with self.assertRaisesRegex(HardwareSafetyError, 'downward'):
            self.creep(FakeLift(-97000), -96000)


class ScanTests(unittest.TestCase):
    def test_nothing_goes_lower_after_resistance_and_the_zero_is_read_again(self):
        plan, asked = make_plan(), []

        def sample(phase, target):
            asked.append((phase, target))
            if phase == 'scan' and target < plan.center_target:
                raise LiftBlocked(target + 100)
            return target, (.1, .2, .3)

        fit = scan_height_survey(plan, sample, [], thickness=192, cancelled=lambda: False)
        self.assertIsNotNone(fit.blocked_at)
        scans = [target for phase, target in asked if phase == 'scan']
        self.assertEqual(sum(target < plan.center_target for target in scans), 1)
        self.assertEqual([phase for phase, _ in asked[-3:]], ['baseline_end'] * 3)

    def test_finish_early_still_reads_the_zero(self):
        plan, readings = make_plan(), []
        fit = scan_height_survey(plan, lambda _phase, target: (target, (.1, .2, .3)), readings, thickness=192,
                                 cancelled=lambda: False, finish=lambda: len(readings) >= 6)
        self.assertTrue(fit.stopped_early)
        self.assertEqual([r.phase for r in readings], ['baseline'] * 3 + ['scan'] * 3 + ['baseline_end'] * 3)


class ChipLift(LiftSerial):
    """The pickup stops on a chip lying on the cup floor."""
    home_offset = 0
    stop_at = -4761
    end_of_travel = -10**9
    lag = 63                    # what the station's lift shows at reduced torque
    limit = 12800
    goal = None                 # a slow descent into the cup, moving a little at each reading

    def read_until(self, terminator):
        if self.goal is not None and self.command.startswith('12 ') and '1' in self.command.split()[1:]:
            self.position = max(self.position - 60, self.goal, self.stop_at)
        if self.command == '12 9':
            touching = self.position <= self.end_of_travel or self.goal is not None and self.position <= self.stop_at
            share = 1. if touching else .43   # as in the station's tray survey
            return f'# 10 000C FFFF {-round(share * self.limit) & 0xFFFF:04X}\r'.encode()
        return super().read_until(terminator)

    def write(self, payload):
        before = self.position
        super().write(payload)
        if self.command.startswith(('134 ', '3 ', '146')):
            self.goal = None
        if self.command.startswith('149 '):
            self.limit = int(self.command.split()[2])
        if self.port == 'COM5' and self.command.startswith('134 '):
            target = int(self.command.split()[1])
            if -5600 < target < -500 and self.limit < 10000:
                self.position, self.goal = before, target
            elif target == -5000:
                self.position = self.stop_at
            elif target < -5000 and self.limit < 10000:
                self.position = max(target + self.lag, self.end_of_travel)


class NativeTests(QueueStartupFixture, unittest.TestCase):
    def setUp(self):
        self.enterContext(patch('tests.test_queue_lift_transfer.LiftSerial', ChipLift))
        super().setUp()
        station = self.backend._config.motor_station
        station.lift_counts_per_cm, station.lift_min_counts = 961., -120000

    def survey(self, **changes):
        plan = plan_from_config(HeightSurveyRequest('Chip', 1), self.backend._config, cup_floor=-4953.5)
        scan = TrayRodScan(self.backend, self.vacuum, plan, operator='Operator')
        prepare_lifetime, squid = self.backend.prepare_queue_lifetime, self.backend._measurement
        targets, original_move = [], self.motor.move_motor

        def prepare(*args, **kwargs):
            original = prepare_lifetime(*args, **kwargs)
            self.session = original.session
            self.addCleanup(self.session.release)
            original.table.sleep = self.clock.sleep
            return original

        def connect():
            scan.startup.instruments._client('squid')._serial = ScientificSerial(self, 'squid')

        def read():
            self.assertTrue(self.vacuum.is_valve_connected())
            offset = (self.lift_serial().position - 96 - plan.meas_pos) / 96.1
            signal = math.exp(-.5 * ((offset - 4) / 30) ** 2)
            return .4 * signal, -.3 * signal, .6 * signal

        def move(axis, target, *args, **kwargs):
            if axis.motor_id == 3:
                targets.append(target)
            return original_move(axis, target, *args, **kwargs)

        # The slow descent has a time limit, so it must run on the test's clock, not the computer's.
        descend = gentle_pickup.touch_down

        def touch_down(*args, **kwargs):
            return descend(*args, **{**kwargs, 'monotonic': self.clock.monotonic})

        with (patch.object(self.backend, 'prepare_queue_lifetime', side_effect=prepare),
              patch.object(gentle_pickup, 'touch_down', touch_down),
              patch.object(squid, 'connect_for_acquisition', side_effect=connect),
              patch.object(squid, 'read_raw_xyz', side_effect=read),
              patch.object(self.motor, 'move_motor', side_effect=move),
              patch('rapid_main.tray_rod.time.monotonic', side_effect=self.clock.monotonic),
              self.arm_xy_edges()):
            job = HeightSurveyJob(plan, self.path.with_name('survey.json'), operator='Operator', config_hash='cfg', scan=scan)
            return plan, job.run(cancelled=lambda: False), targets

    def test_picks_up_scans_and_returns_the_chip(self):
        plan, result, targets = self.survey()
        self.assertEqual(result.error, '')
        self.assertAlmostEqual(result.fit.thickness_mm, 2., delta=.05)
        self.assertAlmostEqual(result.fit.peak.offset_mm, 4, delta=.2)
        self.assertEqual(min(targets), plan.deepest_target)
        self.assertAlmostEqual(result.fit.deepest_offset_mm, -9.3, delta=.2)
        self.assertIsNone(self.store.pending())
        transfer = json.loads(result.artifact.read_text())['station_evidence']['tray_transfer']
        self.assertEqual((transfer['returned']['phase'], transfer['returned']['original_slot']), ('clear', 1))
        self.assertTrue(result.artifact.with_name('profile.csv').is_file())

    def test_blocked_lift_ends_the_descent_and_still_returns_the_chip(self):
        with patch.object(ChipLift, 'end_of_travel', -97800):
            plan, result, targets = self.survey()
        self.assertEqual(result.error, '')
        self.assertEqual(result.fit.blocked_at, -97800)
        self.assertEqual(sum(target < -97860 for target in targets), 1)
        self.assertGreater(min(targets), plan.deepest_target)
        self.assertIsNone(self.store.pending())

    def test_an_empty_cup_never_reaches_the_squid(self):
        with patch.object(ChipLift, 'stop_at', -4954):
            _plan, result, targets = self.survey()
        self.assertIn('not the 2 mm entered. Check the cup and the thickness. The chip must lie flat', result.error)
        self.assertGreaterEqual(min(targets), -5500)
        self.assertIsNone(self.store.pending())

    def test_a_chip_out_of_place_ends_cleanly(self):
        # The second live survey: the tube stopped 0.8 mm above the cup floor and left the station stuck.
        with patch.object(ChipLift, 'stop_at', -4880):
            _plan, result, _targets = self.survey()
        self.assertIn('The lift measured 0.8 mm', result.error)
        self.assertIsNone(self.store.pending())

    def test_the_tube_never_drives_into_the_chip(self):
        speeds, original = [], self.motor.move_motor

        def move(axis, target, velocity, *args, **kwargs):
            if axis.motor_id == 3:
                speeds.append((target, velocity))
            return original(axis, target, velocity, *args, **kwargs)

        with patch.object(self.motor, 'move_motor', side_effect=move):
            _plan, result, _targets = self.survey()
        self.assertEqual(result.error, '')
        self.assertNotIn(-5000, [target for target, _ in speeds])
        first, second = [speed for target, speed in speeds if -5600 < target < -500][:2]
        self.assertGreater(first, second)
        rate = self.motor.config.turning_motor_1rps / abs(self.motor.config.turning_motor_full_rotation)
        self.assertAlmostEqual(second / rate, 961, delta=1)         # 1 cm/s onto the chip

    def test_no_torque_reading_means_no_descent(self):
        with patch.object(self.motor, 'read_telemetry', return_value=SimpleNamespace(actual_torque=None)):
            _plan, result, targets = self.survey()
        self.assertIn("can't feel the chip", result.error)
        self.assertFalse([target for target in targets if -5600 < target < -500])

    def test_a_wrong_sample_is_returned_without_a_scan(self):
        with patch.object(ChipLift, 'stop_at', -3000):
            _plan, result, targets = self.survey()
        self.assertIn('not the 2 mm entered', result.error)
        self.assertGreaterEqual(min(targets), -5500)
        self.assertIsNone(self.store.pending())

    def test_a_tray_scan_needs_no_pulse_cutoff_but_a_mixed_plan_does(self):
        require_nrm_plan(dict(kind='tray_rod_calibration', calibration_plan={}))
        with self.assertRaises(HardwareSafetyError):
            require_nrm_plan(dict(kind='tray_rod_calibration', calibration_plan={},
                                  commands=[dict(command_type='IRM')]))


class NoPulseStationTests(NativeTrayFixture, unittest.TestCase):
    """The start path in RAPID Main on a station with no pulse IRM and no pressure gauge."""

    def setUp(self):
        super().setUp()
        self.window = offline_main_window()
        self.addCleanup(self.window.deleteLater)
        self.window.config = self.cfg
        self.window._measurement_backend, self.window._vacuum_backend = self.backend, self.vacuum
        self.backend._backend_errors = []
        self.cfg.motor_station.lift_counts_per_cm, self.cfg.motor_station.lift_min_counts = 961., -120000
        self.plan = plan_from_config(HeightSurveyRequest('Chip', 1), self.cfg)

    def start(self):
        return self.window._prepare_tray_rod_scan(self.plan, self.cfg, config_fingerprint(self.cfg), 'Operator')

    def test_start_reaches_the_queue_owner_after_both_questions(self):
        buttons = QtWidgets.QMessageBox.StandardButton
        with (patch.object(QtWidgets.QMessageBox, 'question', return_value=buttons.Yes) as ask,
              patch('rapid_main.queue_pulse_prompt.confirm_pulse_off', return_value=True) as pulse):
            scan, reservation = self.start()
        self.addCleanup(scan.startup.session.release)
        self.assertEqual((ask.call_count, pulse.call_count), (1, 1))
        self.assertIs(self.backend._queue_startup, scan.startup)
        self.assertFalse(self.commands or self.writes)      # nothing moved or switched yet

    def test_everything_missing_is_listed_before_any_question(self):
        self.vacuum._cfg.output_only_approved = False
        self.cfg.vacuum.output_only_approved = False
        self.af.board = AdwinBoardConfig(wiring=RelayWiring())
        with patch.object(QtWidgets.QMessageBox, 'question') as ask, self.assertRaises(ValueError) as refused:
            self.start()
        ask.assert_not_called()
        self.assertIn('no pressure gauge', str(refused.exception))
        self.assertIn('Relay Wiring Setup', str(refused.exception))
        self.assertIsNone(self.store.pending())


class NoPulseRunTests(NativeTrayFixture, unittest.TestCase):
    """The whole survey with MCC vacuum outputs, no gauge and no pulse IRM."""
    survey = NativeTests.survey

    def setUp(self):
        self.enterContext(patch('tests.test_queue_lift_transfer.LiftSerial', ChipLift))
        super().setUp()
        self.cfg.motor_station.lift_counts_per_cm, self.cfg.motor_station.lift_min_counts = 961., -120000
        self.enterContext(patch('rapid_main.queue_pulse_prompt.confirm_pulse_off', return_value=True))

    def test_picks_up_scans_and_returns_the_chip(self):
        plan, result, targets = self.survey()
        self.assertEqual(result.error, '')
        self.assertFalse(result.recovery_required)
        self.assertAlmostEqual(result.fit.peak.offset_mm, 4, delta=.2)
        self.assertEqual(min(targets), plan.deepest_target)
        self.assertIsNone(self.store.pending())


class ApplyCenterTests(unittest.TestCase):
    """The chosen center becomes MeasPos only for an instrument survey the operator confirms."""

    def setUp(self):
        self.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.file = Path(directory) / 'config.json'
        self.enterContext(patch.dict('os.environ', RAPID_CONFIG=str(self.file)))
        self.window = offline_main_window()
        self.addCleanup(self.window.deleteLater)
        config = self.window.config = AppConfig()
        config.general.nocomm = False
        config.motion.zero_pos, config.motion.meas_pos = -50000, -97500
        config.motor_station.lift_counts_per_cm, config.motor_station.lift_min_counts = 961., -120000
        self.enterContext(patch.object(self.window, '_on_nocomm_toggled'))
        self.blocker = self.enterContext(patch.object(self.window, '_operating_mode_change_blocker', return_value=''))
        self.said = self.enterContext(patch.object(QtWidgets.QMessageBox, 'information'))
        self.warned = self.enterContext(patch.object(QtWidgets.QMessageBox, 'warning'))
        self.folder = Path(directory) / 'squid-height-20261222-111024'
        self.source = dict(counts=-96549, survey=self.folder.name, survey_meas_pos=-97500, fit_counts=-96549,
                           method='fit', counts_per_cm=961.)

    def apply(self, yes=True, folder=None, **changes):
        buttons = QtWidgets.QMessageBox.StandardButton
        with patch.object(QtWidgets.QMessageBox, 'question', return_value=buttons.Yes if yes else buttons.No) as self.ask:
            return self.window._apply_squid_center({**self.source, **changes}, folder or self.folder)

    def test_it_is_saved_with_where_it_came_from(self):
        self.assertTrue(self.apply())
        self.assertIn('-97,500 → -96,549', self.ask.call_args.args[2])
        self.assertIn('9.9 mm higher', self.ask.call_args.args[2])
        saved = AppConfig.load().motion
        self.assertEqual((saved.meas_pos, self.window.config.motion.meas_pos), (-96549, -96549))
        self.assertEqual((saved.meas_pos_source['previous_counts'], saved.meas_pos_source['survey']),
                         (-97500, self.folder.name))
        self.window._on_nocomm_toggled.assert_called_once_with(False)

    def test_no_means_no(self):
        self.assertFalse(self.apply(yes=False))
        self.assertEqual(self.window.config.motion.meas_pos, -97500)
        self.assertFalse(self.file.exists())

    def test_refusals_come_before_the_question(self):
        cases = [lambda: self.apply(folder=self.folder.parent / 'SIMULATED' / self.folder.name),
                 lambda: self.apply(counts_per_cm=900.), lambda: self.apply(counts=-49000),
                 lambda: self.apply(counts=-120000)]
        for case in cases:
            self.assertFalse(case())
            self.ask.assert_not_called()
        self.blocker.return_value = 'A run is active.'
        self.assertFalse(self.apply())
        self.ask.assert_not_called()
        self.blocker.return_value = ''
        self.window.config.general.nocomm = True
        self.assertFalse(self.apply())
        self.assertEqual(self.warned.call_count, 6)
        self.assertEqual(self.window.config.motion.meas_pos, -97500)

    def test_a_failed_save_changes_nothing(self):
        with (patch.object(AppConfig, 'save', side_effect=OSError('disk full')),
              patch.object(QtWidgets.QMessageBox, 'critical') as failed):
            self.assertFalse(self.apply())
        failed.assert_called_once()
        self.assertEqual(self.window.config.motion.meas_pos, -97500)


class DesktopTests(unittest.TestCase):
    def test_the_center_can_be_edited_and_goes_back_to_the_fit(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        panel = HeightSurveyPanel()
        self.addCleanup(panel.deleteLater)
        plan = make_plan()
        rows = readings_for(plan, center=5, width=30)
        fit, center, asked = analyse(plan, rows, 192), panel.center, []
        self.assertFalse(center.apply_button.isEnabled())
        center.current = lambda: -97500
        center.apply = lambda source, folder: asked.append((source, folder)) or True
        panel.show_fit(plan, rows, fit)
        center.offer(plan, fit, 'squid-height-x')
        self.assertEqual(center.counts.value(), fit.suggested_meas_pos)
        self.assertIn('Inside the optimal zone', center.note.text())
        center.apply_button.click()
        self.assertEqual((asked[0][0]['counts'], asked[0][0]['method']), (fit.suggested_meas_pos, 'fit'))
        center.counts.setValue(-96700)
        self.assertAlmostEqual(center.mm.value(), 800 / 96.1, delta=.01)
        self.assertAlmostEqual(panel.plot.pick_line.value(), 800 / 96.1, delta=.01)
        center.mm.setValue(2)
        self.assertEqual(center.counts.value(), round(-97500 + 192.2))
        panel.plot.picked.emit(3.)
        self.assertEqual(center.source()['method'], 'chosen by hand')
        self.assertEqual(center.counts.value(), round(-97500 + 288.3))
        center.choose(-500000)                          # never below the lowest height measured
        self.assertGreaterEqual(center.offset(center.counts.value()), panel.plot.points[0].offset_mm)
        center.choose(-97500)
        self.assertFalse(center.apply_button.isEnabled())   # already in Settings
        center.fit_button.click()
        self.assertEqual(center.counts.value(), fit.suggested_meas_pos)
        panel.clear()
        self.assertFalse(center.apply_button.isEnabled())
        app.processEvents()

    def test_a_refused_start_pops_up(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

        def refuse(*_args):
            raise ValueError('Reason to show')

        panel = CalibrationCenterPanel(rod_scan_provider=refuse)
        self.addCleanup(panel.deleteLater)
        panel.set_procedure('squid_height')
        panel._run_rod_scan()
        box, = panel.findChildren(QtWidgets.QMessageBox)
        self.assertEqual(box.text(), 'Reason to show')
        box.close()
        app.processEvents()

    def test_gauge_free_approval_without_a_name_is_not_dropped_silently(self):
        QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        config = AppConfig()
        config.general.nocomm = True
        with patch('rapid_main.app.AppConfig.load', return_value=config):
            window = MainWindow()
        self.addCleanup(window.deleteLater)
        panel = window._settings_panel
        panel._vac_approved.setChecked(True)
        with (patch.object(QtWidgets.QMessageBox, 'warning') as warning,
              patch.object(QtWidgets.QMessageBox, 'information'), patch.object(AppConfig, 'save') as save):
            panel._save()
            save.assert_not_called()
            self.assertIn('needs a name', warning.call_args.args[2])
            panel._vac_approver.setText('Operator')
            panel._save()
            save.assert_called()
        self.assertTrue(window.config.vacuum.output_only_approved)
        self.assertEqual(window.config.vacuum.output_only_approver, 'Operator')

    def test_practice_survey_runs_from_the_diagnostics_menu(self):
        app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        with tempfile.TemporaryDirectory() as directory:
            config = AppConfig()
            config.general.nocomm = True
            config.general.data_dir = directory
            with patch('rapid_main.app.AppConfig.load', return_value=config):
                window = MainWindow()
            panel = window._calibration_panel
            try:
                names = [action.text() for action in window._diagnostics_menu.actions()]
                self.assertEqual(names.count('SQUID &Height Survey…'), 1)
                window._launch_squid_height_survey()
                self.assertFalse(panel._height_panel.isHidden())
                self.assertEqual(panel._height_panel.request().tray_slot, 45)
                panel._rod_run.click()
                end = time.monotonic() + 20
                while panel.rod_scan_active and time.monotonic() < end:
                    app.processEvents()
                    threading.Event().wait(.005)
                self.assertFalse(panel.rod_scan_active)
                self.assertIn('Simulated survey finished', panel._status.text())
                saved, = Path(directory).glob('SIMULATED/calibration/squid_height/*/squid-height-*/survey.json')
                data = json.loads(saved.read_text())
                self.assertAlmostEqual(data['proposal']['peak']['offset_mm'], 3, delta=1)
                self.assertTrue(panel._height_panel.plot.peak_line.isVisible())
                history = panel._height_panel.history
                self.assertFalse(panel._height_panel.history_button.isHidden())
                panel._height_panel.history_button.click()
                self.assertTrue(history.topLevelItem(0).isSelected() or history.currentItem() is not None)
                self.assertEqual(history.topLevelItemCount(), 1)
                panel._height_panel.clear()
                history.topLevelItem(0).setSelected(True)
                self.assertTrue(panel._height_panel.plot.points)
                self.assertIn('Saved survey', panel._result.toPlainText())
                self.assertIn('SQUID baseline at', panel._result.toPlainText())
                self.assertIn('Change, emu', panel._height_panel.baseline.text())
            finally:
                if panel.rod_scan_active:
                    panel.stop_rod_scan()
                    panel._rod_worker.wait(5000)
                    panel._rod_scan_finished()
                window.deleteLater()
                QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
                app.processEvents()


if __name__ == '__main__':
    unittest.main()
