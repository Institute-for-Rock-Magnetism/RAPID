from __future__ import annotations

from typing import TYPE_CHECKING

from rapidpy_common.plots import pg
from PySide6 import QtCore, QtWidgets

from .common import (
    DesignHooks,
    chevron_paths,
    choose_mono_font,
    choose_ui_font,
    create_core_widgets,
    make_scroll_area,
    make_section_label,
)

if TYPE_CHECKING:
    from ..app import MainWindow

# Literal Okabe-Ito luminous dark-mode traces on #090D12:
# Sky Blue (#56B4E9, ~9.0:1), Amber Gold (#F0A500, ~9.5:1), Soft Magenta (#E078B8, ~7.1:1)
TRACE_COLORS = ("#56B4E9", "#F0A500", "#E078B8")


def build_ui(window: "MainWindow", abs_axis: pg.AxisItem) -> DesignHooks:
    lbl_style = create_core_widgets(
        window,
        abs_axis,
        trace_colors=TRACE_COLORS,
        trace_width=2.3,
        plot_bg="#090D12",
        grid_alpha=0.22,
        axis_pen_color="#41556E",
        axis_text_color="#B2C4D8",
        label_style={"font-size": "11pt", "color": "#B2C4D8"},
        legend_bg="#101824EE",
        legend_border="#2E4057",
        legend_text="#E4EEF8",
    )

    root = QtWidgets.QWidget()
    root.setObjectName("designRoot")
    window.setCentralWidget(root)

    outer = QtWidgets.QVBoxLayout(root)
    outer.setContentsMargins(10, 10, 10, 10)
    outer.setSpacing(10)

    # ---------------- Top Instrument Readout Bezel ----------------
    meter_bar = QtWidgets.QFrame()
    meter_bar.setObjectName("bezelCard")
    m_lay = QtWidgets.QHBoxLayout(meter_bar)
    m_lay.setContentsMargins(12, 8, 12, 8)
    m_lay.setSpacing(10)

    brand_col = QtWidgets.QVBoxLayout()
    brand_col.setSpacing(3)
    brand_top = QtWidgets.QHBoxLayout()
    brand_top.setSpacing(6)
    led = QtWidgets.QLabel("●")
    led.setObjectName("ledIdle")
    brand_title = QtWidgets.QLabel("VRM // NIGHT CONSOLE")
    brand_title.setObjectName("consoleBrand")
    brand_top.addWidget(led)
    brand_top.addWidget(brand_title)
    brand_top.addStretch()
    brand_col.addLayout(brand_top)

    window.status_label.setObjectName("nightStatus")
    window.status_label.setMaximumWidth(290)
    brand_col.addWidget(window.status_label)
    m_lay.addLayout(brand_col, stretch=0)

    # 3 Big Monospace Digital Meter Cells
    mono_big = choose_mono_font(13.5)
    mono_big.setBold(True)
    mono_sub = choose_mono_font(8.5)

    for axis_code, val_lbl, base_lbl, cell_obj in (
        ("CH-X", window.value_x, window.baseline_x_label, "meterCellX"),
        ("CH-Y", window.value_y, window.baseline_y_label, "meterCellY"),
        ("CH-Z", window.value_z, window.baseline_z_label, "meterCellZ"),
    ):
        cell = QtWidgets.QFrame()
        cell.setObjectName(cell_obj)
        cell.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Preferred)
        c_v = QtWidgets.QVBoxLayout(cell)
        c_v.setContentsMargins(10, 6, 10, 6)
        c_v.setSpacing(1)

        top_line = QtWidgets.QHBoxLayout()
        tag = QtWidgets.QLabel(axis_code)
        tag.setObjectName("meterTag")
        base_lbl.setObjectName("meterSub")
        base_lbl.setFont(mono_sub)
        base_lbl.setAlignment(QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter)
        top_line.addWidget(tag)
        top_line.addStretch()
        top_line.addWidget(base_lbl)
        c_v.addLayout(top_line)

        val_lbl.setObjectName("meterDigits")
        val_lbl.setFont(mono_big)
        c_v.addWidget(val_lbl)
        m_lay.addWidget(cell, stretch=1)

    outer.addWidget(meter_bar)

    # ---------------- Main Area: Plot+Terminal (Left) | Rack Controls (Right) ----------------
    splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal)
    splitter.setChildrenCollapsible(False)
    splitter.setHandleWidth(8)
    outer.addWidget(splitter, stretch=1)

    # Left: Plot + Bottom Console Terminal
    left_pane = QtWidgets.QWidget()
    left_lay = QtWidgets.QVBoxLayout(left_pane)
    left_lay.setContentsMargins(0, 0, 0, 0)
    left_lay.setSpacing(8)

    plot_bezel = QtWidgets.QFrame()
    plot_bezel.setObjectName("bezelCard")
    pb_lay = QtWidgets.QVBoxLayout(plot_bezel)
    pb_lay.setContentsMargins(8, 8, 8, 8)
    pb_lay.setSpacing(4)

    plot_hdr = QtWidgets.QHBoxLayout()
    scope_lbl = QtWidgets.QLabel("OSCILLOSCOPE // 3-AXIS DECAY TRACE")
    scope_lbl.setObjectName("sectionTitle")
    sample_lbl = QtWidgets.QLabel("0 PTS  |  0.0 s")
    sample_lbl.setObjectName("scopeMeta")
    sample_lbl.setFont(mono_sub)
    plot_hdr.addWidget(scope_lbl)
    plot_hdr.addStretch()
    plot_hdr.addWidget(sample_lbl)
    pb_lay.addLayout(plot_hdr)
    pb_lay.addWidget(window.plot, stretch=1)
    left_lay.addWidget(plot_bezel, stretch=4)

    term_bezel = QtWidgets.QFrame()
    term_bezel.setObjectName("bezelCard")
    term_bezel.setMaximumHeight(135)
    t_lay = QtWidgets.QVBoxLayout(term_bezel)
    t_lay.setContentsMargins(10, 6, 10, 8)
    t_lay.setSpacing(4)
    t_lay.addWidget(make_section_label("> SYSTEM TERMINAL"))
    window.console_output.setMinimumHeight(68)
    t_lay.addWidget(window.console_output, stretch=1)
    left_lay.addWidget(term_bezel, stretch=1)

    # Right: Instrument Control Rack
    right_host = QtWidgets.QWidget()
    right_host.setObjectName("scrollHost")
    rh_lay = QtWidgets.QVBoxLayout(right_host)
    rh_lay.setContentsMargins(4, 0, 0, 0)
    rh_lay.setSpacing(0)

    rack_card = QtWidgets.QFrame()
    rack_card.setObjectName("bezelCard")
    rack_card.setMinimumWidth(332)
    r_lay = QtWidgets.QVBoxLayout(rack_card)
    r_lay.setContentsMargins(12, 12, 12, 12)
    r_lay.setSpacing(9)

    # Run Control Block (top of rack for instant lab access)
    r_lay.addWidget(make_section_label("RUN CONTROL"))
    window.baseline_btn.setObjectName("amberOutlineBtn")
    r_lay.addWidget(window.baseline_btn)
    run_row = QtWidgets.QHBoxLayout()
    run_row.setSpacing(6)
    window.start_btn.setObjectName("cyanActionBtn")
    window.stop_btn.setObjectName("crimsonStopBtn")
    run_row.addWidget(window.start_btn, stretch=2)
    run_row.addWidget(window.stop_btn, stretch=1)
    r_lay.addLayout(run_row)

    # Acquisition Block
    r_lay.addWidget(make_section_label("ACQUISITION"))
    acq_grid = QtWidgets.QGridLayout()
    acq_grid.setHorizontalSpacing(6)
    acq_grid.setVerticalSpacing(3)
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
    r_lay.addLayout(acq_grid)

    # SQUID Interface Block
    r_lay.addWidget(make_section_label("SQUID INTERFACE"))
    port_row = QtWidgets.QHBoxLayout()
    port_row.setSpacing(6)
    port_row.addWidget(window.port_combo, stretch=1)
    port_row.addWidget(window.refresh_btn)
    port_row.addWidget(window.find_btn)
    r_lay.addLayout(port_row)

    conn_row = QtWidgets.QHBoxLayout()
    conn_row.setSpacing(6)
    window.connect_btn.setObjectName("cyanActionBtn")
    conn_row.addWidget(window.connect_btn, stretch=1)
    conn_row.addWidget(window.disconnect_btn, stretch=1)
    r_lay.addLayout(conn_row)

    # Calibration Block
    r_lay.addWidget(make_section_label("CALIBRATION"))
    cal_grid = QtWidgets.QGridLayout()
    cal_grid.setHorizontalSpacing(6)
    cal_grid.setVerticalSpacing(2)
    for col, (txt, sp) in enumerate((("X Cal", window.cal_x), ("Y Cal", window.cal_y), ("Z Cal", window.cal_z))):
        l = QtWidgets.QLabel(txt)
        l.setObjectName("fieldLabel")
        cal_grid.addWidget(l, 0, col)
        cal_grid.addWidget(sp, 1, col)
        cal_grid.setColumnStretch(col, 1)
    r_lay.addLayout(cal_grid)

    rf_row = QtWidgets.QHBoxLayout()
    rf_row.setSpacing(8)
    rf_lbl = QtWidgets.QLabel("Range Factor")
    rf_lbl.setObjectName("fieldLabel")
    rf_row.addWidget(rf_lbl)
    rf_row.addWidget(window.range_fact_spin, stretch=1)
    r_lay.addLayout(rf_row)

    ini_row = QtWidgets.QHBoxLayout()
    ini_row.setSpacing(6)
    ini_row.addWidget(window.ini_path_edit, stretch=1)
    ini_row.addWidget(window.load_ini_btn)
    r_lay.addLayout(ini_row)

    # Data Output Block
    r_lay.addWidget(make_section_label("DATA OUTPUT"))
    csv_row = QtWidgets.QHBoxLayout()
    csv_row.setSpacing(6)
    csv_row.addWidget(window.file_edit, stretch=1)
    csv_row.addWidget(window.browse_btn)
    r_lay.addLayout(csv_row)
    r_lay.addStretch(1)

    rh_lay.addWidget(rack_card)
    right_scroll = make_scroll_area(right_host)
    right_scroll.setMinimumWidth(346)

    splitter.addWidget(left_pane)
    splitter.addWidget(right_scroll)
    splitter.setStretchFactor(0, 1)
    splitter.setStretchFactor(1, 0)
    splitter.setSizes([960, 355])

    count = [0]

    def _on_sample(t: float, _x: float, _y: float, _z: float, unit: str) -> None:
        count[0] += 1
        sample_lbl.setText(f"{count[0]} PTS  |  {t:.1f} s  |  {unit.upper()}")

    def _on_logging(active: bool) -> None:
        led.setObjectName("ledActive" if active else "ledIdle")
        led.style().unpolish(led)
        led.style().polish(led)

    def _on_reset() -> None:
        count[0] = 0
        sample_lbl.setText("0 PTS  |  0.0 s")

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
    down_url, up_url = chevron_paths("light")

    app.setStyleSheet(
        f"""
        QWidget {{
            background: #0B0F15;
            color: #E4EDF7;
        }}
        QLabel {{
            background: transparent;
        }}
        QWidget#scrollHost, QScrollArea#panelScroll,
        QScrollArea#panelScroll > QWidget > QWidget {{
            background: transparent;
            border: none;
        }}
        QFrame#bezelCard {{
            background: #121A24;
            border: 1px solid #243244;
            border-radius: 12px;
        }}
        QLabel#consoleBrand {{
            color: #F0F6FC;
            font-size: 13.5px;
            font-weight: 700;
            letter-spacing: 0.9px;
        }}
        QLabel#ledIdle {{
            color: #56B4E9;
            font-size: 13px;
        }}
        QLabel#ledActive {{
            color: #F0A500;
            font-size: 13px;
        }}
        QLabel#nightStatus {{
            color: #A5B8CC;
            font-size: 11px;
        }}
        QFrame#meterCellX {{
            background: #090D12;
            border: 1px solid #25364A;
            border-top: 3px solid #56B4E9;
            border-radius: 8px;
        }}
        QFrame#meterCellY {{
            background: #090D12;
            border: 1px solid #3D3520;
            border-top: 3px solid #F0A500;
            border-radius: 8px;
        }}
        QFrame#meterCellZ {{
            background: #090D12;
            border: 1px solid #3E283A;
            border-top: 3px solid #E078B8;
            border-radius: 8px;
        }}
        QLabel#meterTag {{
            color: #9FB2C6;
            font-size: 10px;
            font-weight: 700;
            letter-spacing: 0.8px;
        }}
        QLabel#meterSub {{
            color: #9DB2C7;
        }}
        QLabel#meterDigits {{
            color: #F4F8FC;
        }}
        QLabel#sectionTitle {{
            color: #7DC4EC;
            font-size: 10px;
            font-weight: 700;
            letter-spacing: 1.0px;
            padding-top: 2px;
        }}
        QLabel#scopeMeta {{
            color: #A3B7CC;
        }}
        QLabel#fieldLabel {{
            color: #A5B7CA;
            font-size: 10.5px;
            font-weight: 600;
        }}
        QPlainTextEdit#console {{
            background: #090D12;
            color: #C9DAEA;
            border: 1px solid #223042;
            border-radius: 8px;
            padding: 5px 8px;
            selection-background-color: #1D6E9E;
            selection-color: #FFFFFF;
        }}
        QPushButton {{
            background: #1B2635;
            color: #E4EDF7;
            border: 1px solid #32445A;
            border-radius: 8px;
            padding: 6px 11px;
            font-weight: 600;
        }}
        QPushButton:hover {{
            background: #243347;
            border-color: #56B4E9;
        }}
        QPushButton:disabled {{
            background: #141C27;
            color: #728599;
            border-color: #202C3C;
        }}
        QPushButton#cyanActionBtn {{
            background: #0F6A9A;
            color: #FFFFFF;
            border: 1px solid #3595C7;
            font-weight: 700;
        }}
        QPushButton#cyanActionBtn:hover {{
            background: #147DB4;
        }}
        QPushButton#cyanActionBtn:disabled {{
            background: #172736;
            color: #7790A6;
            border-color: #23374A;
        }}
        QPushButton#amberOutlineBtn {{
            background: #241E11;
            color: #FFD166;
            border: 1px solid #C88A00;
            font-weight: 700;
            padding: 7px 12px;
        }}
        QPushButton#amberOutlineBtn:hover {{
            background: #332914;
            border-color: #F0A500;
        }}
        QPushButton#amberOutlineBtn:disabled {{
            background: #181C23;
            color: #7D8996;
            border-color: #263140;
        }}
        QPushButton#crimsonStopBtn {{
            background: #A92738;
            color: #FFFFFF;
            border: 1px solid #D94E60;
            font-weight: 700;
        }}
        QPushButton#crimsonStopBtn:hover {{
            background: #C43144;
        }}
        QPushButton#crimsonStopBtn:disabled {{
            background: #181E27;
            color: #738496;
            border-color: #24303F;
        }}
        QLineEdit, QComboBox, QDoubleSpinBox {{
            background: #090D12;
            color: #EDF4FB;
            border: 1px solid #2B3C50;
            border-radius: 7px;
            padding: 4px 6px;
            selection-background-color: #0F6A9A;
            selection-color: #FFFFFF;
        }}
        QLineEdit:focus, QComboBox:focus, QDoubleSpinBox:focus {{
            border-color: #56B4E9;
        }}
        QLineEdit:disabled, QComboBox:disabled, QDoubleSpinBox:disabled {{
            background: #0D1219;
            color: #7A8DA1;
            border-color: #1F2B3A;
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
            border-radius: 5px;
            background: #1B2736;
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
            background: #1B2736;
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
        QComboBox QAbstractItemView {{
            background: #121A24;
            color: #EDF4FB;
            border: 1px solid #354A63;
            selection-background-color: #0F6A9A;
            selection-color: #FFFFFF;
        }}
        QSplitter::handle {{
            background: #1F2C3D;
            border-radius: 3px;
            margin: 24px 1px;
        }}
        QSplitter::handle:hover {{
            background: #56B4E9;
        }}
        QScrollBar:vertical {{
            background: transparent;
            width: 10px;
            margin: 2px;
        }}
        QScrollBar::handle:vertical {{
            background: #2D3F54;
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
