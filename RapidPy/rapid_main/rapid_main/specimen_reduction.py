"""Single reduction path for current and replayed specimen acquisitions."""
from dataclasses import replace
import math

from .magnetometer import (
    BracketedMeasurementBlock, BracketedMeasurementResult, _fischer_sd_deg, _safe_ratio,
    reduce_bracketed_measurement, vector_magnitude,
)


def specimen_path(block: BracketedMeasurementBlock) -> str:
    # Older adapters may supply explicit VB6 vectors without a decision tag.
    return block.holder_decision or ("vb6_raw" if any(map(any, block.holder_positions)) else "none")


def specimen_action(block: BracketedMeasurementBlock) -> str:
    if (specimen_path(block) == "vb6_raw" and not any(map(any, block.holder_positions))
            and block.audit and not block.audit.holder_record_id):
        return "no holder; i/5 baseline (vb6_raw)"
    return {
        "subtracted": "holder subtracted",
        "ignored": "holder ignored (below drift); average baseline",
        "none": "no holder; average baseline",
        "vb6_raw": "holder subtracted (vb6_raw)",
    }[specimen_path(block)]


def reduce_specimen(block: BracketedMeasurementBlock) -> BracketedMeasurementResult:
    """Validate the original six reads before applying the recorded decision."""
    path = specimen_path(block)
    if path == "vb6_raw":
        return reduce_bracketed_measurement(block)
    if any(map(any, block.holder_positions)):
        raise ValueError("Moment mode cannot carry a per-position holder")
    # Keep the original observation, zero-pair and i/5 staircase checks in
    # front of BOTH moment paths. Never validate only a synthetic midpoint.
    result = reduce_bracketed_measurement(block)
    if path in ("ignored", "none"):
        midpoint = tuple((a + b) / 2 for a, b in zip(block.zero_before, block.zero_after))
        positions = tuple(tuple(v - m for v, m in zip(row, midpoint)) for row in block.positions)
        # Reuse the exact rotation and statistics with the baseline already
        # removed. The original validation, observations and drift stay attached.
        zero = (0., 0., 0.)
        adjusted = reduce_bracketed_measurement(replace(
            block, zero_before=zero, positions=positions, zero_after=zero, observations=()))
        return replace(adjusted, block=block, validation=result.validation, drift_raw=result.drift_raw,
                       sig_drift=_safe_ratio(adjusted.average_magnitude_raw, vector_magnitude(result.drift_raw)))
    if path != "subtracted":
        raise ValueError("Unknown holder decision")

    # The rod never flips. Every position mapping multiplies only its Y and Z
    # outputs by direction, so the same transform applies to the Up rod mean.
    x, y, z = block.holder_moment_emu
    holder = (x, y, z) if block.is_up else (x, -y, -z)
    moment = tuple(v - h for v, h in zip(result.moment_emu, holder))
    if not all(map(math.isfinite, moment)) or not math.hypot(*holder):
        raise ValueError("Invalid specimen or holder moment")
    # Express the same translation in the rotated frame for raw statistics.
    # Instrument readings (including fixed XY) remain untouched.
    gains = tuple(c * block.range_factor for c in block.axis_calibration)
    if not all(gains):
        raise ValueError("Moment subtraction requires nonzero specimen gains")
    offset = tuple(h / g for h, g in zip(holder, gains))
    frame = tuple(tuple(v - h for v, h in zip(row, offset)) for row in result.holder_frame_raw)
    mean = tuple(v / g for v, g in zip(moment, gains))
    signal = vector_magnitude(mean)
    return replace(result, moment_emu=moment, mean_raw=mean, holder_frame_raw=frame,
                   holder_average_raw=offset, average_magnitude_raw=signal,
                   fischer_sd_deg=_fischer_sd_deg(frame),
                   sig_holder=math.hypot(*moment) / math.hypot(*holder),
                   sig_drift=_safe_ratio(signal, vector_magnitude(result.drift_raw)),
                   sig_induced=_safe_ratio(signal, vector_magnitude(result.induced_raw)))
