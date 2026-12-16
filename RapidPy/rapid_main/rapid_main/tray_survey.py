"""Measure where each tray cup's floor is by touching it with the empty glass tube.

The lift comes down slowly with the pickup's reduced torque. The floor is where the
tube stops while the lift drive's torque readback rises above its free-travel level.
"""
from __future__ import annotations

import csv
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import random
from statistics import median

RETREAT = 600          # Counts raised between touches, enough travel to read the free torque again.
LIMIT_TOLERANCE = 150  # RAPID's lift tolerance: a lift this close to its target has arrived.


@dataclass(frozen=True)
class SurveySettings:
    """Counts are relative to the pickup height (SampleBottom)."""
    start_above: int = 1000   # slow descent begins this far above the pickup height
    search_below: int = 500   # and gives up this far below it
    touches: int = 2
    creep_cm_s: float = 1.
    approach_cm_s: float = 5.

    def __post_init__(self):
        if not (200 <= self.start_above <= 2000 and LIMIT_TOLERANCE < self.search_below <= 1000
                and 1 <= self.touches <= 5 and .2 <= self.creep_cm_s <= 2 and 0 < self.approach_cm_s <= 5):
            raise ValueError('The tray survey settings are outside their safe range.')


@dataclass(frozen=True)
class LiftSample:
    time_s: float
    position: int
    target: int
    velocity: int
    torque: int | None
    error: int = 0            # the drive's position error


class ContactDetector:
    """Decide from lift readings whether the tube is moving, blocked or at the limit.

    'torque': blocked for two readings while torque left its free-travel level.
    'stall': blocked for five readings without that rise. 'limit': no contact.
    """
    START_TIMEOUT_S = 3.

    def __init__(self, target, counts_per_s, torque_limit):
        self.target, self.speed = target, counts_per_s
        self.minimum_rise = .08 * torque_limit
        self.first = self.previous = None
        self.moving = False
        self.free, self.blocked, self.loaded, self.arrived = [], 0, 0, 0

    @property
    def free_torque(self):
        return median(self.free) if len(self.free) >= 4 else None

    def rise(self, torque):
        """Torque change from free travel, or None while that level isn't known."""
        level = self.free_torque
        return None if level is None or torque is None else abs(torque - level)

    def risen(self, torque):
        rise = self.rise(torque)
        if rise is None:
            return False
        spread = median(abs(value - self.free_torque) for value in self.free)
        return rise >= max(self.minimum_rise, 6 * spread)

    def add(self, sample):
        previous, self.previous = self.previous, sample
        if previous is None:
            self.first = sample
            return ''
        moved = abs(sample.position - previous.position)
        if abs(self.target - sample.position) <= LIMIT_TOLERANCE:
            self.arrived = self.arrived + 1 if moved < 5 else 0
            return 'limit' if self.arrived >= 5 else ''
        if not self.moving:
            self.moving = abs(sample.position - self.first.position) >= 40
            return 'no motion' if not self.moving and sample.time_s - self.first.time_s > self.START_TIMEOUT_S else ''
        if moved >= .25 * self.speed * (sample.time_s - previous.time_s):
            self.blocked = self.loaded = 0
            if sample.torque is not None and not self.risen(sample.torque):
                self.free.append(sample.torque)
            return ''
        self.blocked += 1
        self.loaded = self.loaded + 1 if self.risen(sample.torque) else 0
        return 'torque' if self.loaded >= 2 else 'stall' if self.blocked >= 5 else ''


@dataclass(frozen=True)
class Touch:
    contact: str              # 'torque', 'stall' or 'limit'
    position: int             # settled counts, still pressed against the floor
    torque: int | None
    free_torque: float | None
    time: str = ''


@dataclass(frozen=True)
class CupReading:
    cup: int
    touches: tuple[Touch, ...]
    xy: tuple[int, int] | None = None    # X, Y readback over the cup
    top_counts: int | None = None        # lift count at the top switch afterwards, before it is zeroed

    @property
    def found(self):
        return bool(self.touches) and all(touch.contact != 'limit' for touch in self.touches)

    @property
    def counts(self):
        return sum(touch.position for touch in self.touches) / len(self.touches) if self.found else None

    @property
    def repeat(self):
        values = [touch.position for touch in self.touches]
        return max(values) - min(values) if self.found else None

    @property
    def certain(self):
        return self.found and all(touch.contact == 'torque' for touch in self.touches)


@dataclass(frozen=True)
class TraySummary:
    count: int
    median_counts: float
    range_counts: float
    sd_counts: float
    tilt_counts: float | None         # highest minus lowest corner of the fitted plane
    off_plane_counts: float | None    # RMS distance from that plane
    outliers: tuple[int, ...]
    not_found: tuple[int, ...]
    uncertain: tuple[int, ...]
    home_shift_counts: float | None   # first cup, last reading minus first


def summarize(readings, positions):
    """Compare the cup floors. ``positions`` maps each cup to its X, Y counts."""
    cups, shift = {}, None
    for reading in readings:
        if reading.cup in cups:
            if reading.found and cups[reading.cup].found:
                shift = reading.counts - cups[reading.cup].counts
        else:
            cups[reading.cup] = reading
    found = {cup: reading.counts for cup, reading in cups.items() if reading.found}
    if not found:
        return None
    middle = median(found.values())
    mean = sum(found.values()) / len(found)
    sd = math.sqrt(sum((value - mean) ** 2 for value in found.values()) / len(found))
    residuals = {cup: value - middle for cup, value in found.items()}
    tilt = off_plane = None
    if len(found) >= 6:
        import numpy as np
        xy = np.array([positions[cup] for cup in found], float)
        centred = (xy - xy.mean(axis=0)) / 1000
        design = np.column_stack((centred, np.ones(len(xy))))
        values = np.array(list(found.values()))
        plane, _, rank, _ = np.linalg.lstsq(design, values, rcond=None)
        if rank == 3:
            fitted = design @ plane
            tilt = float(fitted.max() - fitted.min())
            residuals = dict(zip(found, (values - fitted).tolist()))
            off_plane = float(np.sqrt(np.mean((values - fitted) ** 2)))
    centre = median(residuals.values())
    spread = median(abs(value - centre) for value in residuals.values())
    limit = max(20., 5 * spread)
    return TraySummary(
        count=len(found), median_counts=middle, range_counts=max(found.values()) - min(found.values()),
        sd_counts=sd, tilt_counts=tilt, off_plane_counts=off_plane,
        outliers=tuple(cup for cup, value in residuals.items() if abs(value - centre) > limit),
        not_found=tuple(cup for cup, reading in cups.items() if not reading.found),
        uncertain=tuple(cup for cup, reading in cups.items() if reading.found and not reading.certain),
        home_shift_counts=shift)


def parse_cups(text, available):
    """Read '1-10, 45' as cup numbers, keeping the typed order."""
    cups = []
    for part in text.replace(';', ',').split(','):
        part = part.strip()
        if not part:
            continue
        first, dash, last = part.partition('-')
        if not first.strip().isdecimal() or (dash and not last.strip().isdecimal()):
            raise ValueError(f'“{part}” is not a cup number or range.')
        low, high = int(first), int(last) if dash else int(first)
        if high < low or high > max(available):
            raise ValueError(f'“{part}” is outside the tray.')
        for cup in range(low, high + 1):
            if cup in available and cup not in cups:
                cups.append(cup)
            elif not dash and cup not in available:
                raise ValueError(f'Cup {cup} can’t be surveyed. It is the empty hole or has no XY position.')
    if not cups:
        raise ValueError('Enter at least one cup.')
    return cups


def format_cups(cups):
    """Write consecutive cups as ranges, the form parse_cups reads."""
    runs = []
    for cup in cups:
        if runs and cup == runs[-1][1] + 1:
            runs[-1][1] = cup
        else:
            runs.append([cup, cup])
    return ', '.join(str(a) if a == b else f'{a}-{b}' for a, b in runs)


def trial_cups(positions):
    """The four corner cups and the one nearest the middle."""
    items = list(positions.items())
    middle = [sum(xy[axis] for _, xy in items) / len(items) for axis in (0, 1)]
    picks = [min(items, key=lambda item: sx * item[1][0] + sy * item[1][1])[0]
             for sx, sy in ((1, 1), (1, -1), (-1, 1), (-1, -1))]
    picks.append(min(items, key=lambda item: math.dist(item[1], middle))[0])
    return list(dict.fromkeys(picks))


class SurveyFiles:
    """Save every cup as it is measured, so a stopped survey keeps its results."""

    def __init__(self, folder, details):
        started = datetime.now(timezone.utc)
        self.details = dict(schema='rapidpy.tray_survey.v1', started_at=started.isoformat(), **details)
        name = 'tray-survey-' + started.astimezone().strftime('%Y%m%d-%H%M%S')
        self.folder = Path(folder) / 'tray_surveys' / name
        self.folder.mkdir(parents=True)
        self._append('cups.csv', ['cup', 'x_counts', 'y_counts', 'x_readback', 'y_readback', 'floor_counts',
                                  'floor_mm_below_top', 'repeat_counts', 'contact', 'lift_top_counts'])
        self._append('touches.csv', ['measured_at', 'cup', 'touch', 'floor_counts', 'contact',
                                     'torque_register', 'free_torque_register'])
        self._append('lift_trace.csv', ['cup', 'pass', 'touch', 'time_s', 'position_counts', 'target_counts',
                                        'position_error', 'velocity_register', 'torque_register'])
        self._measured = []
        self._write('running', None, '')

    def _append(self, name, *rows):
        with (self.folder / name).open('a', encoding='utf-8', newline='') as handle:
            csv.writer(handle).writerows(rows)
            handle.flush()
            os.fsync(handle.fileno())

    def _write(self, status, summary, error):
        payload = dict(self.details, status=status, error=error,
                       saved_at=datetime.now(timezone.utc).isoformat(),
                       summary=asdict(summary) if summary else None)
        temporary = self.folder / 'survey.json.tmp'
        temporary.write_text(json.dumps(payload, indent=1, allow_nan=False), encoding='utf-8')
        os.replace(temporary, self.folder / 'survey.json')

    def add(self, reading, xy, counts_per_cm):
        counts = reading.counts
        self._append('touches.csv', *([touch.time, reading.cup, number, touch.position, touch.contact,
                                       '' if touch.torque is None else touch.torque,
                                       '' if touch.free_torque is None else f'{touch.free_torque:.0f}']
                                      for number, touch in enumerate(reading.touches, 1)))
        self._append('cups.csv', [reading.cup, *xy, *(reading.xy or ('', '')), '' if counts is None else f'{counts:.1f}',
                                  '' if counts is None else f'{-counts / counts_per_cm * 10:.3f}',
                                  '' if counts is None else reading.repeat,
                                  '/'.join(touch.contact for touch in reading.touches),
                                  '' if reading.top_counts is None else reading.top_counts])

    def trace(self, cup, traces):
        self._measured.append(cup)
        rows = [[cup, self._measured.count(cup), number or 'approach', f'{row.time_s - samples[0].time_s:.3f}',
                 row.position, row.target, row.error, row.velocity, '' if row.torque is None else row.torque]
                for number, samples in enumerate(traces) for row in samples]
        if rows:
            self._append('lift_trace.csv', *rows)

    def finish(self, status, summary, error=''):
        self._write(status, summary, error)


class SimulatedTray:
    """A slightly tilted tray for No-Comm practice. It opens no port."""

    def __init__(self, positions, sample_bottom):
        self.positions, self.level, self.random = positions, sample_bottom - 60, random.Random(46)

    def start(self):
        pass

    def finish(self):
        pass

    def survey_cup(self, cup, settings, traces):
        x, y = self.positions[cup]
        floor = self.level + .0012 * x - .0007 * y + self.random.gauss(0, 4)
        now = datetime.now(timezone.utc).isoformat(timespec='milliseconds')
        touches = tuple(Touch('torque', round(floor + self.random.gauss(0, 1.5)), -4200, -900., now)
                        for _ in range(settings.touches))
        return CupReading(cup, touches, (x, y), 0)


class TraySurvey:
    """Measure the chosen cups in order, then the first again to check the lift's zero."""

    def __init__(self, station, positions, cups, settings, files, *, counts_per_cm, pause=None):
        self.station, self.positions, self.cups = station, positions, list(cups)
        self.settings, self.files, self.counts_per_cm = settings, files, counts_per_cm
        self.finish_early = False
        self.readings = []
        self.pause = pause

    def run(self, *, cancelled=lambda: False, report=lambda reading: None):
        error, status = '', 'complete'
        order = self.cups + ([self.cups[0]] if len(self.cups) > 1 else [])
        try:
            self.station.start()
            for cup in order:
                if cancelled():
                    raise InterruptedError('The survey was stopped.')
                if self.finish_early:
                    status = 'stopped'
                    break
                traces = []
                try:
                    reading = self.station.survey_cup(cup, self.settings, traces)
                finally:
                    self.files.trace(cup, traces)
                self.files.add(reading, self.positions[cup], self.counts_per_cm)
                self.readings.append(reading)
                report(reading)
                if self.pause is not None:
                    self.pause()
        except Exception as exc:
            error, status = str(exc) or type(exc).__name__, 'failed'
        try:
            self.station.finish()
        except Exception as exc:
            error = '. '.join(filter(None, (error.rstrip('.'), str(exc) or type(exc).__name__)))
            status = 'failed'
        self.files.finish(status, summarize(self.readings, self.positions), error)
        if error:
            raise RuntimeError(error)
        return status
