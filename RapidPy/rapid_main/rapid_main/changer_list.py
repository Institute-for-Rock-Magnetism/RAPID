"""VB6's changer list edits on plain queue rows, without the faults of ``frmChanger``.

VB6 kept one sample per cup in an array. Its "Delete without Gap" never emptied the last cup, so
the last sample stayed listed twice, and adding a file again listed its samples twice as well.
Every function here returns new rows in which a sample has one cup and a cup has one sample.
"""
from __future__ import annotations

import os
import re

SPAN = 10  # VB6's "Delete next 9 samples": the chosen cup and the nine after it


def cup_number(position: str) -> int | None:
    match = re.search(r"\d+", str(position or ""))
    return int(match[0]) if match and int(match[0]) >= 1 else None


def row_cup(row: dict) -> int | None:
    return cup_number(row.get("position", ""))


def sample_key(source_file: str, sample_set: str, name: str) -> tuple[str, str]:
    """Identify a sample by its file, or by its set when it was typed in."""
    source = os.path.normcase(os.path.normpath(source_file)) if source_file else f"set:{sample_set or 'SampleSet'}"
    return source, name


def row_key(row: dict) -> tuple[str, str]:
    return sample_key(row.get("source_file", ""), row.get("sample_set", ""), row.get("sample_name", ""))


def tray_cups(geometry) -> list[int]:
    return [cup for cup in range(geometry.slot_min, geometry.slot_max + 1) if not geometry.is_empty(cup)]


def cups_from(geometry, first: int, *, ascending: bool, skip=()) -> list[int]:
    """Cups in load order from ``first``. A chain goes round once; a tray ends at its edge."""
    cups = tray_cups(geometry)
    if not ascending:
        cups.reverse()
    ahead = [cup for cup in cups if (cup >= first if ascending else cup <= first)]
    if not geometry.use_xy_table:
        ahead += [cup for cup in cups if cup not in set(ahead)]
    return [cup for cup in ahead if cup not in skip]


def without_cups(rows, cups) -> list[dict]:
    cups = set(cups)
    return [dict(row) for row in rows if row_cup(row) not in cups]


def without_samples(rows, keys) -> list[dict]:
    keys = set(keys)
    return [dict(row) for row in rows if row_key(row) not in keys]


def next_ten(cup: int) -> range:
    return range(cup, cup + SPAN)


def close_gap(rows, geometry, cup: int, *, ascending: bool) -> list[dict]:
    """Empty ``cup`` and move every later sample one cup towards it, stepping over the open hole."""
    order = tray_cups(geometry)
    if not ascending:
        order.reverse()
    place = order.index(cup)
    target = {later: order[index] for index, later in enumerate(order[place + 1:], start=place)}
    kept = without_cups(rows, (cup,))
    for row in kept:
        if row_cup(row) in target:
            row["position"] = f"A{target[row_cup(row)]}"
    return kept


def close_gaps(rows, geometry, cups, *, ascending: bool) -> list[dict]:
    """Close several gaps, the last in load order first, so the other cups keep their numbers."""
    for cup in sorted(cups, reverse=ascending):
        rows = close_gap(rows, geometry, cup, ascending=ascending)
    return rows


def put(rows, row: dict) -> list[dict]:
    """Give ``row`` its cup, replacing what was there and leaving any cup it had before."""
    kept = without_samples(without_cups(rows, (row_cup(row),)), (row_key(row),))
    return sorted([*kept, dict(row)], key=lambda item: row_cup(item) or 10 ** 9)


def settings_fields(treatment: str, *, do_up: bool, do_both: bool, avg_steps: int) -> dict[str, str]:
    return {"treatment": treatment, "orientation": "Up" if do_up else "Down",
            "both_sides": "Yes" if do_both else "No", "avg_steps": str(avg_steps)}


def same_settings(row: dict, fields: dict[str, str]) -> bool:
    defaults = {"treatment": "NRM", "orientation": "Up", "both_sides": "No", "avg_steps": "1"}
    return all((row.get(name) or default) == fields[name] for name, default in defaults.items())
