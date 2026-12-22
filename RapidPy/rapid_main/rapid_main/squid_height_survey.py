"""Check the SQUID measurement height with a thin rock chip from a tray cup.

The chip is picked up, lowered through the measurement zone in small steps and a
little past it, then returned. The fitted peak shows how far the set measurement
position (MeasPos) is from the strongest signal.

Nothing may push the lift past its physical end. Three limits apply:

* the plan can never ask for more than ``MAX_PAST_MM`` past the set position, nor for
  the station's carriage limit (MinUpDownPos);
* below the first point the lift creeps with the pickup's reduced torque;
* the descent ends at the first step where the drive's torque shows it pushing. It is never retried.
"""
from __future__ import annotations

import csv
from dataclasses import asdict, dataclass
import json
import math
import os
from pathlib import Path
from statistics import fmean, pstdev
import threading

from rapidpy_common.hardware_safety import HardwareSafetyError

from . import calibration_archive
from .rod_calibration import RodScanJob
from .signal_zone import ZONE_LOSS_PERCENT, Peak, fit_peak, height_text, zone_lines

HEIGHT_PROCEDURE = 'calibration/squid-height'
HEIGHT_SCHEMA = 'rapidpy.calibration.squid_height.v1'
AXES = ('X', 'Y', 'Z')

MAX_THICK_MM = 30.      # a 1-inch core is 25.4 mm
MAX_ABOVE_MM = 400.     # the start must also stay below ZeroPos, where the baseline is read
MAX_PAST_MM = 20.       # never lower the chip further than this past MeasPos
CREEP_CM_S = 1.
ARRIVED = 60            # counts (0.6 mm) a step may end below its target
# At the pickup's torque the lift normally stops 45 to 70 counts short, so distance can't show contact.
# In the station's tray survey of 21 December 2026, free travel stayed under 44 % of that torque
# (1,888 readings) and every contact passed 85 %.
PRESSING = .65          # share of the reduced torque that means the lift is pushing on something
MAX_LAG = 250           # counts short of the target that means blocked, whatever the torque says
BLIND_LAG = 140         # the same when the drive reports no torque
STILL = 3               # counts between readings that count as not moving
READING_S = .05
BASELINES = 3


class LiftBlocked(Exception):
    """The lift couldn't finish a step. It stopped, holding, where it was."""

    def __init__(self, position):
        super().__init__(f'The lift met resistance at {position:,d} counts.')
        self.position = position


@dataclass(frozen=True)
class HeightSurveyRequest:
    standard: str            # the chip's name; the transfer journal uses this field
    tray_slot: int
    thickness_mm: float = 2.
    above_mm: float = 60.
    past_mm: float = 10.
    step_mm: float = 2.


@dataclass(frozen=True)
class HeightSurveyPlan:
    request: HeightSurveyRequest
    zero_pos: int
    meas_pos: int
    counts_per_cm: float
    axis_factors_emu: tuple[float, float, float]
    settle_s: float
    sample_bottom: int
    cup_floor: float         # where the empty tube touches this cup, or SampleBottom
    carriage_limit: int
    baseline_position: int
    center_target: int       # tube position that puts the chip's middle at MeasPos
    positions: tuple[int, ...]
    readback_tolerance: int = 300    # every point uses the position read back, so a lagging lift is fine

    @property
    def counts_per_mm(self):
        return self.counts_per_cm / 10

    @property
    def deepest_target(self):
        return self.positions[-1]

    @property
    def lowest_end_mm(self):
        """How far past MeasPos the sample's own lower end goes. A core hangs half its height below its middle."""
        return (self.meas_pos - self.deepest_target) / self.counts_per_mm + self.request.thickness_mm

    @property
    def loaded_height(self):
        """The height RAPID should measure at pickup, from SampleBottom, and its tolerance."""
        chip = self.request.thickness_mm * self.counts_per_mm
        return chip + self.cup_floor - self.sample_bottom, max(.5 * chip, 50.) if chip < 200 else 100.

    @property
    def reading_budget(self):
        return len(self.positions) + 2 * BASELINES + 1

    def thickness_counts(self, loaded_height):
        return loaded_height - (self.cup_floor - self.sample_bottom)


def plan_height_survey(request, *, zero_pos, meas_pos, counts_per_cm, axis_factors_emu, settle_s,
                       sample_bottom, carriage_limit, cup_floor=None):
    if not isinstance(request.standard, str) or not request.standard.strip():
        raise ValueError('Enter a name for the rock chip.')
    if type(request.tray_slot) is not int or request.tray_slot < 1:
        raise ValueError('Enter the cup holding the rock chip.')
    lengths = (request.thickness_mm, request.above_mm, request.past_mm, request.step_mm)
    if any(type(value) not in (int, float) or not math.isfinite(value) for value in lengths):
        raise ValueError('Enter the survey distances in millimetres.')
    if not 1.2 <= request.thickness_mm <= MAX_THICK_MM:
        raise ValueError(f'The chip or core must be 1.2 to {MAX_THICK_MM:g} mm high, so RAPID can tell it from an empty cup.')
    if not 30 <= request.above_mm <= MAX_ABOVE_MM:
        raise ValueError(f'Start the survey 30 to {MAX_ABOVE_MM:g} mm above the set position.')
    if not 0 <= request.past_mm <= MAX_PAST_MM:
        raise ValueError(f'RAPID lowers the chip at most {MAX_PAST_MM:g} mm past the set position.')
    if not 1 <= request.step_mm <= 10:
        raise ValueError('Use steps of 1 to 10 mm.')
    if (type(zero_pos) is not int or type(meas_pos) is not int or type(sample_bottom) is not int
            or not meas_pos < zero_pos < sample_bottom < 0
            or type(counts_per_cm) not in (int, float) or not 200 <= counts_per_cm <= 20000):
        raise ValueError('Import the station INI. The survey needs its lift positions and lift scale.')
    if type(carriage_limit) is not int or carriage_limit >= 0:
        raise ValueError('Import the station INI. The survey needs the carriage limit, MinUpDownPos.')
    if (len(axis_factors_emu) != 3 or any(not math.isfinite(value) or value == 0 for value in axis_factors_emu)
            or not math.isfinite(settle_s) or not 0 <= settle_s <= 60):
        raise ValueError('Check the SQUID calibration factors and settle time.')
    floor = float(sample_bottom if cup_floor is None else cup_floor)
    if not math.isfinite(floor) or abs(floor - sample_bottom) > counts_per_cm:
        raise ValueError('The surveyed cup floor is more than 1 cm from SampleBottom. Survey the tray again.')
    mm = counts_per_cm / 10
    center = math.floor(meas_pos + request.thickness_mm * mm / 2)
    offsets = {0., float(request.above_mm), -float(request.past_mm)}
    step = float(request.step_mm)
    offsets.update(n * step for n in range(1, math.ceil(request.above_mm / step)))
    offsets.update(-n * step for n in range(1, math.ceil(request.past_mm / step)))
    # A last step under 1 mm is too short to feel whether the lift is still free.
    ordered = sorted(offsets, reverse=True)
    if len(ordered) > 2 and ordered[-2] - ordered[-1] < 1 and ordered[-2] != 0:
        del ordered[-2]
    positions = tuple(center + round(offset * mm) for offset in ordered)
    if positions[-1] - ARRIVED <= carriage_limit:
        raise ValueError('The survey would reach the carriage limit, MinUpDownPos. Lower the chip less.')
    if positions[0] >= zero_pos:
        highest = math.floor((zero_pos - center) / mm)
        raise ValueError(f'The survey must start below the SQUID zero position. Start less than {highest} mm above '
                         'the set position.')
    return HeightSurveyPlan(request, zero_pos, meas_pos, counts_per_cm, tuple(axis_factors_emu),
                            max(2., float(settle_s)), sample_bottom, floor, carriage_limit,
                            zero_pos, center, positions)


def plan_from_config(request, config, *, cup_floor=None, simulated=False):
    from .squid_rod_calibration import coil_factors
    motion, station = config.motion, config.motor_station
    spare = (lambda value, default: value or default) if simulated else (lambda value, default: value)
    return plan_height_survey(
        request, zero_pos=spare(motion.zero_pos, -50000), meas_pos=spare(motion.meas_pos, -97500),
        counts_per_cm=spare(station.lift_counts_per_cm, 961.) or 0, axis_factors_emu=coil_factors(config.calibration),
        settle_s=config.squid.settle_time, sample_bottom=spare(motion.sample_bottom, -5000),
        carriage_limit=spare(station.lift_min_counts, -120000), cup_floor=cup_floor)


def surveyed_cup_floor(data_root, cup):
    """The newest saved floor for this cup, or None. Practice surveys live elsewhere."""
    from .tray_survey import saved_floors
    for folder in calibration_archive.run_folders(data_root, 'tray_survey'):
        floor = saved_floors(folder, include_touches=False).get(cup)
        if floor is not None and floor.counts is not None and 'limit' not in floor.contact:
            return floor.counts
    return None


def creep_down(motor, axis, target, *, counts_per_cm, sleep):
    """Lower one step at reduced torque. Stop, holding, and raise LiftBlocked at any resistance."""
    config = motor.config
    gentle = round(config.pickup_torque_throttle * config.updown_torque_factor)
    full = math.floor(config.updown_torque_factor)
    if not 0 < gentle < full:
        raise HardwareSafetyError('Check the pickup torque. It must be lower than the travel torque.')
    start = previous = motor.read_position(axis)
    if target > start:
        raise HardwareSafetyError('The survey can only creep downward.')
    if start - target < STILL:
        return start
    rotation, one_rps = abs(config.turning_motor_full_rotation), abs(config.turning_motor_1rps)
    scale = one_rps / rotation if rotation and one_rps else 2000.
    speed = max(1, min(round(CREEP_CM_S * counts_per_cm * scale), int(config.lift_speed_slow)))
    allowed = 40 + math.ceil(5 * (start - target) / (CREEP_CM_S * counts_per_cm) / READING_S)
    pressing_at = PRESSING * gentle * .01 * config.updown_max_torque
    still, pressing, moving, torque = 0, 0, False, None
    try:
        motor.set_torques(axis, gentle, gentle, gentle, gentle)
        motor.move_motor(axis, target, speed, wait_for_stop=False)
        for _ in range(allowed):
            motor._check_motion_cancel(axis)
            sleep(READING_S)
            reading = motor.read_telemetry(axis)
            position, torque = reading.actual_position, reading.actual_torque
            motor._notify_position(axis, position)
            if position < target - ARRIVED:
                break
            moving = moving or start - position >= STILL
            stopped = abs(position - previous) < STILL
            still = still + 1 if stopped else 0
            pressing = pressing + 1 if stopped and torque is not None and abs(torque) >= pressing_at else 0
            previous = position
            if pressing >= 3 or still >= (4 if moving else 20):
                break
    finally:
        # Hold the measured position before restoring torque. Never push through contact.
        try:
            motor.stop_holding(axis)
        finally:
            motor.enable_driver(axis)
            motor.set_torques(axis, full, full, full, full)
    position = motor.read_position(axis)
    if position < target - ARRIVED:
        raise HardwareSafetyError('The lift went lower than the planned step.')
    if pressing >= 3 or position - target > (MAX_LAG if torque is not None else BLIND_LAG):
        raise LiftBlocked(position)
    return position


@dataclass(frozen=True)
class HeightReading:
    phase: str               # 'baseline', 'scan', 'verify' or 'baseline_end'
    target: int
    position: int
    raw_xyz: tuple[float, float, float]


@dataclass(frozen=True)
class HeightPoint:
    position: int
    offset_mm: float         # chip's middle, above (+) or below (-) MeasPos
    moment_emu: tuple[float, float, float]
    total_emu: float


@dataclass(frozen=True)
class HeightSurveyFit:
    verdict: str             # 'good', 'move', 'deeper', 'higher', 'weak' or 'incomplete'
    thickness_mm: float
    noise_emu: float
    peak: Peak | None
    axis_peaks: dict
    suggested_meas_pos: int | None
    deepest_offset_mm: float | None
    blocked_at: int | None
    stopped_early: bool
    verify_ratio: float | None
    zero_shift_percent: float = 0.   # change between the first and last zero readings, against the strongest signal


def height_points(plan, readings, thickness, *, phases=('scan',)):
    """Subtract a baseline that drifts evenly from the first readings to the last."""
    first = [(index, reading) for index, reading in enumerate(readings) if reading.phase == 'baseline']
    last = [(index, reading) for index, reading in enumerate(readings) if reading.phase == 'baseline_end']
    if not first:
        return []

    def level(rows):
        return fmean(index for index, _ in rows), tuple(fmean(r.raw_xyz[a] for _, r in rows) for a in range(3))

    begin, start = level(first)
    end, stop = level(last) if last else (begin + 1, start)
    points = []
    for index, reading in enumerate(readings):
        if reading.phase not in phases:
            continue
        part = (index - begin) / (end - begin)
        moment = tuple((reading.raw_xyz[a] - start[a] - part * (stop[a] - start[a])) * plan.axis_factors_emu[a]
                       for a in range(3))
        offset = (reading.position - thickness / 2 - plan.meas_pos) / plan.counts_per_mm
        points.append(HeightPoint(reading.position, offset, moment, math.hypot(*moment)))
    return points


def baseline_noise(plan, readings):
    """Scatter of the repeated empty-zone readings, all three axes together."""
    variances = []
    for phase in ('baseline', 'baseline_end'):
        rows = [reading.raw_xyz for reading in readings if reading.phase == phase]
        if len(rows) >= 2:
            variances.append(sum((pstdev(row[a] for row in rows) * plan.axis_factors_emu[a]) ** 2 for a in range(3))
                             * len(rows) / (len(rows) - 1))
    return math.sqrt(fmean(variances)) if variances else 0.


@dataclass(frozen=True)
class AxisBaseline:
    """One axis with the chip far above the sensors. Raw SQUID units, and emu where named."""
    start: float
    scatter: float           # sample standard deviation of the first readings
    end: float | None        # None until the survey's last readings
    factor_emu: float

    @property
    def change(self):
        return None if self.end is None else self.end - self.start


def baseline_axes(plan, readings):
    """{'X': AxisBaseline, ...}, or {} before the first zero reading."""
    first = [reading.raw_xyz for reading in readings if reading.phase == 'baseline']
    last = [reading.raw_xyz for reading in readings if reading.phase == 'baseline_end']
    if not first:
        return {}
    spread = math.sqrt(len(first) / (len(first) - 1)) if len(first) > 1 else 0.
    return {name: AxisBaseline(fmean(row[a] for row in first), pstdev(row[a] for row in first) * spread,
                               fmean(row[a] for row in last) if last else None, plan.axis_factors_emu[a])
            for a, name in enumerate('XYZ')}


def baseline_lines(plan, readings):
    """The baseline as text, for the result."""
    axes = baseline_axes(plan, readings)
    if not axes:
        return []
    lines = [f'SQUID baseline at {plan.baseline_position:,d} counts, already subtracted (raw): '
             + ', '.join(f'{name} {axis.start:.5f} ± {axis.scatter:.5f}' for name, axis in axes.items()) + '.']
    if axes['X'].change is not None:
        lines.append('Baseline change by the end (raw): '
                     + ', '.join(f'{name} {axis.change:+.5f}' for name, axis in axes.items())
                     + f'. Together {zero_shift(plan, readings):.1e} emu.')
    return lines


def zero_shift(plan, readings):
    """How far the empty-zone reading moved from start to end. A lost SQUID count shows up here."""
    ends = [[reading.raw_xyz for reading in readings if reading.phase == phase] for phase in ('baseline', 'baseline_end')]
    if not all(ends):
        return 0.
    return math.hypot(*((fmean(row[a] for row in ends[1]) - fmean(row[a] for row in ends[0])) * plan.axis_factors_emu[a]
                        for a in range(3)))


def analyse(plan, readings, thickness, *, blocked_at=None, stopped_early=False):
    points = height_points(plan, readings, thickness)
    noise = baseline_noise(plan, readings)
    offsets = [point.offset_mm for point in points]
    totals = [point.total_emu for point in points]
    peak, place = fit_peak(offsets, totals)
    if points and max(totals) < 10 * noise:
        peak, place = None, 'weak'
    axes = {}
    for index, name in enumerate(AXES):
        values = [point.moment_emu[index] for point in points]
        strongest = max(values, key=abs, default=0.)
        if place == 'inside' and abs(strongest) >= max(10 * noise, .2 * max(totals)):
            found, where = fit_peak(offsets, [math.copysign(1, strongest) * value for value in values])
            if where == 'inside':
                axes[name] = found
    if place == 'inside':
        place = 'good' if peak.loss_at_set_percent <= ZONE_LOSS_PERCENT else 'move'
    verify = height_points(plan, readings, thickness, phases=('verify',))
    ratio = None
    if verify and points:
        nearest = min(points, key=lambda point: abs(point.offset_mm - verify[0].offset_mm))
        ratio = verify[0].total_emu / nearest.total_emu if nearest.total_emu else None
    return HeightSurveyFit(
        verdict=place, thickness_mm=thickness / plan.counts_per_mm, noise_emu=noise, peak=peak, axis_peaks=axes,
        suggested_meas_pos=(round(plan.meas_pos + peak.offset_mm * plan.counts_per_mm)
                            if peak and peak.center_known else None),
        deepest_offset_mm=min(offsets, default=None), blocked_at=blocked_at, stopped_early=stopped_early,
        verify_ratio=ratio, zero_shift_percent=100 * zero_shift(plan, readings) / max(totals) if totals and max(totals) else 0.)


def describe(fit, plan):
    """Plain sentences for the operator."""
    lines = []
    if fit.verdict == 'good':
        lines.append('The set measurement position is good.')
    elif fit.verdict == 'move':
        lines.append('The set measurement position is off the peak.')
    elif fit.verdict == 'deeper':
        lines.append('The signal was still rising at the lowest point. The best height is lower than this survey went.')
    elif fit.verdict == 'higher':
        lines.append('The signal was strongest where the survey began. Start further above the set position.')
    elif fit.verdict == 'weak':
        lines.append('The signal is too weak to judge. Use a more magnetic chip, and check that it was picked up.')
    else:
        lines.append('There are too few usable readings to find the peak.')
    if fit.peak:
        if not fit.peak.center_known:
            lines.append('The survey ended while the signal was still on its flat top, so the middle is not known. '
                         'Survey again and go further past the set position, or start higher, until the signal '
                         'falls on both sides.')
        where = 'The signal has a flat top. Its middle is' if fit.peak.curve else 'Strongest signal'
        middle = f'{where} {height_text(fit.peak.offset_mm)} (± {fit.peak.error_mm:.1f} mm). '
        lines.append(f'{middle if fit.peak.center_known else ""}At the set position the signal is {100 - fit.peak.loss_at_set_percent:.1f} % of the peak.')
        lines += zone_lines(fit.peak, plan.meas_pos, plan.counts_per_mm)
        edge = min(-fit.peak.zone_low_mm, fit.peak.zone_high_mm)
        if fit.verdict == 'good' and fit.peak.curve and 0 <= edge < 3 and fit.thickness_mm < 5:
            lines.append(f'The set position is only {edge:.1f} mm from the edge of the zone. A sample longer than '
                         f'{2 * edge:.0f} mm reaches outside it.')
        if fit.verdict == 'move' and fit.suggested_meas_pos is not None:
            lines.append(f'The {"middle" if fit.peak.curve else "peak"} is at MeasPos {fit.suggested_meas_pos:,d} counts. RAPID has not changed the setting.')
    if fit.axis_peaks:
        lines.append('By axis: ' + ', '.join(f'{name} {peak.offset_mm:+.1f} mm' if peak.center_known
                                               else f'{name} not known' for name, peak in fit.axis_peaks.items())
                     + ' (+ above).')
    if fit.blocked_at is not None:
        lines.append(f'The lift met resistance at {fit.blocked_at:,d} counts and went no lower. '
                     'Use a smaller distance past the set position.')
    if fit.zero_shift_percent > 1:
        lines.append(f'The SQUID zero moved by {fit.zero_shift_percent:.1f} % of the strongest signal during the survey. '
                     'It may have lost count, so do not rely on this result. Try a weaker chip.')
    if fit.stopped_early:
        lines.append('The survey was finished early.')
    if fit.verify_ratio is not None and fit.verdict in ('good', 'move'):
        lines.append(f'A repeat reading at the set position gave {100 * fit.verify_ratio:.1f} % of the first.')
    if fit.verdict == 'incomplete' and fit.deepest_offset_mm is not None:
        lines.append(f'The lowest reading was {height_text(fit.deepest_offset_mm)}.')
    lines.append(f'Sample height from the lift {fit.thickness_mm:.1f} mm.')
    return lines


def scan_height_survey(plan, sample, readings, *, thickness, cancelled, finish=lambda: False):
    """``sample(phase, target)`` moves, settles and reads. It may raise LiftBlocked while creeping."""
    def take(phase, target):
        if cancelled():
            raise InterruptedError('The SQUID height survey was stopped.')
        position, raw = sample(phase, target)
        if (type(position) is not int or abs(position - target) > plan.readback_tolerance
                or not isinstance(raw, (list, tuple)) or len(raw) != 3
                or any(type(value) not in (int, float) or not math.isfinite(value) for value in raw)):
            raise ValueError('A survey point lacks its lift position or three SQUID readings.')
        readings.append(HeightReading(phase, target, position, tuple(raw)))

    blocked, early = None, False
    for _ in range(BASELINES):
        take('baseline', plan.baseline_position)
    for target in plan.positions:
        if finish():
            early = True
            break
        try:
            take('scan', target)
        except LiftBlocked as stop:
            blocked = stop.position
            break
    if blocked is None and not early and plan.positions[-1] < plan.center_target:
        take('verify', plan.center_target)
    for _ in range(BASELINES):
        take('baseline_end', plan.baseline_position)
    return analyse(plan, readings, thickness, blocked_at=blocked, stopped_early=early)


def open_survey(folder):
    """Read a saved survey again. Returns (plan, readings, fit) with the zone worked out afresh."""
    folder = Path(folder)
    saved = json.loads((folder / 'survey.json').read_text(encoding='utf-8'))
    if saved.get('schema') != HEIGHT_SCHEMA:
        raise ValueError('This is not a SQUID Height Survey.')
    values = {key: tuple(value) if isinstance(value, list) else value for key, value in saved['plan'].items()}
    plan = HeightSurveyPlan(**{**values, 'request': HeightSurveyRequest(**values['request'])})
    with (folder / 'readings.csv').open(encoding='utf-8', newline='') as handle:
        readings = [HeightReading(row['phase'], int(row['target_counts']), int(row['position_counts']),
                                  tuple(float(row[f'raw_{axis}']) for axis in 'xyz')) for row in csv.DictReader(handle)]
    old = saved.get('proposal') or {}
    thickness = old.get('thickness_mm', plan.request.thickness_mm) * plan.counts_per_mm
    return plan, readings, analyse(plan, readings, thickness, blocked_at=old.get('blocked_at'),
                                   stopped_early=old.get('stopped_early', False))


def simulate_height_survey(plan, readings, *, cancelled, finish=lambda: False, pause=lambda: None):
    """A chip whose signal peaks 3 mm above the set position. It opens no port."""
    import random
    noise = random.Random(45)
    thickness = plan.request.thickness_mm * plan.counts_per_mm

    def sample(_phase, target):
        pause()
        offset = (target - thickness / 2 - plan.meas_pos) / plan.counts_per_mm
        signal = math.exp(-.5 * ((offset - 3) / 30) ** 2)
        return target, tuple(base + strength * signal + noise.gauss(0, .0005)
                             for base, strength in ((.1, .4), (-.2, -.25), (.3, .6)))

    return scan_height_survey(plan, sample, readings, thickness=thickness, cancelled=cancelled, finish=finish)


class _SavedReadings(list):
    """Write every reading as it is taken, so a stopped survey keeps its data."""

    def __init__(self, path, report):
        super().__init__()
        self._path, self._report = path, report
        self._write(['phase', 'target_counts', 'position_counts', 'raw_x', 'raw_y', 'raw_z'], 'x')

    def _write(self, row, mode='a'):
        with self._path.open(mode, encoding='utf-8', newline='') as handle:
            csv.writer(handle).writerow(row)
            handle.flush()
            os.fsync(handle.fileno())

    def append(self, reading):
        super().append(reading)
        self._write([reading.phase, reading.target, reading.position, *reading.raw_xyz])
        if self._report is not None:
            self._report(len(self))


class HeightSurveyJob(RodScanJob):
    schema = HEIGHT_SCHEMA
    procedure_id = HEIGHT_PROCEDURE
    procedure_name = 'SQUID Height Survey'

    def __init__(self, plan, path, *, operator, config_hash, scan=None):
        super().__init__(plan, path, operator=operator, config_hash=config_hash, scan=scan)
        self.report_progress = None
        self.readings = []
        self._finish = threading.Event()
        if scan is not None:
            scan.finish_requested = self._finish.is_set

    def finish_early(self):
        self._finish.set()

    def new_readings(self):
        self.readings = _SavedReadings(self.path.with_name('readings.csv'), self.report_progress)
        return self.readings

    def simulate(self, plan, readings, *, cancelled):
        return simulate_height_survey(plan, readings, cancelled=cancelled, finish=self._finish.is_set,
                                      pause=lambda: threading.Event().wait(.03))

    def run(self, *, cancelled):
        result = super().run(cancelled=cancelled)
        if result.fit is not None:
            points = height_points(self.plan, self.readings, result.fit.thickness_mm * self.plan.counts_per_mm)
            with self.path.with_name('profile.csv').open('x', encoding='utf-8', newline='') as handle:
                writer = csv.writer(handle)
                writer.writerow(['position_counts', 'mm_above_set_position', 'x_emu', 'y_emu', 'z_emu', 'total_emu'])
                writer.writerows([p.position, f'{p.offset_mm:.3f}', *(f'{v:.6e}' for v in p.moment_emu),
                                  f'{p.total_emu:.6e}'] for p in points)
        return result
