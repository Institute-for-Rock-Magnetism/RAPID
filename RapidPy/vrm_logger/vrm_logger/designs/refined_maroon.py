from __future__ import annotations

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

# Colorblind-safe UMN-harmonized traces on warm ivory (#FCF9F4):
# Maroon (#7A0219, ~10.4:1), Cerulean Blue (#0066A1, ~6.1:1), Rich Ochre (#B36200, ~4.7:1)
TRACE_COLORS = ("#7A0219", "#0066A1", "#B36200")


def build_ui(window: "MainWindow", abs_axis: pg.AxisItem) -> DesignHooks:
    lbl_style = create_core_widgets(
        window,
        abs_axis,
        trace_colors=TRACE_COLORS,
        trace_width=2.3,
        plot_bg="#FCF9F4",
        grid_alpha=0.22,
        axis_pen_color="#8C7E79",
        axis_text_color="#4A3F3D",
        label_style={"font-size": "11pt", "color": "#4A3F3D"},
        legend_bg="#FFFFFFE8",
        legend_border="#D8CCC2",
        legend_text="#2B2321",
    )

    root = QtWidgets.QWidget()
    root.setObjectName("designRoot")
    window.setCentralWidget(root)

    outer = QtWidgets.QHBoxLayout(root)
    outer.setContentsMargins(12, 12, 12, 12)
    outer.setSpacing(0)

    splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal)
    splitter.setChildrenCollapsible(False)
    splitter.setHandleWidth(10)
    outer.addWidget(splitter)

    # ---------------- Left Sidebar Card ----------------
    left_host = QtWidgets.QWidget()
    left_host.setObjectName("scrollHost")
    left_host_layout = QtWidgets.QVBoxLayout(left_host)
    left_host_layout.setContentsMargins(0, 0, 4, 0)
    left_host_layout.setSpacing(0)

    controls_card = QtWidgets.QFrame()
    controls_card.setObjectName("card")
    controls_card.setMinimumWidth(342)
    controls_layout = QtWidgets.QVBoxLayout(controls_card)
    controls_layout.setContentsMargins(12, 9, 12, 10)
    controls_layout.setSpacing(6)

    # Gold top accent rule
    gold_bar = QtWidgets.QFrame()
    gold_bar.setObjectName("goldRule")
    gold_bar.setFixedHeight(3)
    controls_layout.addWidget(gold_bar)

    # Header block
    header_row = QtWidgets.QHBoxLayout()
    header_row.setSpacing(8)
    title_col = QtWidgets.QVBoxLayout()
    title_col.setSpacing(1)
    title = QtWidgets.QLabel("VRM Decay Logger")
    title.setObjectName("title")
    subtitle = QtWidgets.QLabel(
        "Simulated 2G SQUID · CSV under SIMULATED"
        if window._simulated
        else "Three-axis 2G SQUID live decay & CSV logger"
    )
    subtitle.setObjectName("subtitle")
    subtitle.setWordWrap(True)
    title_col.addWidget(title)
    title_col.addWidget(subtitle)
    header_row.addLayout(title_col, stretch=1)

    mode_badge = QtWidgets.QLabel("SIMULATED" if window._simulated else "LIVE")
    mode_badge.setObjectName("modeBadgeSim" if window._simulated else "modeBadgeLive")
    mode_badge.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
    header_row.addWidget(mode_badge, alignment=QtCore.Qt.AlignmentFlag.AlignTop)
    controls_layout.addLayout(header_row)

    # Section 1: Connection
    conn_box = QtWidgets.QFrame()
    conn_box.setObjectName("sectionBox")
    conn_lay = QtWidgets.QVBoxLayout(conn_box)
    conn_lay.setContentsMargins(9, 6, 9, 7)
    conn_lay.setSpacing(5)
    conn_lay.addWidget(make_section_label("CONNECTION"))

    port_row = QtWidgets.QHBoxLayout()
    port_row.setSpacing(6)
    port_row.addWidget(window.port_combo, stretch=1)
    port_row.addWidget(window.refresh_btn)
    port_row.addWidget(window.find_btn)
    conn_lay.addLayout(port_row)

    conn_btns = QtWidgets.QHBoxLayout()
    conn_btns.setSpacing(6)
    conn_btns.addWidget(window.connect_btn, stretch=1)
    conn_btns.addWidget(window.disconnect_btn, stretch=1)
    conn_lay.addLayout(conn_btns)
    controls_layout.addWidget(conn_box)

    # Section 2: Acquisition & Output
    acq_box = QtWidgets.QFrame()
    acq_box.setObjectName("sectionBox")
    acq_lay = QtWidgets.QVBoxLayout(acq_box)
    acq_lay.setContentsMargins(9, 6, 9, 7)
    acq_lay.setSpacing(5)
    acq_lay.addWidget(make_section_label("ACQUISITION & OUTPUT"))

    acq_grid = QtWidgets.QGridLayout()
    acq_grid.setHorizontalSpacing(8)
    acq_grid.setVerticalSpacing(3)
    for col, text in enumerate(("Interval", "Step Scale", "Units")):
        lbl = QtWidgets.QLabel(text)
        lbl.setObjectName("fieldLabel")
        acq_grid.addWidget(lbl, 0, col)
    acq_grid.addWidget(window.interval_spin, 1, 0)
    acq_grid.addWidget(window.spacing_combo, 1, 1)
    acq_grid.addWidget(window.unit_combo, 1, 2)
    acq_grid.addWidget(window._make_field_label("Settle", window.read_delay_spin), 0, 3)
    acq_grid.addWidget(window.read_delay_spin, 1, 3)
    acq_grid.setColumnStretch(0, 1)
    acq_grid.setColumnStretch(1, 1)
    acq_grid.setColumnStretch(2, 1)
    acq_lay.addLayout(acq_grid)

    csv_lbl = QtWidgets.QLabel("CSV Output Path")
    csv_lbl.setObjectName("fieldLabel")
    acq_lay.addWidget(csv_lbl)
    file_row = QtWidgets.QHBoxLayout()
    file_row.setSpacing(6)
    file_row.addWidget(window.file_edit, stretch=1)
    file_row.addWidget(window.browse_btn)
    acq_lay.addLayout(file_row)
    controls_layout.addWidget(acq_box)

    # Section 3: Calibration
    cal_box = QtWidgets.QFrame()
    cal_box.setObjectName("sectionBox")
    cal_lay = QtWidgets.QVBoxLayout(cal_box)
    cal_lay.setContentsMargins(9, 6, 9, 7)
    cal_lay.setSpacing(5)
    cal_lay.addWidget(make_section_label("CALIBRATION"))

    cal_grid = QtWidgets.QGridLayout()
    cal_grid.setHorizontalSpacing(6)
    cal_grid.setVerticalSpacing(2)
    for col, (text, spin) in enumerate((("X Cal", window.cal_x), ("Y Cal", window.cal_y), ("Z Cal", window.cal_z))):
        lbl = QtWidgets.QLabel(text)
        lbl.setObjectName("fieldLabel")
        cal_grid.addWidget(lbl, 0, col)
        cal_grid.addWidget(spin, 1, col)
        cal_grid.setColumnStretch(col, 1)
    cal_lay.addLayout(cal_grid)

    rf_row = QtWidgets.QHBoxLayout()
    rf_row.setSpacing(8)
    rf_lbl = QtWidgets.QLabel("Range Factor")
    rf_lbl.setObjectName("fieldLabel")
    rf_row.addWidget(rf_lbl)
    rf_row.addWidget(window.range_fact_spin, stretch=1)
    cal_lay.addLayout(rf_row)

    ini_row = QtWidgets.QHBoxLayout()
    ini_row.setSpacing(6)
    ini_row.addWidget(window.ini_path_edit, stretch=1)
    ini_row.addWidget(window.load_ini_btn)
    cal_lay.addLayout(ini_row)
    controls_layout.addWidget(cal_box)

    # Section 4: Baseline & Run Control
    run_box = QtWidgets.QFrame()
    run_box.setObjectName("sectionBox")
    run_lay = QtWidgets.QVBoxLayout(run_box)
    run_lay.setContentsMargins(9, 6, 9, 7)
    run_lay.setSpacing(5)

    base_hdr = QtWidgets.QHBoxLayout()
    base_hdr.addWidget(make_section_label("BASELINE & RUN"))
    base_hdr.addStretch()
    base_hdr.addWidget(window.baseline_btn)
    run_lay.addLayout(base_hdr)

    mono_small = choose_mono_font(8.5)
    base_row = QtWidgets.QHBoxLayout()
    base_row.setSpacing(5)
    for lbl in (window.baseline_x_label, window.baseline_y_label, window.baseline_z_label):
        lbl.setObjectName("baselinePill")
        lbl.setFont(mono_small)
        lbl.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        lbl.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Preferred)
        base_row.addWidget(lbl)
    run_lay.addLayout(base_row)

    actions = QtWidgets.QHBoxLayout()
    actions.setSpacing(6)
    actions.addWidget(window.start_btn, stretch=2)
    actions.addWidget(window.stop_btn, stretch=1)
    run_lay.addLayout(actions)
    controls_layout.addWidget(run_box)

    # Status & Console
    controls_layout.addWidget(window.status_label)
    controls_layout.addWidget(make_section_label("CONSOLE"))
    window.console_output.setMinimumHeight(74)
    controls_layout.addWidget(window.console_output, stretch=1)

    left_host_layout.addWidget(controls_card)
    left_scroll = make_scroll_area(left_host)
    left_scroll.setMinimumWidth(356)

    # ---------------- Right Main Plot Card ----------------
    view_card = QtWidgets.QFrame()
    view_card.setObjectName("card")
    view_card.setSizePolicy(
        QtWidgets.QSizePolicy.Policy.Expanding,
        QtWidgets.QSizePolicy.Policy.Expanding,
    )
    view_layout = QtWidgets.QVBoxLayout(view_card)
    view_layout.setContentsMargins(14, 12, 14, 12)
    view_layout.setSpacing(10)

    # Plot header bar
    plot_hdr = QtWidgets.QHBoxLayout()
    plot_hdr.setSpacing(8)
    plot_title = QtWidgets.QLabel("Live 3-Axis VRM Decay")
    plot_title.setObjectName("plotTitle")
    unit_badge = QtWidgets.QLabel("Moment (emu)")
    unit_badge.setObjectName("unitBadge")
    sample_badge = QtWidgets.QLabel("0 samples")
    sample_badge.setObjectName("metaBadge")
    plot_hdr.addWidget(plot_title)
    plot_hdr.addStretch()
    plot_hdr.addWidget(sample_badge)
    plot_hdr.addWidget(unit_badge)
    view_layout.addLayout(plot_hdr)

    # Axis live readout cards
    mono_val = choose_mono_font(10.5)
    mono_val.setBold(True)
    value_row = QtWidgets.QHBoxLayout()
    value_row.setSpacing(8)
    for lbl, obj_name in (
        (window.value_x, "axisReadoutX"),
        (window.value_y, "axisReadoutY"),
        (window.value_z, "axisReadoutZ"),
    ):
        lbl.setObjectName(obj_name)
        lbl.setFont(mono_val)
        lbl.setAlignment(QtCore.Qt.AlignmentFlag.AlignVCenter | QtCore.Qt.AlignmentFlag.AlignLeft)
        lbl.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Fixed)
        value_row.addWidget(lbl)
    view_layout.addLayout(value_row)

    # Plot frame wrapper
    plot_frame = QtWidgets.QFrame()
    plot_frame.setObjectName("plotFrame")
    pf_lay = QtWidgets.QVBoxLayout(plot_frame)
    pf_lay.setContentsMargins(4, 4, 4, 4)
    pf_lay.addWidget(window.plot)
    view_layout.addWidget(plot_frame, stretch=1)

    splitter.addWidget(left_scroll)
    splitter.addWidget(view_card)
    splitter.setStretchFactor(0, 0)
    splitter.setStretchFactor(1, 1)
    splitter.setSizes([380, 960])

    apply_soft_shadow(controls_card, blur=26, dy=6, rgba=(45, 22, 24, 34))
    apply_soft_shadow(view_card, blur=26, dy=6, rgba=(45, 22, 24, 34))

    sample_count = [0]

    def _on_sample(t: float, _x: float, _y: float, _z: float, unit: str) -> None:
        sample_count[0] += 1
        sample_badge.setText(f"{sample_count[0]} samples · {t:.1f} s")
        unit_badge.setText("Moment (emu)" if unit == "Moment" else "Voltage (V)")

    def _on_units(unit: str) -> None:
        unit_badge.setText("Moment (emu)" if unit == "Moment" else "Voltage (V)")

    def _on_reset() -> None:
        sample_count[0] = 0
        sample_badge.setText("0 samples")

    return DesignHooks(
        plot_label_style=lbl_style,
        on_sample=_on_sample,
        on_units_changed=_on_units,
        on_reset_plot=_on_reset,
    )


def apply_style(window: "MainWindow") -> None:
    app = QtWidgets.QApplication.instance()
    if app is None:
        return
    app.setStyle("Fusion")
    app.setFont(choose_ui_font(9.2))
    window.setFont(choose_ui_font(9.2))
    down_url, up_url = chevron_paths("maroon")

    app.setStyleSheet(
        f"""
        QWidget {{
            background: #F3EEE2;
            color: #241D1B;
        }}
        QLabel {{
            background: transparent;
        }}
        QWidget#scrollHost, QScrollArea#panelScroll,
        QScrollArea#panelScroll > QWidget > QWidget {{
            background: transparent;
            border: none;
        }}
        QFrame#card {{
            background: #FFFFFF;
            border: 1px solid #DFCFC5;
            border-radius: 18px;
        }}
        QFrame#goldRule {{
            background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #7A0219, stop:0.55 #D9A100, stop:1 #FFCD34);
            border: none;
            border-radius: 2px;
        }}
        QFrame#sectionBox {{
            background: #FAF6EE;
            border: 1px solid #E8DDD2;
            border-radius: 12px;
        }}
        QFrame#plotFrame {{
            background: #FCF9F4;
            border: 1px solid #E3D6CB;
            border-radius: 12px;
        }}
        QLabel#title {{
            font-size: 19px;
            font-weight: 700;
            color: #7A0219;
        }}
        QLabel#subtitle {{
            font-size: 11px;
            color: #5C4F4B;
        }}
        QLabel#plotTitle {{
            font-size: 15px;
            font-weight: 700;
            color: #2B201E;
        }}
        QLabel#sectionTitle {{
            font-size: 10px;
            font-weight: 700;
            color: #7A0219;
            letter-spacing: 0.8px;
        }}
        QLabel#fieldLabel {{
            font-size: 10.5px;
            font-weight: 600;
            color: #4E423E;
        }}
        QLabel#modeBadgeSim {{
            background: #FFF3CC;
            color: #6B4700;
            border: 1px solid #E0B228;
            border-radius: 10px;
            padding: 3px 9px;
            font-size: 10px;
            font-weight: 700;
        }}
        QLabel#modeBadgeLive {{
            background: #FBE9ED;
            color: #7A0219;
            border: 1px solid #D99BA7;
            border-radius: 10px;
            padding: 3px 9px;
            font-size: 10px;
            font-weight: 700;
        }}
        QLabel#unitBadge {{
            background: #F6ECEF;
            color: #7A0219;
            border: 1px solid #DFC2C9;
            border-radius: 10px;
            padding: 3px 10px;
            font-size: 11px;
            font-weight: 700;
        }}
        QLabel#metaBadge {{
            background: #F6F1E6;
            color: #4E433F;
            border: 1px solid #E2D7C7;
            border-radius: 10px;
            padding: 3px 10px;
            font-size: 11px;
            font-weight: 600;
        }}
        QLabel#axisReadoutX {{
            background: #FCF7F8;
            color: #231B1A;
            border: 1px solid #E5CFD4;
            border-left: 4px solid #7A0219;
            border-radius: 10px;
            padding: 7px 11px;
        }}
        QLabel#axisReadoutY {{
            background: #F4F9FC;
            color: #1B242B;
            border: 1px solid #C8DDE9;
            border-left: 4px solid #0066A1;
            border-radius: 10px;
            padding: 7px 11px;
        }}
        QLabel#axisReadoutZ {{
            background: #FDF8F0;
            color: #261E16;
            border: 1px solid #E8D5B8;
            border-left: 4px solid #B36200;
            border-radius: 10px;
            padding: 7px 11px;
        }}
        QLabel#baselinePill {{
            background: #FFFFFF;
            color: #362D2A;
            border: 1px solid #E0D2C5;
            border-radius: 8px;
            padding: 5px 6px;
            font-weight: 600;
        }}
        QLabel#status {{
            background: #F7F1E7;
            color: #3A2E2B;
            border: 1px solid #DFD2C3;
            border-radius: 9px;
            padding: 6px 10px;
            font-size: 11px;
            font-weight: 600;
        }}
        QPlainTextEdit#console {{
            background: #FCF9F4;
            color: #231C19;
            border: 1px solid #DECFC3;
            border-radius: 10px;
            padding: 6px 8px;
            selection-background-color: #7A0219;
            selection-color: #FFFFFF;
        }}
        QPushButton {{
            background: #FFFFFF;
            color: #2B211F;
            border: 1px solid #C9B1B5;
            border-radius: 10px;
            padding: 6px 12px;
            font-weight: 600;
        }}
        QPushButton:hover {{
            background: #FDF7F8;
            border-color: #7A0219;
        }}
        QPushButton:pressed {{
            background: #F4E7EA;
        }}
        QPushButton:disabled {{
            background: #F2ECE6;
            color: #7D706B;
            border-color: #DDD3CA;
        }}
        QPushButton#accent, QPushButton#primaryAction {{
            background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #8A0620, stop:1 #6A0115);
            color: #FFFFFF;
            border: 1px solid #5E0012;
            font-weight: 700;
        }}
        QPushButton#accent:hover, QPushButton#primaryAction:hover {{
            background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #9E0A28, stop:1 #7A0219);
        }}
        QPushButton#accent:disabled, QPushButton#primaryAction:disabled {{
            background: #D8C7CA;
            color: #6B575B;
            border-color: #CBB7BB;
        }}
        QPushButton#secondaryAccent {{
            background: #FFF6D6;
            color: #5C3D00;
            border: 1px solid #D4A118;
            font-weight: 700;
            padding: 5px 11px;
        }}
        QPushButton#secondaryAccent:hover {{
            background: #FFEDB3;
        }}
        QPushButton#secondaryAccent:disabled {{
            background: #F3EDE0;
            color: #7D7060;
            border-color: #DED5C2;
        }}
        QPushButton#dangerAction {{
            background: #FFFFFF;
            color: #8F1024;
            border: 1.5px solid #8F1024;
            font-weight: 700;
        }}
        QPushButton#dangerAction:hover {{
            background: #8F1024;
            color: #FFFFFF;
        }}
        QPushButton#dangerAction:disabled {{
            background: #F2ECE6;
            color: #7D706B;
            border: 1px solid #DDD3CA;
        }}
        QLineEdit, QComboBox, QDoubleSpinBox {{
            background: #FFFFFF;
            color: #241D1B;
            border: 1px solid #D3C1B8;
            border-radius: 8px;
            padding: 4px 6px;
            selection-background-color: #7A0219;
            selection-color: #FFFFFF;
        }}
        QLineEdit:focus, QComboBox:focus, QDoubleSpinBox:focus {{
            border-color: #7A0219;
        }}
        QLineEdit:disabled, QComboBox:disabled, QDoubleSpinBox:disabled {{
            background: #EFEAE3;
            color: #6E625D;
            border-color: #DCD3CA;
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
            border-radius: 6px;
            background: rgba(122, 2, 25, 0.08);
        }}
        QComboBox::down-arrow {{
            image: url({down_url});
            width: 11px;
            height: 11px;
        }}
        QAbstractSpinBox {{
            padding-right: 17px;
        }}
        QAbstractSpinBox::up-button, QAbstractSpinBox::down-button {{
            width: 15px;
            border: none;
            border-radius: 3px;
            background: rgba(122, 2, 25, 0.08);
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
        QSplitter::handle {{
            background: rgba(122, 2, 25, 0.14);
            border-radius: 4px;
            margin: 24px 2px;
        }}
        QSplitter::handle:hover {{
            background: rgba(122, 2, 25, 0.34);
        }}
        QScrollBar:vertical {{
            background: transparent;
            width: 10px;
            margin: 2px;
        }}
        QScrollBar::handle:vertical {{
            background: rgba(122, 2, 25, 0.28);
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
