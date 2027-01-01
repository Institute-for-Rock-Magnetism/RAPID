"""Plain run-log text for SQUID blocks that were repeated, kept or accepted with a jump. Display only."""
from .magnetometer import DEFAULT_MAX_CONTINUOUS_ZERO_DRIFT

#: A jump of at least this part of the moment is named at the end of the queue. It never causes a repeat.
LARGE_JUMP_FRACTION = 0.005


def jump_text(validation) -> str:
    """The axes whose zeros differ by more than the repeat limit, or the other reason for a rejection."""
    jumps = [f"{axis} jumped {size:.3f}" for axis, size in zip("XYZ", validation.deltas)
             if size > DEFAULT_MAX_CONTINUOUS_ZERO_DRIFT]
    return ", ".join(jumps) or validation.reason


def repeat_text(validation, attempt: int, attempts: int) -> str:
    """``attempt`` is the try that was rejected, from 1."""
    return f"SQUID block repeated (try {attempt + 1} of {attempts}), {jump_text(validation)}"


def accepted_jump(result) -> tuple[str, bool] | None:
    """Text for a strong block accepted despite a jump, and whether the jump is large for its moment."""
    validation, block = result.validation, result.block
    if not validation.valid or max(validation.deltas) <= DEFAULT_MAX_CONTINUOUS_ZERO_DRIFT:
        return None
    jump = max(abs(size * gain * block.range_factor) for size, gain in zip(validation.deltas, block.axis_calibration))
    part = jump / result.moment_magnitude_emu
    return f"{jump_text(validation)}, {100 * part:.2g}% of the moment", part >= LARGE_JUMP_FRACTION
