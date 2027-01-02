"""A sample's saved steps, and how far each new step has moved from them.

VB6 read the sample's own file after every measurement and linked the earlier steps on its plots.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
import math
from pathlib import Path

from .data_model import MeasurementStep
from .specimen_paths import contained_path, record_name
from rapidpy_common.io.specimen_reader import read_specimen


def read_saved_steps(folder: Path | None, name: str) -> list[MeasurementStep]:
    """Every readable step in the sample's file, oldest first, with its moment in emu.

    The file holds moment per cm³, so the volume in the same file turns it back into a moment.
    """
    if folder is None:
        return []
    path = contained_path(folder, record_name(folder, name))
    if not path.is_file():
        return []
    meta, steps = read_specimen(path, name)
    volume = meta.volume if meta.volume > 0 else 1.
    return [replace(step, moment=step.moment * volume) for step in steps
            if all(map(math.isfinite, (step.moment, step.crdec, step.crinc, step.gdec, step.ginc, step.sdec, step.sinc)))]


def same_step(a: MeasurementStep, b: MeasurementStep) -> bool:
    """Whether two records are one measurement. The sample file keeps whole seconds."""
    return a.demag_label == b.demag_label and a.timestamp.replace(microsecond=0) == b.timestamp.replace(microsecond=0)


def _unit(step: MeasurementStep):
    dec, inc = math.radians(step.crdec), math.radians(step.crinc)
    return math.cos(inc) * math.cos(dec), math.cos(inc) * math.sin(dec), math.sin(inc)


def angle_between(a: MeasurementStep, b: MeasurementStep) -> float:
    """Degrees between two directions. It is the same in core, geographic and bedding coordinates."""
    (x, y, z), (u, v, w) = _unit(a), _unit(b)
    cross = math.hypot(y * w - z * v, z * u - x * w, x * v - y * u)
    return math.degrees(math.atan2(cross, x * u + y * v + z * w))


@dataclass(frozen=True, slots=True)
class StepChange:
    label: str
    moment_percent: float | None  # change in moment, percent of the reference step
    angle_deg: float
    path_deg: float  # every step-to-step turn since the reference, added up


def _change(steps, start: int) -> StepChange:
    reference, latest = steps[start], steps[-1]
    percent = 100 * (latest.moment / reference.moment - 1) if reference.moment > 0 else None
    turns = (angle_between(a, b) for a, b in zip(steps[start:], steps[start + 1:]))
    return StepChange(reference.demag_label, percent, angle_between(reference, latest), sum(turns))


def step_changes(steps) -> tuple[StepChange, StepChange] | None:
    """Change of the last step from the one before it and from the first, or None for a first step."""
    return (_change(steps, len(steps) - 2), _change(steps, 0)) if len(steps) > 1 else None
