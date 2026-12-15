from __future__ import annotations

from collections import deque
from collections.abc import Callable, Mapping
import sys
import threading
import time
from pathlib import Path
from typing import Any

from PySide6 import QtCore, QtGui, QtWidgets

try:
    from rapidpy_common.plots import pg
except ImportError:  # pragma: no cover - operator-facing fallback
    pg = None


def _bootstrap_common_imports() -> None:
    root = Path(__file__).resolve().parents[2]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))


_bootstrap_common_imports()
from rapidpy_common.hardware import (  # noqa: E402
    HardwareError,
    MotorAxisConfig,
    MotorSerialClient,
    MotorTelemetry,
    MoveResult,
    convert_position_to_hole,
)
from rapidpy_common.safety_ui import LifecycleRunner, SafetyBanner  # noqa: E402
from rapidpy_common.startup_closeout import SafeStateResult, describe_pending  # noqa: E402
from .motor_safety import MotorCloseoutGuard, MotorCommandThread, MotorLifecycle, MotorSafety  # noqa: E402
from rapidpy_common.glass import (  # noqa: E402
    GLASS,
    apply_glass_shadow,
    apply_glassmorphism_theme,
    install_glass_shell,
)
from rapidpy_common.ui import (  # noqa: E402
    apply_window_bounds_guard,
    load_app_icon,
    set_app_icon,
    workspace_window_size,
)
from rapidpy_common.widgets import ContentComboBox  # noqa: E402


_ASSETS_DIR = Path(__file__).resolve().parent.parent / "assets"
_ICON_NAME = "dc_motor_control_icon.png"

DC_MOTOR_GLASS_QSS = f"""
QMainWindow#dcMotorWindow QWidget#glassBackdrop QFrame#glassHeader {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 255, 255, 0.90), stop:1 rgba(255, 250, 248, 0.74));
    border: 1px solid rgba(122, 2, 25, 0.20);
    border-radius: 16px;
}}
QMainWindow#dcMotorWindow QWidget#glassBackdrop QLabel#glassHeaderTitle {{
    color: {GLASS.maroon_dark};
    font-size: 19px;
    font-weight: 780;
}}
QMainWindow#dcMotorWindow QWidget#glassBackdrop QLabel#glassHeaderSubtitle {{
    color: {GLASS.muted};
    font-size: 11px;
}}
QMainWindow#dcMotorWindow QWidget#glassBackdrop QLabel#brandMark {{
    background: transparent;
    border: none;
}}
QMainWindow#dcMotorWindow QWidget#glassBackdrop QFrame#card {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 255, 255, 0.86), stop:1 rgba(255, 252, 250, 0.70));
    border: 1px solid rgba(255, 255, 255, 0.94);
    border-bottom-color: rgba(122, 2, 25, 0.16);
    border-radius: 15px;
}}
QMainWindow#dcMotorWindow QWidget#glassBackdrop QFrame#liveHeroCard {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 255, 255, 0.94), stop:1 rgba(255, 248, 244, 0.80));
    border: 1px solid rgba(122, 2, 25, 0.22);
    border-left: 4px solid {GLASS.maroon};
    border-radius: 15px;
}}
QMainWindow#dcMotorWindow QWidget#glassBackdrop QFrame#plotContainer {{
    background: #fffdf9;
    border: 1px solid rgba(122, 2, 25, 0.16);
    border-radius: 11px;
}}
QMainWindow#dcMotorWindow QWidget#glassBackdrop QFrame#divider {{
    background: rgba(122, 2, 25, 0.13);
    min-height: 1px;
    max-height: 1px;
    border: none;
}}
QMainWindow#dcMotorWindow QWidget#glassBackdrop QScrollArea#panelScroll,
QMainWindow#dcMotorWindow QWidget#glassBackdrop QScrollArea#panelScroll > QWidget > QWidget {{
    background: transparent;
    border: none;
}}
QMainWindow#dcMotorWindow QWidget#glassBackdrop QLabel#cardTitle {{
    color: {GLASS.maroon_dark};
    font-size: 13.5px;
    font-weight: 760;
}}
QMainWindow#dcMotorWindow QWidget#glassBackdrop QLabel#sectionEyebrow {{
    color: {GLASS.maroon};
    font-size: 9.5px;
    font-weight: 760;
    letter-spacing: 0.7px;
}}
QMainWindow#dcMotorWindow QWidget#glassBackdrop QLabel#hint {{
    color: {GLASS.muted};
    font-size: 10.5px;
}}
QMainWindow#dcMotorWindow QWidget#glassBackdrop QLabel#fieldLabel {{
    color: {GLASS.ink};
    font-size: 11px;
    font-weight: 600;
}}
QMainWindow#dcMotorWindow QWidget#glassBackdrop QLabel#metaPill {{
    background: rgba(122, 2, 25, 0.08);
    border: 1px solid rgba(122, 2, 25, 0.18);
    border-radius: 8px;
    padding: 2px 8px;
    color: {GLASS.maroon_dark};
    font-size: 10px;
    font-weight: 700;
}}
QMainWindow#dcMotorWindow QWidget#glassBackdrop QLabel#valuePill {{
    background: rgba(255, 255, 255, 0.88);
    border: 1px solid rgba(122, 2, 25, 0.16);
    border-left: 3px solid rgba(122, 2, 25, 0.35);
    border-top-left-radius: 3px;
    border-bottom-left-radius: 3px;
    border-top-right-radius: 8px;
    border-bottom-right-radius: 8px;
    padding: 4px 8px;
    min-height: 22px;
    color: {GLASS.ink};
    font-family: Consolas, "Cascadia Mono", monospace;
    font-size: 11px;
    font-weight: 680;
}}
QMainWindow#dcMotorWindow QWidget#glassBackdrop QLabel#valuePill[prominence="primary"] {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 255, 255, 0.97), stop:1 rgba(253, 246, 242, 0.91));
    border: 1px solid rgba(122, 2, 25, 0.22);
    border-left: 3.5px solid {GLASS.maroon};
    color: {GLASS.maroon_dark};
    font-size: 11.5px;
    font-weight: 760;
}}
QMainWindow#dcMotorWindow QWidget#glassBackdrop QLabel#valuePill[channel="target"] {{
    border-left: 3.5px solid #b45309;
}}
QMainWindow#dcMotorWindow QWidget#glassBackdrop QLabel#valuePill[channel="actual"] {{
    border-left: 3.5px solid #7a0219;
}}
QMainWindow#dcMotorWindow QWidget#glassBackdrop QLabel#valuePill[channel="delta"] {{
    border-left: 3.5px solid #8f4ba8;
}}
QMainWindow#dcMotorWindow QWidget#glassBackdrop QLabel#valuePill[channel="error"] {{
    border-left: 3.5px solid #d05f2d;
}}
QMainWindow#dcMotorWindow QWidget#glassBackdrop QLabel#valuePill[channel="vel1"] {{
    border-left: 3px solid #31566d;
}}
QMainWindow#dcMotorWindow QWidget#glassBackdrop QLabel#valuePill[channel="vel2"] {{
    border-left: 3px solid #70a2b8;
}}
QMainWindow#dcMotorWindow QWidget#glassBackdrop QLabel#valuePill[channel="torque"] {{
    border-left: 3px solid #28755f;
}}
QMainWindow#dcMotorWindow QWidget#glassBackdrop QLabel#statusChip {{
    background: rgba(255, 255, 255, 0.84);
    border: 1px solid rgba(73, 59, 62, 0.24);
    border-radius: 9px;
    padding: 4px 10px;
    color: #493b3e;
    font-size: 10.5px;
    font-weight: 700;
}}
QMainWindow#dcMotorWindow QWidget#glassBackdrop QPushButton {{
    min-height: 20px;
    padding: 3px 10px;
    border-radius: 9px;
    font-size: 11px;
    font-weight: 600;
    color: {GLASS.ink};
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 255, 255, 0.95), stop:1 rgba(250, 245, 242, 0.82));
    border: 1px solid rgba(122, 2, 25, 0.26);
}}
QMainWindow#dcMotorWindow QWidget#glassBackdrop QPushButton:hover {{
    background: rgba(255, 255, 255, 1.0);
    border-color: rgba(122, 2, 25, 0.52);
}}
QMainWindow#dcMotorWindow QWidget#glassBackdrop QPushButton:pressed {{
    background: rgba(242, 228, 224, 0.96);
}}
QMainWindow#dcMotorWindow QWidget#glassBackdrop QPushButton:focus {{
    border: 2px solid {GLASS.maroon};
}}
QMainWindow#dcMotorWindow QWidget#glassBackdrop QPushButton:disabled {{
    color: rgba(56, 46, 48, 0.44);
    background: rgba(255, 255, 255, 0.44);
    border: 1px dashed rgba(122, 2, 25, 0.20);
}}
QMainWindow#dcMotorWindow QWidget#glassBackdrop QPushButton#accent {{
    color: #fff9eb;
    font-weight: 720;
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 {GLASS.maroon}, stop:1 {GLASS.maroon_dark});
    border: 1px solid rgba(76, 0, 16, 0.78);
}}
QMainWindow#dcMotorWindow QWidget#glassBackdrop QPushButton#accent:hover {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #940422, stop:1 #5d0013);
}}
QMainWindow#dcMotorWindow QWidget#glassBackdrop QPushButton#accent:focus {{
    border: 2px solid {GLASS.gold};
}}
QMainWindow#dcMotorWindow QWidget#glassBackdrop QPushButton#accent:disabled {{
    color: rgba(255, 255, 255, 0.65);
    background: rgba(122, 2, 25, 0.35);
    border: 1px solid rgba(122, 2, 25, 0.25);
}}
QMainWindow#dcMotorWindow QWidget#glassBackdrop QPushButton#secondaryTint:enabled {{
    color: {GLASS.maroon_dark};
    background: rgba(253, 181, 21, 0.24);
    border: 1px solid rgba(180, 120, 10, 0.48);
    font-weight: 680;
}}
QMainWindow#dcMotorWindow QWidget#glassBackdrop QPushButton#secondaryTint:hover:enabled {{
    background: rgba(253, 181, 21, 0.36);
    border-color: rgba(180, 120, 10, 0.72);
}}
QMainWindow#dcMotorWindow QWidget#glassBackdrop QLineEdit,
QMainWindow#dcMotorWindow QWidget#glassBackdrop QComboBox,
QMainWindow#dcMotorWindow QWidget#glassBackdrop QSpinBox,
QMainWindow#dcMotorWindow QWidget#glassBackdrop QDoubleSpinBox {{
    min-height: 20px;
    padding: 4px 8px;
    border-radius: 9px;
    background: rgba(255, 255, 255, 0.92);
    border: 1px solid rgba(122, 2, 25, 0.26);
    color: {GLASS.ink};
    selection-background-color: {GLASS.maroon};
    selection-color: #ffffff;
}}
QMainWindow#dcMotorWindow QWidget#glassBackdrop QComboBox {{
    padding-right: 30px;
}}
QMainWindow#dcMotorWindow QWidget#glassBackdrop QSpinBox,
QMainWindow#dcMotorWindow QWidget#glassBackdrop QDoubleSpinBox {{
    padding-right: 28px;
    font-family: Consolas, "Cascadia Mono", monospace;
}}
QMainWindow#dcMotorWindow QWidget#glassBackdrop QLineEdit:focus,
QMainWindow#dcMotorWindow QWidget#glassBackdrop QComboBox:focus,
QMainWindow#dcMotorWindow QWidget#glassBackdrop QSpinBox:focus,
QMainWindow#dcMotorWindow QWidget#glassBackdrop QDoubleSpinBox:focus {{
    border: 2px solid {GLASS.maroon};
    background: #ffffff;
}}
QMainWindow#dcMotorWindow QWidget#glassBackdrop QCheckBox {{
    color: {GLASS.ink};
    font-weight: 600;
    spacing: 6px;
}}
QMainWindow#dcMotorWindow QWidget#glassBackdrop QCheckBox::indicator {{
    width: 15px;
    height: 15px;
    background: #ffffff;
    border: 1.5px solid rgba(122, 2, 25, 0.55);
    border-radius: 4px;
}}
QMainWindow#dcMotorWindow QWidget#glassBackdrop QCheckBox::indicator:checked {{
    background: {GLASS.maroon};
    border: 1.5px solid {GLASS.maroon_dark};
}}
QMainWindow#dcMotorWindow QWidget#glassBackdrop QCheckBox:focus {{
    color: {GLASS.maroon_dark};
}}
QMainWindow#dcMotorWindow QWidget#glassBackdrop QFrame#card QPlainTextEdit#console {{
    background: #251a1e;
    color: #fff3d1;
    border: 1px solid rgba(253, 181, 21, 0.34);
    border-radius: 10px;
    padding: 6px 8px;
    font-family: Consolas, "Cascadia Mono", monospace;
    font-size: 10.5px;
    selection-background-color: {GLASS.maroon};
    selection-color: #ffffff;
}}
"""


class TelemetryThread(QtCore.QThread):
    """Continuously sample one axis without blocking Qt's GUI thread."""

    sample_ready = QtCore.Signal(object)
    poll_failed = QtCore.Signal(str)

    def __init__(self, client: MotorSerialClient, parent: QtCore.QObject | None = None) -> None:
        super().__init__(parent)
        self._client = client
        self._axis: MotorAxisConfig | None = None
        self._axis_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._poll_interval_s = 0.10

    def set_axis(self, axis: MotorAxisConfig) -> None:
        with self._axis_lock:
            self._axis = axis

    def stop_monitoring(self) -> None:
        self._stop_event.set()

    def resume_monitoring(self) -> None:
        if not self.isRunning():
            self._stop_event.clear()
            self.start()

    def run(self) -> None:
        previous_error = ""
        while not self._stop_event.is_set():
            with self._axis_lock:
                axis = self._axis
            if axis is not None and self._client.is_connected:
                try:
                    sample = self._client.read_telemetry(axis)
                    self.sample_ready.emit(sample)
                    previous_error = ""
                except Exception as exc:  # serial failures are surfaced in the UI
                    message = str(exc)
                    if message != previous_error:
                        self.poll_failed.emit(message)
                        previous_error = message
            self._stop_event.wait(self._poll_interval_s)


class MainWindow(QtWidgets.QMainWindow):
    _motion_admitted = QtCore.Signal()
    TRACE_LIMIT = 2400
    _TORQUE_FULL_SCALE = 32767.0
    _TORQUE_FIELD_ALIASES = (
        "actual_torque",
        "feedback_torque",
        "feedback_torque_raw",
        "actual_torque_raw",
        "actual_torque_percent",
        "torque",
        "torque_current",
        "torque_feedback",
        "torque_adc",
        "torque_feedback_raw",
        "torque_raw",
        "torque_value",
        "current_torque",
        "motor_torque",
        "motor_torque_raw",
        "load_torque",
        "feedback_load",
    )
    _TIMESTAMP_FIELD_ALIASES = (
        "timestamp",
        "time",
        "ts",
        "time_ms",
        "sample_time",
    )
    _AXIS_FIELD_ALIASES = (
        "axis_name",
        "axis",
        "axis_id",
        "motor",
        "motor_axis",
        "axis_label",
    )
    _INPUT_SIGNAL_FIELD_ALIASES = (
        "target_position",
        "command",
        "command_position",
        "commanded_position",
        "input_position",
        "input_position_counts",
        "command_position_counts",
        "position_command",
        "command_position_setpoint",
        "command_pos",
        "input_signal",
        "position_cmd",
        "target",
        "setpoint",
        "input_cmd",
        "position_setpoint",
    )
    _OUTPUT_SIGNAL_FIELD_ALIASES = (
        "actual_position",
        "feedback_position",
        "feedback",
        "output_position",
        "output_signal",
        "position_feedback",
        "actual",
        "position",
        "actual_position_counts",
        "feedback_position_counts",
        "output_position_counts",
        "position_output",
        "measured_position",
        "motor_feedback",
        "encoder_position",
        "actual_feedback",
        "output_actual",
        "actual_pos",
        "encoder_counts",
    )
    _VALUE_GRID_COLUMNS = 4
    _VALUE_GRID_COMPACT_COLUMNS = 2
    _VALUE_GRID_NARROW_COLUMNS = 1
    _COMPACT_SPLIT_WIDTH = 1200
    _COMPACT_SPLIT_HEIGHT = 700
    _NARROW_SPLIT_WIDTH = 560
    _DEFAULT_WINDOW_SIZE = (1280, 800)
    _SPLIT_LEFT_WIDTH_MIN = 200
    _SPLIT_LEFT_WIDTH_MAX = 372

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("dcMotorWindow")
        self.setWindowTitle("RapidPy DC Motor Control")
        self.setAccessibleName("RapidPy Quicksilver DC Motor Control")
        self.resize(*self._DEFAULT_WINDOW_SIZE)
        self.setStyleSheet(DC_MOTOR_GLASS_QSS)
        self.client = MotorSerialClient()
        self._values_per_row = self._VALUE_GRID_COLUMNS
        self.axes = {
            "Changer (X)": MotorAxisConfig("ChangerX", 1, 1),
            "Turning": MotorAxisConfig("Turning", 2, 2),
            "Up/Down": MotorAxisConfig("UpDown", 3, 3),
            "Changer (Y)": MotorAxisConfig("ChangerY", 4, 4),
        }
        self._motors = MotorSafety("dc_motor_control", self.axes, client_factory=MotorSerialClient)
        self._safety_busy = False
        self._startup_started = False
        self._safety_ready = False
        self._command_thread: MotorCommandThread | None = None
        self._last_sample: object | None = None
        self._trace_origin: float | None = None
        self._sample_tick: int = 0
        self._last_render_tick: int = 0
        self._torque_seen = False
        self._traces: dict[str, deque[float]] = {
            key: deque(maxlen=self.TRACE_LIMIT)
            for key in (
                "time",
                "target",
                "actual",
                "error",
                "velocity_1",
                "velocity_2",
                "io_delta",
                "torque",
            )
        }
        self._build_ui()
        self._lifecycle = MotorLifecycle(self._motors, stop_workers=self._stop_workers)
        self._safety_runner = LifecycleRunner(self)
        self._safety_runner.finished.connect(self._safety_finished)
        self._closeout = MotorCloseoutGuard(self, self._lifecycle, banner=self._safety_banner, log=self._log)
        self._closeout.cancelled.connect(self._close_cancelled)
        self._motion_admitted.connect(self._resume_motion_telemetry, QtCore.Qt.ConnectionType.QueuedConnection)
        self._safety_banner.recover_requested.connect(lambda: self._run_safety(self._lifecycle.recover_now))
        self._set_motion_enabled(False)

        self._telemetry_thread = TelemetryThread(self.client, self)
        self._telemetry_thread.set_axis(self._selected_axis())
        self._telemetry_thread.sample_ready.connect(self._on_telemetry)
        self._telemetry_thread.poll_failed.connect(self._on_poll_error)
        self._telemetry_thread.start()

        self._plot_timer = QtCore.QTimer(self)
        self._plot_timer.setInterval(100)
        self._plot_timer.timeout.connect(self._refresh_plots)
        self._plot_timer.start()

    def _build_ui(self) -> None:
        workspace = QtWidgets.QWidget(self)
        workspace_layout = QtWidgets.QVBoxLayout(workspace)
        workspace_layout.setContentsMargins(0, 0, 0, 0)
        workspace_layout.setSpacing(0)

        self._header = install_glass_shell(
            self,
            workspace,
            title="Quicksilver Motor Lab",
            subtitle="Multi-axis DC motor control · Live command/encoder feedback, velocity filters & torque traces",
            badge="DC MOTORS",
            margins=10,
        )
        icon = load_app_icon(_ICON_NAME, _ASSETS_DIR)
        if not icon.isNull():
            brand_mark = QtWidgets.QLabel(self._header)
            brand_mark.setObjectName("brandMark")
            brand_mark.setPixmap(icon.pixmap(34, 34))
            brand_mark.setFixedSize(36, 36)
            brand_mark.setAccessibleName("DC Motor Control icon")
            header_layout = self._header.layout()
            if isinstance(header_layout, QtWidgets.QHBoxLayout):
                header_layout.insertWidget(0, brand_mark)

        self.status = self._header.status_chip
        self.status.setText("Disconnected")
        self.status.setAccessibleDescription("")
        self.status.setWordWrap(True)
        self.status.setMaximumWidth(260)
        self._header.title_label.setWordWrap(True)
        self._safety_banner = SafetyBanner(self)
        self._safety_banner.label.setWordWrap(True)
        workspace_layout.addWidget(self._safety_banner)
        self.menuBar().addMenu("File").addAction("Exit", self.close)

        splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)
        splitter.setHandleWidth(8)
        splitter.addWidget(self._build_control_scroll())
        splitter.addWidget(self._build_telemetry_panel())
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([
            self._SPLIT_LEFT_WIDTH_MAX,
            max(1, self._DEFAULT_WINDOW_SIZE[0] - self._SPLIT_LEFT_WIDTH_MAX),
        ])
        workspace_layout.addWidget(splitter, 1)
        self._splitter = splitter

        self._update_active_axis_badges(self._selected_axis())

        self.connect_btn.clicked.connect(self._connect)
        self.disconnect_btn.clicked.connect(self._disconnect)
        self.axis_combo.currentTextChanged.connect(self._axis_changed)
        self.move_btn.clicked.connect(self._move)
        self.spin_btn.clicked.connect(self._spin)
        self.goto_hole_btn.clicked.connect(self._goto_hole)
        self.read_hole_btn.clicked.connect(self._read_hole)
        self.home_top_btn.clicked.connect(self._home_to_top)
        self.home_center_btn.clicked.connect(self._home_xy_center)
        self.corner_btn.clicked.connect(self._move_xy_corner)
        self.pickup_btn.clicked.connect(self._sample_pickup)
        self.dropoff_btn.clicked.connect(self._sample_dropoff)
        self.clear_plot_btn.clicked.connect(self._clear_traces)

    @staticmethod
    def _make_card(object_name: str = "card") -> QtWidgets.QFrame:
        card = QtWidgets.QFrame()
        card.setObjectName(object_name)
        apply_glass_shadow(card, blur=24.0, offset_y=6.0, alpha=26)
        return card

    @staticmethod
    def _make_field_label(text: str, buddy: QtWidgets.QWidget | None = None) -> QtWidgets.QLabel:
        label = QtWidgets.QLabel(text)
        label.setObjectName("fieldLabel")
        if buddy is not None:
            label.setBuddy(buddy)
        return label

    def _build_control_scroll(self) -> QtWidgets.QScrollArea:
        scroll = QtWidgets.QScrollArea()
        scroll.setObjectName("panelScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)

        rail = QtWidgets.QWidget()
        rail.setSizePolicy(QtWidgets.QSizePolicy.Policy.Preferred, QtWidgets.QSizePolicy.Policy.Expanding)
        rail_layout = QtWidgets.QVBoxLayout(rail)
        rail_layout.setContentsMargins(0, 0, 2, 0)
        rail_layout.setSpacing(7)

        # Card 1: Serial connection
        conn_card = self._make_card()
        conn_layout = QtWidgets.QVBoxLayout(conn_card)
        conn_layout.setContentsMargins(12, 8, 12, 9)
        conn_layout.setSpacing(6)

        conn_hdr = QtWidgets.QHBoxLayout()
        conn_title = QtWidgets.QLabel("Connection")
        conn_title.setObjectName("cardTitle")
        conn_baud = QtWidgets.QLabel("57600 baud")
        conn_baud.setObjectName("metaPill")
        conn_hdr.addWidget(conn_title)
        conn_hdr.addStretch(1)
        conn_hdr.addWidget(conn_baud)
        conn_layout.addLayout(conn_hdr)

        conn_row = QtWidgets.QHBoxLayout()
        conn_row.setSpacing(6)
        self.port_edit = QtWidgets.QLineEdit("COM4")
        self.port_edit.setPlaceholderText("COM port")
        self.port_edit.setAccessibleName("Motor serial COM port")
        self.port_edit.setToolTip("RS-232 serial port for the Quicksilver motor chain (57600 baud)")
        self.connect_btn = QtWidgets.QPushButton("Connect")
        self.connect_btn.setObjectName("accent")
        self.connect_btn.setAccessibleName("Connect to motor serial port")
        self.disconnect_btn = QtWidgets.QPushButton("Disconnect")
        self.disconnect_btn.setAccessibleName("Disconnect from motor serial port")
        conn_row.addWidget(self.port_edit, 1)
        conn_row.addWidget(self.connect_btn)
        conn_row.addWidget(self.disconnect_btn)
        conn_layout.addLayout(conn_row)
        rail_layout.addWidget(conn_card)

        # Card 2: Axis selection & direct move
        axis_card = self._make_card()
        axis_layout = QtWidgets.QVBoxLayout(axis_card)
        axis_layout.setContentsMargins(12, 8, 12, 9)
        axis_layout.setSpacing(6)

        axis_hdr = QtWidgets.QHBoxLayout()
        axis_title = QtWidgets.QLabel("Axis & Direct Move")
        axis_title.setObjectName("cardTitle")
        axis_title.setWordWrap(True)
        self._axis_addr_badge = QtWidgets.QLabel("@1")
        self._axis_addr_badge.setObjectName("metaPill")
        self._axis_addr_badge.setAccessibleName("Selected motor controller address")
        axis_hdr.addWidget(axis_title)
        axis_hdr.addStretch(1)
        axis_hdr.addWidget(self._axis_addr_badge)
        axis_layout.addLayout(axis_hdr)

        self.axis_combo = ContentComboBox()
        self.axis_combo.addItems(list(self.axes.keys()))
        self.axis_combo.setAccessibleName("Active motor axis")
        self.axis_combo.setToolTip("Select the motor axis for direct moves and live telemetry")

        self.pos_spin = QtWidgets.QSpinBox()
        self.pos_spin.setRange(-5_000_000, 5_000_000)
        self.pos_spin.setAccessibleName("Target position in encoder counts")
        self.pos_spin.setToolTip("Absolute target position (-5,000,000 to +5,000,000 counts)")

        self.speed_spin = QtWidgets.QSpinBox()
        self.speed_spin.setRange(50, 500_000_000)
        self.speed_spin.setValue(1200)
        self.speed_spin.setAccessibleName("Move velocity")

        self.move_btn = QtWidgets.QPushButton("Move Axis")
        self.move_btn.setObjectName("accent")
        self.move_btn.setAccessibleName("Move active axis to target position")

        form = QtWidgets.QFormLayout()
        form.setHorizontalSpacing(10)
        form.setVerticalSpacing(5)
        form.setFieldGrowthPolicy(QtWidgets.QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        form.setRowWrapPolicy(QtWidgets.QFormLayout.RowWrapPolicy.WrapLongRows)
        form.addRow(self._make_field_label("Active Axis", self.axis_combo), self.axis_combo)
        form.addRow(self._make_field_label("Target Position", self.pos_spin), self.pos_spin)
        form.addRow(self._make_field_label("Velocity", self.speed_spin), self.speed_spin)
        axis_layout.addLayout(form)
        axis_layout.addWidget(self.move_btn)
        rail_layout.addWidget(axis_card)

        # Card 3: Turning & Sample Changer
        stage_card = self._make_card()
        stage_layout = QtWidgets.QVBoxLayout(stage_card)
        stage_layout.setContentsMargins(12, 8, 12, 9)
        stage_layout.setSpacing(6)

        stage_title = QtWidgets.QLabel("Turning & Sample Changer")
        stage_title.setObjectName("cardTitle")
        stage_title.setWordWrap(True)
        stage_layout.addWidget(stage_title)

        turning_eyebrow = QtWidgets.QLabel("TURNING MOTOR (@2)")
        turning_eyebrow.setObjectName("sectionEyebrow")
        stage_layout.addWidget(turning_eyebrow)

        self.spin_rps = QtWidgets.QDoubleSpinBox()
        self.spin_rps.setRange(0.01, 20.0)
        self.spin_rps.setValue(1.0)
        self.spin_rps.setAccessibleName("Turning motor spin speed in revolutions per second")
        self.spin_btn = QtWidgets.QPushButton("Spin Turning Motor")
        self.spin_btn.setAccessibleName("Spin turning motor at configured speed")

        spin_form = QtWidgets.QFormLayout()
        spin_form.setHorizontalSpacing(10)
        spin_form.setVerticalSpacing(5)
        spin_form.setFieldGrowthPolicy(QtWidgets.QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        spin_form.addRow(self._make_field_label("Spin (rps)", self.spin_rps), self.spin_rps)
        stage_layout.addLayout(spin_form)
        stage_layout.addWidget(self.spin_btn)

        divider = QtWidgets.QFrame()
        divider.setObjectName("divider")
        divider.setFrameShape(QtWidgets.QFrame.Shape.HLine)
        stage_layout.addWidget(divider)

        changer_hdr = QtWidgets.QHBoxLayout()
        changer_eyebrow = QtWidgets.QLabel("SAMPLE CHANGER (@1)")
        changer_eyebrow.setObjectName("sectionEyebrow")
        changer_range = QtWidgets.QLabel("1.0–101.0")
        changer_range.setObjectName("hint")
        changer_hdr.addWidget(changer_eyebrow)
        changer_hdr.addStretch(1)
        changer_hdr.addWidget(changer_range)
        stage_layout.addLayout(changer_hdr)

        self.hole_spin = QtWidgets.QDoubleSpinBox()
        self.hole_spin.setRange(1.0, 101.0)
        self.hole_spin.setDecimals(1)
        self.hole_spin.setAccessibleName("Target changer hole number from 1.0 to 101.0")
        self.hole_spin.setToolTip("Target sample changer slot (1.0 to 101.0)")
        self.goto_hole_btn = QtWidgets.QPushButton("Changer Motor To Hole")
        self.goto_hole_btn.setAccessibleName("Move changer motor to target hole")
        self.read_hole_btn = QtWidgets.QPushButton("Read Changer Hole")
        self.read_hole_btn.setAccessibleName("Read current changer hole from encoder position")

        hole_form = QtWidgets.QFormLayout()
        hole_form.setHorizontalSpacing(10)
        hole_form.setVerticalSpacing(5)
        hole_form.setFieldGrowthPolicy(QtWidgets.QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        hole_form.addRow(self._make_field_label("Target Hole", self.hole_spin), self.hole_spin)
        stage_layout.addLayout(hole_form)

        stage_layout.addWidget(self.goto_hole_btn)
        stage_layout.addWidget(self.read_hole_btn)
        rail_layout.addWidget(stage_card)

        # Card 4: Homing & Sample Operations
        ops_card = self._make_card()
        ops_layout = QtWidgets.QVBoxLayout(ops_card)
        ops_layout.setContentsMargins(12, 8, 12, 9)
        ops_layout.setSpacing(6)

        ops_title = QtWidgets.QLabel("Homing & Sample Operations")
        ops_title.setObjectName("cardTitle")
        ops_title.setWordWrap(True)
        ops_layout.addWidget(ops_title)

        self.home_top_btn = QtWidgets.QPushButton("Home Z To Top")
        self.home_top_btn.setObjectName("secondaryTint")
        self.home_top_btn.setAccessibleName("Home Up/Down Z axis to top switch")
        self.home_center_btn = QtWidgets.QPushButton("Home XY To Center")
        self.home_center_btn.setObjectName("secondaryTint")
        self.home_center_btn.setAccessibleName("Home XY changer stage to center")
        self.corner_btn = QtWidgets.QPushButton("Move XY To Corner")
        self.corner_btn.setAccessibleName("Move XY changer stage to corner")
        self.pickup_btn = QtWidgets.QPushButton("Sample Pickup")
        self.pickup_btn.setAccessibleName("Execute Up/Down sample pickup sequence")
        self.dropoff_btn = QtWidgets.QPushButton("Sample Dropoff")
        self.dropoff_btn.setAccessibleName("Execute Up/Down sample dropoff sequence")
        ops_layout.addWidget(self.home_top_btn)
        ops_layout.addWidget(self.home_center_btn)
        ops_layout.addWidget(self.corner_btn)
        ops_layout.addWidget(self.pickup_btn)
        ops_layout.addWidget(self.dropoff_btn)
        rail_layout.addWidget(ops_card)

        rail_layout.addStretch(1)
        scroll.setWidget(rail)
        return scroll

    def _build_telemetry_panel(self) -> QtWidgets.QWidget:
        panel = QtWidgets.QWidget()
        r = QtWidgets.QVBoxLayout(panel)
        r.setContentsMargins(2, 0, 0, 0)
        r.setSpacing(8)

        # Top Hero Card: Live Telemetry Readouts & Trace Controls
        hero_card = self._make_card("liveHeroCard")
        hero_layout = QtWidgets.QVBoxLayout(hero_card)
        hero_layout.setContentsMargins(13, 8, 13, 9)
        hero_layout.setSpacing(7)

        telemetry_header = QtWidgets.QHBoxLayout()
        telemetry_header.setSpacing(8)
        legend = QtWidgets.QLabel("LIVE CONTROLLER FEEDBACK")
        legend.setObjectName("sectionEyebrow")
        legend.setWordWrap(True)
        self._live_axis_badge = QtWidgets.QLabel("Changer (X) · @1")
        self._live_axis_badge.setObjectName("metaPill")
        self._live_axis_badge.setAccessibleName("Active telemetry axis")
        telemetry_header.addWidget(legend)
        telemetry_header.addWidget(self._live_axis_badge)
        telemetry_header.addStretch(1)
        hero_layout.addLayout(telemetry_header)

        trace_controls = QtWidgets.QHBoxLayout()
        trace_controls.setSpacing(8)
        self.pause_plot = QtWidgets.QCheckBox("Pause traces")
        self.pause_plot.setAccessibleName("Pause live telemetry trace updates")
        window_lbl = QtWidgets.QLabel("Window:")
        window_lbl.setObjectName("hint")
        self.history_combo = ContentComboBox()
        self.history_combo.addItems(["30 s", "60 s", "120 s", "240 s"])
        self.history_combo.setCurrentText("60 s")
        self.history_combo.setAccessibleName("Trace history window duration")
        window_lbl.setBuddy(self.history_combo)
        self.clear_plot_btn = QtWidgets.QPushButton("Clear")
        self.clear_plot_btn.setAccessibleName("Clear live telemetry traces and readouts")
        trace_controls.addWidget(self.pause_plot)
        trace_controls.addStretch(1)
        trace_controls.addWidget(window_lbl)
        trace_controls.addWidget(self.history_combo)
        trace_controls.addWidget(self.clear_plot_btn)
        hero_layout.addLayout(trace_controls)

        values = QtWidgets.QGridLayout()
        values.setHorizontalSpacing(7)
        values.setVerticalSpacing(5)
        self._values_grid = values
        self.target_value = self._make_value("Input command --", primary=True, channel="target")
        self.target_value.setAccessibleName("Command input position readout")
        self.actual_value = self._make_value("Output actual --", primary=True, channel="actual")
        self.actual_value.setAccessibleName("Actual encoder feedback position readout")
        self.io_delta_value = self._make_value("Input/output delta --", primary=True, channel="delta")
        self.io_delta_value.setAccessibleName("Input to output position delta readout")
        self.error_value = self._make_value("Error --", primary=True, channel="error")
        self.error_value.setAccessibleName("Controller position error readout")
        self.velocity_value = self._make_value("Velocity1 --", channel="vel1")
        self.velocity_value.setAccessibleName("Velocity filter 1 readout")
        self.velocity2_value = self._make_value("Velocity2 --", channel="vel2")
        self.velocity2_value.setAccessibleName("Velocity filter 2 readout")
        self.torque_value = self._make_value("Torque -- (N/A)", channel="torque")
        self.torque_value.setAccessibleName("Actual torque feedback readout")
        self._value_grid_tiles = (
            self.target_value,
            self.actual_value,
            self.io_delta_value,
            self.error_value,
            self.velocity_value,
            self.velocity2_value,
            self.torque_value,
        )
        self._apply_value_grid_columns(self._values_per_row)
        hero_layout.addLayout(values)
        r.addWidget(hero_card)

        # Center Card: Live Telemetry Plots (no drop-shadow on live plot ancestor)
        plots_card = QtWidgets.QFrame()
        plots_card.setObjectName("card")
        plots_layout = QtWidgets.QVBoxLayout(plots_card)
        plots_layout.setContentsMargins(11, 7, 11, 8)
        plots_layout.setSpacing(5)

        plots_hdr = QtWidgets.QHBoxLayout()
        plots_title = QtWidgets.QLabel("Live Telemetry Traces")
        plots_title.setObjectName("cardTitle")
        plots_hint = QtWidgets.QLabel("Vertically time-aligned · Position, Error, Velocity, I/O Delta & Torque")
        plots_hint.setObjectName("hint")
        plots_hint.setWordWrap(True)
        plots_hdr.addWidget(plots_title)
        plots_hdr.addStretch(1)
        plots_hdr.addWidget(plots_hint)
        plots_layout.addLayout(plots_hdr)

        self._build_plots(plots_layout)
        r.addWidget(plots_card, 1)

        # Bottom Card: Activity Console
        console_card = self._make_card()
        console_layout = QtWidgets.QVBoxLayout(console_card)
        console_layout.setContentsMargins(11, 7, 11, 8)
        console_layout.setSpacing(4)

        console_hdr = QtWidgets.QHBoxLayout()
        console_title = QtWidgets.QLabel("Activity Console")
        console_title.setObjectName("cardTitle")
        console_hint = QtWidgets.QLabel("Connection, axis & motion events")
        console_hint.setObjectName("hint")
        console_hdr.addWidget(console_title)
        console_hdr.addStretch(1)
        console_hdr.addWidget(console_hint)
        console_layout.addLayout(console_hdr)

        self.console = QtWidgets.QPlainTextEdit()
        self.console.setObjectName("console")
        self.console.setReadOnly(True)
        self.console.setMaximumBlockCount(500)
        self.console.setMinimumHeight(60)
        self.console.setMaximumHeight(82)
        self.console.setPlaceholderText("Connection and motion events appear here.")
        console_palette = self.console.palette()
        console_palette.setColor(QtGui.QPalette.ColorRole.PlaceholderText, QtGui.QColor("#cbb89d"))
        self.console.setPalette(console_palette)
        self.console.setAccessibleName("Motor controller activity console")
        console_layout.addWidget(self.console)
        r.addWidget(console_card)
        return panel

    def _apply_value_grid_columns(self, columns: int) -> None:
        if not hasattr(self, "_values_grid") or not hasattr(self, "_value_grid_tiles"):
            return
        columns = max(1, min(int(columns), max(1, len(self._value_grid_tiles))))

        layout = self._values_grid
        previous_columns = getattr(self, "_values_per_row", None)
        if columns == previous_columns and layout.count() == len(self._value_grid_tiles):
            return
        self._values_per_row = columns
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                layout.removeWidget(widget)

        last_index = len(self._value_grid_tiles) - 1
        for index, widget in enumerate(self._value_grid_tiles):
            row = index // columns
            col = index % columns
            col_span = (
                2
                if index == last_index and columns in (2, 4) and col + 2 <= columns
                else 1
            )
            layout.addWidget(widget, row, col, 1, col_span)

    @staticmethod
    def _make_value(
        text: str,
        *,
        primary: bool = False,
        channel: str | None = None,
    ) -> QtWidgets.QLabel:
        label = QtWidgets.QLabel(text)
        label.setObjectName("valuePill")
        if primary:
            label.setProperty("prominence", "primary")
        if channel:
            label.setProperty("channel", channel)
        label.setWordWrap(True)
        label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        label.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Fixed)
        return label

    def _update_active_axis_badges(self, axis: MotorAxisConfig) -> None:
        self._axis_addr_badge.setText(f"@{axis.address}")
        self._live_axis_badge.setText(f"{self.axis_combo.currentText()} · @{axis.address}")

    @staticmethod
    def _read_sample_field(sample: object, field: str) -> object | None:
        if isinstance(sample, Mapping):
            if field in sample:
                return sample[field]
            field_key = field.lower()
            for key in sample:
                try:
                    if str(key).lower() == field_key:
                        return sample[key]  # type: ignore[index]
                except Exception:
                    continue
            return None

        if hasattr(sample, field):
            try:
                return getattr(sample, field)
            except Exception:
                return None
        return None

    @staticmethod
    def _coerce_float(value: object | None) -> float | None:
        if value is None:
            return None
        text = str(value).strip()
        if not text:
            return None
        text = text.replace(",", "")
        try:
            value_float = float(text)
        except (TypeError, ValueError):
            return None
        if value_float != value_float:
            return None
        return value_float

    @classmethod
    def _coerce_int(cls, value: object | None) -> int | None:
        number = cls._coerce_float(value)
        if number is None:
            return None
        return int(number)

    @staticmethod
    def _axis_token(value: object | None) -> str:
        text = ("" if value is None else str(value)).strip().lower()
        if not text:
            return ""
        return "".join(char for char in text if char.isalnum())

    def _extract_axis_token(self, sample: object) -> str:
        for field in self._AXIS_FIELD_ALIASES:
            axis_value = self._read_sample_field(sample, field)
            token = self._axis_token(axis_value)
            if token:
                return token
        return self._axis_token(self._selected_axis().name)

    def _axis_matches(self, sample: object) -> bool:
        return self._extract_axis_token(sample) == self._axis_token(self._selected_axis().name)

    @classmethod
    def _extract_timestamp(cls, sample: object) -> float | None:
        for field in cls._TIMESTAMP_FIELD_ALIASES:
            value = cls._coerce_float(cls._read_sample_field(sample, field))
            if value is not None:
                return value / 1000.0 if field == "time_ms" else value
        return None

    def _build_plots(self, layout: QtWidgets.QVBoxLayout) -> None:
        self._curves: dict[str, Any] = {}
        self._plots: list[Any] = []
        if pg is None:
            fallback = QtWidgets.QLabel("Live plotting requires pyqtgraph. Install the app requirements.")
            fallback.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
            fallback.setObjectName("valuePill")
            fallback.setWordWrap(True)
            fallback.setSizePolicy(
                QtWidgets.QSizePolicy.Policy.Ignored,
                QtWidgets.QSizePolicy.Policy.Expanding,
            )
            layout.addWidget(fallback, 1)
            return

        graph = pg.GraphicsLayoutWidget()
        graph.setBackground("#fffdf9")
        graph.ci.layout.setContentsMargins(6, 2, 10, 2)
        graph.ci.layout.setVerticalSpacing(2)
        # Five vertically aligned traces share one exact X-axis; 560 px keeps
        # each plot's vertical axis title legible without overlapping adjacent plots.
        graph.setMinimumHeight(560)

        position_plot = graph.addPlot(row=0, col=0)
        error_plot = graph.addPlot(row=1, col=0)
        velocity_plot = graph.addPlot(row=2, col=0)
        delta_plot = graph.addPlot(row=3, col=0)
        torque_plot = graph.addPlot(row=4, col=0)
        graph.ci.layout.setRowStretchFactor(0, 12)
        graph.ci.layout.setRowStretchFactor(1, 9)
        graph.ci.layout.setRowStretchFactor(2, 10)
        graph.ci.layout.setRowStretchFactor(3, 9)
        graph.ci.layout.setRowStretchFactor(4, 14)

        title_specs = (
            (position_plot, "Command input vs encoder output"),
            (error_plot, "Position error"),
            (velocity_plot, "Actual velocity filters"),
            (delta_plot, "Input-output delta"),
            (torque_plot, "Actual torque feedback"),
        )
        self._plots = [position_plot, error_plot, velocity_plot, delta_plot, torque_plot]
        axis_pen = pg.mkPen("#9a888c", width=1)
        text_pen = pg.mkPen(GLASS.ink)
        label_style = {"color": GLASS.ink, "font-size": "8pt"}
        for plot, heading in title_specs:
            plot.setTitle(heading, color=GLASS.maroon_dark, size="9pt")
            plot.showGrid(x=True, y=True, alpha=0.18)
            plot.setDownsampling(auto=True, mode="peak")
            plot.setClipToView(True)
            left_axis = plot.getAxis("left")
            left_axis.setPen(axis_pen)
            left_axis.setTextPen(text_pen)
            bottom_axis = plot.getAxis("bottom")
            bottom_axis.setPen(axis_pen)
            bottom_axis.setTextPen(text_pen)
        for plot in self._plots[:-1]:
            plot.hideAxis("bottom")
        torque_plot.setLabel("bottom", "Elapsed", units="s", **label_style)
        position_plot.setLabel("left", "Position", units="counts", **label_style)
        error_plot.setLabel("left", "Error", units="counts", **label_style)
        velocity_plot.setLabel("left", "Velocity", units="SAV", **label_style)
        delta_plot.setLabel("left", "Input-Output", units="counts", **label_style)
        torque_plot.setLabel("left", "Torque", units="controller", **label_style)
        error_plot.setXLink(position_plot)
        velocity_plot.setXLink(position_plot)
        delta_plot.setXLink(position_plot)
        torque_plot.setXLink(position_plot)

        for legend_plot, cols in ((position_plot, 2), (velocity_plot, 2), (delta_plot, 1)):
            legend = legend_plot.addLegend(
                offset=(6, 2),
                colCount=cols,
                horSpacing=16,
                verSpacing=-2,
                labelTextColor=GLASS.ink,
                labelTextSize="8pt",
            )
            legend.setBrush(pg.mkBrush(255, 253, 249, 225))
            legend.setPen(pg.mkPen(122, 2, 25, 36))
        self._curves["target"] = position_plot.plot(
            pen=pg.mkPen("#b45309", width=2), name="Target / input command"
        )
        self._curves["actual"] = position_plot.plot(
            pen=pg.mkPen("#7a0219", width=2), name="Actual / output feedback"
        )
        self._curves["error"] = error_plot.plot(pen=pg.mkPen("#d05f2d", width=2))
        self._curves["velocity_1"] = velocity_plot.plot(
            pen=pg.mkPen("#31566d", width=2), name="Filter 1"
        )
        self._curves["velocity_2"] = velocity_plot.plot(
            pen=pg.mkPen("#70a2b8", width=1.5), name="Filter 2"
        )
        self._curves["io_delta"] = delta_plot.plot(
            pen=pg.mkPen("#8f4ba8", width=2), name="Actual - Command"
        )
        self._curves["torque"] = torque_plot.plot(pen=pg.mkPen("#28755f", width=2))
        graph_scroll = QtWidgets.QScrollArea()
        graph_scroll.setObjectName("panelScroll")
        graph_scroll.setWidgetResizable(True)
        graph_scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        graph_scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        graph_scroll.setWidget(graph)

        plot_frame = QtWidgets.QFrame()
        plot_frame.setObjectName("plotContainer")
        plot_frame_layout = QtWidgets.QVBoxLayout(plot_frame)
        plot_frame_layout.setContentsMargins(4, 4, 4, 4)
        plot_frame_layout.addWidget(graph_scroll)
        layout.addWidget(plot_frame, 1)
        self._graph = graph
        self._graph_scroll = graph_scroll

    def _extract_torque(self, sample: object) -> float | None:
        for attr in self._TORQUE_FIELD_ALIASES:
            value = self._coerce_float(self._read_sample_field(sample, attr))
            if value is not None:
                return value
        return None

    @classmethod
    def _extract_signal_position(cls, sample: object, aliases: tuple[str, ...]) -> int | None:
        for alias in aliases:
            value = cls._coerce_int(cls._read_sample_field(sample, alias))
            if value is not None:
                return value
        return None

    def _selected_axis(self) -> MotorAxisConfig:
        return self.axes[self.axis_combo.currentText()]

    def _axis_changed(self, _name: str) -> None:
        axis = self._selected_axis()
        self._telemetry_thread.set_axis(axis)
        self._clear_traces()
        self._update_active_axis_badges(axis)
        self._log(f"Telemetry axis: {self.axis_combo.currentText()} (@{axis.address})")

    def _connect(self) -> None:
        port = self.port_edit.text().strip().upper()

        def connect():
            result = self._lifecycle.prepare_output()
            if not result.ok:
                return result
            if self._motors.bound and port != next(iter(self._motors.bound.values())).port:
                self._motors.disconnect(self.axes)
            self._motors.connect(port, self.axes, client=self.client)
            return SafeStateResult(True, "none", f"Connected to motor serial on {port}.")

        self._run_safety(connect, after=self._clear_traces)

    def _disconnect(self) -> None:
        def disconnect():
            result = self._lifecycle.disconnect(self.axes)
            if not result.ok:
                return result
            return SafeStateResult(True, "none", "Disconnected after verifying all motors stopped.")

        self._run_safety(disconnect, after=self._clear_traces)

    def _run_safety(self, operation, *, after=None) -> None:
        if self._safety_busy or self._command_is_running() or self._closeout.closing:
            return
        self._safety_busy = True
        self._set_motion_enabled(False)
        self._safety_banner.recover_button.setEnabled(False)
        self._telemetry_thread.stop_monitoring()
        self._after_safety = after

        def check():
            self._telemetry_thread.wait()
            return operation()

        self._safety_runner.start(check)

    @QtCore.Slot(object)
    def _safety_finished(self, result) -> None:
        self._safety_busy = False
        self._safety_ready = getattr(result, "kind", None) != "live"
        if not isinstance(result, Exception) and result.ok and self._after_safety is not None:
            self._after_safety()
        self._show_safety(result)
        self._resume_controls()

    def _show_safety(self, result):
        result = self._motors.status_for_display(result)
        self._safety_banner.show_status(result)
        self._log(result.message)

    def _resume_controls(self):
        if not self._closeout.closing:
            self._set_motion_enabled(self._safety_ready)
            self._safety_banner.recover_button.setEnabled(True)
            self._telemetry_thread.resume_monitoring()
            self._plot_timer.start()

    def _stop_workers(self):
        self._set_motion_enabled(False)
        self._safety_banner.recover_button.setEnabled(False)
        self._plot_timer.stop()
        self._telemetry_thread.stop_monitoring()
        if self._command_thread is not None:
            self._command_thread.cancel.set()
        return not (self._command_is_running() or self._telemetry_thread.isRunning() or self._safety_busy)

    @QtCore.Slot(str)
    def _close_cancelled(self, message):
        self._log(message)
        self._resume_controls()

    def _log(self, text: str) -> None:
        self.console.appendPlainText(text)
        self.status.setText(text)

    def _require_connection(self) -> bool:
        if self.client.is_connected:
            return True
        QtWidgets.QMessageBox.warning(
            self, "Not Connected", "Connect motor serial before issuing motor commands."
        )
        return False

    def _command_is_running(self) -> bool:
        return self._command_thread is not None

    @QtCore.Slot()
    def _resume_motion_telemetry(self):
        if self._command_is_running() and not self._closeout.closing:
            self._telemetry_thread.resume_monitoring()

    def _warn_busy(self) -> None:
        QtWidgets.QMessageBox.information(
            self, "Motor Busy", "Wait for the active motor operation to finish before starting another."
        )

    def _set_motion_enabled(self, enabled: bool) -> None:
        for button in (
            self.move_btn,
            self.spin_btn,
            self.goto_hole_btn,
            self.read_hole_btn,
            self.home_top_btn,
            self.home_center_btn,
            self.corner_btn,
            self.pickup_btn,
            self.dropoff_btn,
            self.connect_btn,
            self.disconnect_btn,
        ):
            button.setEnabled(enabled)

    def _run_command(
        self,
        label: str,
        operation: Callable[[], Any],
        formatter: Callable[[Any], str],
        *,
        action: str | None = None,
        axes: tuple[str, ...] = (),
        **parameters,
    ) -> None:
        if not self._safety_ready or self._safety_busy or self._closeout.closing:
            return
        if not self._require_connection():
            return
        if self._command_is_running():
            self._warn_busy()
            return
        self._set_motion_enabled(False)
        self._safety_banner.recover_button.setEnabled(False)
        self._telemetry_thread.stop_monitoring()
        self._log(f"{label} started")

        def run(cancel):
            self._telemetry_thread.wait()
            if cancel.is_set():
                raise HardwareError("Motor command cancelled.")
            if action is None:
                return operation()
            result = self._lifecycle.prepare_output()
            if not result.ok:
                return result
            self._motion_admitted.emit()
            return self._motors.run_motion(action, axes, operation, cancel, **parameters)

        self._command_label = label
        self._command_formatter = formatter
        thread = MotorCommandThread(run, self)
        thread.succeeded.connect(self._command_succeeded)
        thread.failed.connect(self._command_failed)
        thread.finished.connect(self._command_finished)
        self._command_thread = thread
        thread.start()

    @QtCore.Slot(object)
    def _command_succeeded(self, result) -> None:
        if isinstance(result, SafeStateResult):
            self._show_safety(result)
        elif not self._closeout.closing:
            self._safety_banner.show_status(describe_pending(self._motors.app_id, self._motors.store))
            self._log(self._command_formatter(result))

    @QtCore.Slot(str)
    def _command_failed(self, message: str) -> None:
        pending = describe_pending(self._motors.app_id, self._motors.store)
        self._safety_banner.show_status(pending)
        label = self._command_label
        self._log(f"{label} failed: {pending.message if pending.kind == 'foreign' else message}")

    @QtCore.Slot()
    def _command_finished(self) -> None:
        if self._command_thread is not None:
            self._command_thread.deleteLater()
            self._command_thread = None
        self._resume_controls()

    def _move(self) -> None:
        name = self.axis_combo.currentText()
        axis = self.axes[name]
        target = self.pos_spin.value()
        speed = self.speed_spin.value()
        self._run_command(
            f"{axis.name} move",
            lambda: self.client.move_motor(axis, target, speed, wait_for_stop=True),
            lambda result: self._format_move(axis.name, result),
            action="move_motor", axes=(name,), target=target, speed=speed,
        )

    @staticmethod
    def _format_move(label: str, result: MoveResult) -> str:
        return (
            f"{label}: target={result.target:,}, final={result.final_position:,}, "
            f"success={result.success}"
        )

    def _spin(self) -> None:
        rps = self.spin_rps.value()
        turning = self.axes["Turning"]
        self.axis_combo.setCurrentText("Turning")

        def spin():
            result = self.client.turning_motor_spin(turning, speed_rps=rps, duration_s=60.0)
            self.client.wait_for_motor_stop(turning, timeout_s=75.0)
            position = self.client.read_position(turning)
            if not result.success or abs(position - result.target) > 150:
                raise HardwareError("Turning motor stopped short of the requested target.")
            return MoveResult(result.target, position, True)

        self._run_command(
            "Turning spin",
            spin,
            lambda result: self._format_move("Turning spin complete", result),
            action="spin_turning", axes=("Turning",), speed_rps=rps, duration_s=60.0,
        )

    def _goto_hole(self) -> None:
        hole = self.hole_spin.value()
        axis = self.axes["Changer (X)"]
        self.axis_combo.setCurrentText("Changer (X)")
        self._run_command(
            f"Changer move to hole {hole:.2f}",
            lambda: self.client.changer_motor_to_hole(axis, hole, wait_for_stop=True),
            lambda result: self._format_move(f"Changer hole {hole:.2f}", result),
            action="go_to_hole", axes=("Changer (X)",), hole=hole,
        )

    def _read_hole(self) -> None:
        axis = self.axes["Changer (X)"]
        self.axis_combo.setCurrentText("Changer (X)")
        self._run_command(
            "Read changer hole",
            lambda: self.client.read_position(axis),
            lambda position: (
                f"Changer position {position:,} = hole "
                f"{convert_position_to_hole(position, slot_min=1, slot_max=101, one_step=-1000):.2f}"
            ),
        )

    def _home_to_top(self) -> None:
        axis = self.axes["Up/Down"]
        self.axis_combo.setCurrentText("Up/Down")
        self._run_command(
            "Home Z to top",
            lambda: self.client.home_to_top(axis),
            lambda result: self._format_move("Home Z", result),
            action="home_to_top", axes=("Up/Down",),
        )

    def _home_xy_center(self) -> None:
        self._run_command(
            "Home XY to center",
            lambda: self.client.home_xy_to_center(
                self.axes["Changer (X)"], self.axes["Changer (Y)"], self.axes["Up/Down"]
            ),
            lambda results: (
                f"Home XY: x={results[0].final_position:,}, y={results[1].final_position:,}, "
                f"success={results[0].success and results[1].success}"
            ),
            action="home_xy_center", axes=("Changer (X)", "Changer (Y)", "Up/Down"),
        )

    def _move_xy_corner(self) -> None:
        self._run_command(
            "Move XY to corner",
            lambda: self.client.move_xy_to_corner(
                self.axes["Changer (X)"], self.axes["Changer (Y)"], self.axes["Up/Down"]
            ),
            lambda results: (
                f"XY corner: x={results[0].final_position:,}, y={results[1].final_position:,}"
            ),
            action="move_xy_corner", axes=("Changer (X)", "Changer (Y)", "Up/Down"),
        )

    def _sample_pickup(self) -> None:
        axis = self.axes["Up/Down"]
        self.axis_combo.setCurrentText("Up/Down")
        self._run_command(
            "Sample pickup",
            lambda: self.client.sample_pickup(axis),
            lambda result: self._format_move("Sample pickup", result),
            action="sample_pickup", axes=("Up/Down",),
        )

    def _sample_dropoff(self) -> None:
        axis = self.axes["Up/Down"]
        self.axis_combo.setCurrentText("Up/Down")
        self._run_command(
            "Sample dropoff",
            lambda: self.client.sample_dropoff(axis, use_xy_table=True),
            lambda result: self._format_move("Sample dropoff", result),
            action="sample_dropoff", axes=("Up/Down",),
        )

    @QtCore.Slot(object)
    def _on_telemetry(self, sample: object) -> None:
        if not self._axis_matches(sample):
            return

        timestamp = self._extract_timestamp(sample)
        if timestamp is None:
            timestamp = time.monotonic()
        if timestamp is None:
            return

        self._sample_tick += 1

        target_position = self._extract_signal_position(sample, self._INPUT_SIGNAL_FIELD_ALIASES)
        actual_position = self._extract_signal_position(sample, self._OUTPUT_SIGNAL_FIELD_ALIASES)
        if target_position is None or actual_position is None:
            return

        self._last_sample = sample
        position_error = self._coerce_int(self._read_sample_field(sample, "position_error"))
        velocity_1 = self._coerce_int(self._read_sample_field(sample, "velocity_1"))
        velocity_2 = self._coerce_int(self._read_sample_field(sample, "velocity_2"))

        self.target_value.setText(f"Input command {target_position:,}")
        self.actual_value.setText(f"Output feedback {actual_position:,}")
        io_delta = int(actual_position - target_position)
        self.io_delta_value.setText(f"Input-output delta {io_delta:+,}")

        if position_error is None:
            self.error_value.setText("Error --")
            self._traces["error"].append(float("nan"))
        else:
            self.error_value.setText(f"Error {position_error:+,}")
            self._traces["error"].append(float(position_error))

        if velocity_1 is None:
            self.velocity_value.setText("Velocity1 --")
            self._traces["velocity_1"].append(float("nan"))
        else:
            self.velocity_value.setText(f"Velocity1 {velocity_1:+,} SAV")
            self._traces["velocity_1"].append(float(velocity_1))

        if velocity_2 is None:
            self.velocity2_value.setText("Velocity2 --")
            self._traces["velocity_2"].append(float("nan"))
        else:
            self.velocity2_value.setText(f"Velocity2 {velocity_2:+,} SAV")
            self._traces["velocity_2"].append(float(velocity_2))

        actual_torque = self._extract_torque(sample)
        if actual_torque is None:
            self.torque_value.setText("Torque -- (N/A)")
            self._traces["torque"].append(float("nan"))
        else:
            self._torque_seen = True
            self._traces["torque"].append(float(actual_torque))
            torque_percent = (float(actual_torque) / self._TORQUE_FULL_SCALE) * 100.0
            self.torque_value.setText(
                f"Torque {int(actual_torque):+,} ({torque_percent:+.1f}% FS)"
            )

        if self._trace_origin is None:
            self._trace_origin = timestamp
        elapsed = timestamp - self._trace_origin
        self._traces["time"].append(elapsed)
        self._traces["target"].append(float(target_position))
        self._traces["actual"].append(float(actual_position))
        self._traces["io_delta"].append(float(io_delta))
        if not self._command_is_running():
            self.status.setText(
                f"Live @{self._selected_axis().address} | {actual_position:,} counts"
            )

    @QtCore.Slot(str)
    def _on_poll_error(self, message: str) -> None:
        self._log(f"Telemetry read error: {message}")

    def _history_seconds(self) -> float:
        try:
            return float(self.history_combo.currentText().split()[0])
        except (ValueError, IndexError):
            return 60.0

    def _refresh_plots(self) -> None:
        if (
            pg is None
            or self.pause_plot.isChecked()
            or self._sample_tick == self._last_render_tick
            or not self._traces["time"]
        ):
            return
        self._last_render_tick = self._sample_tick
        history = self._history_seconds()
        latest = self._traces["time"][-1]
        cutoff = latest - history
        while self._traces["time"] and self._traces["time"][0] < cutoff:
            for trace in self._traces.values():
                trace.popleft()
        times = list(self._traces["time"])
        for name, curve in self._curves.items():
            trace = self._traces[name]
            if name == "torque" and not self._torque_seen:
                continue
            if not trace:
                curve.setData([], [])
                continue
            curve.setData(times[-len(trace) :], list(trace), skipFiniteCheck=True)
        if latest > history:
            self._plots[0].setXRange(latest - history, latest, padding=0.01)

    def _clear_traces(self) -> None:
        self._last_sample = None
        for trace in self._traces.values():
            trace.clear()
        self._trace_origin = None
        self._sample_tick = 0
        self._last_render_tick = 0
        self._torque_seen = False
        if pg is not None:
            for curve in self._curves.values():
                curve.setData([], [])

        self.target_value.setText("Input command --")
        self.actual_value.setText("Output actual --")
        self.error_value.setText("Error --")
        self.io_delta_value.setText("Input-output delta --")
        self.velocity_value.setText("Velocity1 --")
        self.velocity2_value.setText("Velocity2 --")
        self.torque_value.setText("Torque -- (N/A)")

    def showEvent(self, event: QtGui.QShowEvent) -> None:
        super().showEvent(event)
        if not self._startup_started:
            self._startup_started = True
            QtCore.QTimer.singleShot(0, lambda: self._run_safety(self._lifecycle.startup))
        QtCore.QTimer.singleShot(0, self._fit_to_screen)
        handle = self.windowHandle()
        if handle is not None and not getattr(self, "_screen_signal_connected", False):
            handle.screenChanged.connect(self._fit_to_screen)
            self._screen_signal_connected = True

    @QtCore.Slot()
    def _fit_to_screen(self, screen: QtGui.QScreen | None = None) -> None:
        active_screen = screen or self.screen() or QtWidgets.QApplication.primaryScreen()
        if active_screen is None:
            return
        available = active_screen.availableGeometry()
        fitted_w, fitted_h = workspace_window_size(available, (self.width(), self.height()))
        if self.isMaximized():
            self.showNormal()
        # The window may grow to the work area; only the startup size is fitted.
        self.setMaximumSize(available.width(), available.height())

        min_size = self.minimumSize()
        if min_size.isValid() and not min_size.isNull():
            self.setMinimumSize(min(min_size.width(), fitted_w), min(min_size.height(), fitted_h))

        # Stack the panels only when the screen is narrow; a short but wide
        # screen keeps them side by side so the traces keep their height.
        compact = available.width() < self._COMPACT_SPLIT_WIDTH
        if available.width() < self._NARROW_SPLIT_WIDTH:
            wanted_columns = self._VALUE_GRID_NARROW_COLUMNS
        elif compact:
            wanted_columns = self._VALUE_GRID_COMPACT_COLUMNS
        else:
            wanted_columns = self._VALUE_GRID_COLUMNS
        self._apply_value_grid_columns(wanted_columns)
        wanted_orientation = (
            QtCore.Qt.Orientation.Vertical if compact else QtCore.Qt.Orientation.Horizontal
        )
        if self._splitter.orientation() != wanted_orientation:
            self._splitter.setOrientation(wanted_orientation)

        if self._splitter.orientation() == QtCore.Qt.Orientation.Horizontal:
            left = max(
                self._SPLIT_LEFT_WIDTH_MIN,
                min(self._SPLIT_LEFT_WIDTH_MAX, fitted_w // 3),
            )
            self._splitter.setSizes([left, max(1, fitted_w - left)])
        else:
            top = max(
                self._SPLIT_LEFT_WIDTH_MIN,
                min(self._SPLIT_LEFT_WIDTH_MAX, fitted_h // 3),
            )
            self._splitter.setSizes([top, max(1, fitted_h - top)])

        self.resize(
            min(self.width(), fitted_w),
            min(self.height(), fitted_h),
        )
        self.centralWidget().layout().activate()
        frame = self.frameGeometry()
        frame.setSize(QtCore.QSize(
            min(frame.width(), fitted_w),
            min(frame.height(), fitted_h),
        ))
        if not available.intersects(frame):
            frame.moveCenter(available.center())
        else:
            x = max(
                available.left(),
                min(frame.left(), available.right() - frame.width() + 1),
            )
            y = max(
                available.top(),
                min(frame.top(), available.bottom() - frame.height() + 1),
            )
            frame.moveTopLeft(QtCore.QPoint(x, y))
        self.setGeometry(frame)

    def closeEvent(self, event: QtGui.QCloseEvent) -> None:
        self._closeout.handle_close(event)


def main() -> int:
    app = QtWidgets.QApplication(sys.argv)
    apply_window_bounds_guard(app)
    apply_glassmorphism_theme(app)
    set_app_icon(app, _ICON_NAME, _ASSETS_DIR)
    window = MainWindow()
    set_app_icon(window, _ICON_NAME, _ASSETS_DIR)
    window.show()
    return app.exec()
