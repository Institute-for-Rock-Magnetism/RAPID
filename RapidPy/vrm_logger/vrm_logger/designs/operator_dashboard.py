from __future__ import annotations

from collections import deque
from typing import TYPE_CHECKING

from rapidpy_common.plots import pg
from PySide6 import QtCore, QtGui, QtWidgets

from .common import (
    DesignHooks,
    apply_soft_shadow,
    chevron_paths,
    choose_mono_font,
    choose_ui_font,
    create_core_widgets,
    make_scroll_area,
    make_section_label,
)

if TYPE_CHECKING:
    from ..app import MainWindow

# Okabe-Ito colorblind-safe dashboard palette on soft slate-white (#FAFBFC):
# Blue (#0072B2, ~5.1:1), Burnt Vermilion (#C75100, ~4.8:1), Deep Plum (#7A2865, ~8.6:1)
TRACE_COLORS = ("#0072B2", "#C75100", "#7A2865")


class SparklineWidget(QtWidgets.QWidget):
    """Lightweight antialiased trend sparkline painted directly with QPainter."""

    def __init__(self, color_hex: str, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self._color = QtGui.QColor(color_hex)
        self._values: deque[float] = deque(maxlen=120)
        self.setMinimumSize(92, 46)
        self.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Expanding,
            QtWidgets.QSizePolicy.Policy.Expanding,
        )

    def push(self, value: float) -> None:
        self._values.append(float(value))
        self.update()

    def clear(self) -> None:
        self._values.clear()
        self.update()

    def set_values(self, values: list[float]) -> None:
        self._values.clear()
        self._values.extend(values)
        self.update()

    def paintEvent(self, _event: QtGui.QPaintEvent) -> None:  # noqa: N802
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
        rect = self.rect().adjusted(4, 6, -6, -6)
        if rect.width() <= 4 or rect.height() <= 4:
            return

        # Subtle zero/mid reference line
        ref_pen = QtGui.QPen(QtGui.QColor("#D8E0EA"), 1.0, QtCore.Qt.PenStyle.DashLine)
        painter.setPen(ref_pen)
        mid_y = rect.center().y()
        painter.drawLine(rect.left(), mid_y, rect.right(), mid_y)

        if len(self._values) < 2:
            return

        vals = list(self._values)
        vmin = min(vals)
        vmax = max(vals)
        span = vmax - vmin
        if span <= 1e-18:
            span = 1.0
            vmin -= 0.5

        n = len(vals)
        points: list[QtCore.QPointF] = []
        for idx, v in enumerate(vals):
            x = rect.left() + (idx / (n - 1)) * rect.width()
            norm = (v - vmin) / span
            y = rect.bottom() - norm * rect.height()
            points.append(QtCore.QPointF(x, y))

        # Soft fill under curve
        fill_path = QtGui.QPainterPath()
        fill_path.moveTo(points[0].x(), rect.bottom())
        for pt in points:
            fill_path.lineTo(pt)
        fill_path.lineTo(points[-1].x(), rect.bottom())
        fill_path.closeSubpath()

        grad = QtGui.QLinearGradient(0, rect.top(), 0, rect.bottom())
        top_c = QtGui.QColor(self._color)
        top_c.setAlpha(58)
        bot_c = QtGui.QColor(self._color)
        bot_c.setAlpha(6)
        grad.setColorAt(0.0, top_c)
        grad.setColorAt(1.0, bot_c)
        painter.fillPath(fill_path, grad)

        # Crisp curve stroke
        line_path = QtGui.QPainterPath()
        line_path.moveTo(points[0])
        for pt in points[1:]:
            line_path.lineTo(pt)
        stroke_pen = QtGui.QPen(self._color, 2.0)
        stroke_pen.setCapStyle(QtCore.Qt.PenCapStyle.RoundCap)
        stroke_pen.setJoinStyle(QtCore.Qt.PenJoinStyle.RoundJoin)
        painter.setPen(stroke_pen)
        painter.drawPath(line_path)

        # Endpoint marker dot
        last_pt = points[-1]
        painter.setBrush(self._color)
        painter.setPen(QtGui.QPen(QtGui.QColor("#FFFFFF"), 1.5))
        painter.drawEllipse(last_pt, 3.6, 3.6)


def build_ui(window: "MainWindow", abs_axis: pg.AxisItem) -> DesignHooks:
    lbl_style = create_core_widgets(
        window,
        abs_axis,
        trace_colors=TRACE_COLORS,
        trace_width=2.2,
        plot_bg="#FAFBFC",
        grid_alpha=0.20,
        axis_pen_color="#738396",
        axis_text_color="#2A3847",
        label_style={"font-size": "11pt", "color": "#2A3847"},
        legend_bg="#FFFFFFEE",
        legend_border="#CFD9E4",
        legend_text="#1D2B38",
    )

    root = QtWidgets.QWidget()
    root.setObjectName("designRoot")
    window.setCentralWidget(root)

    vbox = QtWidgets.QVBoxLayout(root)
    vbox.setContentsMargins(12, 10, 12, 12)
    vbox.setSpacing(10)

    # ---------------- Full-Width Dynamic Run State Banner ----------------
    banner = QtWidgets.QFrame()
    banner.setObjectName("bannerStandby")
    banner.setFixedHeight(52)
    b_lay = QtWidgets.QHBoxLayout(banner)
    b_lay.setContentsMargins(14, 7, 14, 7)
    b_lay.setSpacing(10)

    state_pill = QtWidgets.QLabel("● STANDBY")
    state_pill.setObjectName("statePillStandby")
    b_lay.addWidget(state_pill)

    title_lbl = QtWidgets.QLabel("VRM Operator Dashboard")
    title_lbl.setObjectName("bannerTitle")
    b_lay.addWidget(title_lbl)

    window.status_label.setObjectName("bannerStatus")
    window.status_label.setWordWrap(False)
    b_lay.addWidget(window.status_label, stretch=1)

    run_metrics = QtWidgets.QLabel("0 samples · 00:00")
    run_metrics.setObjectName("bannerMetrics")
    run_metrics.setFont(choose_mono_font(9.0))
    b_lay.addWidget(run_metrics)

    window.baseline_btn.setObjectName("bannerOutlineBtn")
    window.start_btn.setObjectName("bannerStartBtn")
    window.stop_btn.setObjectName("bannerStopBtn")
    b_lay.addWidget(window.baseline_btn)
    b_lay.addWidget(window.start_btn)
    b_lay.addWidget(window.stop_btn)

    vbox.addWidget(banner)

    # ---------------- 3 Big Per-Axis KPI Hero Tiles ----------------
    kpi_row = QtWidgets.QHBoxLayout()
    kpi_row.setSpacing(10)

    mono_hero = choose_mono_font(13.5)
    mono_hero.setBold(True)
    mono_delta = choose_mono_font(8.8)
    mono_delta.setBold(True)
    mono_base = choose_mono_font(8.4)

    sparklines: list[SparklineWidget] = []
    drift_labels: list[QtWidgets.QLabel] = []

    tile_specs = (
        ("X AXIS", TRACE_COLORS[0], "kpiTileX", "axisBadgeX", window.value_x, window.baseline_x_label),
        ("Y AXIS", TRACE_COLORS[1], "kpiTileY", "axisBadgeY", window.value_y, window.baseline_y_label),
        ("Z AXIS", TRACE_COLORS[2], "kpiTileZ", "axisBadgeZ", window.value_z, window.baseline_z_label),
    )

    for axis_name, color_hex, tile_obj, badge_obj, val_lbl, base_lbl in tile_specs:
        tile = QtWidgets.QFrame()
        tile.setObjectName(tile_obj)
        tile.setFixedHeight(106)
        t_lay = QtWidgets.QHBoxLayout(tile)
        t_lay.setContentsMargins(12, 8, 10, 8)
        t_lay.setSpacing(8)

        # Left data column: badge + delta + hero current reading + baseline ref
        info_col = QtWidgets.QVBoxLayout()
        info_col.setSpacing(2)

        hdr = QtWidgets.QHBoxLayout()
        hdr.setSpacing(6)
        badge = QtWidgets.QLabel(axis_name)
        badge.setObjectName(badge_obj)
        drift_lbl = QtWidgets.QLabel("Δ run: --")
        drift_lbl.setObjectName("driftChip")
        drift_lbl.setFont(mono_delta)
        hdr.addWidget(badge)
        hdr.addWidget(drift_lbl)
        hdr.addStretch()
        info_col.addLayout(hdr)

        sub_caption = QtWidgets.QLabel("Δ FROM BASELINE")
        sub_caption.setObjectName("kpiCaption")
        info_col.addWidget(sub_caption)

        val_lbl.setObjectName("kpiHeroValue")
        val_lbl.setFont(mono_hero)
        info_col.addWidget(val_lbl)

        base_row = QtWidgets.QHBoxLayout()
        base_row.setSpacing(5)
        base_tag = QtWidgets.QLabel("BASE")
        base_tag.setObjectName("baseMicroTag")
        base_lbl.setObjectName("kpiBaseRef")
        base_lbl.setFont(mono_base)
        base_row.addWidget(base_tag)
        base_row.addWidget(base_lbl, stretch=1)
        info_col.addLayout(base_row)

        t_lay.addLayout(info_col, stretch=3)

        # Right sparkline column
        spark = SparklineWidget(color_hex)
        t_lay.addWidget(spark, stretch=2)

        apply_soft_shadow(tile, blur=18, dy=4, rgba=(20, 35, 55, 24))
        kpi_row.addWidget(tile, stretch=1)
        sparklines.append(spark)
        drift_labels.append(drift_lbl)

    vbox.addLayout(kpi_row)

    # ---------------- Lower Workspace: Plot (Left) + Controls/Console (Right) ----------------
    splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal)
    splitter.setChildrenCollapsible(False)
    splitter.setHandleWidth(8)
    vbox.addWidget(splitter, stretch=1)

    # Plot Card
    plot_card = QtWidgets.QFrame()
    plot_card.setObjectName("dashCard")
    p_lay = QtWidgets.QVBoxLayout(plot_card)
    p_lay.setContentsMargins(12, 10, 12, 10)
    p_lay.setSpacing(6)

    p_hdr = QtWidgets.QHBoxLayout()
    p_title = QtWidgets.QLabel("3-Axis VRM Decay Timeline")
    p_title.setObjectName("cardTitle")
    p_unit = QtWidgets.QLabel("Display: Moment (emu)")
    p_unit.setObjectName("cardMeta")
    p_hdr.addWidget(p_title)
    p_hdr.addStretch()
    p_hdr.addWidget(p_unit)
    p_lay.addLayout(p_hdr)

    plot_box = QtWidgets.QFrame()
    plot_box.setObjectName("plotWell")
    pb_lay = QtWidgets.QVBoxLayout(plot_box)
    pb_lay.setContentsMargins(3, 3, 3, 3)
    pb_lay.addWidget(window.plot)
    p_lay.addWidget(plot_box, stretch=1)

    apply_soft_shadow(plot_card, blur=20, dy=4, rgba=(20, 35, 55, 22))

    # Right Settings & Console Card
    right_host = QtWidgets.QWidget()
    right_host.setObjectName("scrollHost")
    rh_lay = QtWidgets.QVBoxLayout(right_host)
    rh_lay.setContentsMargins(2, 0, 0, 0)
    rh_lay.setSpacing(0)

    ctrl_card = QtWidgets.QFrame()
    ctrl_card.setObjectName("dashCard")
    ctrl_card.setMinimumWidth(315)
    c_lay = QtWidgets.QVBoxLayout(ctrl_card)
    c_lay.setContentsMargins(12, 10, 12, 10)
    c_lay.setSpacing(7)

    # Hardware link
    c_lay.addWidget(make_section_label("HARDWARE LINK"))
    port_row = QtWidgets.QHBoxLayout()
    port_row.setSpacing(5)
    port_row.addWidget(window.port_combo, stretch=1)
    port_row.addWidget(window.refresh_btn)
    port_row.addWidget(window.find_btn)
    c_lay.addLayout(port_row)

    conn_row = QtWidgets.QHBoxLayout()
    conn_row.setSpacing(5)
    window.connect_btn.setObjectName("dashPrimaryBtn")
    conn_row.addWidget(window.connect_btn, stretch=1)
    conn_row.addWidget(window.disconnect_btn, stretch=1)
    c_lay.addLayout(conn_row)

    # Acquisition & Output
    c_lay.addWidget(make_section_label("ACQUISITION & OUTPUT"))
    acq_grid = QtWidgets.QGridLayout()
    acq_grid.setHorizontalSpacing(6)
    acq_grid.setVerticalSpacing(2)
    for col, txt in enumerate(("Interval", "Scale", "Units")):
        l = QtWidgets.QLabel(txt)
        l.setObjectName("fieldLabel")
        acq_grid.addWidget(l, 0, col)
    acq_grid.addWidget(window.interval_spin, 1, 0)
    acq_grid.addWidget(window.spacing_combo, 1, 1)
    acq_grid.addWidget(window.unit_combo, 1, 2)
    acq_grid.addWidget(window._make_field_label("Settle", window.read_delay_spin), 0, 3)
    acq_grid.addWidget(window.read_delay_spin, 1, 3)
    acq_grid.setColumnStretch(0, 1)
    acq_grid.setColumnStretch(1, 1)
    acq_grid.setColumnStretch(2, 1)
    c_lay.addLayout(acq_grid)

    csv_row = QtWidgets.QHBoxLayout()
    csv_row.setSpacing(5)
    csv_row.addWidget(window.file_edit, stretch=1)
    csv_row.addWidget(window.browse_btn)
    c_lay.addLayout(csv_row)

    # Calibration
    c_lay.addWidget(make_section_label("CALIBRATION"))
    cal_grid = QtWidgets.QGridLayout()
    cal_grid.setHorizontalSpacing(5)
    cal_grid.setVerticalSpacing(2)
    for col, (txt, sp) in enumerate((("X Cal", window.cal_x), ("Y Cal", window.cal_y), ("Z Cal", window.cal_z))):
        l = QtWidgets.QLabel(txt)
        l.setObjectName("fieldLabel")
        cal_grid.addWidget(l, 0, col)
        cal_grid.addWidget(sp, 1, col)
        cal_grid.setColumnStretch(col, 1)
    c_lay.addLayout(cal_grid)

    rf_row = QtWidgets.QHBoxLayout()
    rf_row.setSpacing(6)
    rf_lbl = QtWidgets.QLabel("Range Factor")
    rf_lbl.setObjectName("fieldLabel")
    rf_row.addWidget(rf_lbl)
    rf_row.addWidget(window.range_fact_spin, stretch=1)
    c_lay.addLayout(rf_row)

    ini_row = QtWidgets.QHBoxLayout()
    ini_row.setSpacing(5)
    ini_row.addWidget(window.ini_path_edit, stretch=1)
    ini_row.addWidget(window.load_ini_btn)
    c_lay.addLayout(ini_row)

    # Console
    c_lay.addWidget(make_section_label("ACTIVITY CONSOLE"))
    window.console_output.setMinimumHeight(76)
    c_lay.addWidget(window.console_output, stretch=1)

    rh_lay.addWidget(ctrl_card)
    right_scroll = make_scroll_area(right_host)
    right_scroll.setMinimumWidth(325)

    splitter.addWidget(plot_card)
    splitter.addWidget(right_scroll)
    splitter.setStretchFactor(0, 1)
    splitter.setStretchFactor(1, 0)
    splitter.setSizes([940, 360])

    first_volts: tuple[float, float, float] | None = None
    sample_count = [0]

    def _update_drift(values: tuple[float, float, float], unit: str) -> None:
        if first_volts is None:
            return
        suffix = "emu" if unit == "Moment" else "V"
        initial = window._display_values(*first_volts, unit)
        for label, value, first in zip(drift_labels, values, initial):
            label.setText(f"drift {value - first:+.3g} {suffix}")

    def _on_sample(t: float, x: float, y: float, z: float, unit: str) -> None:
        nonlocal first_volts
        if first_volts is None:
            first_volts = (window._x_vals[-1], window._y_vals[-1], window._z_vals[-1])
        sample_count[0] += 1
        mins, secs = divmod(int(max(0.0, t)), 60)
        run_metrics.setText(f"{sample_count[0]} samples · {mins:02d}:{secs:02d}")
        p_unit.setText("Display: Moment (emu)" if unit == "Moment" else "Display: Voltage (V)")
        for sparkline, value in zip(sparklines, (x, y, z)):
            sparkline.push(value)
        _update_drift((x, y, z), unit)

    def _on_series_changed(times, xs, ys, zs, unit, reset_view) -> None:
        if reset_view and times:
            for sparkline, values in zip(sparklines, (xs, ys, zs)):
                sparkline.set_values(values)
            _update_drift((xs[-1], ys[-1], zs[-1]), unit)

    def _on_units(unit: str) -> None:
        p_unit.setText("Display: Moment (emu)" if unit == "Moment" else "Display: Voltage (V)")

    def _on_logging(active: bool) -> None:
        banner.setObjectName("bannerActive" if active else "bannerStandby")
        state_pill.setText("● LOGGING ACTIVE" if active else "● STANDBY")
        state_pill.setObjectName("statePillActive" if active else "statePillStandby")
        for w in (banner, state_pill):
            w.style().unpolish(w)
            w.style().polish(w)

    def _on_reset() -> None:
        nonlocal first_volts
        first_volts = None
        sample_count[0] = 0
        run_metrics.setText("0 samples · 00:00")
        for idx in range(3):
            sparklines[idx].clear()
            drift_labels[idx].setText("drift --")

    return DesignHooks(
        plot_label_style=lbl_style,
        on_sample=_on_sample,
        on_units_changed=_on_units,
        on_logging_state_changed=_on_logging,
        on_reset_plot=_on_reset,
        on_series_changed=_on_series_changed,
    )


def apply_style(window: "MainWindow") -> None:
    app = QtWidgets.QApplication.instance()
    if app is None:
        return
    app.setStyle("Fusion")
    app.setFont(choose_ui_font(9.0))
    window.setFont(choose_ui_font(9.0))
    down_url, up_url = chevron_paths("slate")

    app.setStyleSheet(
        f"""
        QWidget {{
            background: #EDF1F6;
            color: #1A2430;
        }}
        QLabel {{
            background: transparent;
        }}
        QWidget#scrollHost, QScrollArea#panelScroll,
        QScrollArea#panelScroll > QWidget > QWidget {{
            background: transparent;
            border: none;
        }}
        QFrame#bannerStandby {{
            background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #1B2E46, stop:1 #26405E);
            border-radius: 12px;
        }}
        QFrame#bannerActive {{
            background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #0E4D45, stop:1 #16665C);
            border-radius: 12px;
        }}
        QLabel#statePillStandby {{
            background: rgba(255, 255, 255, 0.16);
            color: #F2F7FC;
            border: 1px solid rgba(255, 255, 255, 0.34);
            border-radius: 10px;
            padding: 4px 10px;
            font-size: 10px;
            font-weight: 800;
            letter-spacing: 0.7px;
        }}
        QLabel#statePillActive {{
            background: #FFF3CC;
            color: #5E3B00;
            border: 1px solid #F2C14E;
            border-radius: 10px;
            padding: 4px 10px;
            font-size: 10px;
            font-weight: 800;
            letter-spacing: 0.7px;
        }}
        QLabel#bannerTitle {{
            color: #FFFFFF;
            font-size: 15px;
            font-weight: 700;
        }}
        QLabel#bannerStatus {{
            color: #DAE6F2;
            font-size: 11px;
            padding-left: 6px;
        }}
        QLabel#bannerMetrics {{
            background: rgba(0, 0, 0, 0.24);
            color: #F4F9FD;
            border-radius: 8px;
            padding: 4px 10px;
            font-weight: 600;
        }}
        QFrame#kpiTileX {{
            background: #FFFFFF;
            border: 1px solid #CFDCE9;
            border-top: 4px solid #0072B2;
            border-radius: 12px;
        }}
        QFrame#kpiTileY {{
            background: #FFFFFF;
            border: 1px solid #E5D4C6;
            border-top: 4px solid #C75100;
            border-radius: 12px;
        }}
        QFrame#kpiTileZ {{
            background: #FFFFFF;
            border: 1px solid #DECDE0;
            border-top: 4px solid #7A2865;
            border-radius: 12px;
        }}
        QLabel#axisBadgeX {{
            background: #E6F2FA;
            color: #005485;
            border-radius: 5px;
            padding: 2px 7px;
            font-size: 9.5px;
            font-weight: 800;
            letter-spacing: 0.6px;
        }}
        QLabel#axisBadgeY {{
            background: #FCEEE3;
            color: #8F3800;
            border-radius: 5px;
            padding: 2px 7px;
            font-size: 9.5px;
            font-weight: 800;
            letter-spacing: 0.6px;
        }}
        QLabel#axisBadgeZ {{
            background: #F6EAF3;
            color: #5E1E4D;
            border-radius: 5px;
            padding: 2px 7px;
            font-size: 9.5px;
            font-weight: 800;
            letter-spacing: 0.6px;
        }}
        QLabel#driftChip {{
            color: #3E4F61;
            background: #F1F5F9;
            border-radius: 5px;
            padding: 2px 6px;
        }}
        QLabel#kpiCaption {{
            color: #526273;
            font-size: 9px;
            font-weight: 700;
            letter-spacing: 0.6px;
        }}
        QLabel#kpiHeroValue {{
            color: #121D29;
        }}
        QLabel#kpiBaseRef {{
            color: #465768;
            font-weight: 600;
        }}
        QLabel#baseMicroTag {{
            background: #EDF2F7;
            color: #47586A;
            border-radius: 4px;
            padding: 1px 5px;
            font-size: 8.5px;
            font-weight: 800;
            letter-spacing: 0.5px;
        }}
        QFrame#dashCard {{
            background: #FFFFFF;
            border: 1px solid #D5DFE9;
            border-radius: 13px;
        }}
        QFrame#plotWell {{
            background: #FAFBFC;
            border: 1px solid #DCE4ED;
            border-radius: 9px;
        }}
        QLabel#cardTitle {{
            color: #16283B;
            font-size: 13.5px;
            font-weight: 700;
        }}
        QLabel#cardMeta {{
            color: #46586B;
            font-size: 11px;
            font-weight: 600;
        }}
        QLabel#sectionTitle {{
            color: #1D4A73;
            font-size: 9.5px;
            font-weight: 800;
            letter-spacing: 0.8px;
            padding-top: 2px;
        }}
        QLabel#fieldLabel {{
            color: #425365;
            font-size: 10.5px;
            font-weight: 600;
        }}
        QPlainTextEdit#console {{
            background: #F7F9FC;
            color: #1E2C3A;
            border: 1px solid #D4DEE8;
            border-radius: 8px;
            padding: 5px 7px;
            selection-background-color: #0072B2;
            selection-color: #FFFFFF;
        }}
        QPushButton {{
            background: #FFFFFF;
            color: #1D2C3C;
            border: 1px solid #BDCAE0;
            border-radius: 8px;
            padding: 5px 10px;
            font-weight: 600;
        }}
        QPushButton:hover {{
            background: #EDF4FB;
            border-color: #0072B2;
        }}
        QPushButton:disabled {{
            background: #EFF3F7;
            color: #6B7988;
            border-color: #D6DFE8;
        }}
        QPushButton#dashPrimaryBtn {{
            background: #0066A1;
            color: #FFFFFF;
            border: 1px solid #005180;
            font-weight: 700;
        }}
        QPushButton#dashPrimaryBtn:disabled {{
            background: #CDD9E5;
            color: #546678;
            border-color: #BCCAD8;
        }}
        QPushButton#bannerOutlineBtn {{
            background: rgba(255, 255, 255, 0.16);
            color: #FFFFFF;
            border: 1px solid rgba(255, 255, 255, 0.48);
            border-radius: 8px;
            padding: 5px 12px;
            font-weight: 700;
        }}
        QPushButton#bannerOutlineBtn:hover {{
            background: rgba(255, 255, 255, 0.28);
        }}
        QPushButton#bannerOutlineBtn:disabled {{
            background: rgba(255, 255, 255, 0.08);
            color: #B4C8D6;
            border-color: rgba(255, 255, 255, 0.22);
        }}
        QPushButton#bannerStartBtn {{
            background: #0072B2;
            color: #FFFFFF;
            border: 1px solid #4CA6D9;
            border-radius: 8px;
            padding: 5px 13px;
            font-weight: 700;
        }}
        QPushButton#bannerStartBtn:hover {{
            background: #0084CF;
        }}
        QPushButton#bannerStartBtn:disabled {{
            background: rgba(255, 255, 255, 0.10);
            color: #B2C6D4;
            border-color: rgba(255, 255, 255, 0.22);
        }}
        QPushButton#bannerStopBtn {{
            background: #C52828;
            color: #FFFFFF;
            border: 1px solid #F08080;
            border-radius: 8px;
            padding: 5px 13px;
            font-weight: 700;
        }}
        QPushButton#bannerStopBtn:hover {{
            background: #DC3030;
        }}
        QPushButton#bannerStopBtn:disabled {{
            background: rgba(255, 255, 255, 0.10);
            color: #B2C6D4;
            border-color: rgba(255, 255, 255, 0.22);
        }}
        QLineEdit, QComboBox, QDoubleSpinBox {{
            background: #FFFFFF;
            color: #1A2430;
            border: 1px solid #C2CEDB;
            border-radius: 7px;
            padding: 4px 7px;
            selection-background-color: #0072B2;
            selection-color: #FFFFFF;
        }}
        QLineEdit:focus, QComboBox:focus, QDoubleSpinBox:focus {{
            border-color: #0072B2;
        }}
        QLineEdit:disabled, QComboBox:disabled, QDoubleSpinBox:disabled {{
            background: #EEF2F6;
            color: #627180;
            border-color: #D6DFE8;
        }}
        QComboBox {{
            padding-right: 22px;
        }}
        QComboBox::drop-down {{
            subcontrol-origin: padding;
            subcontrol-position: top right;
            width: 20px;
            margin: 2px;
            border: none;
            border-radius: 4px;
            background: #EDF2F7;
        }}
        QComboBox::down-arrow {{
            image: url({down_url});
            width: 11px;
            height: 11px;
        }}
        QAbstractSpinBox {{
            padding-right: 20px;
        }}
        QAbstractSpinBox::up-button, QAbstractSpinBox::down-button {{
            width: 16px;
            border: none;
            border-radius: 3px;
            background: #EDF2F7;
        }}
        QAbstractSpinBox::up-button {{
            subcontrol-origin: border;
            subcontrol-position: top right;
            margin: 2px 2px 1px 0px;
        }}
        QAbstractSpinBox::down-button {{
            subcontrol-origin: border;
            subcontrol-position: bottom right;
            margin: 1px 2px 2px 0px;
        }}
        QAbstractSpinBox::up-arrow {{
            image: url({up_url});
            width: 9px;
            height: 9px;
        }}
        QAbstractSpinBox::down-arrow {{
            image: url({down_url});
            width: 9px;
            height: 9px;
        }}
        QSplitter::handle {{
            background: #CFD9E4;
            border-radius: 3px;
            margin: 24px 1px;
        }}
        QSplitter::handle:hover {{
            background: #0072B2;
        }}
        QScrollBar:vertical {{
            background: transparent;
            width: 9px;
            margin: 2px;
        }}
        QScrollBar::handle:vertical {{
            background: #B5C4D4;
            border-radius: 4px;
            min-height: 28px;
        }}
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
        QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
            background: transparent;
            border: none;
            height: 0px;
        }}
        """
    )
