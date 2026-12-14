from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import datetime
import math
from pathlib import Path
import sys
import time

from rapidpy_common.plots import pg
from PySide6 import QtCore, QtGui, QtWidgets
from serial.tools import list_ports


def _bootstrap_common_imports() -> None:
    root = Path(__file__).resolve().parents[2]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))


_bootstrap_common_imports()
from rapidpy_common.safety_ui import LifecycleRunner, ask_close_unverified
from rapidpy_common.gaussmeter import (  # noqa: E402
    AUTO_PORT,
    BASE_UNIT_LABELS,
    DEFAULT_MODE,
    GaussmeterClient,
    GaussmeterConnectionError,
    GaussmeterDriverError,
    GaussmeterError,
    GaussmeterReading,
    MODE_LABELS,
    fwbell_driver_status,
    gaussmeter_driver_status,
    serial_port_name_to_number,
)
from rapidpy_common.glass import (  # noqa: E402
    GLASS,
    apply_glass_shadow,
    apply_glassmorphism_theme,
    fit_workspace_window,
    install_glass_shell,
    style_glass_plot,
)
from rapidpy_common.ui import apply_window_bounds_guard, load_app_icon, set_app_icon  # noqa: E402
from rapidpy_common.resources import asset_directory  # noqa: E402


_SEMANTIC_PREFIXES: dict[str, str] = {
    "neutral": "STATUS",
    "ready": "READY",
    "active": "ACTIVE",
    "warning": "WARNING",
    "error": "ERROR",
    "unavailable": "UNAVAILABLE",
    "simulated": "SIMULATED",
}


def _repolish(widget: QtWidgets.QWidget) -> None:
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)
    widget.update()


def _set_semantic_chip(
    label: QtWidgets.QLabel,
    text: str,
    level: str = "neutral",
    *,
    accessible_name: str | None = None,
    object_name: str = "statusChip",
) -> None:
    """Display state with an explicit textual prefix plus semantic colour."""
    normalized = level if level in _SEMANTIC_PREFIXES else "neutral"
    prefix = _SEMANTIC_PREFIXES[normalized]
    message = str(text).strip() or "Idle"
    visible = f"{prefix} — {message}"
    style_changed = label.objectName() != object_name or label.property("status") != normalized
    if style_changed:
        label.setObjectName(object_name)
        label.setProperty("status", normalized)
    label.setText(visible)
    if accessible_name:
        label.setAccessibleName(accessible_name)
    label.setAccessibleDescription(f"{prefix.title()} state: {message}")
    if style_changed:
        _repolish(label)


GAUSSMETER_QSS = f"""
QMainWindow#gaussmeterWindow QWidget#glassBackdrop QFrame#glassHeader {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 255, 255, 0.88), stop:1 rgba(255, 250, 248, 0.70));
    border: 1px solid rgba(122, 2, 25, 0.22);
    border-radius: 16px;
}}
QMainWindow#gaussmeterWindow QWidget#glassBackdrop QLabel#glassHeaderTitle {{
    color: {GLASS.maroon_dark};
    font-size: 20px;
    font-weight: 780;
}}
QMainWindow#gaussmeterWindow QWidget#glassBackdrop QLabel#glassHeaderSubtitle {{
    color: {GLASS.muted};
    font-size: 11px;
}}
QMainWindow#gaussmeterWindow QWidget#glassBackdrop QFrame#card {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 255, 255, 0.82), stop:1 rgba(255, 252, 250, 0.62));
    border: 1px solid rgba(255, 255, 255, 0.92);
    border-bottom-color: rgba(122, 2, 25, 0.18);
    border-radius: 16px;
}}
QMainWindow#gaussmeterWindow QWidget#glassBackdrop QFrame#livePanel {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 rgba(255, 255, 255, 0.90), stop:1 rgba(255, 248, 242, 0.74));
    border: 1px solid rgba(122, 2, 25, 0.24);
    border-radius: 16px;
}}
QMainWindow#gaussmeterWindow QWidget#glassBackdrop QFrame#modeStrip {{
    background: rgba(255, 255, 255, 0.56);
    border: 1px solid rgba(122, 2, 25, 0.14);
    border-radius: 10px;
}}
QMainWindow#gaussmeterWindow QWidget#glassBackdrop QLabel#sectionHeader {{
    color: {GLASS.maroon_dark};
    font-size: 11px;
    font-weight: 760;
    letter-spacing: 0.7px;
}}
QMainWindow#gaussmeterWindow QWidget#glassBackdrop QLabel#fieldLabel {{
    color: #3d3033;
    font-weight: 600;
}}
QMainWindow#gaussmeterWindow QWidget#glassBackdrop QLabel#readingDisplay {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 255, 255, 0.98), stop:1 rgba(255, 251, 246, 0.90));
    border: 1px solid rgba(122, 2, 25, 0.22);
    border-radius: 14px;
    padding: 12px 16px;
    color: {GLASS.maroon};
}}
QMainWindow#gaussmeterWindow QWidget#glassBackdrop QLabel#durationPill {{
    background: rgba(255, 255, 255, 0.72);
    border: 1px solid rgba(122, 2, 25, 0.14);
    border-radius: 9px;
    padding: 3px 8px;
    color: #3d3033;
    font-size: 11px;
    font-weight: 600;
}}
QMainWindow#gaussmeterWindow QWidget#glassBackdrop QLabel#unitsPill {{
    background: rgba(253, 181, 21, 0.20);
    border: 1px solid rgba(184, 123, 18, 0.36);
    border-radius: 10px;
    padding: 4px 10px;
    color: #51360d;
    font-weight: 700;
}}
QMainWindow#gaussmeterWindow QWidget#glassBackdrop QLabel#valuePill,
QMainWindow#gaussmeterWindow QWidget#glassBackdrop QPlainTextEdit#valuePill,
QMainWindow#gaussmeterWindow QWidget#glassBackdrop QPlainTextEdit#statusPill {{
    background: rgba(255, 255, 255, 0.72);
    border: 1px solid rgba(122, 2, 25, 0.14);
    border-radius: 10px;
    padding: 4px 8px;
    color: #261E21;
    font-weight: 560;
}}
QMainWindow#gaussmeterWindow QWidget#glassBackdrop QPlainTextEdit#valuePill,
QMainWindow#gaussmeterWindow QWidget#glassBackdrop QPlainTextEdit#statusPill {{
    font-size: 11px;
}}
QMainWindow#gaussmeterWindow QWidget#glassBackdrop QLabel#statusChip,
QMainWindow#gaussmeterWindow QWidget#glassBackdrop QLabel#inlineStatusChip {{
    background: rgba(242, 236, 237, 0.90);
    border: 1px solid rgba(73, 59, 62, 0.24);
    border-radius: 10px;
    padding: 3px 9px;
    color: #493b3e;
    font-size: 11px;
    font-weight: 700;
}}
QMainWindow#gaussmeterWindow QWidget#glassBackdrop QLabel#statusChip[status="ready"],
QMainWindow#gaussmeterWindow QWidget#glassBackdrop QLabel#inlineStatusChip[status="ready"] {{
    color: #14532d;
    background: rgba(220, 252, 231, 0.90);
    border-color: rgba(21, 128, 61, 0.42);
}}
QMainWindow#gaussmeterWindow QWidget#glassBackdrop QLabel#statusChip[status="active"],
QMainWindow#gaussmeterWindow QWidget#glassBackdrop QLabel#inlineStatusChip[status="active"] {{
    color: #713f12;
    background: rgba(254, 249, 195, 0.92);
    border-color: rgba(202, 138, 4, 0.48);
}}
QMainWindow#gaussmeterWindow QWidget#glassBackdrop QLabel#statusChip[status="warning"],
QMainWindow#gaussmeterWindow QWidget#glassBackdrop QLabel#inlineStatusChip[status="warning"] {{
    color: #7c2d12;
    background: rgba(255, 237, 213, 0.92);
    border-color: rgba(180, 83, 9, 0.48);
}}
QMainWindow#gaussmeterWindow QWidget#glassBackdrop QLabel#statusChip[status="error"],
QMainWindow#gaussmeterWindow QWidget#glassBackdrop QLabel#inlineStatusChip[status="error"],
QMainWindow#gaussmeterWindow QWidget#glassBackdrop QLabel#statusChip[status="unavailable"],
QMainWindow#gaussmeterWindow QWidget#glassBackdrop QLabel#inlineStatusChip[status="unavailable"] {{
    color: #7f1d1d;
    background: rgba(254, 226, 226, 0.92);
    border-color: rgba(185, 28, 28, 0.48);
}}
QMainWindow#gaussmeterWindow QWidget#glassBackdrop QLabel#statusChip[status="simulated"],
QMainWindow#gaussmeterWindow QWidget#glassBackdrop QLabel#inlineStatusChip[status="simulated"] {{
    color: #4c1d95;
    background: rgba(237, 233, 254, 0.92);
    border-color: rgba(109, 40, 217, 0.44);
}}
QMainWindow#gaussmeterWindow QWidget#glassBackdrop QPushButton {{
    min-height: 22px;
    padding: 5px 12px;
    border-radius: 9px;
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 255, 255, 0.92), stop:1 rgba(250, 246, 245, 0.78));
    border: 1px solid rgba(122, 2, 25, 0.24);
    border-bottom-color: rgba(122, 2, 25, 0.34);
    color: #261E21;
    font-weight: 600;
}}
QMainWindow#gaussmeterWindow QWidget#glassBackdrop QPushButton:hover {{
    background: #fff9f8;
    border-color: rgba(122, 2, 25, 0.45);
}}
QMainWindow#gaussmeterWindow QWidget#glassBackdrop QPushButton:pressed {{
    background: #f2e4e6;
}}
QMainWindow#gaussmeterWindow QWidget#glassBackdrop QPushButton:focus {{
    border: 2px solid {GLASS.maroon};
}}
QMainWindow#gaussmeterWindow QWidget#glassBackdrop QPushButton:disabled {{
    color: #7d6e72;
    background: rgba(246, 241, 241, 0.58);
    border: 1px dashed rgba(122, 2, 25, 0.22);
    font-weight: 500;
}}
QMainWindow#gaussmeterWindow QWidget#glassBackdrop QPushButton#accent {{
    color: #fff9eb;
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #8E0420, stop:1 {GLASS.maroon_dark});
    border: 1px solid rgba(76, 0, 16, 0.72);
    font-weight: 700;
}}
QMainWindow#gaussmeterWindow QWidget#glassBackdrop QPushButton#accent:hover {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #A3072A, stop:1 #600014);
}}
QMainWindow#gaussmeterWindow QWidget#glassBackdrop QPushButton#accent:focus {{
    border: 2px solid {GLASS.gold};
}}
QMainWindow#gaussmeterWindow QWidget#glassBackdrop QPushButton#accent:disabled {{
    color: rgba(255, 255, 255, 0.82);
    background: rgba(122, 2, 25, 0.36);
    border: 1px dashed rgba(122, 2, 25, 0.40);
}}
QMainWindow#gaussmeterWindow QWidget#glassBackdrop QPushButton[sampling="true"] {{
    color: #ffffff;
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #B91C1C, stop:1 #7F1D1D);
    border: 1px solid #691010;
    font-weight: 750;
}}
QMainWindow#gaussmeterWindow QWidget#glassBackdrop QPushButton[sampling="true"]:hover {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #DC2626, stop:1 #991B1B);
}}
QMainWindow#gaussmeterWindow QWidget#glassBackdrop QPushButton[sampling="true"]:focus {{
    border: 2px solid {GLASS.gold};
}}
QMainWindow#gaussmeterWindow QWidget#glassBackdrop QPushButton[alarmActive="true"] {{
    background: rgba(253, 181, 21, 0.34);
    border: 1px solid #b87b12;
    color: #51360d;
    font-weight: 700;
}}
QMainWindow#gaussmeterWindow QWidget#glassBackdrop QLineEdit,
QMainWindow#gaussmeterWindow QWidget#glassBackdrop QComboBox,
QMainWindow#gaussmeterWindow QWidget#glassBackdrop QSpinBox,
QMainWindow#gaussmeterWindow QWidget#glassBackdrop QDoubleSpinBox {{
    min-height: 22px;
    padding: 4px 8px;
    border-radius: 9px;
    background: rgba(255, 255, 255, 0.90);
    border: 1px solid rgba(122, 2, 25, 0.24);
    color: #261E21;
}}
QMainWindow#gaussmeterWindow QWidget#glassBackdrop QComboBox {{
    padding-right: 30px;
}}
QMainWindow#gaussmeterWindow QWidget#glassBackdrop QSpinBox,
QMainWindow#gaussmeterWindow QWidget#glassBackdrop QDoubleSpinBox {{
    padding-right: 26px;
}}
QMainWindow#gaussmeterWindow QWidget#glassBackdrop QLineEdit:disabled,
QMainWindow#gaussmeterWindow QWidget#glassBackdrop QComboBox:disabled,
QMainWindow#gaussmeterWindow QWidget#glassBackdrop QSpinBox:disabled,
QMainWindow#gaussmeterWindow QWidget#glassBackdrop QDoubleSpinBox:disabled {{
    color: #7d6e72;
    background: rgba(246, 241, 241, 0.56);
    border: 1px dashed rgba(122, 2, 25, 0.20);
}}
QMainWindow#gaussmeterWindow QWidget#glassBackdrop QTabWidget::pane {{
    background: rgba(255, 255, 255, 0.52);
    border: 1px solid rgba(255, 255, 255, 0.90);
    border-bottom-color: rgba(122, 2, 25, 0.14);
    border-radius: 14px;
    top: -1px;
}}
QMainWindow#gaussmeterWindow QWidget#glassBackdrop QTabBar::tab {{
    background: rgba(255, 255, 255, 0.54);
    border: 1px solid rgba(122, 2, 25, 0.16);
    border-radius: 9px;
    padding: 5px 14px;
    margin: 2px 4px 4px 0px;
    color: {GLASS.muted};
    font-weight: 650;
}}
QMainWindow#gaussmeterWindow QWidget#glassBackdrop QTabBar::tab:selected {{
    background: rgba(255, 255, 255, 0.94);
    color: {GLASS.maroon};
    border-bottom: 2px solid {GLASS.maroon};
}}
QMainWindow#gaussmeterWindow QWidget#glassBackdrop QPlainTextEdit#detailsPane {{
    background: rgba(255, 255, 255, 0.78);
    border: 1px solid rgba(122, 2, 25, 0.14);
    border-radius: 10px;
    padding: 6px 8px;
    color: #261E21;
    font-family: Consolas, "Cascadia Mono", monospace;
}}
QStatusBar#gaussmeterStatusBar {{
    background: rgba(255, 250, 248, 0.94);
    border-top: 1px solid rgba(122, 2, 25, 0.18);
    color: #493b3e;
    padding: 2px 10px;
    font-size: 11px;
}}
QStatusBar#gaussmeterStatusBar::item {{
    border: none;
}}
QLabel#statusBarMeta {{
    color: {GLASS.muted};
    font-weight: 600;
    padding-right: 6px;
}}
"""


# Physical unit conversion: displayed label → Tesla (B-field)
_LABEL_TO_TESLA: dict[str, float] = {
    "T":    1.0,
    "mT":   1e-3,
    "G":    1e-4,
    "kG":   0.1,
    "A/m":  4 * math.pi * 1e-7,  # μ₀
    "kA/m": 4 * math.pi * 1e-4,
    "Oe":   1e-4,
    "kOe":  0.1,
}

# Tesla → plot base unit conversion factors and axis labels
_PLOT_UNIT_CONFIGS: tuple[tuple[str, str, float], ...] = (
    # (base_unit_label, y_axis_label, factor_from_T)
    ("T",   "Field (T)",    1.0),
    ("mT",  "Field (mT)",   1e3),
    ("G",   "Field (G)",    1e4),
    ("kG",  "Field (kG)",   10.0),
    ("A/m", "Field (A/m)", 1.0 / (4 * math.pi * 1e-7)),
    ("Oe",  "Field (Oe)",  1e4),
)


RANGE_OPTIONS = (
    ("Auto", 4),
    ("Range 0", 0),
    ("Range 1", 1),
    ("Range 2", 2),
    ("Range 3", 3),
)

SAMPLE_EXPORT_HEADERS = (
    "index",
    "elapsed_s",
    "captured_at",
    "value",
    "raw_value",
    "units_label",
    "base_units_label",
    "mode_index",
    "mode_label",
    "units_index",
    "range_index",
    "driver_path",
)


@dataclass(slots=True)
class SessionSample:
    index: int
    elapsed_s: float
    captured_at: datetime
    reading: GaussmeterReading
    driver_path: str


class MainWindow(QtWidgets.QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("gaussmeterWindow")
        self.setWindowTitle("RapidPy Gaussmeter Control")
        self._preferred_size = (1440, 900)
        self.setMinimumSize(1040, 680)
        self.resize(*self._preferred_size)
        self.setStyleSheet(GAUSSMETER_QSS)
        compact_font = QtGui.QFont(self.font())
        compact_size = compact_font.pointSizeF()
        if compact_size > 0:
            compact_font.setPointSizeF(max(9.0, compact_size - 0.3))
            self.setFont(compact_font)
        self._client: GaussmeterClient | None = None
        self._poll_timer = QtCore.QTimer(self)
        self._poll_timer.timeout.connect(self._poll_once)
        self._sample_timer = QtCore.QTimer(self)
        self._close_runner = LifecycleRunner(self)
        self._close_runner.finished.connect(self._close_released)
        self._closing = False
        self._close_confirmed = False
        self._sample_timer.timeout.connect(self._sample_session_step)
        self._session_samples: list[SessionSample] = []
        self._session_anchor_s: float | None = None
        self._sampling_active = False
        self._sampling_target_count = 0
        self._sampling_captured_count = 0
        self._sampling_alarm_enabled = False
        self._plot_unit_config_index: int = 0  # index into _PLOT_UNIT_CONFIGS; 0 = T
        self._building = False
        self._driver_available = False
        self._connected_ui = False
        self._active_reading_unit: str | None = None
        self._build_ui()
        self._wire_events()
        self._refresh_ports()
        self._refresh_driver_status()
        self._set_connected_state(False)

    def _fit_to_screen(self, screen: QtGui.QScreen | None = None) -> None:
        """Bounds-guard hook: size to the working area instead of the compact default."""
        self._preferred_size = fit_workspace_window(self, self._preferred_size, screen=screen)

    @staticmethod
    def _section_label(text: str) -> QtWidgets.QLabel:
        label = QtWidgets.QLabel(text)
        label.setObjectName("sectionHeader")
        return label

    @staticmethod
    def _field_label(text: str, buddy: QtWidgets.QWidget | None = None) -> QtWidgets.QLabel:
        label = QtWidgets.QLabel(text)
        label.setObjectName("fieldLabel")
        if buddy is not None:
            label.setBuddy(buddy)
        return label

    def _build_ui(self) -> None:
        root = QtWidgets.QWidget(self)
        layout = QtWidgets.QHBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        self.header = install_glass_shell(
            self,
            root,
            title="Gaussmeter Control",
            subtitle="Live magnetic field readout, sampling sessions, and 908A / FW Bell instrument commands.",
            badge="RapidPy",
            margins=12,
        )

        # Add compact brand icon mark inside header when available.
        assets_dir = asset_directory(
            "gaussmeter_control_assets",
            Path(__file__).resolve().parent.parent / "assets",
        )
        icon = load_app_icon("gaussmeter_icon.png", assets_dir)
        if not icon.isNull() and isinstance(self.header.layout(), QtWidgets.QHBoxLayout):
            mark = QtWidgets.QLabel()
            mark.setPixmap(icon.pixmap(34, 34))
            mark.setFixedSize(36, 36)
            mark.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
            self.header.layout().insertWidget(0, mark)

        fixed_font = QtGui.QFontDatabase.systemFont(QtGui.QFontDatabase.SystemFont.FixedFont)
        if self.font().pointSizeF() > 0:
            fixed_font.setPointSizeF(self.font().pointSizeF())

        splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)
        splitter.setHandleWidth(8)
        layout.addWidget(splitter)

        # ---- Left Sidebar: 3 cleanly grouped titled cards ----
        left_scroll = QtWidgets.QScrollArea()
        left_scroll.setObjectName("panelScroll")
        left_scroll.setWidgetResizable(True)
        left_scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        left_scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        left_scroll.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        left_scroll.setMinimumWidth(348)
        left_scroll.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Preferred,
            QtWidgets.QSizePolicy.Policy.Expanding,
        )

        left_host = QtWidgets.QWidget()
        left_col = QtWidgets.QVBoxLayout(left_host)
        left_col.setContentsMargins(2, 0, 4, 4)
        left_col.setSpacing(10)

        # Card 1: Connection & Driver
        conn_card = QtWidgets.QFrame()
        conn_card.setObjectName("card")
        conn_layout = QtWidgets.QVBoxLayout(conn_card)
        conn_layout.setContentsMargins(14, 12, 14, 12)
        conn_layout.setSpacing(8)

        conn_hdr = QtWidgets.QHBoxLayout()
        conn_hdr.setSpacing(8)
        conn_hdr.addWidget(self._section_label("CONNECTION & DRIVER"))
        conn_hdr.addStretch(1)
        self._driver_chip = QtWidgets.QLabel()
        self._driver_chip.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Fixed,
            QtWidgets.QSizePolicy.Policy.Fixed,
        )
        _set_semantic_chip(
            self._driver_chip,
            "Checking",
            "neutral",
            accessible_name="Driver availability status",
            object_name="inlineStatusChip",
        )
        conn_hdr.addWidget(self._driver_chip)
        conn_layout.addLayout(conn_hdr)

        mode_strip = QtWidgets.QFrame()
        mode_strip.setObjectName("modeStrip")
        mode_layout = QtWidgets.QHBoxLayout(mode_strip)
        mode_layout.setContentsMargins(10, 6, 10, 6)
        mode_layout.setSpacing(12)
        self.manual_port_radio = QtWidgets.QRadioButton("RS232 / COM port")
        self.manual_port_radio.setAccessibleName("Connection mode RS232 COM port")
        self.auto_port_radio = QtWidgets.QRadioButton("USB / driver auto")
        self.auto_port_radio.setAccessibleName("Connection mode USB driver auto")
        self.auto_port_radio.setChecked(True)
        mode_layout.addWidget(self.manual_port_radio)
        mode_layout.addWidget(self.auto_port_radio)
        mode_layout.addStretch(1)
        conn_layout.addWidget(mode_strip)

        port_row = QtWidgets.QHBoxLayout()
        port_row.setSpacing(6)
        self.port_combo = QtWidgets.QComboBox()
        self.port_combo.setEditable(True)
        self.port_combo.setInsertPolicy(QtWidgets.QComboBox.NoInsert)
        self.port_combo.setAccessibleName("Serial COM port")
        self.refresh_ports_btn = QtWidgets.QPushButton("Refresh Ports")
        self.refresh_ports_btn.setAccessibleName("Refresh serial COM ports")
        port_row.addWidget(self.port_combo, stretch=1)
        port_row.addWidget(self.refresh_ports_btn)
        conn_layout.addLayout(port_row)

        dll_row = QtWidgets.QHBoxLayout()
        dll_row.setSpacing(6)
        self.dll_path_edit = QtWidgets.QLineEdit()
        self.dll_path_edit.setPlaceholderText("Optional driver DLL path")
        self.dll_path_edit.setAccessibleName("Optional driver DLL path")
        self.browse_dll_btn = QtWidgets.QPushButton("Browse DLL")
        self.browse_dll_btn.setAccessibleName("Browse for gaussmeter driver DLL")
        dll_row.addWidget(self.dll_path_edit, stretch=1)
        dll_row.addWidget(self.browse_dll_btn)
        conn_layout.addLayout(dll_row)

        self.driver_status = QtWidgets.QPlainTextEdit()
        self.driver_status.setObjectName("valuePill")
        self.driver_status.setAccessibleName("Driver status details")
        self.driver_status.setReadOnly(True)
        self.driver_status.setLineWrapMode(QtWidgets.QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.driver_status.setWordWrapMode(QtGui.QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self.driver_status.document().setDocumentMargin(2)
        self.driver_status.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.driver_status.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.driver_status.setSizeAdjustPolicy(
            QtWidgets.QAbstractScrollArea.SizeAdjustPolicy.AdjustIgnored
        )
        self.driver_status.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Expanding,
            QtWidgets.QSizePolicy.Policy.Fixed,
        )
        self.driver_status.setFixedHeight(56)
        conn_layout.addWidget(self.driver_status)

        button_row = QtWidgets.QHBoxLayout()
        button_row.setSpacing(8)
        self.connect_btn = QtWidgets.QPushButton("Connect")
        self.connect_btn.setObjectName("accent")
        self.connect_btn.setAccessibleName("Connect or disconnect gaussmeter")
        self.refresh_btn = QtWidgets.QPushButton("Refresh Now")
        self.refresh_btn.setAccessibleName("Read gaussmeter immediately")
        button_row.addWidget(self.connect_btn, stretch=1)
        button_row.addWidget(self.refresh_btn, stretch=1)
        conn_layout.addLayout(button_row)
        left_col.addWidget(conn_card)

        # Card 2: Instrument Settings
        settings_card = QtWidgets.QFrame()
        settings_card.setObjectName("card")
        settings_layout = QtWidgets.QVBoxLayout(settings_card)
        settings_layout.setContentsMargins(14, 12, 14, 12)
        settings_layout.setSpacing(8)
        settings_layout.addWidget(self._section_label("INSTRUMENT SETTINGS"))

        grid = QtWidgets.QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(6)
        grid.setColumnStretch(1, 1)

        self.poll_spin = QtWidgets.QSpinBox()
        self.poll_spin.setRange(100, 5000)
        self.poll_spin.setSingleStep(100)
        self.poll_spin.setValue(500)
        self.poll_spin.setAlignment(QtCore.Qt.AlignmentFlag.AlignLeft)
        self.poll_spin.setFont(fixed_font)
        self.poll_spin.setAccessibleName("Poll interval in milliseconds")
        grid.addWidget(self._field_label("Poll interval (ms)", self.poll_spin), 0, 0)
        grid.addWidget(self.poll_spin, 0, 1)

        self.mode_combo = QtWidgets.QComboBox()
        self.mode_combo.setAccessibleName("Measurement mode")
        for index, label in enumerate(MODE_LABELS):
            self.mode_combo.addItem(label, index)
        grid.addWidget(self._field_label("Measurement mode", self.mode_combo), 1, 0)
        grid.addWidget(self.mode_combo, 1, 1)

        self.units_combo = QtWidgets.QComboBox()
        self.units_combo.setAccessibleName("Instrument units")
        for index, label in enumerate(BASE_UNIT_LABELS):
            self.units_combo.addItem(label, index)
        grid.addWidget(self._field_label("Units", self.units_combo), 2, 0)
        grid.addWidget(self.units_combo, 2, 1)

        self.range_combo = QtWidgets.QComboBox()
        self.range_combo.setAccessibleName("Measurement range")
        for label, value in RANGE_OPTIONS:
            self.range_combo.addItem(label, value)
        grid.addWidget(self._field_label("Range", self.range_combo), 3, 0)
        grid.addWidget(self.range_combo, 3, 1)
        settings_layout.addLayout(grid)
        left_col.addWidget(settings_card)

        # Card 3: Instrument Commands
        cmd_card = QtWidgets.QFrame()
        cmd_card.setObjectName("card")
        cmd_layout = QtWidgets.QVBoxLayout(cmd_card)
        cmd_layout.setContentsMargins(14, 12, 14, 12)
        cmd_layout.setSpacing(8)
        cmd_layout.addWidget(self._section_label("INSTRUMENT COMMANDS"))

        command_grid = QtWidgets.QGridLayout()
        command_grid.setHorizontalSpacing(8)
        command_grid.setVerticalSpacing(6)
        self.auto_range_btn = QtWidgets.QPushButton("Auto Range")
        self.auto_range_btn.setAccessibleName("Set gaussmeter to auto range")
        self.null_btn = QtWidgets.QPushButton("Auto Null")
        self.null_btn.setAccessibleName("Run gaussmeter auto null")
        self.auto_zero_btn = QtWidgets.QPushButton("Auto Zero")
        self.auto_zero_btn.setAccessibleName("Run gaussmeter auto zero")
        self.reset_peak_btn = QtWidgets.QPushButton("Reset Peak")
        self.reset_peak_btn.setAccessibleName("Reset gaussmeter peak hold")
        self.get_time_btn = QtWidgets.QPushButton("Get Time")
        self.get_time_btn.setAccessibleName("Read gaussmeter instrument clock")
        self.set_time_btn = QtWidgets.QPushButton("Set System Time")
        self.set_time_btn.setAccessibleName("Sync gaussmeter clock to system time")
        buttons = (
            self.auto_range_btn,
            self.null_btn,
            self.auto_zero_btn,
            self.reset_peak_btn,
            self.get_time_btn,
            self.set_time_btn,
        )
        for index, button in enumerate(buttons):
            command_grid.addWidget(button, index // 2, index % 2)
        cmd_layout.addLayout(command_grid)
        left_col.addWidget(cmd_card)
        left_col.addStretch(1)

        left_scroll.setWidget(left_host)

        # ---- Right Workspace: Live Hero + Sampling Top Row, Session Plot, Console/Details ----
        right_pane = QtWidgets.QWidget()
        right_col = QtWidgets.QVBoxLayout(right_pane)
        right_col.setContentsMargins(2, 0, 2, 0)
        right_col.setSpacing(10)

        top_splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal)
        top_splitter.setChildrenCollapsible(False)
        top_splitter.setHandleWidth(8)

        # Hero Card: Live Magnetic Field Readout (largest & top)
        status_panel = QtWidgets.QFrame()
        status_panel.setObjectName("livePanel")
        status_panel.setMinimumWidth(260)
        status_panel.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Expanding,
            QtWidgets.QSizePolicy.Policy.Preferred,
        )
        status_layout = QtWidgets.QVBoxLayout(status_panel)
        status_layout.setContentsMargins(16, 12, 16, 12)
        status_layout.setSpacing(8)

        live_hdr = QtWidgets.QHBoxLayout()
        live_hdr.setSpacing(8)
        display_title = self._section_label("LIVE FIELD")
        live_hdr.addWidget(display_title)
        live_hdr.addStretch(1)
        self._live_chip = QtWidgets.QLabel()
        self._live_chip.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Fixed,
            QtWidgets.QSizePolicy.Policy.Fixed,
        )
        _set_semantic_chip(
            self._live_chip,
            "Standby",
            "neutral",
            accessible_name="Live reading state",
            object_name="inlineStatusChip",
        )
        live_hdr.addWidget(self._live_chip)
        status_layout.addLayout(live_hdr)

        self.reading_label = QtWidgets.QLabel("--")
        self.reading_label.setObjectName("readingDisplay")
        self.reading_label.setAccessibleName("Live magnetic field reading")
        reading_font = QtGui.QFont(self.font())
        reading_font.setPointSize(42)
        reading_font.setBold(True)
        self.reading_label.setFont(reading_font)
        self.reading_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.reading_label.setMinimumHeight(88)
        self.reading_label.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Expanding,
            QtWidgets.QSizePolicy.Policy.Expanding,
        )
        status_layout.addWidget(self.reading_label, stretch=1)

        self.units_label = QtWidgets.QLabel("Units: -")
        self.units_label.setObjectName("unitsPill")
        self.units_label.setAccessibleName("Active magnetic field units")
        self.units_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.units_label.setFixedHeight(30)
        self.units_label.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Expanding,
            QtWidgets.QSizePolicy.Policy.Fixed,
        )
        status_layout.addWidget(self.units_label)

        self.meta_label = QtWidgets.QLabel("Mode: -\nRange: -\nInstrument time: -")
        self.meta_label.setObjectName("valuePill")
        self.meta_label.setAccessibleName("Instrument mode, range, and clock metadata")
        self.meta_label.setWordWrap(True)
        self.meta_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter)
        self.meta_label.setMinimumHeight(58)
        self.meta_label.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Expanding,
            QtWidgets.QSizePolicy.Policy.Fixed,
        )
        status_layout.addWidget(self.meta_label)

        # Sampling Session Card
        sampling_card = QtWidgets.QFrame()
        sampling_card.setObjectName("card")
        sampling_card.setMinimumWidth(400)
        sampling_card.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Expanding,
            QtWidgets.QSizePolicy.Policy.Preferred,
        )
        sampling_outer = QtWidgets.QVBoxLayout(sampling_card)
        sampling_outer.setContentsMargins(16, 12, 16, 12)
        sampling_outer.setSpacing(8)

        sampling_hdr = QtWidgets.QHBoxLayout()
        sampling_hdr.setSpacing(6)
        sampling_hdr.addWidget(self._section_label("SAMPLING SESSION"))
        self._sampling_chip = QtWidgets.QLabel()
        self._sampling_chip.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Fixed,
            QtWidgets.QSizePolicy.Policy.Fixed,
        )
        _set_semantic_chip(
            self._sampling_chip,
            "Idle",
            "neutral",
            accessible_name="Sampling session state",
            object_name="inlineStatusChip",
        )
        sampling_hdr.addWidget(self._sampling_chip)
        sampling_hdr.addStretch(1)
        self.session_duration_label = QtWidgets.QLabel()
        self.session_duration_label.setObjectName("durationPill")
        self.session_duration_label.setAccessibleName("Estimated sampling run duration")
        sampling_hdr.addWidget(self.session_duration_label)
        sampling_outer.addLayout(sampling_hdr)

        sampling_grid = QtWidgets.QGridLayout()
        sampling_grid.setContentsMargins(0, 0, 0, 0)
        sampling_grid.setHorizontalSpacing(10)
        sampling_grid.setVerticalSpacing(6)
        sampling_grid.setColumnStretch(1, 1)
        sampling_grid.setColumnStretch(3, 1)

        self.sample_rate_spin = QtWidgets.QSpinBox()
        self.sample_rate_spin.setRange(50, 60000)
        self.sample_rate_spin.setSingleStep(50)
        self.sample_rate_spin.setValue(500)
        self.sample_rate_spin.setAlignment(QtCore.Qt.AlignmentFlag.AlignLeft)
        self.sample_rate_spin.setFont(fixed_font)
        self.sample_rate_spin.setAccessibleName("Sampling interval in milliseconds")
        sampling_grid.addWidget(self._field_label("Rate (ms)", self.sample_rate_spin), 0, 0)
        sampling_grid.addWidget(self.sample_rate_spin, 0, 1)

        self.sample_count_spin = QtWidgets.QSpinBox()
        self.sample_count_spin.setRange(1, 100000)
        self.sample_count_spin.setValue(100)
        self.sample_count_spin.setAlignment(QtCore.Qt.AlignmentFlag.AlignLeft)
        self.sample_count_spin.setFont(fixed_font)
        self.sample_count_spin.setAccessibleName("Target sample count")
        sampling_grid.addWidget(self._field_label("Sample count", self.sample_count_spin), 0, 2)
        sampling_grid.addWidget(self.sample_count_spin, 0, 3)

        self.alarm_low_spin = QtWidgets.QDoubleSpinBox()
        self.alarm_low_spin.setRange(-1_000_000_000.0, 1_000_000_000.0)
        self.alarm_low_spin.setDecimals(3)
        self.alarm_low_spin.setValue(-1.0)
        self.alarm_low_spin.setAlignment(QtCore.Qt.AlignmentFlag.AlignLeft)
        self.alarm_low_spin.setFont(fixed_font)
        self.alarm_low_spin.setAccessibleName("Alarm window lower bound")
        sampling_grid.addWidget(self._field_label("Alarm low", self.alarm_low_spin), 1, 0)
        sampling_grid.addWidget(self.alarm_low_spin, 1, 1)

        self.alarm_high_spin = QtWidgets.QDoubleSpinBox()
        self.alarm_high_spin.setRange(-1_000_000_000.0, 1_000_000_000.0)
        self.alarm_high_spin.setDecimals(3)
        self.alarm_high_spin.setValue(1.0)
        self.alarm_high_spin.setAlignment(QtCore.Qt.AlignmentFlag.AlignLeft)
        self.alarm_high_spin.setFont(fixed_font)
        self.alarm_high_spin.setAccessibleName("Alarm window upper bound")
        sampling_grid.addWidget(self._field_label("Alarm high", self.alarm_high_spin), 1, 2)
        sampling_grid.addWidget(self.alarm_high_spin, 1, 3)
        sampling_outer.addLayout(sampling_grid)

        capture_row = QtWidgets.QHBoxLayout()
        capture_row.setSpacing(8)
        self.sample_now_btn = QtWidgets.QPushButton("Sample Once Now")
        self.sample_now_btn.setAccessibleName("Capture one magnetic field sample now")
        self.start_sampling_btn = QtWidgets.QPushButton("Start Sampling")
        self.start_sampling_btn.setAccessibleName("Start or stop timed sampling run")
        self.header.trailing.addWidget(self.start_sampling_btn)
        self.sample_on_alarm_btn = QtWidgets.QPushButton("Sample On Alarm")
        self.sample_on_alarm_btn.setAccessibleName("Toggle alarm-window sample gating")
        capture_row.addWidget(self.sample_now_btn, stretch=1)
        capture_row.addWidget(self.sample_on_alarm_btn, stretch=1)
        sampling_outer.addLayout(capture_row)

        session_io_row = QtWidgets.QHBoxLayout()
        session_io_row.setSpacing(8)
        self.clear_session_btn = QtWidgets.QPushButton("Clear Session")
        self.clear_session_btn.setAccessibleName("Clear captured session samples")
        self.save_session_btn = QtWidgets.QPushButton("Save Session")
        self.save_session_btn.setAccessibleName("Save captured session samples to CSV")
        session_io_row.addWidget(self.clear_session_btn, stretch=1)
        session_io_row.addWidget(self.save_session_btn, stretch=2)
        sampling_outer.addLayout(session_io_row)

        self.session_status = QtWidgets.QPlainTextEdit()
        self.session_status.setObjectName("statusPill")
        self.session_status.setAccessibleName("Sampling session summary")
        self.session_status.setReadOnly(True)
        self.session_status.setLineWrapMode(QtWidgets.QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.session_status.document().setDocumentMargin(2)
        self.session_status.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.session_status.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.session_status.setSizeAdjustPolicy(
            QtWidgets.QAbstractScrollArea.SizeAdjustPolicy.AdjustIgnored
        )
        self.session_status.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        self.session_status.setFixedHeight(78)
        self.session_status.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Expanding,
            QtWidgets.QSizePolicy.Policy.Fixed,
        )
        sampling_outer.addWidget(self.session_status)

        top_splitter.addWidget(status_panel)
        top_splitter.addWidget(sampling_card)
        top_splitter.setStretchFactor(0, 2)
        top_splitter.setStretchFactor(1, 3)
        top_splitter.setSizes([350, 550])
        right_col.addWidget(top_splitter, stretch=0)

        # Lower vertical splitter: Session Plot Card (primary) + Diagnostics Tabs (Console / Details)
        content_splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Vertical)
        content_splitter.setChildrenCollapsible(False)
        content_splitter.setHandleWidth(8)

        plot_card = QtWidgets.QFrame()
        plot_card.setObjectName("card")
        plot_layout = QtWidgets.QVBoxLayout(plot_card)
        plot_layout.setContentsMargins(14, 10, 14, 12)
        plot_layout.setSpacing(6)

        plot_header_layout = QtWidgets.QHBoxLayout()
        plot_header_layout.setContentsMargins(0, 0, 0, 0)
        plot_header_layout.setSpacing(8)
        plot_header_layout.addWidget(self._section_label("SESSION PLOT"))
        self._plot_summary_label = QtWidgets.QLabel("No samples recorded")
        self._plot_summary_label.setObjectName("subtitle")
        plot_header_layout.addWidget(self._plot_summary_label)
        plot_header_layout.addStretch(1)
        self.plot_units_combo = QtWidgets.QComboBox()
        self.plot_units_combo.setAccessibleName("Plot vertical axis units")
        for cfg in _PLOT_UNIT_CONFIGS:
            self.plot_units_combo.addItem(cfg[0])
        self.plot_units_combo.setFixedWidth(92)
        self.plot_units_combo.setCurrentIndex(0)
        plot_header_layout.addWidget(self._field_label("Plot units", self.plot_units_combo))
        plot_header_layout.addWidget(self.plot_units_combo)
        plot_layout.addLayout(plot_header_layout)

        self.session_plot = pg.PlotWidget()
        self.session_plot.setAccessibleName("Session magnetic field trend plot")
        self.session_plot.setMinimumHeight(180)
        style_glass_plot(
            self.session_plot,
            x_label="Elapsed (s)",
            y_label=_PLOT_UNIT_CONFIGS[0][1],
        )
        self.session_plot.setMenuEnabled(False)
        self.session_plot.getPlotItem().hideButtons()
        self.session_curve = self.session_plot.plot(
            [],
            [],
            pen=pg.mkPen(GLASS.maroon, width=2.2),
            symbol="o",
            symbolSize=6,
            symbolBrush=GLASS.gold,
            symbolPen=pg.mkPen(GLASS.maroon, width=1.2),
        )

        # Snap-to-point tooltip on hover
        self._plot_mouse_proxy = pg.SignalProxy(
            self.session_plot.scene().sigMouseMoved,
            rateLimit=30,
            slot=self._on_plot_mouse_moved,
        )
        plot_layout.addWidget(self.session_plot, stretch=1)

        self.console = QtWidgets.QPlainTextEdit()
        self.console.setObjectName("console")
        self.console.setAccessibleName("Operator event console")
        self.console.setReadOnly(True)
        self.console.setLineWrapMode(QtWidgets.QPlainTextEdit.LineWrapMode.NoWrap)
        self.console.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.console.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.console.setSizeAdjustPolicy(
            QtWidgets.QAbstractScrollArea.SizeAdjustPolicy.AdjustIgnored
        )
        self.console.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Expanding,
            QtWidgets.QSizePolicy.Policy.Expanding,
        )
        self.console.setMinimumHeight(88)

        self.details = QtWidgets.QPlainTextEdit()
        self.details.setObjectName("detailsPane")
        self.details.setAccessibleName("Instrument reading and driver details")
        self.details.setReadOnly(True)
        self.details.setMinimumHeight(88)

        details_section = QtWidgets.QTabWidget()
        details_section.setDocumentMode(True)
        details_section.setAccessibleName("Console and instrument details tabs")
        details_section.addTab(self.console, "Console")
        details_section.addTab(self.details, "Instrument Details")
        self.details_tabs = details_section

        content_splitter.addWidget(plot_card)
        content_splitter.addWidget(details_section)
        content_splitter.setStretchFactor(0, 3)
        content_splitter.setStretchFactor(1, 1)
        content_splitter.setSizes([310, 125])
        right_col.addWidget(content_splitter, stretch=1)

        right_scroll = QtWidgets.QScrollArea()
        right_scroll.setObjectName("panelScroll")
        right_scroll.setWidgetResizable(True)
        right_scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        right_scroll.setWidget(right_pane)

        splitter.addWidget(left_scroll)
        splitter.addWidget(right_scroll)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([380, 960])

        # Bottom status bar for concise operator state
        status_bar = self.statusBar()
        status_bar.setObjectName("gaussmeterStatusBar")
        status_bar.setSizeGripEnabled(False)
        self._status_meta_label = QtWidgets.QLabel()
        self._status_meta_label.setObjectName("statusBarMeta")
        status_bar.addPermanentWidget(self._status_meta_label)

        for card in (conn_card, settings_card, cmd_card, sampling_card, plot_card):
            apply_glass_shadow(card, blur=24, offset_y=5, alpha=26)
        apply_glass_shadow(status_panel, blur=28, offset_y=6, alpha=32)

    def _refresh_status_chrome(self) -> None:
        """Keep header chip, live badge, sampling badge, and status bar in sync."""
        connected = self._connected_ui or (self._client is not None and self._client.connected)
        if self._sampling_active:
            progress = f"Sampling {self._sampling_captured_count}/{self._sampling_target_count}"
            _set_semantic_chip(
                self.header.status_chip,
                progress,
                "active",
                accessible_name="Gaussmeter status",
            )
            _set_semantic_chip(
                self._live_chip,
                "Sampling",
                "active",
                accessible_name="Live reading state",
                object_name="inlineStatusChip",
            )
            _set_semantic_chip(
                self._sampling_chip,
                f"Recording {self._sampling_captured_count}/{self._sampling_target_count}",
                "active",
                accessible_name="Sampling session state",
                object_name="inlineStatusChip",
            )
            bar_text = (
                f"ACTIVE — {progress} at {self.sample_rate_spin.value()} ms interval. "
                "Use Stop Sampling to halt."
            )
        elif connected:
            _set_semantic_chip(
                self.header.status_chip,
                "Connected",
                "ready",
                accessible_name="Gaussmeter status",
            )
            _set_semantic_chip(
                self._live_chip,
                "Live" if self._active_reading_unit else "Connected",
                "ready",
                accessible_name="Live reading state",
                object_name="inlineStatusChip",
            )
            if self._sampling_alarm_enabled:
                _set_semantic_chip(
                    self._sampling_chip,
                    "Alarm gate on",
                    "warning",
                    accessible_name="Sampling session state",
                    object_name="inlineStatusChip",
                )
            else:
                _set_semantic_chip(
                    self._sampling_chip,
                    "Ready",
                    "ready",
                    accessible_name="Sampling session state",
                    object_name="inlineStatusChip",
                )
            conn_mode = "USB auto" if self.auto_port_radio.isChecked() else self.port_combo.currentText().strip() or "COM"
            bar_text = f"READY — Connected ({conn_mode})"
        else:
            if self._driver_available:
                _set_semantic_chip(
                    self.header.status_chip,
                    "Disconnected",
                    "neutral",
                    accessible_name="Gaussmeter status",
                )
                bar_text = "STATUS — Disconnected · Driver ready. Click Connect to start live polling."
            else:
                _set_semantic_chip(
                    self.header.status_chip,
                    "Driver missing",
                    "unavailable",
                    accessible_name="Gaussmeter status",
                )
                bar_text = (
                    "UNAVAILABLE — Driver missing · Browse for usb5100.dll / gm0.dll "
                    "or switch connection mode."
                )
            if self._active_reading_unit:
                _set_semantic_chip(
                    self._live_chip,
                    "Preview",
                    "simulated",
                    accessible_name="Live reading state",
                    object_name="inlineStatusChip",
                )
            elif not self._driver_available:
                _set_semantic_chip(
                    self._live_chip,
                    "Offline",
                    "unavailable",
                    accessible_name="Live reading state",
                    object_name="inlineStatusChip",
                )
            else:
                _set_semantic_chip(
                    self._live_chip,
                    "Standby",
                    "neutral",
                    accessible_name="Live reading state",
                    object_name="inlineStatusChip",
                )
            if self._sampling_alarm_enabled:
                _set_semantic_chip(
                    self._sampling_chip,
                    "Alarm gate on",
                    "warning",
                    accessible_name="Sampling session state",
                    object_name="inlineStatusChip",
                )
            else:
                _set_semantic_chip(
                    self._sampling_chip,
                    "Offline",
                    "unavailable" if not self._driver_available else "neutral",
                    accessible_name="Sampling session state",
                    object_name="inlineStatusChip",
                )

        self.statusBar().showMessage(bar_text)
        sample_count = len(self._session_samples)
        alarm_word = "Alarm gate ON" if self._sampling_alarm_enabled else "Alarm gate off"
        self._status_meta_label.setText(
            f"{sample_count} sample{'s' if sample_count != 1 else ''}  ·  {alarm_word}"
        )

    def _wire_events(self) -> None:
        self.browse_dll_btn.clicked.connect(self._browse_for_dll)
        self.dll_path_edit.textChanged.connect(self._refresh_driver_status)
        self.refresh_ports_btn.clicked.connect(self._refresh_ports)
        self.manual_port_radio.toggled.connect(self._update_port_controls)
        self.auto_port_radio.toggled.connect(self._update_port_controls)
        self.manual_port_radio.toggled.connect(self._refresh_driver_status)
        self.auto_port_radio.toggled.connect(self._refresh_driver_status)
        self.connect_btn.clicked.connect(self._toggle_connection)
        self.refresh_btn.clicked.connect(lambda: self._poll_once(wait_for_new_data=False))
        self.mode_combo.currentIndexChanged.connect(self._push_mode)
        self.units_combo.currentIndexChanged.connect(self._push_units)
        self.range_combo.currentIndexChanged.connect(self._push_range)
        self.auto_range_btn.clicked.connect(self._set_auto_range)
        self.null_btn.clicked.connect(self._run_null)
        self.auto_zero_btn.clicked.connect(self._run_auto_zero)
        self.reset_peak_btn.clicked.connect(self._run_reset_peak)
        self.get_time_btn.clicked.connect(self._show_instrument_time)
        self.set_time_btn.clicked.connect(self._set_system_time)
        self.sample_now_btn.clicked.connect(self._sample_now)
        self.start_sampling_btn.clicked.connect(self._toggle_sampling)
        self.sample_on_alarm_btn.clicked.connect(self._toggle_alarm_sampling)
        self.clear_session_btn.clicked.connect(self._clear_session)
        self.save_session_btn.clicked.connect(self._save_session)
        self.sample_rate_spin.valueChanged.connect(self._update_sampling_controls)
        self.sample_count_spin.valueChanged.connect(self._update_sampling_controls)
        self.alarm_low_spin.valueChanged.connect(self._update_sampling_controls)
        self.alarm_high_spin.valueChanged.connect(self._update_sampling_controls)
        self.plot_units_combo.currentIndexChanged.connect(self._on_plot_units_changed)

    def _browse_for_dll(self) -> None:
        file_path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self,
            "Select gaussmeter DLL",
            self.dll_path_edit.text() or str(Path.cwd()),
            "Dynamic Libraries (*.dll)",
        )
        if file_path:
            self.dll_path_edit.setText(file_path)

    def _driver_search_paths(self) -> list[str] | None:
        text = self.dll_path_edit.text().strip()
        if not text:
            return None
        return [text]

    def _refresh_driver_status(self) -> None:
        user_paths = self._driver_search_paths()
        if self.auto_port_radio.isChecked():
            available, detail = fwbell_driver_status(user_paths)
        else:
            available, detail = gaussmeter_driver_status(user_paths)
        self._driver_available = available
        if available:
            # Indicate whether the DLL was supplied by the user or auto-found.
            if user_paths:
                source = "User-specified"
            else:
                source = "Auto-detected"
            self.driver_status.setPlainText(f"Driver ready ({source}):\n{detail}")
            _set_semantic_chip(
                self._driver_chip,
                source,
                "ready",
                accessible_name="Driver availability status",
                object_name="inlineStatusChip",
            )
        else:
            # Provide a clear next-step hint when no DLL is found.
            if "not found" in detail.lower() and not user_paths:
                hint = (
                    "\nPlace usb5100.dll next to the app, or use Browse DLL to locate it."
                )
            else:
                hint = ""
            self.driver_status.setPlainText(f"Driver unavailable:\n{detail}{hint}")
            _set_semantic_chip(
                self._driver_chip,
                "No DLL",
                "unavailable",
                accessible_name="Driver availability status",
                object_name="inlineStatusChip",
            )
        self.connect_btn.setEnabled(available)
        if not available and self._client is None:
            self._set_reading(None)
        self._refresh_status_chrome()

    def _refresh_ports(self) -> None:
        current_text = self.port_combo.currentText().strip()
        self.port_combo.blockSignals(True)
        self.port_combo.clear()
        for info in sorted(list_ports.comports(), key=lambda item: item.device.upper()):
            label = info.device
            if info.description:
                label = f"{info.device} - {info.description}"
            self.port_combo.addItem(label, info.device)
        if current_text:
            self.port_combo.setEditText(current_text)
        elif self.port_combo.count():
            self.port_combo.setCurrentIndex(0)
        else:
            self.port_combo.setEditText("COM1")
        self.port_combo.blockSignals(False)
        self._update_port_controls()

    def _update_port_controls(self) -> None:
        manual = self.manual_port_radio.isChecked()
        self.port_combo.setEnabled(manual)
        self.refresh_ports_btn.setEnabled(manual)

    def _selected_port(self) -> int:
        if self.auto_port_radio.isChecked():
            return AUTO_PORT
        data = self.port_combo.currentData()
        if data is None:
            return serial_port_name_to_number(self.port_combo.currentText())
        return serial_port_name_to_number(str(data))

    def _toggle_connection(self) -> None:
        if self._client is not None:
            self._disconnect()
            return

        try:
            port = self._selected_port()
            self._client = GaussmeterClient(
                port=port,
                mode=DEFAULT_MODE,
                dll_search_paths=self._driver_search_paths(),
            )
            self._client.connect(timeout_s=8.0)
            self._apply_requested_settings()
            self._set_connected_state(True)
            mode_text = "USB auto" if port == AUTO_PORT else f"COM{port}"
            self._log(f"Connected using {mode_text}. Driver: {self._client.dll_path}")
            self._poll_once(wait_for_new_data=False)
            self._poll_timer.start(self.poll_spin.value())
        except (ValueError, GaussmeterError) as exc:
            self._disconnect(log_message=False)
            QtWidgets.QMessageBox.warning(self, "Gaussmeter", str(exc))

    def _disconnect(self, *, log_message: bool = True) -> None:
        self._stop_for_disconnect()
        try:
            if self._client is not None:
                self._client.disconnect()
        except Exception as exc:
            self._release_failed(exc)
            return
        self._finish_disconnect()
        if log_message:
            self._log("Disconnected")

    def _stop_for_disconnect(self) -> None:
        self._stop_sampling_session(log_message=None, restart_poll=False)
        self._poll_timer.stop()

    def _finish_disconnect(self) -> None:
        self._client = None
        self._set_connected_state(False)
        self._set_reading(None)
        self.statusBar().showMessage("Gaussmeter disconnected.")

    def _release_failed(self, exc) -> str:
        self._set_connected_state(False)
        self.connect_btn.setText("Retry disconnect")
        message = f"Could not release the gaussmeter connection. {exc}"
        self.statusBar().showMessage(message)
        self._log(message)
        return message

    def _set_connected_state(self, connected: bool) -> None:
        self._connected_ui = connected
        self.connect_btn.setText("Disconnect" if connected else "Connect")
        for button in (
            self.refresh_btn,
            self.auto_range_btn,
            self.null_btn,
            self.auto_zero_btn,
            self.reset_peak_btn,
            self.get_time_btn,
            self.set_time_btn,
        ):
            button.setEnabled(connected)
        self._update_sampling_controls()

    def _apply_requested_settings(self) -> None:
        self._push_mode()
        self._push_units()
        self._push_range()

    def _push_mode(self) -> None:
        if self._client is None or not self._client.connected:
            return
        self._client.set_mode(int(self.mode_combo.currentData()))

    def _push_units(self) -> None:
        if self._client is None or not self._client.connected:
            return
        self._client.set_units(int(self.units_combo.currentData()))

    def _push_range(self) -> None:
        if self._client is None or not self._client.connected:
            return
        self._client.set_range(int(self.range_combo.currentData()))

    def _set_auto_range(self) -> None:
        self.range_combo.setCurrentIndex(0)
        if self._client is not None and self._client.connected:
            self._client.set_range(4)
            self._poll_once(wait_for_new_data=False)
            self._log("Requested auto range")

    def _run_null(self) -> None:
        self._run_command("Auto null", lambda client: client.null())

    def _run_auto_zero(self) -> None:
        self._run_command("Auto zero", lambda client: client.auto_zero())

    def _run_reset_peak(self) -> None:
        self._run_command("Reset peak", lambda client: client.reset_peak())

    def _show_instrument_time(self) -> None:
        if self._client is None or not self._client.connected:
            return
        timestamp = self._client.read(wait_for_new_data=False).timestamp
        if timestamp is None:
            self._log("Instrument time is unavailable")
        else:
            self._log(f"Instrument time: {timestamp:%Y-%m-%d %H:%M:%S}")
            self._poll_once(wait_for_new_data=False)

    def _set_system_time(self) -> None:
        self._run_command("Set system time", lambda client: client.set_system_time())

    def _run_command(self, label: str, action) -> None:
        if self._client is None or not self._client.connected:
            return
        try:
            action(self._client)
            self._log(f"{label} complete")
            self._poll_once(wait_for_new_data=False)
        except GaussmeterError as exc:
            QtWidgets.QMessageBox.warning(self, "Gaussmeter", str(exc))

    def _read_current_reading(self, *, wait_for_new_data: bool = True) -> GaussmeterReading | None:
        if self._client is None or not self._client.connected:
            return None
        try:
            timeout_s = max(1.0, (self.poll_spin.value() / 1000.0) + 0.25)
            reading = self._client.read(
                wait_for_new_data=wait_for_new_data,
                sample_timeout_s=timeout_s,
            )
            self._set_reading(reading)
            return reading
        except GaussmeterConnectionError as exc:
            self._disconnect(log_message=False)
            QtWidgets.QMessageBox.warning(self, "Gaussmeter", str(exc))
        except GaussmeterError as exc:
            self._log(f"Read failed: {exc}")
        return None

    def _poll_once(self, *, wait_for_new_data: bool = True) -> None:
        self._read_current_reading(wait_for_new_data=wait_for_new_data)

    def _alarm_window_bounds(self) -> tuple[float, float]:
        low = self.alarm_low_spin.value()
        high = self.alarm_high_spin.value()
        if low <= high:
            return low, high
        return high, low

    def _update_sampling_controls(self) -> None:
        connected = self._client is not None and self._client.connected
        self.sample_now_btn.setEnabled(connected and not self._sampling_active)
        self.start_sampling_btn.setEnabled(connected or self._sampling_active)
        self.start_sampling_btn.setText("Stop Sampling" if self._sampling_active else "Start Sampling")
        if self.start_sampling_btn.property("sampling") != self._sampling_active:
            self.start_sampling_btn.setProperty("sampling", self._sampling_active)
            _repolish(self.start_sampling_btn)
        self.sample_on_alarm_btn.setEnabled(not self._sampling_active)
        self.sample_on_alarm_btn.setText("Turn Alarm Off" if self._sampling_alarm_enabled else "Sample On Alarm")
        if self.sample_on_alarm_btn.property("alarmActive") != self._sampling_alarm_enabled:
            self.sample_on_alarm_btn.setProperty("alarmActive", self._sampling_alarm_enabled)
            _repolish(self.sample_on_alarm_btn)
        for widget in (
            self.sample_rate_spin,
            self.sample_count_spin,
            self.alarm_low_spin,
            self.alarm_high_spin,
        ):
            widget.setEnabled(not self._sampling_active)
        has_samples = bool(self._session_samples)
        self.clear_session_btn.setEnabled(has_samples and not self._sampling_active)
        self.save_session_btn.setEnabled(has_samples and not self._sampling_active)

        estimated_duration_s = self.sample_rate_spin.value() * self.sample_count_spin.value() / 1000.0
        self.session_duration_label.setText(f"Estimated duration: {estimated_duration_s:.1f} s")

        low, high = self._alarm_window_bounds()
        lines = [
            f"Stored samples: {len(self._session_samples)}",
            f"Run plan: {self.sample_count_spin.value()} samples @ {self.sample_rate_spin.value()} ms",
            (
                f"Alarm window: {low:.6g} to {high:.6g}"
                if self._sampling_alarm_enabled
                else "Alarm window: off"
            ),
        ]
        if self._sampling_active:
            lines.append(f"Run progress: {self._sampling_captured_count}/{self._sampling_target_count}")
        elif self._session_samples:
            lines.append(f"Session span: {self._session_samples[-1].elapsed_s:.2f} s")
        self.session_status.setPlainText("\n".join(lines))
        self._refresh_status_chrome()

    def _toggle_alarm_sampling(self) -> None:
        self._sampling_alarm_enabled = not self._sampling_alarm_enabled
        low, high = self._alarm_window_bounds()
        if self._sampling_alarm_enabled:
            self._log(f"Alarm-window capture enabled for values between {low:.6g} and {high:.6g}.")
        else:
            self._log("Alarm-window capture disabled.")
        self._update_sampling_controls()

    def _toggle_sampling(self) -> None:
        if self._sampling_active:
            self._stop_sampling_session(log_message="Sampling stopped by user.")
            return
        if self._client is None or not self._client.connected:
            return
        self._sampling_target_count = int(self.sample_count_spin.value())
        self._sampling_captured_count = 0
        self._sampling_active = True
        self._poll_timer.stop()
        self._sample_timer.start(int(self.sample_rate_spin.value()))
        self._log(
            f"Sampling run started for {self._sampling_target_count} samples at {self.sample_rate_spin.value()} ms."
        )
        self._update_sampling_controls()
        self._sample_session_step()

    def _stop_sampling_session(self, *, log_message: str | None, restart_poll: bool = True) -> None:
        was_active = self._sampling_active
        self._sample_timer.stop()
        self._sampling_active = False
        self._sampling_target_count = 0
        self._sampling_captured_count = 0
        self._update_sampling_controls()
        if log_message and was_active:
            self._log(log_message)
        if restart_poll and self._client is not None and self._client.connected and not self._poll_timer.isActive():
            self._poll_timer.start(self.poll_spin.value())

    def _sample_should_be_recorded(self, reading: GaussmeterReading) -> bool:
        if not self._sampling_alarm_enabled:
            return True
        low, high = self._alarm_window_bounds()
        return low <= reading.value <= high

    def _append_session_sample(self, reading: GaussmeterReading) -> None:
        now_s = time.monotonic()
        if self._session_anchor_s is None:
            self._session_anchor_s = now_s
        elapsed_s = now_s - self._session_anchor_s
        sample = SessionSample(
            index=len(self._session_samples) + 1,
            elapsed_s=elapsed_s,
            captured_at=datetime.now(),
            reading=reading,
            driver_path=str(self._client.dll_path) if self._client is not None else "-",
        )
        self._session_samples.append(sample)
        self._update_session_plot()
        self._update_sampling_controls()

    def _sample_session_step(self) -> None:
        if not self._sampling_active:
            return
        if self._client is None or not self._client.connected:
            self._stop_sampling_session(log_message="Sampling stopped: gaussmeter disconnected.", restart_poll=False)
            return
        reading = self._read_current_reading(wait_for_new_data=False)
        if reading is None:
            if self._client is None or not self._client.connected:
                self._stop_sampling_session(log_message="Sampling stopped: gaussmeter disconnected.", restart_poll=False)
            return
        if not self._sample_should_be_recorded(reading):
            self._update_sampling_controls()
            return
        self._append_session_sample(reading)
        self._sampling_captured_count += 1
        if self._sampling_captured_count >= self._sampling_target_count:
            self._stop_sampling_session(
                log_message=f"Sampling run complete with {self._sampling_captured_count} captured samples."
            )
        else:
            self._update_sampling_controls()

    def _sample_now(self) -> None:
        reading = self._read_current_reading(wait_for_new_data=False)
        if reading is None:
            return
        self._append_session_sample(reading)
        self._log(f"Captured sample {len(self._session_samples)} at {reading.value:.6g} {reading.units_label}.")

    def _clear_session(self) -> None:
        if self._sampling_active:
            self._stop_sampling_session(log_message="Sampling stopped before clearing the session.")
        self._session_samples.clear()
        self._session_anchor_s = None
        self._update_session_plot()
        self._update_sampling_controls()
        self._log("Cleared session data.")

    def _save_session(self) -> None:
        if not self._session_samples:
            return
        default_name = f"gaussmeter-session-{datetime.now():%Y%m%d-%H%M%S}.csv"
        file_path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self,
            "Save gaussmeter session",
            str(Path.cwd() / default_name),
            "CSV Files (*.csv)",
        )
        if not file_path:
            return
        with open(file_path, "w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(SAMPLE_EXPORT_HEADERS)
            for sample in self._session_samples:
                writer.writerow(
                    [
                        sample.index,
                        f"{sample.elapsed_s:.6f}",
                        sample.captured_at.isoformat(timespec="seconds"),
                        sample.reading.value,
                        sample.reading.raw_value,
                        sample.reading.units_label,
                        sample.reading.base_units_label,
                        sample.reading.mode_index,
                        sample.reading.mode_label,
                        sample.reading.units_index,
                        sample.reading.range_index,
                        sample.driver_path,
                    ]
                )
        self._log(f"Saved {len(self._session_samples)} session samples to {file_path}.")

    def _update_session_plot(self) -> None:
        cfg = _PLOT_UNIT_CONFIGS[self._plot_unit_config_index]
        if not self._session_samples:
            self.session_curve.setData([], [])
            self.session_plot.setLabel("left", cfg[1], color=GLASS.ink)
            self._plot_summary_label.setText("No samples recorded")
            return
        x_values = [sample.elapsed_s for sample in self._session_samples]
        y_values = [self._sample_to_plot_value(sample) for sample in self._session_samples]
        self.session_curve.setData(x_values, y_values)
        self.session_plot.setLabel("left", cfg[1], color=GLASS.ink)
        count = len(self._session_samples)
        span = x_values[-1] if x_values else 0.0
        self._plot_summary_label.setText(
            f"{count} sample{'s' if count != 1 else ''} · {span:.1f} s span"
        )

    def _sample_to_plot_value(self, sample: SessionSample) -> float:
        """Convert a SessionSample's reading to the currently selected plot units."""
        cfg = _PLOT_UNIT_CONFIGS[self._plot_unit_config_index]
        target_factor = cfg[2]          # T → target unit
        src_label = sample.reading.units_label
        src_to_T = _LABEL_TO_TESLA.get(src_label)
        if src_to_T is None:
            # Unknown label — return raw value unchanged
            return sample.reading.value
        return sample.reading.value * src_to_T * target_factor

    def _on_plot_units_changed(self, index: int) -> None:
        self._plot_unit_config_index = index
        self._update_session_plot()

    def _on_plot_mouse_moved(self, event: tuple) -> None:
        pos = event[0]
        plot_item = self.session_plot.getPlotItem()
        if not self.session_plot.sceneBoundingRect().contains(pos):
            QtWidgets.QToolTip.hideText()
            return
        if not self._session_samples:
            QtWidgets.QToolTip.hideText()
            return

        mouse_pt = plot_item.vb.mapSceneToView(pos)
        mx = mouse_pt.x()

        # Snap to nearest sample within 2% of view width
        vb_rect = plot_item.vb.viewRect()
        snap_tol = vb_rect.width() * 0.02
        nearest = min(self._session_samples, key=lambda s: abs(s.elapsed_s - mx))
        if abs(nearest.elapsed_s - mx) > snap_tol:
            QtWidgets.QToolTip.hideText()
            return

        py = self._sample_to_plot_value(nearest)
        cfg = _PLOT_UNIT_CONFIGS[self._plot_unit_config_index]
        units_label = cfg[0]

        tip = (
            f"#{nearest.index}  t = {nearest.elapsed_s:.3f} s\n"
            f"Field = {py:.6g} {units_label}"
        )
        global_pos = self.session_plot.mapToGlobal(
            self.session_plot.mapFromScene(pos)
        )
        QtWidgets.QToolTip.showText(global_pos, tip, self.session_plot)

    def _set_reading(self, reading: GaussmeterReading | None) -> None:
        if reading is None:
            self._active_reading_unit = None
            self.reading_label.setText("--")
            self.units_label.setText("Units: -")
            self.meta_label.setText("Mode: -\nRange: -\nInstrument time: -")
            self.details.clear()
            self._refresh_status_chrome()
            return

        self._active_reading_unit = reading.units_label
        self.reading_label.setText(f"{reading.value:.6g}")
        self.units_label.setText(f"Units: {reading.units_label} (base {reading.base_units_label})")
        timestamp_text = "-"
        if reading.timestamp is not None:
            timestamp_text = reading.timestamp.strftime("%Y-%m-%d %H:%M:%S")
        self.meta_label.setText(
            f"Mode: {reading.mode_label}\n"
            f"Range: {reading.range_index}\n"
            f"Instrument time: {timestamp_text}"
        )
        details = [
            f"Displayed value: {reading.value}",
            f"Raw value: {reading.raw_value}",
            f"Mode index: {reading.mode_index}",
            f"Units index: {reading.units_index}",
            f"Range index: {reading.range_index}",
            f"Driver mode: {'USB auto' if self.auto_port_radio.isChecked() else 'Manual COM'}",
            f"Driver path: {self._client.dll_path if self._client is not None else '-'}",
            f"Stored session samples: {len(self._session_samples)}",
            f"Sampling active: {'yes' if self._sampling_active else 'no'}",
        ]
        self.details.setPlainText("\n".join(details))
        self._refresh_status_chrome()

    def _log(self, message: str) -> None:
        self.console.appendPlainText(message)

    def closeEvent(self, event: QtGui.QCloseEvent) -> None:
        self._stop_for_disconnect()
        if self._close_confirmed or self._client is None:
            super().closeEvent(event)
            return
        event.ignore()
        if not self._closing:
            self._closing = True
            self.centralWidget().setEnabled(False)
            self.statusBar().showMessage("Releasing the gaussmeter connection.")
            self._close_runner.start(self._client.disconnect)

    @QtCore.Slot(object)
    def _close_released(self, result) -> None:
        if isinstance(result, Exception):
            choice = ask_close_unverified(self, self._release_failed(result))
            if choice == "retry":
                self._close_runner.start(self._client.disconnect)
                return
            if choice != "close_anyway":
                self._closing = False
                self.centralWidget().setEnabled(True)
                return
        else:
            self._finish_disconnect()
        self._close_confirmed = True
        self.close()


def main() -> int:
    pg.setConfigOptions(antialias=True)
    app = QtWidgets.QApplication(sys.argv)
    apply_window_bounds_guard(app)
    apply_glassmorphism_theme(app)
    assets_dir = asset_directory(
        "gaussmeter_control_assets",
        Path(__file__).resolve().parent.parent / "assets",
    )
    set_app_icon(app, "gaussmeter_icon.png", assets_dir)
    window = MainWindow()
    set_app_icon(window, "gaussmeter_icon.png", assets_dir)
    window.show()
    return app.exec()
