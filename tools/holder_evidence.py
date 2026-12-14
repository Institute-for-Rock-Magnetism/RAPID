"""Summarize archived VB6 .UP blocks and draw the holder evidence figures.

Usage: python -I tools/holder_evidence.py DATASET docs [--since 2026-01-01]
The second directory receives data/ and site/images/holder/. No station imports.
"""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime
import json
import math
from pathlib import Path
from xml.sax.saxutils import escape

import numpy as np

EXAMPLE = "Iron_Formation/JP1-/TT 687.UP"
WEAK_FILE = "Iron_Formation/JP1-/TT 685.UP"
H_TIMES = ("2026-12-08 14:45:57", "2026-12-08 14:50:05")
WEAK_TIMES = ("2026-12-08 11:15:44", "2026-12-08 11:18:21")
NAMES = ("fixed", "reverse", "twofold", "z_range")
STRONG_XY = .01


def files(root, since, available_before):
    cutoff = datetime.combine(since, datetime.min.time()).timestamp()
    for path in sorted(root.rglob("*.[uU][pP]")):
        info = path.stat()
        if available_before is not None:
            # Windows creation time lets repeated passes use the same arrivals during a sync.
            if not hasattr(info, "st_birthtime"):
                raise ValueError("--available-before requires file creation times")
            if info.st_birthtime >= available_before.timestamp():
                continue
        if info.st_mtime >= cutoff and path.is_file():
            yield path


ROW_ORDER = (("Z", 1), ("Z", 2), *((t, i) for t in "SH" for i in range(1, 5)))
WEIGHTS = np.arange(1, 5)[:, None] / 5


@dataclass
class Block:
    sample: str
    direction: str
    time: datetime | None
    rows: np.ndarray

    @property
    def holder(self):
        return self.rows[6:]

    @property
    def adjusted(self):
        return self.rows[2:6] - ((1 - WEIGHTS) * self.rows[0] + WEIGHTS * self.rows[1])


def parse_blocks(lines, counts):
    """Keep complete VB6 blocks. Resynchronize on Z1, even for repeated sample names."""
    rows = []
    identity = time = None
    for line in lines:
        if not line.strip() or line.startswith("Sample|Direction|"):
            continue
        try:
            sample, direction, total, kind, number, pos, xyz, *stamp = line.strip().split("|")
            key = sample, direction, int(total), int(number)
            role = kind, int(pos)
            if role == ("Z", 1):
                if rows:
                    counts["discarded_rows"] += len(rows)
                    rows.clear()
                identity = key
                time = datetime.fromisoformat(stamp[0]) if stamp and stamp[0] else None
                if time and time.tzinfo:
                    raise ValueError
            if (not sample.strip() or direction not in ("U", "D") or not 1 <= key[3] <= key[2]
                    or len(stamp) > 1 or role != ROW_ORDER[len(rows)] or key != identity):
                raise ValueError
            vector = tuple(map(float, xyz.split(",")))
            if len(vector) != 3 or not all(map(math.isfinite, vector)):
                raise ValueError
            rows.append(vector)
        except ValueError:
            counts["discarded_rows"] += len(rows) + 1
            rows.clear()
            continue
        if len(rows) == len(ROW_ORDER):
            yield Block(sample, direction, time, np.array(rows))
            rows.clear()
    counts["discarded_rows"] += len(rows)


def modes(vectors):
    """Return complex XY coefficients for 0, +1, -1 and 2, in reading order."""
    a, b, c, d = np.moveaxis(vectors[..., 0] + 1j * vectors[..., 1], -1, 0)
    return ((a + b + c + d) / 4, (a - c - 1j * (b - d)) / 4,
            (a - c + 1j * (b - d)) / 4, (a - b + c - d) / 4)


def read_archive(root, since, available_before=None):
    counts = Counter(discarded_rows=0, undated_or_earlier=0)
    blocks = []
    examples = {}
    for path in files(root, since, available_before):
        counts["files"] += 1
        relative = path.relative_to(root).as_posix()
        with path.open(encoding="latin1") as stream:
            for block in parse_blocks(stream, counts):
                counts["blocks"] += 1
                if block.time is None or block.time.date() < since:
                    counts["undated_or_earlier"] += 1
                    continue
                blocks.append(block)
                stamp = str(block.time)
                if ((relative == EXAMPLE and stamp in H_TIMES and block.direction == "U")
                        or (relative == WEAK_FILE and stamp in WEAK_TIMES and block.direction == "D")):
                    examples[stamp] = block
    return blocks, examples, counts


def norm(v):
    return np.linalg.norm(v, axis=-1)


def quantiles(values):
    return np.percentile(values, [10, 25, 50, 75, 90]).tolist() if len(values) else []


def ratios(vectors):
    fixed, forward, reverse, two = np.abs(modes(vectors))
    z_range = np.ptp(vectors[..., 2], axis=-1)
    valid = forward > 0
    return {name: quantiles(part[valid] / forward[valid])
            for name, part in zip(NAMES, (fixed, reverse, two, z_range))}


def moment(vectors, direction):
    """Raw mean in the orientation used by reduce_bracketed_measurement."""
    turn = modes(vectors)[1]
    sign = 1 if direction == "U" else -1
    return np.array([turn.real, -sign * turn.imag, sign * vectors[:, 2].mean()])


def compare(block):
    """Illustration only. Assume equal gains and ranges. No holder scatter is saved."""
    before, after = block.rows[:2]
    h = moment(block.holder, block.direction)
    old = moment(block.adjusted - block.holder, block.direction)
    drift = norm(after - before)
    above = norm(h) > drift
    if above:
        new = moment(block.adjusted, block.direction) - h
    else:
        new = moment(block.rows[2:6] - (before + after) / 2, block.direction)
    angle = math.degrees(math.atan2(norm(np.cross(old, new)), old @ new))
    return dict(sample=block.sample, timestamp=str(block.time), direction=block.direction,
                holder_norm=norm(h), drift=drift, above_drift=bool(above),
                vb6=old.tolist(), proxy=new.tolist(), separation_deg=angle)


def summarize(blocks, examples, counts):
    # A combined U/D export can repeat an earlier U block under a later timestamp.
    # Keep all archived blocks for the drift distribution, each installed H only once.
    unique = {}
    for block in sorted(blocks, key=lambda b: b.time):
        unique.setdefault(tuple(block.holder.flat), block)
    installed = list(unique.values())
    times = [b.time for b in installed]
    h = np.stack([b.holder for b in installed])
    sizes = norm(h).mean(axis=1)
    delta = norm(np.diff(h, axis=0)).mean(axis=1)
    near = np.array([0 < (b - a).total_seconds() < 10800 for a, b in zip(times, times[1:])],
                    dtype=bool)
    pairs = near & (sizes[:-1] > 0)
    drift = norm(np.array([b.rows[1] - b.rows[0] for b in blocks]))
    adjusted = np.stack([b.adjusted for b in blocks])
    _, plus, minus, _ = np.abs(modes(adjusted))
    # Symmetric selection: the threshold cannot determine which winding wins.
    strong = np.maximum(plus, minus) >= STRONG_XY
    counts.update(analyzed_blocks=len(blocks), holders=len(h), close_pairs=int(near.sum()),
                  strong_blocks=int(strong.sum()), plus_dominant=int((plus[strong] > minus[strong]).sum()))
    result = dict(counts=dict(counts), units="raw SQUID units", percentiles=[10, 25, 50, 75, 90],
                  first_use=str(times[0]), last_first_use=str(times[-1]),
                  holder_size=quantiles(sizes), change_under_3h=quantiles(delta[near]),
                  change_over_previous_size=quantiles(delta[pairs] / sizes[:-1][pairs]),
                  zero_drift=quantiles(drift), strong_xy_cutoff=STRONG_XY,
                  holder_ratios=ratios(h), strong_ratios=ratios(adjusted[strong]))
    if all(t in examples for t in H_TIMES):
        result["jp1_holders"] = [
            dict(file=EXAMPLE, timestamp=t, positions=examples[t].holder.tolist(),
                 xy_amplitudes_0_plus_minus_2=np.abs(modes(examples[t].holder)).tolist())
            for t in H_TIMES]
    if all(t in examples for t in WEAK_TIMES):
        result["weak_examples"] = [dict(file=WEAK_FILE, **compare(examples[t])) for t in WEAK_TIMES]
    return result, (times, sizes, delta, near)


UNITS = "raw SQUID units (×10⁻³)"
STYLE = """
svg { color: #1A1A1A; font-family: Arial, sans-serif; }
text { fill: currentColor; }
.paper { fill: #FFFFFF; }
.muted { color: #555; }
.accent { color: #7B1628; }
.second { color: #2E7D32; }
.gold { color: #FFCD34; }
.grid { color: #555; opacity: .22; }
@media (prefers-color-scheme: dark) {
  svg { color: #F5F0E8; }
  .paper { fill: #1A1A1A; }
  .muted, .grid { color: #EBE4D4; }
  .accent { color: #FFE07A; }
  .second { color: #E8F5E9; }
}
"""


class Chart:
    def __init__(self, height, title, subtitle):
        self.parts = [
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 720 {height}" '
            f'width="720" height="{height}" role="img">',
            f'<title>{escape(title)}</title><desc>{escape(subtitle)}</desc>',
            f'<style>{STYLE}</style><rect class="paper" width="100%" height="100%"/>',
        ]
        self.label(24, 33, title, 21, bold=True)
        self.label(24, 57, subtitle, 15, "muted")

    def label(self, x, y, text, size=15, color="", anchor="start", bold=False):
        self.parts.append(f'<text x="{x:.2f}" y="{y:.2f}" class="{color}" '
                          f'font-size="{size}" font-weight="{700 if bold else 400}" '
                          f'text-anchor="{anchor}">{escape(str(text))}</text>')

    def line(self, x, y, end_x, end_y, color="grid", width=1, dashed=False):
        dash = ' stroke-dasharray="6 4"' if dashed else ''
        self.parts.append(f'<path d="M{x:.2f} {y:.2f}L{end_x:.2f} {end_y:.2f}" '
                          f'class="{color}" stroke="currentColor" stroke-width="{width}"{dash}/>')

    def dot(self, x, y, color="accent", radius=5):
        self.parts.append(f'<circle cx="{x:.2f}" cy="{y:.2f}" r="{radius}" '
                          f'class="{color}" fill="currentColor"/>')

    def rect(self, x, y, w, h, color, opacity=1):
        self.parts.append(f'<rect x="{x:.2f}" y="{y:.2f}" width="{w:.2f}" height="{h:.2f}" '
                          f'class="{color}" opacity="{opacity}" fill="currentColor"/>')

    def svg(self):
        return "\n".join([*self.parts, "</svg>", ""])


def block_chart():
    c = Chart(320, "One measurement block", "Baseline interpolation in reading order  ·  schematic, one axis")
    for i, label in enumerate(("Z1", "0°", "90°", "180°", "270°", "Z2")):
        x = 65 + i * 118
        c.label(x, 96, label, 17, "accent", "middle", True)
        if i < 5:
            c.label(x + 59, 96, "→", 20, "muted", "middle")
        c.line(x, 111, x, 232)
        if 0 < i < 5:
            c.line(x, 125 + 18 * i, x, 215, "second", 3)
            c.label(x, 253, f"{1 - i / 5:.1f}δ", 16, "second", "middle", True)
    c.line(65, 215, 655, 215, "muted", 2, True)
    c.line(65, 125, 655, 215, "accent", 2)
    for i in range(6):
        c.dot(65 + i * 118, 125 + 18 * i)
    c.label(65, 253, "δ", 16, "second", "middle", True)
    c.label(655, 253, "0", 16, "second", "middle", True)
    c.label(24, 284, "Solid line   (1 − i/5) Z1 + (i/5) Z2", 15, "accent", bold=True)
    c.label(382, 284, "Dashed line   assumed true baseline", 15, "muted")
    c.label(24, 307, "If Z1 reads high by δ, subtraction leaves −0.8δ, −0.6δ, −0.4δ and −0.2δ.")
    return c


def anatomy(records):
    first, second = records
    c = Chart(534, "Anatomy of one holder   ·   JP1", "8 Dec 2026   /   14:45:57     •     " + UNITS)
    c.label(24, 92, "Instrument XY", 16, bold=True)
    c.label(324, 92, "XY amplitude", 16, bold=True)
    c.line(147, 109, 147, 291, "muted")
    c.line(40, 200, 253, 200, "muted")
    c.label(260, 205, "X")
    c.label(157, 121, "Y")
    positions = np.array(first["positions"]) * 1000
    for i, (x, y, _) in enumerate(positions):
        end_x, end_y = 147 + x * 59, 200 - y * 59
        angle = math.atan2(-y, x)
        c.line(147, 200, end_x, end_y, "accent", 2.5)
        for a in (angle + .45, angle - .45):
            c.line(end_x, end_y, end_x - 10 * math.cos(a), end_y - 10 * math.sin(a), "accent", 2.5)
        c.label(end_x + (-15, 15, -13, -15)[i], end_y + (9, 12, -3, -4)[i],
                i + 1, 16, "accent", "middle", True)
    c.line(200, 274, 259, 274, "muted", 2)
    c.label(230, 266, "1.0", 14, "muted", "middle")
    labels = ["c₀    Fixed", "c₊₁  With rod", "c₋₁  Reverse", "c₂    Two-fold"]
    for i, amp in enumerate(first["xy_amplitudes_0_plus_minus_2"]):
        y = 130 + i * 44
        color = "accent" if i == 1 else "muted"
        c.label(324, y + 5, labels[i], 16, color, bold=i == 1)
        c.rect(454, y - 9, amp * 157000, 18, color)
        c.label(691, y + 5, f"{amp * 1000:.3f}", 16, color, "end", True)
    c.line(24, 304, 696, 304)
    c.label(24, 333, "Z by position", 16, bold=True)
    c.rect(185, 321, 14, 14, "accent")
    c.label(207, 333, "14:45:57")
    c.dot(316, 328, "second")
    c.label(328, 333, "14:50:05")
    c.line(439, 328, 471, 328, "", 2, True)
    c.label(481, 333, "−2.8 × (1 − i/5)")
    for z in (0, -1, -2):
        y = 371 - 52 * z
        c.line(67, y, 683, y, "muted" if z == 0 else "grid")
        c.label(54, y + 5, z, anchor="end")
    for i, z in enumerate(positions[:, 2]):
        x = 150 + 150 * i
        c.rect(x - 28, 371, 56, -z * 52, "accent", .62)
        c.dot(x, 371 - second["positions"][i][2] * 52000, "second")
        c.label(x, 518, f"Pos. {i + 1}", anchor="middle")
    c.line(150, 371 + 52 * 2.24, 600, 371 + 52 * .56, "", 2.5, True)
    return c


def timeline(result, data):
    times, sizes, delta, near = data
    drift = np.array(result["zero_drift"]) * 1000
    c = Chart(504, "How much did the holder change?", UNITS + "   ·   log scale   ·   first archived use")
    c.rect(24, 76, 28, 15, "gold", .35)
    c.label(61, 89, "Middle 50% of block drifts")
    c.line(307, 83, 337, 83, "", 2, True)
    c.label(349, 89, f"Median drift   {drift[2]:.2f}")
    start = datetime(times[0].year, 1, 1)
    end = datetime(times[-1].year + 1, 1, 1)
    months = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
    years = end.year - start.year

    def x(t):
        return 76 + 609 * ((t - start) / (end - start))

    series = [(times, sizes, "Holder size", "accent"),
              (np.array(times[1:])[near], delta[near], "Change since previous record (<3 h)", "second")]
    for j, (dates, values, label, color) in enumerate(series):
        top = 139 + 185 * j
        c.label(24, top - 15, f"{label}   ·   n = {len(values):,}", 16, color, bold=True)
        if len(values):
            c.label(685, top - 15, f"Median   {np.median(values) * 1000:.2f}", 15, color, "end", True)

        def y(value):
            return top + 23 * (4 - math.log10(max(value, .01)))

        c.rect(76, y(drift[3]), 609, y(drift[1]) - y(drift[3]), "gold", .28)
        for tick in (.01, .1, 1, 10, 100, 1000, 10000):
            c.line(76, y(tick), 685, y(tick))
            c.label(65, y(tick) + 5, f"{tick:g}", 14, "muted", "end")
        for i in range(6):
            year, month = divmod(i * 2 * years, 12)
            t = datetime(start.year + year, month + 1, 1)
            c.line(x(t), top, x(t), top + 138)
            if j:
                c.label(x(t), 488, f"{months[month]} {t.year % 100:02}", 14, "muted", "middle")
        c.line(76, y(drift[2]), 685, y(drift[2]), "", 1.5, True)
        dots = "".join(f"M{x(t):.1f} {y(v * 1000):.1f}h.01" for t, v in zip(dates, values) if v > 0)
        c.parts.append(f'<path d="{dots}" class="{color}" stroke="currentColor" '
                       'opacity=".75" stroke-width="4" stroke-linecap="round"/>')
    return c


def distributions(result):
    c = Chart(386, "Which signals turn with the rod?",
              "Ratio to |c₊₁|   ·   dimensionless, log scale   ·   1 means equal amplitude")
    def x(value):
        return 205 + 105 * (3 + math.log10(value))

    for tick in (.001, .01, .1, 1, 10):
        c.line(x(tick), 80, x(tick), 324, "muted" if tick == 1 else "grid")
        c.label(x(tick), 344, tick, 14, "muted", "middle")
    c.label(698, 84, "Median", 14, "muted", "end")
    for i, (name, label) in enumerate(zip(NAMES[1:], ["Reverse", "Two-fold", "Z range"])):
        top = 106 + i * 86
        c.label(22, top + 20, label, 16, bold=True)
        for j, (key, group, color) in enumerate([("strong_ratios", "Strong", "second"),
                                                ("holder_ratios", "Holder", "accent")]):
            values = result[key][name]
            if not values or values[0] <= 0:
                continue
            lo, q1, med, q3, hi = map(x, values)
            y = top + 30 * j
            c.label(119, y + 5, group, 15, color)
            c.line(lo, y, hi, y, color, 2)
            c.rect(q1, y - 8, q3 - q1, 16, color, .36)
            c.line(med, y - 10, med, y + 10, color, 4)
            c.label(698, y + 5, f"{values[2]:.4f}", 15, color, "end", True)
    c.label(24, 373, "Lines span the 10th–90th percentiles. Boxes show the middle 50%. Ticks mark medians.", 15)
    return c


def weak_chart(examples):
    c = Chart(402, "Two weak Down blocks   ·   JP1", "8 Dec 2026   /   TT 685   ·   raw orientation components   ·   " + UNITS)
    c.dot(30, 88)
    c.label(45, 93, "VB6")
    c.rect(118, 82, 12, 12, "second")
    c.label(141, 93, "Drift rule using specimen zeros as a proxy")
    for v in (-2, -1.5, -1, -.5, 0, .5, 1):
        x = 497 + 180 * v
        c.line(x, 131, x, 356, "muted" if not v else "grid")
        c.label(x, 380, f"{v:g}", anchor="middle")
    for i, record in enumerate(examples):
        top = 126 + 126 * i
        c.label(24, top, record["sample"], 16, bold=True)
        c.label(695, top, f'{record["separation_deg"]:.1f}° apart', 16, anchor="end", bold=True)
        for j, (axis, old, new) in enumerate(zip("XYZ", record["vb6"], record["proxy"])):
            y = top + 27 + 30 * j
            c.label(67, y + 5, axis, 16, "muted")
            a, b = 497 + 180000 * old, 497 + 180000 * new
            c.line(a, y, b, y, "muted", 2)
            c.dot(a, y, "accent", 6)
            c.rect(b - 6, y - 6, 12, 12, "second")
    return c


def rounded(value):
    if isinstance(value, dict):
        return {key: rounded(v) for key, v in value.items()}
    if isinstance(value, list):
        return [rounded(v) for v in value]
    if isinstance(value, float):
        return float(f"{value:.10g}")
    return value


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--since", type=date.fromisoformat, default=date(2026, 1, 1))
    parser.add_argument("--available-before", type=datetime.fromisoformat,
                        help="optional local file creation cutoff (ISO datetime) during active sync")
    args = parser.parse_args()
    root = args.root.resolve(strict=True)
    out = args.output.resolve()
    images = out / "site/images/holder"
    summary = out / "data/holder_evidence.json"
    if any(p.resolve().is_relative_to(root) for p in (out, images, summary)):
        parser.error("output must be outside the archive")
    blocks, examples, counts = read_archive(root, args.since, args.available_before)
    if not blocks:
        parser.error("no dated blocks in the requested interval")
    result, data = summarize(blocks, examples, counts)
    result["since"] = args.since.isoformat()
    if args.available_before:
        result["available_before_local"] = args.available_before.isoformat()
    charts = {"block": block_chart(), "repeatability": timeline(result, data),
              "modes": distributions(result)}
    if "jp1_holders" in result:
        charts["anatomy"] = anatomy(result["jp1_holders"])
    if "weak_examples" in result:
        charts["weak"] = weak_chart(result["weak_examples"])
    if any((images / f"{name}.svg").resolve().is_relative_to(root) for name in charts):
        parser.error("figure path points into the archive")
    images.mkdir(parents=True, exist_ok=True)
    summary.parent.mkdir(parents=True, exist_ok=True)
    for name, chart in charts.items():
        (images / f"{name}.svg").write_bytes(chart.svg().encode("utf-8"))
    payload = json.dumps(rounded(result), indent=2, sort_keys=True, allow_nan=False)
    summary.write_bytes((payload + "\n").encode("utf-8"))
    print(dict(counts))


if __name__ == "__main__":
    main()
