"""Fit the SQUID signal against height, and find the optimal measurement zone.

The SQUID Height Survey and the SQUID Rod Scan share this fit.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
import math

ZONE_LOSS_PERCENT = 1.   # the optimal zone keeps the signal within this much of the peak
FLAT_MISFIT_PERCENT = .5 # past this the top is not one simple peak, so the readings themselves set the zone
SMOOTH_MM = 6.           # half width of the smoothing used for such a top
MISFIT_PERCENT = 2.      # readings scattered further than this from the curve need a look


@dataclass(frozen=True)
class Peak:
    """The fitted curve. Heights are in mm above (+) or below (-) the set MeasPos."""
    offset_mm: float
    error_mm: float
    signal_emu: float
    loss_at_set_percent: float
    width_mm: float          # Gaussian standard deviation
    zone_low_mm: float
    zone_high_mm: float
    zone_cut: bool           # the zone may continue past the measured heights
    fit_low_mm: float
    fit_high_mm: float
    misfit_percent: float
    curve: tuple = ()        # (mm, emu) along a flat or double-humped top; empty for one simple peak

    @property
    def center_known(self):
        """False when the scan ended on a flat top: its middle can't be known without both edges."""
        return not (self.curve and self.zone_cut)

    def signal(self, offset_mm):
        if self.curve:
            import numpy as np
            return float(np.interp(offset_mm, *zip(*self.curve)))
        return self.signal_emu * math.exp(-.5 * ((offset_mm - self.offset_mm) / self.width_mm) ** 2)


def fit_peak(offsets, values):
    """Fit a Gaussian top through the readings above 80 % of the strongest.

    Returns the peak and where it lies: 'inside', 'deeper' or 'higher'. Offsets fall
    during the scan. The peak needs two readings beyond it on each side. The optimal zone
    is where the fitted signal stays within ZONE_LOSS_PERCENT of the peak, and it never
    extends past the heights that were measured.
    """
    import numpy as np
    x, y = np.asarray(offsets, float), np.asarray(values, float)
    if len(x) < 5:
        return None, 'incomplete'
    order = np.argsort(x)
    x, y = x[order], y[order]
    top = int(np.argmax(y))
    if y[top] <= 0:
        return None, 'incomplete'
    low = high = top
    while low > 0 and y[low - 1] >= .8 * y[top]:
        low -= 1
    while high < len(x) - 1 and y[high + 1] >= .8 * y[top]:
        high += 1
    while high - low < 4:
        if low > 0 and (high == len(x) - 1 or y[low - 1] >= y[high + 1]):
            low -= 1
        else:
            high += 1
    x_fit, y_fit = x[low:high + 1], y[low:high + 1]
    edge = 'deeper' if top <= 1 else 'higher'
    if np.any(y_fit <= 0):
        return None, 'incomplete'
    middle = x_fit.mean()
    design = np.column_stack(((x_fit - middle) ** 2, x_fit - middle, np.ones(len(x_fit))))
    weights = y_fit / y_fit.max()
    (a, b, c), _, rank, _ = np.linalg.lstsq(design * weights[:, None], np.log(y_fit) * weights, rcond=None)
    if rank < 3 or a >= 0:
        return None, edge if top <= 1 or top >= len(x) - 2 else 'incomplete'
    vertex = -b / (2 * a)
    peak_x = float(vertex + middle)
    if np.count_nonzero(x < peak_x) < 2:
        return None, 'deeper'
    if np.count_nonzero(x > peak_x) < 2:
        return None, 'higher'
    residual = (np.log(y_fit) - design @ (a, b, c)) * weights
    scatter = float(residual @ residual) / max(1, len(x_fit) - 3)
    covariance = scatter * np.linalg.inv((design * weights[:, None]).T @ (design * weights[:, None]))
    slope = np.array((b / (2 * a * a), -1 / (2 * a), 0.))
    error = math.sqrt(max(0., float(slope @ covariance @ slope)))
    signal = math.exp(c - b * b / (4 * a))
    if x_fit[0] <= 0 <= x_fit[-1]:
        at_set = math.exp(a * peak_x * peak_x)
    else:
        at_set = float(np.interp(0., x, y)) / signal
    half = math.sqrt(math.log(1 - ZONE_LOSS_PERCENT / 100) / a)
    misfit = y_fit - signal * np.exp(a * (x_fit - peak_x) ** 2)
    peak = Peak(offset_mm=peak_x, error_mm=error, signal_emu=signal,
                loss_at_set_percent=max(0., 100 * (1 - at_set)), width_mm=math.sqrt(-1 / (2 * a)),
                zone_low_mm=max(peak_x - half, float(x[0])), zone_high_mm=min(peak_x + half, float(x[-1])),
                zone_cut=bool(peak_x - half < x[0] or peak_x + half > x[-1]),
                fit_low_mm=float(x_fit[0]), fit_high_mm=float(x_fit[-1]),
                misfit_percent=100 * math.sqrt(float(np.mean(misfit ** 2))) / signal)
    # A scan that ended before the signal fell has not seen that edge, and a fitted curve would only guess it.
    unseen = max(y[0], y[-1]) >= (1 - ZONE_LOSS_PERCENT / 100) * max(y)
    return (follow_top(peak, x, y) if unseen or peak.misfit_percent > FLAT_MISFIT_PERCENT else peak), 'inside'


def follow_top(peak, x, y):
    """Take the zone from the readings when one simple peak does not describe them.

    A pickup coil pair gives a flat top, often with two low humps. Its center is the middle
    of the zone, because the strongest single reading can sit on either hump.
    """
    import numpy as np
    near = (x >= peak.fit_low_mm) & (x <= peak.fit_high_mm)
    if np.count_nonzero(near) < 9:
        return peak
    grid = np.linspace(peak.fit_low_mm, peak.fit_high_mm, 4 * round(peak.fit_high_mm - peak.fit_low_mm) + 1)

    def smooth(at):
        distance = np.abs(x - at)
        reach = max(SMOOTH_MM, 1.001 * np.sort(distance)[4])
        weight = np.clip(1 - (distance / reach) ** 3, 0, None) ** 1.5  # square root of the tricube weight
        design = np.column_stack((np.ones(len(x)), x - at, (x - at) ** 2))
        return float(np.linalg.lstsq(design * weight[:, None], y * weight, rcond=None)[0][0])

    line = np.array([smooth(at) for at in grid])
    top = int(np.argmax(line))
    inside = line >= (1 - ZONE_LOSS_PERCENT / 100) * line[top]
    low = high = top
    while low > 0 and inside[low - 1]:
        low -= 1
    while high < len(grid) - 1 and inside[high + 1]:
        high += 1
    at_set = float(np.interp(0., grid, line)) if grid[0] <= 0 <= grid[-1] else float(np.interp(0., x, y))
    scatter = y[near] - np.interp(x[near], grid, line)
    return replace(peak, offset_mm=float(grid[low] + grid[high]) / 2, signal_emu=float(line[top]),
                   error_mm=max(peak.error_mm, float(np.median(np.diff(x[near]))) / 2),
                   loss_at_set_percent=max(0., 100 * (1 - at_set / line[top])),
                   zone_low_mm=float(grid[low]), zone_high_mm=float(grid[high]),
                   zone_cut=bool(low == 0 and grid[0] <= x[0] or high == len(grid) - 1 and grid[-1] >= x[-1]),
                   misfit_percent=100 * math.sqrt(float(np.mean(scatter ** 2))) / float(line[top]),
                   curve=tuple((float(a), float(b)) for a, b in zip(grid, line)))


def height_text(mm):
    return ('at the set position' if abs(mm) < .05
            else f'{abs(mm):.1f} mm {"above" if mm > 0 else "below"} the set position')


def zone_lines(peak, meas_pos, counts_per_mm):
    """The optimal zone in plain words, with the MeasPos values it covers."""
    low, high = (round(meas_pos + mm * counts_per_mm) for mm in (peak.zone_low_mm, peak.zone_high_mm))
    lines = [f'Optimal measurement zone: the flat peak is {peak.zone_high_mm - peak.zone_low_mm:.1f} mm long, from '
             f'{peak.zone_low_mm:+.1f} to {peak.zone_high_mm:+.1f} mm from the set position (+ above). The signal there '
             f'stays within {ZONE_LOSS_PERCENT:g} % of the peak. In MeasPos counts, {low:,d} to {high:,d}.']
    if peak.zone_cut:
        lines[0] = lines[0].replace(' mm long,', ' mm long or more,')
        lines.append('The zone may continue past the heights measured here.')
    if peak.misfit_percent > MISFIT_PERCENT:
        lines.append(f'The readings scatter {peak.misfit_percent:.1f} % around the fitted curve. '
                     'Check the plot before you rely on the zone.')
    return lines
