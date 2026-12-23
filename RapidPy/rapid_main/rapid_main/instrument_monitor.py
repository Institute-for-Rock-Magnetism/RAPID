"""Read-only telemetry shared by the instrument view and the baseline writer."""

from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
import csv
import math
from pathlib import Path
from queue import Empty, Full, Queue
from threading import Event, Lock, Thread
import time

from rapid_main.live_block import LiveReading
from rapidpy_common.sample_tray import TRAY_CENTER_DROP_HOLE


@dataclass(frozen=True, slots=True)
class SensorSample:
    timestamp: str
    source: str
    simulated: bool
    volts: tuple[float, float, float] | None
    moment_emu: tuple[float, float, float] | None


class BaselineLog:
    """Write every received sample off the acquisition and GUI threads."""

    def __init__(self, path: Path):
        self.path = path
        self._rows = Queue(maxsize=4096)
        self._stop = Event()
        self.error = ""
        self.count = 0
        self.thread = Thread(target=self._write, name="rapid-baseline-log", daemon=True)
        self.thread.start()

    def submit(self, sample):
        if self._stop.is_set():
            return
        try:
            self._rows.put_nowait(sample)
        except Full:
            self.error = "Recording overrun. The CSV contains only the samples received before the overrun."
            self.stop()

    def stop(self):
        self._stop.set()

    @property
    def stopping(self):
        return self._stop.is_set()

    def _write(self):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("x", newline="", encoding="utf-8") as stream:
                writer = csv.writer(stream)
                writer.writerow(("timestamp_utc", "source", "simulated", "x_dvm_v", "y_dvm_v", "z_dvm_v",
                                 "x_emu", "y_emu", "z_emu"))
                stream.flush()
                while True:
                    try:
                        sample = self._rows.get(timeout=0.2)
                    except Empty:
                        if self._stop.is_set():
                            break
                        continue
                    writer.writerow((sample.timestamp, sample.source, sample.simulated,
                                     *(sample.volts or ("",) * 3), *(sample.moment_emu or ("",) * 3)))
                    self.count += 1
                    if self._rows.empty():
                        stream.flush()
        except OSError as exc:
            self.error = str(exc)
            self.stop()


class InstrumentMonitor:
    def __init__(self):
        self._lock = Lock()
        self._points = {}
        self._sample = None
        self._readings = deque(maxlen=240)  # latched block readings for the measuring page
        self._reading_count = 0
        self.recording = None
        self.idle_error = ""
        self._simulated_scales = None

    def reset(self, calibration):
        gains = (calibration.cal_x, calibration.cal_y, calibration.cal_z)
        scales = tuple(gain * calibration.range_factor for gain in gains)
        with self._lock:
            self._points.clear()
            self._sample = None
            self.idle_error = ""
            self._simulated_scales = scales if all(math.isfinite(value) and value != 0 for value in scales) else None

    def simulated_reading(self, source, moment):
        scales = self._simulated_scales
        volts = tuple(-value / scale for value, scale in zip(moment, scales)) if scales else None
        self.publish(source, simulated=True, volts=volts, moment=moment)

    def snapshot(self):
        with self._lock:
            return self._sample, dict(self._points)

    def position(self, axis, _time, counts):
        with self._lock:
            self._points[axis.name] = counts

    def readings_since(self, serial):
        """Block readings after ``serial``, oldest first. The page can fall behind without missing one."""
        with self._lock:
            return [reading for reading in self._readings if reading.serial > serial]

    def observation(self, observation, range_factor, *, simulated=False):
        with self._lock:
            self._reading_count += 1
            self._readings.append(LiveReading(self._reading_count, observation.role,
                                              tuple(observation.calibrated_vector), float(range_factor)))
        self.publish(observation.role, simulated=simulated, timestamp=observation.completed_iso,
                     volts=tuple(axis.dvm for axis in observation.axes),
                     moment=tuple(component * range_factor for component in observation.calibrated_vector))

    def publish(self, source, *, simulated, volts=None, moment=None, timestamp=None):
        if ((volts is not None and not all(math.isfinite(value) for value in volts))
                or (moment is not None and not all(math.isfinite(value) for value in moment))):
            return
        sample = SensorSample(timestamp or datetime.now(timezone.utc).isoformat(), source, simulated, volts, moment)
        with self._lock:
            self._sample = (time.monotonic(), sample)
            if self.recording is not None:
                self.recording.submit(sample)

    def record(self, path):
        with self._lock:
            self.recording = BaselineLog(path)
            return self.recording


def legacy_motion_levels(config):
    """Return the fixed diagram's original count and pixel landmarks."""
    return ((0, 38), (config.motion.sample_bottom, 46),
            (config.susceptibility.coil_position, 64),
            (config.af_demag.coil_position, 80),
            (config.motion.measurement_position(), 98),
            (config.motor_station.lift_floor_counts, 106))


def legacy_height(lift, levels):
    """Project a readback through the original descending landmarks."""
    if lift is None:
        return None
    counts, height = levels[0]
    for lower, next_height in levels[1:]:
        if lower is None or lower >= counts:
            continue
        if lift >= lower:
            return height + (next_height - height) * max(0., (counts - lift) / (counts - lower))
        counts, height = lower, next_height
    return height if counts else None


def legacy_tray_bounds(station):
    points = [pair for pair in station.xy_positions.values() if len(pair) == 2]
    return tuple((min(axis), max(axis)) for axis in zip(*points)) if points else None


def legacy_tray_fraction(positions, bounds):
    changer = [positions.get(axis) for axis in ("ChangerX", "ChangerY")]
    if bounds and None not in changer:
        return tuple(max(-1., min(1., 2 * (count - lo) / (hi - lo) - 1)) if lo != hi else 0.
                     for count, (lo, hi) in zip(changer, bounds))
    return None


def legacy_companion_motion(config, positions):
    """Keep the original Mobile motion fields, units and insertion order."""
    station = config.motor_station
    levels = legacy_motion_levels(config)
    height = legacy_height(positions.get("UpDown"), levels)
    rotation = station.controller.get("turning_motor_full_rotation")
    turn = positions.get("Turning")
    return {"lift_fraction": (height - levels[0][1]) / (levels[-1][1] - levels[0][1]) if height is not None else None,
            "turn_degrees": (turn / -rotation * 360) % 360 if turn is not None and rotation else None,
            "tray_mode": "chain" if station.use_xy_table is False else "xy",
            "tray_xy": legacy_tray_fraction(positions, legacy_tray_bounds(station)),
            "clearance_slot": station.hole_slot or TRAY_CENTER_DROP_HOLE}
