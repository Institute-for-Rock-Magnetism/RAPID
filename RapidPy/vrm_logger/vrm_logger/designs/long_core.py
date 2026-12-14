from __future__ import annotations

from typing import TYPE_CHECKING

from rapidpy_common.plots import pg
from PySide6 import QtCore, QtWidgets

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

# Colorblind-safe Long Core palette on warm cream (#FDFBF7):
# Deep Teal (#0D6E78, ~5.7:1), Burnt Orange (#C45000, ~4.9:1), Deep Indigo-Plum (#5E3A87, ~8.1:1)
TRACE_COLORS = ("#0D6E78", "#C45000", "#5E3A87")


def build_ui(window: "MainWindow", abs_axis: pg.AxisItem) -> DesignHooks:
    lbl_style = create_core_widgets(
        window,
        abs_axis,
        trace_colors=TRACE_COLORS,
        trace_width=2.3,
        plot_bg="#FDFBF7",
        grid_alpha=0.22,
        axis_pen_color="#6E8285",
        axis_text_color="#294044",
        label_style={"font-size": "11pt", "color": "#294044"},
        legend_bg="#FFFFFFEB",
        legend_border="#C9D8DA",
        legend_text="#1D3236",
    )

    root = QtWidgets.QWidget()
    root.setObjectName("designRoot")
    window.setCentralWidget(root)

    main_vbox = QtWidgets.QVBoxLayout(root)
    main_vbox.setContentsMargins(0, 0, 0, 0)
    main_vbox.setSpacing(0)

    # ---------------- Deep Teal Top Navigation Header ----------------
    top_bar = QtWidgets.QFrame()
    top_bar.setObjectName("tealHeader")
    top_bar.setFixedHeight(58)
    top_lay = QtWidgets.QHBoxLayout(top_bar)
    top_lay.setContentsMargins(18, 8, 18, 8)
    top_lay.setSpacing(10)

    suite_pill = QtWidgets.QLabel("LONG CORE")
    suite_pill.setObjectName("suitePill")
    top_lay.addWidget(suite_pill)

    title_col = QtWidgets.QVBoxLayout()
    title_col.setSpacing(0)
    app_title = QtWidgets.QLabel("VRM Decay Logger")
    app_title.setObjectName("headerTitle")
    app_sub = QtWidgets.QLabel(
        "Simulated 2G SQUID · Practice Output"
        if window._simulated
        else "3-Axis 2G SQUID Acquisition & Decay Monitor"
    )
    app_sub.setObjectName("headerSubtitle")
    title_col.addWidget(app_title)
    title_col.addWidget(app_sub)
    top_lay.addLayout(title_col)

    top_lay.addStretch()

    run_pill = QtWidgets.QLabel("STANDBY")
    run_pill.setObjectName("headerStateStandby")
    top_lay.addWidget(run_pill)

    # Primary pill buttons right in the teal nav bar
    window.baseline_btn.setObjectName("headerGhostPill")
    window.start_btn.setObjectName("orangePill")
    window.stop_btn.setObjectName("headerStopPill")
    top_lay.addWidget(window.baseline_btn)
    top_lay.addWidget(window.start_btn)
    top_lay.addWidget(window.stop_btn)

    main_vbox.addWidget(top_bar)

    # ---------------- Cream Canvas Workspace ----------------
    body = QtWidgets.QWidget()
    body.setObjectName("canvasBody")
    body_lay = QtWidgets.QHBoxLayout(body)
    body_lay.setContentsMargins(14, 14, 14, 14)
    body_lay.setSpacing(14)

    # Left rounded glass control card
    left_host = QtWidgets.QWidget()
    left_host.setObjectName("scrollHost")
    left_host_lay = QtWidgets.QVBoxLayout(left_host)
    left_host_lay.setContentsMargins(0, 0, 4, 0)
    left_host_lay.setSpacing(0)

    controls_card = QtWidgets.QFrame()
    controls_card.setObjectName("glassCard")
    controls_card.setMinimumWidth(315)
    c_lay = QtWidgets.QVBoxLayout(controls_card)
    c_lay.setContentsMargins(14, 14, 14, 14)
    c_lay.setSpacing(10)

    # Instrument Link group
    c_lay.addWidget(make_section_label("INSTRUMENT LINK", "tealPillHeader"))
    port_row = QtWidgets.QHBoxLayout()
    port_row.setSpacing(6)
    port_row.addWidget(window.port_combo, stretch=1)
    port_row.addWidget(window.refresh_btn)
    port_row.addWidget(window.find_btn)
    c_lay.addLayout(port_row)

    conn_row = QtWidgets.QHBoxLayout()
    conn_row.setSpacing(6)
    window.connect_btn.setObjectName("tealPillBtn")
    conn_row.addWidget(window.connect_btn, stretch=1)
    conn_row.addWidget(window.disconnect_btn, stretch=1)
    c_lay.addLayout(conn_row)

    # Sampling & Output group
    c_lay.addWidget(make_section_label("SAMPLING & OUTPUT", "tealPillHeader"))
    samp_grid = QtWidgets.QGridLayout()
    samp_grid.setHorizontalSpacing(8)
    samp_grid.setVerticalSpacing(3)
    for col, txt in enumerate(("Interval", "Step Scale", "Units")):
        l = QtWidgets.QLabel(txt)
        l.setObjectName("fieldLabel")
        samp_grid.addWidget(l, 0, col)
    samp_grid.addWidget(window.interval_spin, 1, 0)
    samp_grid.addWidget(window.spacing_combo, 1, 1)
    samp_grid.addWidget(window.unit_combo, 1, 2)
    samp_grid.addWidget(window._make_field_label("Settle", window.read_delay_spin), 0, 3)
    samp_grid.addWidget(window.read_delay_spin, 1, 3)
    samp_grid.setColumnStretch(0, 1)
    samp_grid.setColumnStretch(1, 1)
    samp_grid.setColumnStretch(2, 1)
    c_lay.addLayout(samp_grid)

    csv_row = QtWidgets.QHBoxLayout()
    csv_row.setSpacing(6)
    csv_row.addWidget(window.file_edit, stretch=1)
    csv_row.addWidget(window.browse_btn)
    c_lay.addLayout(csv_row)

    # Calibration group
    c_lay.addWidget(make_section_label("CALIBRATION", "tealPillHeader"))
    cal_grid = QtWidgets.QGridLayout()
    cal_grid.setHorizontalSpacing(6)
    cal_grid.setVerticalSpacing(2)
    for col, (txt, sp) in enumerate((("X Factor", window.cal_x), ("Y Factor", window.cal_y), ("Z Factor", window.cal_z))):
        l = QtWidgets.QLabel(txt)
        l.setObjectName("fieldLabel")
        cal_grid.addWidget(l, 0, col)
        cal_grid.addWidget(sp, 1, col)
        cal_grid.setColumnStretch(col, 1)
    c_lay.addLayout(cal_grid)

    rf_row = QtWidgets.QHBoxLayout()
    rf_row.setSpacing(8)
    rf_lbl = QtWidgets.QLabel("Range Factor")
    rf_lbl.setObjectName("fieldLabel")
    rf_row.addWidget(rf_lbl)
    rf_row.addWidget(window.range_fact_spin, stretch=1)
    c_lay.addLayout(rf_row)

    ini_row = QtWidgets.QHBoxLayout()
    ini_row.setSpacing(6)
    ini_row.addWidget(window.ini_path_edit, stretch=1)
    ini_row.addWidget(window.load_ini_btn)
    c_lay.addLayout(ini_row)

    # Activity Log group
    c_lay.addWidget(make_section_label("SESSION LOG", "tealPillHeader"))
    c_lay.addWidget(window.status_label)
    window.console_output.setMinimumHeight(80)
    c_lay.addWidget(window.console_output, stretch=1)

    left_host_lay.addWidget(controls_card)
    left_scroll = make_scroll_area(left_host)
    left_scroll.setMinimumWidth(335)
    left_scroll.setMaximumWidth(400)

    # Right Column: Telemetry Glass Card + Plot Glass Card
    right_col = QtWidgets.QVBoxLayout()
    right_col.setSpacing(12)

    telemetry_card = QtWidgets.QFrame()
    telemetry_card.setObjectName("glassCard")
    t_lay = QtWidgets.QVBoxLayout(telemetry_card)
    t_lay.setContentsMargins(14, 10, 14, 10)
    t_lay.setSpacing(6)

    mono_val = choose_mono_font(10.5)
    mono_val.setBold(True)
    mono_base = choose_mono_font(8.8)

    live_row = QtWidgets.QHBoxLayout()
    live_row.setSpacing(8)
    live_tag = QtWidgets.QLabel("LIVE")
    live_tag.setObjectName("rowTagTeal")
    live_tag.setFixedWidth(74)
    live_tag.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
    live_row.addWidget(live_tag)
    for lbl, name in (
        (window.value_x, "lcValueX"),
        (window.value_y, "lcValueY"),
        (window.value_z, "lcValueZ"),
    ):
        lbl.setObjectName(name)
        lbl.setFont(mono_val)
        lbl.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Preferred)
        live_row.addWidget(lbl)
    t_lay.addLayout(live_row)

    base_row = QtWidgets.QHBoxLayout()
    base_row.setSpacing(8)
    base_tag = QtWidgets.QLabel("BASELINE")
    base_tag.setObjectName("rowTagWarm")
    base_tag.setFixedWidth(74)
    base_tag.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
    base_row.addWidget(base_tag)
    for lbl in (window.baseline_x_label, window.baseline_y_label, window.baseline_z_label):
        lbl.setObjectName("lcBasePill")
        lbl.setFont(mono_base)
        lbl.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Preferred)
        base_row.addWidget(lbl)
    t_lay.addLayout(base_row)

    right_col.addWidget(telemetry_card)

    plot_card = QtWidgets.QFrame()
    plot_card.setObjectName("glassCard")
    p_lay = QtWidgets.QVBoxLayout(plot_card)
    p_lay.setContentsMargins(12, 10, 12, 12)
    p_lay.setSpacing(6)

    plot_top = QtWidgets.QHBoxLayout()
    plot_heading = QtWidgets.QLabel("Three-Axis Viscous Remanent Decay")
    plot_heading.setObjectName("cardHeading")
    plot_meta = QtWidgets.QLabel("Ready · 0 samples")
    plot_meta.setObjectName("plotMeta")
    plot_top.addWidget(plot_heading)
    plot_top.addStretch()
    plot_top.addWidget(plot_meta)
    p_lay.addLayout(plot_top)

    plot_shell = QtWidgets.QFrame()
    plot_shell.setObjectName("plotShell")
    ps_lay = QtWidgets.QVBoxLayout(plot_shell)
    ps_lay.setContentsMargins(4, 4, 4, 4)
    ps_lay.addWidget(window.plot)
    p_lay.addWidget(plot_shell, stretch=1)

    right_col.addWidget(plot_card, stretch=1)

    body_lay.addWidget(left_scroll, stretch=0)
    body_lay.addLayout(right_col, stretch=1)
    main_vbox.addWidget(body, stretch=1)

    apply_soft_shadow(controls_card, blur=24, dy=6, rgba=(15, 60, 68, 28))
    apply_soft_shadow(telemetry_card, blur=20, dy=4, rgba=(15, 60, 68, 24))
    apply_soft_shadow(plot_card, blur=24, dy=6, rgba=(15, 60, 68, 28))

    count = [0]

    def _on_sample(t: float, _x: float, _y: float, _z: float, unit: str) -> None:
        count[0] += 1
        plot_meta.setText(f"{unit} · {count[0]} samples · {t:.1f} s")

    def _on_logging(active: bool) -> None:
        run_pill.setText("LOGGING" if active else "STANDBY")
        run_pill.setObjectName("headerStateActive" if active else "headerStateStandby")
        run_pill.style().unpolish(run_pill)
        run_pill.style().polish(run_pill)

    def _on_reset() -> None:
        count[0] = 0
        plot_meta.setText("Ready · 0 samples")

    return DesignHooks(
        plot_label_style=lbl_style,
        on_sample=_on_sample,
        on_logging_state_changed=_on_logging,
        on_reset_plot=_on_reset,
    )


def apply_style(window: "MainWindow") -> None:
    app = QtWidgets.QApplication.instance()
    if app is None:
        return
    app.setStyle("Fusion")
    app.setFont(choose_ui_font(9.2))
    window.setFont(choose_ui_font(9.2))
    down_url, up_url = chevron_paths("teal")

    app.setStyleSheet(
        f"""
        QWidget {{
            background: #F6F2E8;
            color: #1E2E30;
        }}
        QLabel {{
            background: transparent;
        }}
        QWidget#scrollHost, QScrollArea#panelScroll,
        QScrollArea#panelScroll > QWidget > QWidget {{
            background: transparent;
            border: none;
        }}
        QFrame#tealHeader {{
            background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #0C434B, stop:0.6 #125963, stop:1 #0E4B53);
            border-bottom: 2px solid #D46519;
        }}
        QLabel#suitePill {{
            background: rgba(255, 255, 255, 0.16);
            color: #FFF4DF;
            border: 1px solid rgba(255, 255, 255, 0.34);
            border-radius: 11px;
            padding: 4px 10px;
            font-size: 10px;
            font-weight: 700;
            letter-spacing: 0.8px;
        }}
        QLabel#headerTitle {{
            color: #FFFFFF;
            font-size: 17px;
            font-weight: 700;
        }}
        QLabel#headerSubtitle {{
            color: #D5E8EA;
            font-size: 11px;
        }}
        QLabel#headerStateStandby {{
            background: rgba(255, 255, 255, 0.14);
            color: #E8F4F5;
            border: 1px solid rgba(255, 255, 255, 0.32);
            border-radius: 12px;
            padding: 4px 11px;
            font-size: 10px;
            font-weight: 700;
            letter-spacing: 0.7px;
        }}
        QLabel#headerStateActive {{
            background: #FFF0D9;
            color: #8A3300;
            border: 1px solid #F0A35C;
            border-radius: 12px;
            padding: 4px 11px;
            font-size: 10px;
            font-weight: 700;
            letter-spacing: 0.7px;
        }}
        QFrame#glassCard {{
            background: rgba(255, 255, 255, 0.94);
            border: 1px solid #DCE2DE;
            border-radius: 20px;
        }}
        QFrame#plotShell {{
            background: #FDFBF7;
            border: 1px solid #DFE5E2;
            border-radius: 14px;
        }}
        QLabel#tealPillHeader {{
            background: #E8F3F4;
            color: #0E4D56;
            border-radius: 9px;
            padding: 3px 10px;
            font-size: 10px;
            font-weight: 700;
            letter-spacing: 0.7px;
        }}
        QLabel#fieldLabel {{
            color: #3B5154;
            font-size: 10.5px;
            font-weight: 600;
        }}
        QLabel#cardHeading {{
            color: #0F4C54;
            font-size: 14px;
            font-weight: 700;
        }}
        QLabel#plotMeta {{
            color: #41585B;
            font-size: 11px;
            font-weight: 600;
        }}
        QLabel#rowTagTeal {{
            background: #0F4C54;
            color: #FFFFFF;
            border-radius: 10px;
            padding: 5px 6px;
            font-size: 9.5px;
            font-weight: 700;
            letter-spacing: 0.6px;
        }}
        QLabel#rowTagWarm {{
            background: #EFE7D8;
            color: #4D3F30;
            border: 1px solid #DACFB9;
            border-radius: 10px;
            padding: 4px 6px;
            font-size: 9.5px;
            font-weight: 700;
            letter-spacing: 0.5px;
        }}
        QLabel#lcValueX {{
            background: #EDF7F8;
            color: #0C3B40;
            border: 1px solid #B7D9DD;
            border-left: 4px solid #0D6E78;
            border-radius: 11px;
            padding: 6px 10px;
        }}
        QLabel#lcValueY {{
            background: #FDF3EB;
            color: #5C2500;
            border: 1px solid #ECC9AD;
            border-left: 4px solid #C45000;
            border-radius: 11px;
            padding: 6px 10px;
        }}
        QLabel#lcValueZ {{
            background: #F4F0FA;
            color: #352052;
            border: 1px solid #CFC2E3;
            border-left: 4px solid #5E3A87;
            border-radius: 11px;
            padding: 6px 10px;
        }}
        QLabel#lcBasePill {{
            background: #FAF7F0;
            color: #364547;
            border: 1px solid #E2DBD0;
            border-radius: 10px;
            padding: 4px 10px;
            font-weight: 600;
        }}
        QLabel#status {{
            background: #F4F8F8;
            color: #1F3C40;
            border: 1px solid #C8DCDF;
            border-radius: 10px;
            padding: 6px 10px;
            font-size: 11px;
            font-weight: 600;
        }}
        QPlainTextEdit#console {{
            background: #FAF8F2;
            color: #213234;
            border: 1px solid #D8DFDD;
            border-radius: 12px;
            padding: 6px 8px;
            selection-background-color: #0F4C54;
            selection-color: #FFFFFF;
        }}
        QPushButton {{
            background: #FFFFFF;
            color: #164047;
            border: 1px solid #A8C4C7;
            border-radius: 12px;
            padding: 5px 13px;
            min-height: 18px;
            font-weight: 600;
        }}
        QPushButton:hover {{
            background: #EEF7F8;
            border-color: #0F4C54;
        }}
        QPushButton:disabled {{
            background: #F1EFE9;
            color: #707D7F;
            border-color: #D7DDD9;
        }}
        QPushButton#tealPillBtn {{
            background: #0F545D;
            color: #FFFFFF;
            border: 1px solid #0B4148;
            border-radius: 12px;
            font-weight: 700;
        }}
        QPushButton#tealPillBtn:hover {{
            background: #146772;
        }}
        QPushButton#tealPillBtn:disabled {{
            background: #CDD9DA;
            color: #5B6E70;
            border-color: #BCCACD;
        }}
        QPushButton#orangePill {{
            background: #C85200;
            color: #FFFFFF;
            border: 1px solid #A14000;
            border-radius: 13px;
            padding: 5px 16px;
            min-height: 18px;
            font-weight: 700;
        }}
        QPushButton#orangePill:hover {{
            background: #DE5D04;
        }}
        QPushButton#orangePill:disabled {{
            background: rgba(255, 255, 255, 0.14);
            color: #B4CCCF;
            border: 1px solid rgba(255, 255, 255, 0.24);
        }}
        QPushButton#headerGhostPill {{
            background: rgba(255, 255, 255, 0.16);
            color: #FFFFFF;
            border: 1px solid rgba(255, 255, 255, 0.45);
            border-radius: 13px;
            padding: 5px 14px;
            min-height: 18px;
            font-weight: 700;
        }}
        QPushButton#headerGhostPill:hover {{
            background: rgba(255, 255, 255, 0.28);
        }}
        QPushButton#headerGhostPill:disabled {{
            background: rgba(255, 255, 255, 0.08);
            color: #AAC3C7;
            border-color: rgba(255, 255, 255, 0.20);
        }}
        QPushButton#headerStopPill {{
            background: #FFFFFF;
            color: #9E1F1F;
            border: 1px solid #F2C4C4;
            border-radius: 13px;
            padding: 5px 15px;
            min-height: 18px;
            font-weight: 700;
        }}
        QPushButton#headerStopPill:hover {{
            background: #FDECEC;
        }}
        QPushButton#headerStopPill:disabled {{
            background: rgba(255, 255, 255, 0.10);
            color: #A7C0C4;
            border: 1px solid rgba(255, 255, 255, 0.22);
        }}
        QLineEdit, QComboBox, QDoubleSpinBox {{
            background: #FFFFFF;
            color: #1D2E30;
            border: 1px solid #C0D1D3;
            border-radius: 11px;
            padding: 5px 8px;
            selection-background-color: #0F4C54;
            selection-color: #FFFFFF;
        }}
        QLineEdit:focus, QComboBox:focus, QDoubleSpinBox:focus {{
            border-color: #0F545D;
        }}
        QLineEdit:disabled, QComboBox:disabled, QDoubleSpinBox:disabled {{
            background: #F1EFEA;
            color: #667577;
            border-color: #D7DDDB;
        }}
        QComboBox {{
            padding-right: 26px;
        }}
        QComboBox::drop-down {{
            subcontrol-origin: padding;
            subcontrol-position: top right;
            width: 24px;
            margin: 2px;
            border: none;
            border-radius: 8px;
            background: rgba(15, 76, 84, 0.10);
        }}
        QComboBox::down-arrow {{
            image: url({down_url});
            width: 12px;
            height: 12px;
        }}
        QAbstractSpinBox {{
            padding-right: 22px;
        }}
        QAbstractSpinBox::up-button, QAbstractSpinBox::down-button {{
            width: 18px;
            border: none;
            border-radius: 4px;
            background: rgba(15, 76, 84, 0.10);
        }}
        QAbstractSpinBox::up-button {{
            subcontrol-origin: border;
            subcontrol-position: top right;
            margin: 3px 3px 1px 0px;
        }}
        QAbstractSpinBox::down-button {{
            subcontrol-origin: border;
            subcontrol-position: bottom right;
            margin: 1px 3px 3px 0px;
        }}
        QAbstractSpinBox::up-arrow {{
            image: url({up_url});
            width: 10px;
            height: 10px;
        }}
        QAbstractSpinBox::down-arrow {{
            image: url({down_url});
            width: 10px;
            height: 10px;
        }}
        QScrollBar:vertical {{
            background: transparent;
            width: 10px;
            margin: 2px;
        }}
        QScrollBar::handle:vertical {{
            background: rgba(15, 76, 84, 0.30);
            border-radius: 5px;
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
