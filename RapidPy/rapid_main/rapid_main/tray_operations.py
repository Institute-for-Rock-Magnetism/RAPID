"""Plan tray edits and saved-CSD reruns without moving the changer."""

from dataclasses import replace
from datetime import datetime
import math
from pathlib import Path

from .io.specimen_reader import read_specimen
from .specimen_paths import contained_path, record_name, specimen_run_directory


def shift_assignments(samples, geometry, first_slot, last_slot, offset):
    ordered = [slot for slot in range(geometry.slot_min, geometry.slot_max + 1) if not geometry.is_empty(slot)]
    positions = {slot: index for index, slot in enumerate(ordered)}
    if first_slot > last_slot or first_slot not in positions or last_slot not in positions:
        raise ValueError("The shift requires an ordered interval of specimen slots.")
    samples = list(samples)
    stationary = {item.hole for item in samples if not first_slot <= item.hole <= last_slot}
    shifted = []
    for sample in samples:
        if sample.hole not in positions:
            raise ValueError("An existing specimen is assigned outside the accepted tray.")
        if first_slot <= sample.hole <= last_slot:
            target = positions[sample.hole] + offset
            if not 0 <= target < len(ordered) or ordered[target] in stationary:
                raise ValueError("The shift would overwrite an assignment or extend beyond the tray.")
            sample = replace(sample, hole=ordered[target])
        shifted.append(sample)
    return shifted


def scan_saved_error_angles(samples, threshold, *, data_dir=None):
    """Select by the most recent saved specimen error angle, as in Sample.WriteData."""
    if not math.isfinite(threshold) or threshold < 0:
        raise ValueError("The rerun threshold must be finite and nonnegative.")
    selected, unreadable = [], []
    for sample in sorted(samples, key=lambda item: item.hole):
        try:
            index = Path(sample.source_file).resolve() if sample.source_file else None
            paths = []
            if data_dir is not None:
                run = specimen_run_directory(data_dir, sample.sample_name, index)
                paths.append(contained_path(run, record_name(run, sample.sample_name)))
            if index is not None:
                paths.append(contained_path(index.parent, sample.sample_name))
            paths = [candidate for candidate in paths if candidate.is_file()]
            if not paths:
                raise FileNotFoundError(sample.sample_name)
            # VB6 may have added to the sample's own file since RAPID last measured it.
            steps = max((read_specimen(path, validate_format=True)[1] for path in paths),
                        key=lambda found: found[-1].timestamp if found else datetime.min)
            if steps and math.isfinite(steps[-1].error_angle) and steps[-1].error_angle > threshold:
                selected.append(sample)
        except (OSError, ValueError) as exc:
            unreadable.append((sample.sample_name, str(exc)))
    return tuple(selected), tuple(unreadable)
