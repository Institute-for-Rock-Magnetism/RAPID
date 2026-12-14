"""Three-axis plot widget with Separate axes (default) and Overlay modes plus robust auto-scaling."""

from __future__ import annotations

import bisect
import math
from typing import TYPE_CHECKING, Callable, Sequence

from rapidpy_common.plots import pg
from PySide6 import QtCore, QtGui, QtWidgets

from . import dock_utils
from .designs.common import choose_ui_font

if TYPE_CHECKING:
    from .designs.umn_soft import UmnSoftPalette

PLOT_MODE_SEPARATE: str = "separate"
PLOT_MODE_OVERLAY: str = "overlay"
PLOT_MODES: tuple[str, str] = (PLOT_MODE_SEPARATE, PLOT_MODE_OVERLAY)
DEFAULT_PLOT_MODE: str = PLOT_MODE_SEPARATE

DEFAULT_Y_PADDING: float = 0.06
DEFAULT_X_PADDING: float = 0.02
MIN_FLAT_ABS_HALF_SPAN: float = 1e-9
MIN_FLAT_REL_HALF_SPAN: float = 0.01
SEPARATE_LEFT_AXIS_WIDTH: int = 78


def normalize_plot_mode(value: object, *, default: str = DEFAULT_PLOT_MODE) -> str:
    """Normalize a stored or user-supplied plot mode to 'separate' or 'overlay'."""
    if value is None:
        return default
    raw = str(value).strip().lower().replace("_", " ")
    if raw in {"separate", "separate axes", "split", "stacked"}:
        return PLOT_MODE_SEPARATE
    if raw in {"overlay", "combined", "single"}:
        return PLOT_MODE_OVERLAY
    return default


def load_plot_mode(
    settings_key: str,
    *,
    settings: QtCore.QSettings | None = None,
    default: str = DEFAULT_PLOT_MODE,
) -> str:
    """Read persisted plot mode from QSettings, falling back to ``default``."""
    store = settings if settings is not None else dock_utils.make_layout_settings()
    if not store.contains(settings_key):
        return default
    return normalize_plot_mode(store.value(settings_key), default=default)


def save_plot_mode(
    settings_key: str,
    mode: str,
    *,
    settings: QtCore.QSettings | None = None,
) -> str:
    """Persist ``mode`` ('separate' or 'overlay') to QSettings and sync."""
    resolved = normalize_plot_mode(mode)
    store = settings if settings is not None else dock_utils.make_layout_settings()
    store.setValue(settings_key, resolved)
    store.sync()
    return resolved


def compute_axis_bounds(
    values: Sequence[float],
    *,
    padding: float = DEFAULT_Y_PADDING,
    min_abs_half_span: float = MIN_FLAT_ABS_HALF_SPAN,
    flat_rel_half_span: float = MIN_FLAT_REL_HALF_SPAN,
) -> tuple[float, float] | None:
    """Compute finite, padded Y-axis bounds with a non-zero span guard for flat traces.

    NaN and +/-inf values are ignored. When all finite values are identical (or
    effectively flat within floating-point resolution), returns a symmetric span
    around the constant value of ``max(|value| * flat_rel_half_span, min_abs_half_span)``.
    """
    lo = math.inf
    hi = -math.inf
    found = False
    for raw in values:
        try:
            v = float(raw)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(v):
            continue
        found = True
        if v < lo:
            lo = v
        if v > hi:
            hi = v

    if not found:
        return None

    span = hi - lo
    scale_ref = max(1.0, abs(lo), abs(hi))
    if not math.isfinite(span) or span <= 1e-15 * scale_ref:
        center = 0.5 * (lo + hi)
        half = max(abs(center) * flat_rel_half_span, min_abs_half_span)
        return (center - half, center + half)

    pad = span * max(0.0, float(padding))
    return (lo - pad, hi + pad)


def compute_time_bounds(
    times: Sequence[float],
    *,
    padding: float = DEFAULT_X_PADDING,
) -> tuple[float, float] | None:
    """Compute finite X-axis (elapsed time) bounds with safe handling for single-point runs."""
    lo = math.inf
    hi = -math.inf
    found = False
    for raw in times:
        try:
            t = float(raw)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(t):
            continue
        found = True
        if t < lo:
            lo = t
        if t > hi:
            hi = t

    if not found:
        return None

    span = hi - lo
    if not math.isfinite(span) or span <= 1e-12:
        half = max(abs(lo) * 0.05, 0.5)
        return (lo - half, lo + half)

    pad = span * max(0.0, float(padding))
    return (lo - pad, hi + pad)


def _sanitize_samples(
    times: Sequence[float],
    xs: Sequence[float],
    ys: Sequence[float],
    zs: Sequence[float],
) -> tuple[list[float], list[float], list[float], list[float]]:
    """Drop non-finite timestamps and replace +/-inf Y values with NaN for safe plotting."""
    n = min(len(times), len(xs), len(ys), len(zs))
    out_t: list[float] = []
    out_x: list[float] = []
    out_y: list[float] = []
    out_z: list[float] = []
    for i in range(n):
        t = float(times[i])
        if not math.isfinite(t):
            continue
        x = float(xs[i])
        y = float(ys[i])
        z = float(zs[i])
        out_t.append(t)
        out_x.append(x if math.isfinite(x) else math.nan)
        out_y.append(y if math.isfinite(y) else math.nan)
        out_z.append(z if math.isfinite(z) else math.nan)
    return out_t, out_x, out_y, out_z


def _nearest_index(times: list[float], target: float) -> int:
    pos = bisect.bisect_left(times, target)
    if pos <= 0:
        return 0
    if pos >= len(times):
        return len(times) - 1
    before = pos - 1
    return before if (target - times[before]) <= (times[pos] - target) else pos


def _default_tooltip(t: float, x: float, y: float, z: float, unit_suffix: str) -> str:
    return (
        f"t = {t:.3f} s\n"
        f"X: {x:+.5g} {unit_suffix}\n"
        f"Y: {y:+.5g} {unit_suffix}\n"
        f"Z: {z:+.5g} {unit_suffix}"
    )


def _sync_mode_toggle_style(
    separate_btn: QtWidgets.QPushButton,
    overlay_btn: QtWidgets.QPushButton,
    mode: str,
) -> None:
    resolved = normalize_plot_mode(mode)
    separate_btn.setObjectName(
        "plotToggleActive" if resolved == PLOT_MODE_SEPARATE else "plotToggleInactive"
    )
    overlay_btn.setObjectName(
        "plotToggleActive" if resolved == PLOT_MODE_OVERLAY else "plotToggleInactive"
    )
    for btn in (separate_btn, overlay_btn):
        btn.style().unpolish(btn)
        btn.style().polish(btn)


class MultiAxisPlotWidget(QtWidgets.QWidget):
    """Switchable 3-axis plot panel supporting Separate axes (default) and Overlay modes.

    Features:
    - Separate axes: vertically stacked X, Y, Z plots sharing a linked X axis (time)
      with independent auto-scaling Y axes so a large step on one channel never squashes
      the others.
    - Overlay: single shared-Y plot with legend.
    - Continuous auto-scaling with 6% Y padding and flat-trace / NaN / inf guards.
    - Manual zoom/pan pauses auto-range and shows a header 'Auto' re-fit button;
      clicking 'Auto' or double-clicking any plot re-enables auto-range and re-fits.
    """

    mode_changed = QtCore.Signal(str)
    auto_range_changed = QtCore.Signal(bool)

    def __init__(
        self,
        palette: "UmnSoftPalette",
        *,
        overlay_plot: pg.PlotWidget | None = None,
        overlay_curves: tuple[pg.PlotDataItem, pg.PlotDataItem, pg.PlotDataItem] | None = None,
        overlay_abs_axis: pg.AxisItem | None = None,
        overlay_left_label: str = "Voltage (V)",
        unit_suffix: str = "V",
        settings_key: str | None = None,
        persist_mode: bool = True,
        settings: QtCore.QSettings | None = None,
        tooltip_formatter: Callable[[float, float, float, float, str], str] | None = None,
        handle_overlay_hover: bool = True,
        y_padding: float = DEFAULT_Y_PADDING,
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._palette = palette
        self._overlay_left_label = overlay_left_label
        self._unit_suffix = unit_suffix
        self._voltage_label = overlay_left_label
        self._settings_key = settings_key
        self._persist_mode = bool(persist_mode)
        self._settings = settings
        self._tooltip_formatter = tooltip_formatter or _default_tooltip
        self._handle_overlay_hover = bool(handle_overlay_hover)
        self._y_padding = float(y_padding)

        self._times: list[float] = []
        self._xs: list[float] = []
        self._ys: list[float] = []
        self._zs: list[float] = []

        self._applying_auto_range: bool = True
        self._auto_range_paused: bool = False
        self._overlay_abs_axis = overlay_abs_axis
        self._sep_abs_axis: pg.AxisItem | None = None

        initial_mode = DEFAULT_PLOT_MODE
        if self._persist_mode and self._settings_key:
            initial_mode = load_plot_mode(
                self._settings_key,
                settings=self._settings,
                default=DEFAULT_PLOT_MODE,
            )
        self._mode: str = initial_mode

        # ---------------- Header Controls (mounted by host in dock title / plot header) ----------------
        self.auto_btn = QtWidgets.QPushButton("Auto")
        self.auto_btn.setObjectName("autoRangeBtn")
        self.auto_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.auto_btn.setToolTip(
            "Auto-range is paused after manual zoom/pan. Click (or double-click any plot) to re-fit."
        )
        self.auto_btn.clicked.connect(self.reset_auto_range)
        self.auto_btn.setVisible(False)

        self.mode_toggle_frame = QtWidgets.QFrame()
        self.mode_toggle_frame.setObjectName("plotToggleFrame")
        toggle_lay = QtWidgets.QHBoxLayout(self.mode_toggle_frame)
        toggle_lay.setContentsMargins(2, 2, 2, 2)
        toggle_lay.setSpacing(2)

        self.separate_btn = QtWidgets.QPushButton("Separate axes", self.mode_toggle_frame)
        self.separate_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.separate_btn.setToolTip(
            "Stack X, Y, and Z on separate Y axes with a linked time axis"
        )
        self.overlay_btn = QtWidgets.QPushButton("Overlay", self.mode_toggle_frame)
        self.overlay_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.overlay_btn.setToolTip("Overlay X, Y, and Z on a single shared Y axis")

        toggle_lay.addWidget(self.separate_btn)
        toggle_lay.addWidget(self.overlay_btn)
        self.separate_btn.clicked.connect(lambda: self.set_mode(PLOT_MODE_SEPARATE))
        self.overlay_btn.clicked.connect(lambda: self.set_mode(PLOT_MODE_OVERLAY))

        # ---------------- Plot Stack ----------------
        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.stack = QtWidgets.QStackedWidget(self)
        outer.addWidget(self.stack, stretch=1)

        # Page 0: Separate axes (three vertically stacked plots with linked X)
        self.separate_page = QtWidgets.QWidget(self.stack)
        self.separate_page.setObjectName("scrollHost")
        sep_lay = QtWidgets.QVBoxLayout(self.separate_page)
        sep_lay.setContentsMargins(0, 0, 0, 0)
        sep_lay.setSpacing(2)

        if overlay_abs_axis is not None:
            self._sep_abs_axis = type(overlay_abs_axis)()
            # Mirror initial session start and forward future updates seamlessly.
            initial_epoch = getattr(overlay_abs_axis, "_session_start", 0.0)
            if initial_epoch:
                self._sep_abs_axis.set_session_start(initial_epoch)
            orig_set_start = overlay_abs_axis.set_session_start

            def _synced_set_start(epoch: float, _orig=orig_set_start, _sep=self._sep_abs_axis) -> None:
                _orig(epoch)
                _sep.set_session_start(epoch)

            overlay_abs_axis.set_session_start = _synced_set_start  # type: ignore[method-assign]
            self.plot_x = pg.PlotWidget(axisItems={"top": self._sep_abs_axis})
            self.plot_x.getPlotItem().showAxis("top")
        else:
            self.plot_x = pg.PlotWidget()
            self.plot_x.getPlotItem().hideAxis("top")

        self.plot_y = pg.PlotWidget()
        self.plot_y.getPlotItem().hideAxis("top")

        self.plot_z = pg.PlotWidget()
        self.plot_z.getPlotItem().hideAxis("top")

        self.plot_x.getPlotItem().setContentsMargins(4, 4, 12, 1)
        self.plot_y.getPlotItem().setContentsMargins(4, 1, 12, 1)
        self.plot_z.getPlotItem().setContentsMargins(4, 1, 12, 4)

        for p in (self.plot_x, self.plot_y, self.plot_z):
            p.setMinimumHeight(48)
            p.getPlotItem().hideButtons()

        self.plot_x.getAxis("bottom").setHeight(4)
        self.plot_y.getAxis("bottom").setHeight(4)

        cx, cy, cz = palette.trace_colors
        self.curve_x_sep = self.plot_x.plot([], [], pen=pg.mkPen(cx, width=2.3))
        self.curve_y_sep = self.plot_y.plot([], [], pen=pg.mkPen(cy, width=2.3))
        self.curve_z_sep = self.plot_z.plot([], [], pen=pg.mkPen(cz, width=2.3))

        # Link X axes across all three stacked plots.
        self.plot_y.setXLink(self.plot_x)
        self.plot_z.setXLink(self.plot_x)

        if self._sep_abs_axis is not None:
            sep_lay.addWidget(self.plot_x, stretch=11)
            sep_lay.addWidget(self.plot_y, stretch=10)
            sep_lay.addWidget(self.plot_z, stretch=13)
        else:
            sep_lay.addWidget(self.plot_x, stretch=10)
            sep_lay.addWidget(self.plot_y, stretch=10)
            sep_lay.addWidget(self.plot_z, stretch=14)
        self.stack.addWidget(self.separate_page)

        # Page 1: Overlay plot (single shared-Y plot)
        self.overlay_page = QtWidgets.QWidget(self.stack)
        self.overlay_page.setObjectName("scrollHost")
        ov_lay = QtWidgets.QVBoxLayout(self.overlay_page)
        ov_lay.setContentsMargins(0, 0, 0, 0)
        ov_lay.setSpacing(0)

        if overlay_plot is not None and overlay_curves is not None:
            self.plot_overlay = overlay_plot
            self.curve_x_overlay, self.curve_y_overlay, self.curve_z_overlay = overlay_curves
        else:
            self.plot_overlay = pg.PlotWidget()
            self.plot_overlay.getPlotItem().setContentsMargins(6, 6, 12, 6)
            self.plot_overlay.addLegend(
                offset=(-14, 10),
                horSpacing=16,
                verSpacing=-2,
                labelTextColor=palette.legend_text,
                labelTextSize="9.5pt",
                brush=pg.mkBrush(palette.legend_bg),
                pen=pg.mkPen(palette.legend_border, width=1),
            )
            self.curve_x_overlay = self.plot_overlay.plot([], [], pen=pg.mkPen(cx, width=2.3), name="X Axis")
            self.curve_y_overlay = self.plot_overlay.plot([], [], pen=pg.mkPen(cy, width=2.3), name="Y Axis")
            self.curve_z_overlay = self.plot_overlay.plot([], [], pen=pg.mkPen(cz, width=2.3), name="Z Axis")

        self.plot_overlay.getPlotItem().hideButtons()
        ov_lay.addWidget(self.plot_overlay, stretch=1)
        self.stack.addWidget(self.overlay_page)

        # Enable initial auto-range state before hooking ViewBox signals.
        self.plot_overlay.getViewBox().enableAutoRange(x=True, y=True)
        self.plot_x.getViewBox().enableAutoRange(x=True, y=True)
        self.plot_y.getViewBox().enableAutoRange(x=False, y=True)
        self.plot_z.getViewBox().enableAutoRange(x=False, y=True)

        # Connect manual zoom/pan detection & double-click re-fit on all plots.
        self._hover_proxies: list[pg.SignalProxy] = []
        for plot in self.all_plots:
            vb = plot.getViewBox()
            vb.sigRangeChangedManually.connect(self._on_manual_interaction)
            vb.sigStateChanged.connect(self._on_view_state_changed)
            plot.viewport().installEventFilter(self)

            if plot is not self.plot_overlay or self._handle_overlay_hover:
                proxy = pg.SignalProxy(
                    plot.scene().sigMouseMoved,
                    rateLimit=30,
                    slot=lambda evt, _p=plot: self._on_mouse_moved(_p, evt),
                )
                self._hover_proxies.append(proxy)

        self._applying_auto_range = False

        self.apply_palette(palette)
        self._apply_mode_ui(self._mode)

    @property
    def mode(self) -> str:
        return self._mode

    @property
    def separate_plots(self) -> tuple[pg.PlotWidget, pg.PlotWidget, pg.PlotWidget]:
        return (self.plot_x, self.plot_y, self.plot_z)

    @property
    def all_plots(self) -> tuple[pg.PlotWidget, ...]:
        return (self.plot_x, self.plot_y, self.plot_z, self.plot_overlay)

    @property
    def auto_range_paused(self) -> bool:
        return self._auto_range_paused

    @property
    def auto_range_enabled(self) -> bool:
        return not self._auto_range_paused

    def header_widgets(self) -> tuple[QtWidgets.QWidget, ...]:
        """Return compact controls (Auto re-fit button + mode toggle) for a plot header."""
        return (self.auto_btn, self.mode_toggle_frame)

    def _apply_mode_ui(self, mode: str) -> None:
        if mode == PLOT_MODE_SEPARATE:
            self.stack.setCurrentWidget(self.separate_page)
        else:
            self.stack.setCurrentWidget(self.overlay_page)
        _sync_mode_toggle_style(self.separate_btn, self.overlay_btn, mode)

    def set_mode(self, mode: str, *, persist: bool | None = None) -> str:
        """Switch between 'separate' and 'overlay', optionally persisting to QSettings."""
        resolved = normalize_plot_mode(mode)
        changed = resolved != self._mode
        self._mode = resolved
        self._apply_mode_ui(resolved)

        should_persist = self._persist_mode if persist is None else bool(persist)
        if should_persist and self._settings_key:
            save_plot_mode(self._settings_key, resolved, settings=self._settings)

        # Ensure the newly visible plot fits the data instead of staying stuck at a stale range.
        if changed or not self._auto_range_paused:
            self.reset_auto_range()
        if changed:
            self.mode_changed.emit(resolved)
        return resolved

    def set_unit(self, unit: str) -> None:
        """Update compact Y-axis labels for 'Volts' or 'Moment'."""
        if str(unit).strip().lower() == "moment":
            self._unit_suffix = "emu"
            self._overlay_left_label = "Moment (emu)"
        else:
            self._unit_suffix = "V"
            self._overlay_left_label = self._voltage_label
        self._apply_axis_labels()

    def _apply_axis_labels(self) -> None:
        p = self._palette
        bottom_style = {"font-size": "10.5pt", "color": p.axis_text}
        overlay_left_style = {"font-size": "11pt", "color": p.axis_text}

        for plot, axis_name, color in (
            (self.plot_x, "X", p.trace_x),
            (self.plot_y, "Y", p.trace_y),
            (self.plot_z, "Z", p.trace_z),
        ):
            sep_left_style = {
                "font-size": "9.5pt",
                "color": color,
                "font-weight": "bold",
            }
            plot.setLabel("left", f"{axis_name} ({self._unit_suffix})", **sep_left_style)

        self.plot_z.setLabel("bottom", "Elapsed Time (s)", **bottom_style)
        self.plot_overlay.setLabel("left", self._overlay_left_label, **overlay_left_style)
        self.plot_overlay.setLabel("bottom", "Elapsed Time (s)", **bottom_style)

    def apply_palette(self, palette: "UmnSoftPalette") -> None:
        """Apply UMN Soft light/dark palette to all separate and overlay plots."""
        self._palette = palette
        tick_font = choose_ui_font(8.5)
        top_tick_font = choose_ui_font(8.0)

        # Style the 3 stacked separate plots.
        for idx, (plot, curve, trace_color) in enumerate(
            (
                (self.plot_x, self.curve_x_sep, palette.trace_x),
                (self.plot_y, self.curve_y_sep, palette.trace_y),
                (self.plot_z, self.curve_z_sep, palette.trace_z),
            )
        ):
            plot.setBackground(palette.plot_bg)
            plot.showGrid(x=True, y=True, alpha=palette.grid_alpha)

            left_ax = plot.getAxis("left")
            left_ax.setPen(pg.mkPen(palette.axis_pen, width=1))
            left_ax.setTextPen(pg.mkPen(palette.axis_text))
            left_ax.setStyle(tickFont=tick_font, tickTextOffset=5, autoExpandTextSpace=False)
            left_ax.setWidth(SEPARATE_LEFT_AXIS_WIDTH)

            bottom_ax = plot.getAxis("bottom")
            bottom_ax.setPen(pg.mkPen(palette.axis_pen, width=1))
            bottom_ax.setTextPen(pg.mkPen(palette.axis_text))
            if idx < 2:
                bottom_ax.setStyle(showValues=False)
                bottom_ax.setHeight(4)
            else:
                bottom_ax.setStyle(showValues=True, tickFont=tick_font, tickTextOffset=5)

            if idx == 0 and self._sep_abs_axis is not None:
                top_ax = plot.getAxis("top")
                top_ax.setPen(pg.mkPen(palette.axis_pen, width=1))
                top_ax.setTextPen(pg.mkPen(palette.axis_text))
                top_ax.setStyle(tickFont=top_tick_font, autoExpandTextSpace=False)
                top_ax.picture = None
                top_ax.update()

            curve.setPen(pg.mkPen(trace_color, width=2.3))
            plot.update()

        # Style the overlay plot.
        self.plot_overlay.setBackground(palette.plot_bg)
        self.plot_overlay.showGrid(x=True, y=True, alpha=palette.grid_alpha)
        ov_axes = ("left", "bottom", "top") if self._overlay_abs_axis is not None else ("left", "bottom")
        for axis_name in ov_axes:
            ax = self.plot_overlay.getAxis(axis_name)
            ax.setPen(pg.mkPen(palette.axis_pen, width=1))
            ax.setTextPen(pg.mkPen(palette.axis_text))
            if axis_name == "top":
                ax.setStyle(tickFont=top_tick_font, autoExpandTextSpace=False)
                ax.picture = None
                ax.update()
            else:
                ax.setStyle(tickFont=tick_font, tickTextOffset=6)

        for curve, color in zip(
            (self.curve_x_overlay, self.curve_y_overlay, self.curve_z_overlay),
            palette.trace_colors,
        ):
            curve.setPen(pg.mkPen(color, width=2.3))

        legend = self.plot_overlay.getPlotItem().legend
        if legend is not None:
            legend.setBrush(pg.mkBrush(palette.legend_bg))
            legend.setPen(pg.mkPen(palette.legend_border, width=1))
            legend.setLabelTextColor(palette.legend_text)
            for sample_item, label_item in legend.items:
                label_item.setText(label_item.text, color=palette.legend_text, size="9.5pt")
                sample_item.update()
            legend.update()

        self._apply_axis_labels()
        _sync_mode_toggle_style(self.separate_btn, self.overlay_btn, self._mode)
        self.plot_overlay.update()

    def set_data(
        self,
        times: Sequence[float],
        xs: Sequence[float],
        ys: Sequence[float],
        zs: Sequence[float],
        *,
        reset_view: bool = False,
    ) -> None:
        """Update trace data on both Separate and Overlay plots and auto-scale if active."""
        clean_t, clean_x, clean_y, clean_z = _sanitize_samples(times, xs, ys, zs)
        self._times = clean_t
        self._xs = clean_x
        self._ys = clean_y
        self._zs = clean_z

        self._applying_auto_range = True
        try:
            self.curve_x_sep.setData(clean_t, clean_x)
            self.curve_y_sep.setData(clean_t, clean_y)
            self.curve_z_sep.setData(clean_t, clean_z)
            self.curve_x_overlay.setData(clean_t, clean_x)
            self.curve_y_overlay.setData(clean_t, clean_y)
            self.curve_z_overlay.setData(clean_t, clean_z)

            if reset_view:
                self._enable_viewbox_auto_flags()
                self._set_auto_range_paused(False)

            if not self._auto_range_paused:
                self._apply_auto_ranges_unlocked()
        finally:
            self._applying_auto_range = False

    def clear(self) -> None:
        """Clear all traces and re-enable auto-range for the next run or selection."""
        self.set_data([], [], [], [], reset_view=True)

    def _enable_viewbox_auto_flags(self) -> None:
        self.plot_overlay.getViewBox().enableAutoRange(x=True, y=True)
        self.plot_x.getViewBox().enableAutoRange(x=True, y=True)
        self.plot_y.getViewBox().enableAutoRange(x=False, y=True)
        self.plot_z.getViewBox().enableAutoRange(x=False, y=True)

    def _apply_auto_ranges_unlocked(self) -> None:
        x_bounds = compute_time_bounds(self._times)

        # Always keep the visible mode tightly fitted (and keep the inactive mode in sync
        # when finite data exists so switching never reveals stale ranges).
        for plot, values in (
            (self.plot_x, self._xs),
            (self.plot_y, self._ys),
            (self.plot_z, self._zs),
        ):
            vb = plot.getViewBox()
            y_bounds = compute_axis_bounds(values, padding=self._y_padding)
            kwargs: dict[str, object] = {"padding": 0.0, "disableAutoRange": False}
            if x_bounds is not None:
                kwargs["xRange"] = x_bounds
            if y_bounds is not None:
                kwargs["yRange"] = y_bounds
            if "xRange" in kwargs or "yRange" in kwargs:
                vb.setRange(**kwargs)
                vb._autoRangeNeedsUpdate = False

        ov_vb = self.plot_overlay.getViewBox()
        ov_y_bounds = compute_axis_bounds(
            (*self._xs, *self._ys, *self._zs),
            padding=self._y_padding,
        )
        ov_kwargs: dict[str, object] = {"padding": 0.0, "disableAutoRange": False}
        if x_bounds is not None:
            ov_kwargs["xRange"] = x_bounds
        if ov_y_bounds is not None:
            ov_kwargs["yRange"] = ov_y_bounds
        if "xRange" in ov_kwargs or "yRange" in ov_kwargs:
            ov_vb.setRange(**ov_kwargs)
            ov_vb._autoRangeNeedsUpdate = False

    def reset_auto_range(self) -> None:
        """Re-enable auto-range on all linked plots, hide the Auto button, and re-fit."""
        self._applying_auto_range = True
        try:
            self._enable_viewbox_auto_flags()
            self._set_auto_range_paused(False)
            self._apply_auto_ranges_unlocked()
        finally:
            self._applying_auto_range = False

    def _set_auto_range_paused(self, paused: bool) -> None:
        changed = self._auto_range_paused != paused
        self._auto_range_paused = paused
        self.auto_btn.setVisible(paused)
        if paused:
            prev_guard = self._applying_auto_range
            self._applying_auto_range = True
            try:
                for plot in self.all_plots:
                    vb = plot.getViewBox()
                    vb._autoRangeNeedsUpdate = False
                    vb.enableAutoRange(x=False, y=False)
            finally:
                self._applying_auto_range = prev_guard
        if changed:
            self.auto_range_changed.emit(not paused)

    def _on_manual_interaction(self, _mask: object = None) -> None:
        if self._applying_auto_range:
            return
        self._set_auto_range_paused(True)

    def _on_view_state_changed(self, vb: pg.ViewBox) -> None:
        if self._applying_auto_range:
            return
        auto_x, auto_y = vb.autoRangeEnabled()
        if self._mode == PLOT_MODE_SEPARATE:
            if vb is self.plot_x.getViewBox():
                if auto_x is False or auto_y is False:
                    self._set_auto_range_paused(True)
            elif vb is self.plot_y.getViewBox() or vb is self.plot_z.getViewBox():
                if auto_y is False:
                    self._set_auto_range_paused(True)
        else:
            if vb is self.plot_overlay.getViewBox():
                if auto_x is False or auto_y is False:
                    self._set_auto_range_paused(True)

    def eventFilter(self, watched: QtCore.QObject, event: QtCore.QEvent) -> bool:  # noqa: N802
        if (
            event.type() == QtCore.QEvent.Type.MouseButtonDblClick
            and isinstance(event, QtGui.QMouseEvent)
            and event.button() == QtCore.Qt.MouseButton.LeftButton
        ):
            self.reset_auto_range()
            return True
        return super().eventFilter(watched, event)

    def _on_mouse_moved(self, plot: pg.PlotWidget, evt: tuple) -> None:
        if not plot.isVisible() or not self._times:
            return
        pos = evt[0]
        if not plot.sceneBoundingRect().contains(pos):
            QtWidgets.QToolTip.hideText()
            return
        vb = plot.getViewBox()
        mouse_pt = vb.mapSceneToView(pos)
        t_cursor = mouse_pt.x()
        idx = _nearest_index(self._times, t_cursor)
        vb_rect = vb.viewRect()
        if vb_rect.width() <= 0 or abs(self._times[idx] - t_cursor) > vb_rect.width() * 0.02:
            QtWidgets.QToolTip.hideText()
            return
        tip = self._tooltip_formatter(
            self._times[idx],
            self._xs[idx],
            self._ys[idx],
            self._zs[idx],
            self._unit_suffix,
        )
        global_pos = plot.mapToGlobal(plot.mapFromScene(pos))
        QtWidgets.QToolTip.showText(global_pos, tip, plot)


__all__ = [
    "DEFAULT_PLOT_MODE",
    "DEFAULT_X_PADDING",
    "DEFAULT_Y_PADDING",
    "MIN_FLAT_ABS_HALF_SPAN",
    "MIN_FLAT_REL_HALF_SPAN",
    "MultiAxisPlotWidget",
    "PLOT_MODES",
    "PLOT_MODE_OVERLAY",
    "PLOT_MODE_SEPARATE",
    "compute_axis_bounds",
    "compute_time_bounds",
    "load_plot_mode",
    "normalize_plot_mode",
    "save_plot_mode",
]
