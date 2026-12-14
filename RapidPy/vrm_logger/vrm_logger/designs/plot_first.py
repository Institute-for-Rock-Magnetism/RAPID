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

# Tableau/Okabe-Ito colorblind-safe crisp traces on pure studio white (#FFFFFF):
# Cobalt Blue (#006BA4, ~5.7:1), Burnt Orange (#C85200, ~4.8:1), Deep Plum (#7A2E6F, ~8.6:1)
TRACE_COLORS = ("#006BA4", "#C85200", "#7A2E6F")


def build_ui(window: "MainWindow", abs_axis: pg.AxisItem) -> DesignHooks:
    lbl_style = create_core_widgets(
        window,
        abs_axis,
        trace_colors=TRACE_COLORS,
        trace_width=2.2,
        plot_bg="#FFFFFF",
        grid_alpha=0.18,
        axis_pen_color="#788494",
        axis_text_color="#2D3745",
        label_style={"font-size": "11pt", "color": "#2D3745"},
        legend_bg="#FFFFFFF2",
        legend_border="#CFD8E3",
        legend_text="#1D2633",
    )

    root = QtWidgets.QWidget()
    root.setObjectName("designRoot")
    window.setCentralWidget(root)

    vbox = QtWidgets.QVBoxLayout(root)
    vbox.setContentsMargins(0, 0, 0, 0)
    vbox.setSpacing(0)

    # ---------------- Slim Top Command Toolbar ----------------
    toolbar = QtWidgets.QFrame()
    toolbar.setObjectName("topToolbar")
    toolbar.setFixedHeight(50)
    tb = QtWidgets.QHBoxLayout(toolbar)
    tb.setContentsMargins(14, 7, 14, 7)
    tb.setSpacing(8)

    brand = QtWidgets.QLabel("VRM")
    brand.setObjectName("brandMark")
    tb.addWidget(brand)

    mode_tag = QtWidgets.QLabel("SIM" if window._simulated else "SQUID")
    mode_tag.setObjectName("toolbarModeChip")
    tb.addWidget(mode_tag)

    tb.addWidget(_vsep())

    # Inline fast-access acquisition parameters
    for text, widget, width in (
        ("Units", window.unit_combo, 92),
        ("Interval", window.interval_spin, 94),
        ("Settle", window.read_delay_spin, 86),
        ("Scale", window.spacing_combo, 86),
    ):
        lbl = QtWidgets.QLabel(text)
        lbl.setObjectName("toolbarLabel")
        widget.setFixedWidth(width)
        tb.addWidget(lbl)
        tb.addWidget(widget)

    tb.addWidget(_vsep())

    window.baseline_btn.setObjectName("tbSecondaryBtn")
    window.start_btn.setObjectName("tbPrimaryBtn")
    window.stop_btn.setObjectName("tbStopBtn")
    tb.addWidget(window.baseline_btn)
    tb.addWidget(window.start_btn)
    tb.addWidget(window.stop_btn)

    tb.addStretch(1)

    drawer_btn = QtWidgets.QPushButton("Hide Drawer ▸")
    drawer_btn.setObjectName("drawerToggle")
    drawer_btn.setCheckable(True)
    drawer_btn.setChecked(True)
    tb.addWidget(drawer_btn)

    vbox.addWidget(toolbar)

    # ---------------- Compact Telemetry Sub-Bar ----------------
    strip = QtWidgets.QFrame()
    strip.setObjectName("telemetryStrip")
    strip.setFixedHeight(36)
    st = QtWidgets.QHBoxLayout(strip)
    st.setContentsMargins(14, 4, 14, 4)
    st.setSpacing(8)

    mono_val = choose_mono_font(9.5)
    mono_val.setBold(True)
    for lbl, obj_name in (
        (window.value_x, "stripReadoutX"),
        (window.value_y, "stripReadoutY"),
        (window.value_z, "stripReadoutZ"),
    ):
        lbl.setObjectName(obj_name)
        lbl.setFont(mono_val)
        st.addWidget(lbl)

    st.addStretch(1)

    pts_chip = QtWidgets.QLabel("0 pts")
    pts_chip.setObjectName("stripMeta")
    pts_chip.setFont(choose_mono_font(8.8))
    st.addWidget(pts_chip)

    window.status_label.setObjectName("stripStatus")
    window.status_label.setWordWrap(False)
    st.addWidget(window.status_label)

    vbox.addWidget(strip)

    # ---------------- Dominant Plot Canvas + Narrow Collapsible Drawer ----------------
    workspace = QtWidgets.QWidget()
    workspace.setObjectName("workspaceBody")
    ws_lay = QtWidgets.QHBoxLayout(workspace)
    ws_lay.setContentsMargins(0, 0, 0, 0)
    ws_lay.setSpacing(0)

    # Plot container takes maximum area
    plot_container = QtWidgets.QFrame()
    plot_container.setObjectName("plotStage")
    pc_lay = QtWidgets.QVBoxLayout(plot_container)
    pc_lay.setContentsMargins(10, 8, 10, 8)
    pc_lay.setSpacing(0)
    pc_lay.addWidget(window.plot)
    ws_lay.addWidget(plot_container, stretch=1)

    # Narrow Collapsible Right Drawer
    drawer_frame = QtWidgets.QFrame()
    drawer_frame.setObjectName("sideDrawer")
    drawer_frame.setFixedWidth(308)
    df_lay = QtWidgets.QVBoxLayout(drawer_frame)
    df_lay.setContentsMargins(0, 0, 0, 0)
    df_lay.setSpacing(0)

    drawer_inner = QtWidgets.QWidget()
    drawer_inner.setObjectName("drawerInner")
    di_lay = QtWidgets.QVBoxLayout(drawer_inner)
    di_lay.setContentsMargins(12, 10, 12, 10)
    di_lay.setSpacing(8)

    # Baseline summary inside drawer
    di_lay.addWidget(make_section_label("BASELINE REFERENCE"))
    mono_base = choose_mono_font(8.5)
    base_box = QtWidgets.QFrame()
    base_box.setObjectName("drawerSubCard")
    bb_lay = QtWidgets.QVBoxLayout(base_box)
    bb_lay.setContentsMargins(8, 6, 8, 6)
    bb_lay.setSpacing(3)
    for lbl in (window.baseline_x_label, window.baseline_y_label, window.baseline_z_label):
        lbl.setObjectName("drawerBaseLine")
        lbl.setFont(mono_base)
        bb_lay.addWidget(lbl)
    di_lay.addWidget(base_box)

    # Serial Connection
    di_lay.addWidget(make_section_label("HARDWARE LINK"))
    port_row = QtWidgets.QHBoxLayout()
    port_row.setSpacing(5)
    port_row.addWidget(window.port_combo, stretch=1)
    port_row.addWidget(window.refresh_btn)
    port_row.addWidget(window.find_btn)
    di_lay.addLayout(port_row)

    conn_row = QtWidgets.QHBoxLayout()
    conn_row.setSpacing(5)
    window.connect_btn.setObjectName("tbPrimaryBtn")
    conn_row.addWidget(window.connect_btn, stretch=1)
    conn_row.addWidget(window.disconnect_btn, stretch=1)
    di_lay.addLayout(conn_row)

    # Calibration
    di_lay.addWidget(make_section_label("CALIBRATION"))
    cal_form = QtWidgets.QGridLayout()
    cal_form.setHorizontalSpacing(6)
    cal_form.setVerticalSpacing(4)
    for row_idx, (txt, widget) in enumerate(
        (
            ("X Cal", window.cal_x),
            ("Y Cal", window.cal_y),
            ("Z Cal", window.cal_z),
            ("Range", window.range_fact_spin),
        )
    ):
        l = QtWidgets.QLabel(txt)
        l.setObjectName("fieldLabel")
        cal_form.addWidget(l, row_idx, 0)
        cal_form.addWidget(widget, row_idx, 1)
    cal_form.setColumnStretch(1, 1)
    di_lay.addLayout(cal_form)

    ini_row = QtWidgets.QHBoxLayout()
    ini_row.setSpacing(5)
    ini_row.addWidget(window.ini_path_edit, stretch=1)
    ini_row.addWidget(window.load_ini_btn)
    di_lay.addLayout(ini_row)

    # CSV Output
    di_lay.addWidget(make_section_label("CSV OUTPUT"))
    csv_row = QtWidgets.QHBoxLayout()
    csv_row.setSpacing(5)
    csv_row.addWidget(window.file_edit, stretch=1)
    csv_row.addWidget(window.browse_btn)
    di_lay.addLayout(csv_row)

    # Console
    di_lay.addWidget(make_section_label("CONSOLE"))
    window.console_output.setMinimumHeight(96)
    di_lay.addWidget(window.console_output, stretch=1)

    drawer_scroll = make_scroll_area(drawer_inner)
    df_lay.addWidget(drawer_scroll)
    ws_lay.addWidget(drawer_frame, stretch=0)

    vbox.addWidget(workspace, stretch=1)

    def _toggle_drawer(checked: bool) -> None:
        drawer_frame.setVisible(checked)
        drawer_btn.setText("Hide Drawer ▸" if checked else "◂ Settings")

    drawer_btn.toggled.connect(_toggle_drawer)

    count = [0]

    def _on_sample(t: float, _x: float, _y: float, _z: float, _unit: str) -> None:
        count[0] += 1
        pts_chip.setText(f"{count[0]} pts · {t:.1f}s")

    def _on_reset() -> None:
        count[0] = 0
        pts_chip.setText("0 pts")

    return DesignHooks(
        plot_label_style=lbl_style,
        on_sample=_on_sample,
        on_reset_plot=_on_reset,
    )


def _vsep() -> QtWidgets.QFrame:
    sep = QtWidgets.QFrame()
    sep.setObjectName("toolbarSep")
    sep.setFixedWidth(1)
    sep.setFixedHeight(24)
    return sep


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
            background: #F4F6F9;
            color: #1A232E;
        }}
        QLabel {{
            background: transparent;
        }}
        QWidget#drawerInner, QScrollArea#panelScroll,
        QScrollArea#panelScroll > QWidget > QWidget {{
            background: #F6F8FB;
            border: none;
        }}
        QFrame#topToolbar {{
            background: #FFFFFF;
            border-bottom: 1px solid #D3DCE6;
        }}
        QFrame#toolbarSep {{
            background: #D5DEE8;
        }}
        QLabel#brandMark {{
            background: #1A2B42;
            color: #FFFFFF;
            border-radius: 6px;
            padding: 4px 9px;
            font-size: 12px;
            font-weight: 800;
            letter-spacing: 1.0px;
        }}
        QLabel#toolbarModeChip {{
            background: #E8F0FA;
            color: #174978;
            border: 1px solid #BCD3EC;
            border-radius: 6px;
            padding: 3px 7px;
            font-size: 10px;
            font-weight: 700;
        }}
        QLabel#toolbarLabel {{
            color: #425265;
            font-size: 11px;
            font-weight: 600;
        }}
        QFrame#telemetryStrip {{
            background: #F5F7FA;
            border-bottom: 1px solid #DCE3EC;
        }}
        QLabel#stripReadoutX {{
            background: #FFFFFF;
            color: #0D2D44;
            border: 1px solid #C3D8EA;
            border-left: 3px solid #006BA4;
            border-radius: 5px;
            padding: 3px 9px;
        }}
        QLabel#stripReadoutY {{
            background: #FFFFFF;
            color: #4A2104;
            border: 1px solid #E8CBB4;
            border-left: 3px solid #C85200;
            border-radius: 5px;
            padding: 3px 9px;
        }}
        QLabel#stripReadoutZ {{
            background: #FFFFFF;
            color: #3D1738;
            border: 1px solid #DAC2D7;
            border-left: 3px solid #7A2E6F;
            border-radius: 5px;
            padding: 3px 9px;
        }}
        QLabel#stripMeta {{
            background: #E9EEF4;
            color: #2B3A4A;
            border-radius: 5px;
            padding: 3px 8px;
            font-weight: 600;
        }}
        QLabel#stripStatus {{
            color: #394A5C;
            font-size: 11px;
            font-weight: 600;
            padding-left: 4px;
        }}
        QFrame#plotStage {{
            background: #FFFFFF;
        }}
        QFrame#sideDrawer {{
            background: #F6F8FB;
            border-left: 1px solid #D3DCE6;
        }}
        QFrame#drawerSubCard {{
            background: #FFFFFF;
            border: 1px solid #D8E0EA;
            border-radius: 7px;
        }}
        QLabel#drawerBaseLine {{
            color: #253342;
            font-weight: 600;
            background: transparent;
        }}
        QLabel#sectionTitle {{
            color: #2C4663;
            font-size: 9.5px;
            font-weight: 800;
            letter-spacing: 0.9px;
            padding-top: 2px;
        }}
        QLabel#fieldLabel {{
            color: #3E4E60;
            font-size: 10.5px;
            font-weight: 600;
        }}
        QPlainTextEdit#console {{
            background: #FFFFFF;
            color: #202C38;
            border: 1px solid #D5DEE8;
            border-radius: 6px;
            padding: 5px 7px;
            selection-background-color: #005A9C;
            selection-color: #FFFFFF;
        }}
        QPushButton {{
            background: #FFFFFF;
            color: #1F2D3D;
            border: 1px solid #BFCBD8;
            border-radius: 6px;
            padding: 5px 10px;
            font-weight: 600;
        }}
        QPushButton:hover {{
            background: #EEF4FA;
            border-color: #005A9C;
        }}
        QPushButton:disabled {{
            background: #EEF1F5;
            color: #6B7886;
            border-color: #D5DCE4;
        }}
        QPushButton#tbPrimaryBtn {{
            background: #005A9C;
            color: #FFFFFF;
            border: 1px solid #004980;
            font-weight: 700;
            padding: 5px 12px;
        }}
        QPushButton#tbPrimaryBtn:hover {{
            background: #006BB8;
        }}
        QPushButton#tbPrimaryBtn:disabled {{
            background: #CBD7E3;
            color: #546678;
            border-color: #BBC9D6;
        }}
        QPushButton#tbSecondaryBtn {{
            background: #EDF4FB;
            color: #0B4675;
            border: 1px solid #96BCE0;
            font-weight: 700;
            padding: 5px 11px;
        }}
        QPushButton#tbSecondaryBtn:hover {{
            background: #DCEBFA;
        }}
        QPushButton#tbSecondaryBtn:disabled {{
            background: #EFF2F6;
            color: #6D7B8A;
            border-color: #D5DCE4;
        }}
        QPushButton#tbStopBtn {{
            background: #B3261E;
            color: #FFFFFF;
            border: 1px solid #8F1D17;
            font-weight: 700;
            padding: 5px 12px;
        }}
        QPushButton#tbStopBtn:hover {{
            background: #C92E25;
        }}
        QPushButton#tbStopBtn:disabled {{
            background: #EFF2F6;
            color: #6D7B8A;
            border-color: #D5DCE4;
        }}
        QPushButton#drawerToggle {{
            background: #F1F5F9;
            color: #243548;
            border: 1px solid #C4D0DD;
            border-radius: 6px;
            padding: 5px 10px;
            font-weight: 600;
        }}
        QPushButton#drawerToggle:hover {{
            background: #E4ECF4;
        }}
        QLineEdit, QComboBox, QDoubleSpinBox {{
            background: #FFFFFF;
            color: #1A232E;
            border: 1px solid #C2CEDB;
            border-radius: 6px;
            padding: 4px 7px;
            selection-background-color: #005A9C;
            selection-color: #FFFFFF;
        }}
        QLineEdit:focus, QComboBox:focus, QDoubleSpinBox:focus {{
            border-color: #005A9C;
        }}
        QLineEdit:disabled, QComboBox:disabled, QDoubleSpinBox:disabled {{
            background: #EDF1F5;
            color: #637180;
            border-color: #D5DCE4;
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
        QScrollBar:vertical {{
            background: transparent;
            width: 9px;
            margin: 2px;
        }}
        QScrollBar::handle:vertical {{
            background: #B8C5D3;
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
