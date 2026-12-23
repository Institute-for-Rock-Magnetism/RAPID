"""The SQUID block being measured, as VB6's measurement window showed it: zero, four positions, zero.

This only follows readings that acquisition has already taken. The saved result always comes from
the finished block. Until the second zero arrives, the first one alone is the baseline.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import math

from .data_model import SpecimenMeta
from .magnetometer import (BracketedMeasurementBlock, BracketedMeasurementResult, FluxCountDiscontinuityError,
                           reduce_bracketed_measurement)
from .specimen_orientation import specimen_directions

ROLES = ('zero-before', 'position-1', 'position-2', 'position-3', 'position-4', 'zero-after')
LABELS = ('Zero', '0°', '90°', '180°', '270°', 'Zero')


@dataclass(frozen=True, slots=True)
class LiveReading:
    """One latched reading in calibrated SQUID units, before any subtraction."""
    serial: int
    role: str
    raw: tuple[float, float, float]
    range_factor: float


def direction(vector) -> tuple[float, float]:
    """Core declination and inclination of a moment in emu."""
    core = specimen_directions(vector, SpecimenMeta('')).core
    return core.dec, core.inc


def unrotate(index: int, vector, is_up: bool):
    """Turn position ``index`` (0 to 3) back into the holder frame, as the reduction does."""
    x, y, z = vector
    sign = 1. if is_up else -1.
    return ((x, -y * sign, z * sign), (y, x * sign, z * sign),
            (-x, y * sign, z * sign), (-y, -x * sign, z * sign))[index]


@dataclass
class LiveBlock:
    name: str = ''
    is_holder: bool = False
    is_up: bool = True
    range_factor: float = 1.
    readings: dict[str, tuple[float, float, float]] = field(default_factory=dict)
    problem: str = ''

    def add(self, reading: LiveReading) -> None:
        self.range_factor = reading.range_factor
        self.readings[reading.role] = reading.raw

    @classmethod
    def from_block(cls, block: BracketedMeasurementBlock, name: str = '') -> 'LiveBlock':
        # Calibration that the reduction would still apply is applied here once.
        raw = [tuple(value * scale for value, scale in zip(vector, block.axis_calibration))
               for vector in (block.zero_before, *block.positions, block.zero_after)]
        return cls(name, False, block.is_up, block.range_factor, dict(zip(ROLES, raw)))

    @property
    def complete(self) -> bool:
        return all(role in self.readings for role in ROLES)

    @property
    def next_role(self) -> str:
        return next((role for role in ROLES if role not in self.readings), '')

    def emu(self, role: str):
        raw = self.readings.get(role)
        return None if raw is None else tuple(value * self.range_factor for value in raw)

    def corrected(self, index: int):
        """Position ``index`` in emu with the baseline removed, in the holder frame."""
        raw, before = self.readings.get(ROLES[index + 1]), self.readings.get(ROLES[0])
        if raw is None or before is None:
            return None
        after = self.readings.get(ROLES[5], before)
        weight = (index + 1) / 5.
        vector = [value - (1 - weight) * start - weight * end for value, start, end in zip(raw, before, after)]
        return tuple(value * self.range_factor for value in unrotate(index, vector, self.is_up))

    def mean(self):
        vectors = [vector for vector in map(self.corrected, range(4)) if vector is not None]
        return tuple(sum(axis) / len(vectors) for axis in zip(*vectors)) if vectors else None

    def spread(self):
        """Largest minus smallest position on each axis: VB6's 4 Positions."""
        vectors = [vector for vector in map(self.corrected, range(4)) if vector is not None]
        return tuple(max(axis) - min(axis) for axis in zip(*vectors)) if len(vectors) > 1 else None

    def reduce(self) -> BracketedMeasurementResult | None:
        """VB6's statistics once both zeros are in, or None with the reason in ``problem``."""
        self.problem = ''
        if not self.complete:
            return None
        rows = [self.readings[role] for role in ROLES]
        try:
            return reduce_bracketed_measurement(BracketedMeasurementBlock(
                rows[0], tuple(rows[1:5]), rows[5], is_up=self.is_up, range_factor=self.range_factor))
        except FluxCountDiscontinuityError as exc:
            self.problem = f'The SQUID baseline jumped, so RAPID rejects this block. {exc}'
        except ValueError as exc:
            self.problem = str(exc)
        return None


def quality(ratio: float | None) -> str:
    """A signal ratio's color: at least 10 is good, below 1 means the noise is as large as the signal."""
    if ratio is None or math.isnan(ratio):
        return ''
    return 'good' if ratio >= 10 else 'fair' if ratio >= 1 else 'poor'
