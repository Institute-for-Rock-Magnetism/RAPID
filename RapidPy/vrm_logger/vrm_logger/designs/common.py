from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Callable

from rapidpy_common.plots import pg
from PySide6 import QtCore, QtGui, QtWidgets

if TYPE_CHECKING:
    from ..app import MainWindow


@dataclass
class DesignHooks:
    """Optional visual callbacks invoked by MainWindow during state transitions."""

    plot_label_style: dict[str, str] = field(
        default_factory=lambda: {"font-size": "11pt", "color": "#4A413E"}
    )
    on_sample: Callable[[float, float, float, float, str], None] | None = None
    on_baseline_updated: Callable[[tuple[float, float, float] | None, str], None] | None = None
    on_status_changed: Callable[[str], None] | None = None
    on_units_changed: Callable[[str], None] | None = None
    on_logging_state_changed: Callable[[bool], None] | None = None
    on_connection_changed: Callable[[bool], None] | None = None
    on_reset_plot: Callable[[], None] | None = None
    on_session_finalized: Callable[[Path], None] | None = None
    # The last argument requests a view reset after a unit or calibration change.
    on_series_changed: Callable[
        [list[float], list[float], list[float], list[float], str, bool], None
    ] | None = None


def chevron_paths(variant: str) -> tuple[str, str]:
    """Return ``(down_url, up_url)`` for QSS chevron icons."""
    if variant == "maroon":
        common_assets = Path(__file__).resolve().parents[3] / "rapidpy_common" / "assets"
        return (
            (common_assets / "arrow_down.svg").as_posix(),
            (common_assets / "arrow_up.svg").as_posix(),
        )
    vrm_assets = Path(__file__).resolve().parents[2] / "assets"
    return (
        (vrm_assets / f"chevron_down_{variant}.svg").as_posix(),
        (vrm_assets / f"chevron_up_{variant}.svg").as_posix(),
    )


def choose_ui_font(point_size: float = 9.5) -> QtGui.QFont:
    for family in ("Segoe UI", "SF Pro Text", "Avenir Next", "Helvetica Neue", "Arial"):
        font = QtGui.QFont(family)
        font.setPointSizeF(point_size)
        if QtGui.QFontInfo(font).exactMatch():
            return font
    font = QtGui.QFont()
    font.setPointSizeF(point_size)
    return font


def choose_mono_font(point_size: float = 9.5) -> QtGui.QFont:
    for family in ("Cascadia Mono", "Consolas", "SF Mono", "Menlo", "DejaVu Sans Mono", "Courier New"):
        font = QtGui.QFont(family)
        font.setPointSizeF(point_size)
        if QtGui.QFontInfo(font).exactMatch():
            return font
    font = QtGui.QFont()
    font.setStyleHint(QtGui.QFont.StyleHint.Monospace)
    font.setPointSizeF(point_size)
    return font


def apply_soft_shadow(
    widget: QtWidgets.QWidget,
    *,
    blur: int = 24,
    dy: int = 6,
    rgba: tuple[int, int, int, int] = (25, 22, 20, 32),
) -> None:
    shadow = QtWidgets.QGraphicsDropShadowEffect(widget)
    shadow.setBlurRadius(blur)
    shadow.setOffset(0, dy)
    shadow.setColor(QtGui.QColor(*rgba))
    widget.setGraphicsEffect(shadow)


def create_controls(window: "MainWindow") -> None:
    """Build the shared controls independently of the live plot."""
    # Serial & connection
    window.port_combo = QtWidgets.QComboBox()
    window.port_combo.setMinimumWidth(60)
    window.port_combo.setSizeAdjustPolicy(
        QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
    )
    window.port_combo.setMinimumContentsLength(8)
    window.refresh_btn = QtWidgets.QPushButton("Refresh")
    window.connect_btn = QtWidgets.QPushButton("Connect")
    window.connect_btn.setObjectName("accent")
    window.disconnect_btn = QtWidgets.QPushButton("Disconnect")

    # Acquisition parameters
    window.interval_spin = QtWidgets.QDoubleSpinBox()
    window.interval_spin.setRange(0.05, 3600.0)
    window.interval_spin.setDecimals(3)
    window.interval_spin.setSuffix(" s")

    window.spacing_combo = QtWidgets.QComboBox()
    window.spacing_combo.addItems(["Linear", "Log"])

    window.unit_combo = QtWidgets.QComboBox()
    window.unit_combo.addItems(["Volts", "Moment"])

    # Calibration
    window.cal_x = QtWidgets.QDoubleSpinBox()
    window.cal_y = QtWidgets.QDoubleSpinBox()
    window.cal_z = QtWidgets.QDoubleSpinBox()
    for spin in (window.cal_x, window.cal_y, window.cal_z):
        spin.setRange(-1_000_000.0, 1_000_000.0)
        spin.setDecimals(6)
        spin.setMinimumWidth(56)

    window.range_fact_spin = QtWidgets.QDoubleSpinBox()
    window.range_fact_spin.setRange(1e-12, 1.0)
    window.range_fact_spin.setDecimals(8)
    window.range_fact_spin.setSingleStep(1e-6)
    window.range_fact_spin.setMinimumWidth(72)

    window.ini_path_edit = QtWidgets.QLineEdit()
    window.ini_path_edit.setPlaceholderText("Path to Paleomag_v3.INI")
    window.ini_path_edit.setMinimumWidth(60)
    window.load_ini_btn = QtWidgets.QPushButton("Load INI")

    # Baseline
    window.baseline_btn = QtWidgets.QPushButton("Take Baseline")
    window.baseline_btn.setObjectName("secondaryAccent")
    window.baseline_x_label = QtWidgets.QLabel("X: --")
    window.baseline_y_label = QtWidgets.QLabel("Y: --")
    window.baseline_z_label = QtWidgets.QLabel("Z: --")

    # Output CSV
    window.file_edit = QtWidgets.QLineEdit()
    window.file_edit.setPlaceholderText("Choose a CSV output file")
    window.file_edit.setMinimumWidth(60)
    window.browse_btn = QtWidgets.QPushButton("Choose CSV")

    # Run actions
    window.start_btn = QtWidgets.QPushButton("Start Logging")
    window.start_btn.setObjectName("primaryAction")
    window.stop_btn = QtWidgets.QPushButton("Stop")
    window.stop_btn.setObjectName("dangerAction")
    window.stop_btn.setEnabled(False)

    # Status & Console
    window.status_label = QtWidgets.QLabel("Idle")
    window.status_label.setObjectName("status")
    window.status_label.setTextFormat(QtCore.Qt.TextFormat.PlainText)
    window.status_label.setWordWrap(True)

    window.console_output = QtWidgets.QPlainTextEdit()
    window.console_output.setReadOnly(True)
    window.console_output.setObjectName("console")
    window.console_output.setFont(choose_mono_font(8.5))

    # Live readouts
    window.value_x = QtWidgets.QLabel("X: --")
    window.value_y = QtWidgets.QLabel("Y: --")
    window.value_z = QtWidgets.QLabel("Z: --")

    window._wire_controls()


def create_core_widgets(
    window: "MainWindow",
    abs_axis: pg.AxisItem,
    *,
    trace_colors: tuple[str, str, str],
    trace_width: float = 2.2,
    plot_bg: str = "#FFFFFF",
    grid_alpha: float = 0.22,
    axis_pen_color: str = "#6B6562",
    axis_text_color: str = "#453E3C",
    label_style: dict[str, str] | None = None,
    legend_bg: str | None = None,
    legend_border: str | None = None,
    legend_text: str | None = None,
) -> dict[str, str]:
    """Instantiate and wire the controls and live plot for each design."""
    create_controls(window)
    lbl_style = dict(label_style or {"font-size": "11pt", "color": axis_text_color})

    # Plot
    window._abs_axis = abs_axis
    window.plot = pg.PlotWidget(axisItems={"top": window._abs_axis})
    style_plot(
        window.plot,
        window._abs_axis,
        bg=plot_bg,
        grid_alpha=grid_alpha,
        axis_pen_color=axis_pen_color,
        axis_text_color=axis_text_color,
        label_style=lbl_style,
        legend_bg=legend_bg,
        legend_border=legend_border,
        legend_text=legend_text,
    )

    cx, cy, cz = trace_colors
    window.curve_x = window.plot.plot(
        [], [], pen=pg.mkPen(cx, width=trace_width), name="X Axis"
    )
    window.curve_y = window.plot.plot(
        [], [], pen=pg.mkPen(cy, width=trace_width), name="Y Axis"
    )
    window.curve_z = window.plot.plot(
        [], [], pen=pg.mkPen(cz, width=trace_width), name="Z Axis"
    )

    window._mouse_proxy = pg.SignalProxy(
        window.plot.scene().sigMouseMoved,
        rateLimit=30,
        slot=window._on_mouse_moved,
    )

    return lbl_style


def style_plot(
    plot: pg.PlotWidget,
    abs_axis: pg.AxisItem,
    *,
    bg: str,
    grid_alpha: float,
    axis_pen_color: str,
    axis_text_color: str,
    label_style: dict[str, str],
    legend_bg: str | None = None,
    legend_border: str | None = None,
    legend_text: str | None = None,
) -> None:
    plot.setBackground(bg)
    plot.showGrid(x=True, y=True, alpha=grid_alpha)
    plot_item = plot.getPlotItem()
    plot_item.showAxis("top")
    plot_item.setContentsMargins(6, 6, 12, 6)

    tick_font = choose_ui_font(8.5)
    for axis_name in ("left", "bottom", "top"):
        ax = plot.getAxis(axis_name)
        ax.setPen(pg.mkPen(axis_pen_color, width=1))
        ax.setTextPen(pg.mkPen(axis_text_color))
        if axis_name != "top":
            ax.setStyle(tickFont=tick_font, tickTextOffset=6)
        else:
            abs_axis.setStyle(tickFont=choose_ui_font(8.0), autoExpandTextSpace=False)

    plot.setLabel("left", "Signal", **label_style)
    plot.setLabel("bottom", "Elapsed Time (s)", **label_style)

    legend_kwargs: dict[str, object] = {
        "offset": (-14, 10),
        "horSpacing": 16,
        "verSpacing": -2,
        "labelTextColor": legend_text or axis_text_color,
        "labelTextSize": "9.5pt",
    }
    if legend_bg is not None:
        legend_kwargs["brush"] = pg.mkBrush(legend_bg)
    if legend_border is not None:
        legend_kwargs["pen"] = pg.mkPen(legend_border, width=1)
    plot.addLegend(**legend_kwargs)

    view_box = plot.getViewBox()
    view_box.enableAutoRange(axis=pg.ViewBox.XAxis, enable=True)
    view_box.enableAutoRange(axis=pg.ViewBox.YAxis, enable=True)


def make_section_label(text: str, object_name: str = "sectionTitle") -> QtWidgets.QLabel:
    lbl = QtWidgets.QLabel(text)
    lbl.setObjectName(object_name)
    return lbl


def make_scroll_area(widget: QtWidgets.QWidget, object_name: str = "panelScroll") -> QtWidgets.QScrollArea:
    scroll = QtWidgets.QScrollArea()
    scroll.setObjectName(object_name)
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
    scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    scroll.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    scroll.setMinimumHeight(100)
    scroll.setWidget(widget)
    return scroll
