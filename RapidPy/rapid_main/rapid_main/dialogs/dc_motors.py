from __future__ import annotations

from collections import deque
import math
import threading
import time
from collections.abc import Mapping

from PySide6 import QtCore, QtGui, QtWidgets

from rapid_main.diagnostic_services import (
    DCMotorBackend,
    build_backend_or_unavailable,
    build_dcmotor_backend,
)
from rapid_main.glass_theme import set_semantic_status
from rapidpy_common.hardware import MotorControllerConfig, MotorTelemetry
from rapidpy_common.widgets import ContentComboBox

try:
    from rapidpy_common.plots import pg
except ImportError:  # pragma: no cover - optional dependency path
    pg = None


class MotorCommandWorker(QtCore.QObject):
    succeeded = QtCore.Signal(str, object)
    failed = QtCore.Signal(str, str)
    settled = QtCore.Signal()

    def __init__(self, backend, label, action):
        super().__init__()
        self.backend, self.label, self.action = backend, label, action
        self._stop_event = threading.Event()

    def stop(self):
        self._stop_event.set()
        stop = getattr(self.backend, 'request_stop', None)
        if callable(stop):
            stop()

    @QtCore.Slot()
    def run(self):
        check = getattr(self.backend, 'set_cancel_check', None)
        try:
            if self._stop_event.is_set():
                raise InterruptedError('Command cancelled before initialization.')
            if callable(check):
                check(self._stop_event.is_set)
            result = self.action()
            if self._stop_event.is_set():
                raise InterruptedError('Command stopped; cleanup has settled.')
            self.succeeded.emit(self.label, result)
        except Exception as exc:
            self.failed.emit(self.label, str(exc))
        finally:
            if callable(check):
                check(None)
            self.settled.emit()


class TelemetryThread(QtCore.QThread):
    """Continuously sample one axis while the rest of the dialog stays responsive."""

    sample_ready = QtCore.Signal(object)
    poll_failed = QtCore.Signal(str)

    def __init__(self, backend: DCMotorBackend, parent: QtCore.QObject | None = None) -> None:
        super().__init__(parent)
        self._backend = backend
        self._axis: str | None = None
        self._axis_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._poll_interval_s = 0.10

    def set_axis(self, axis: str) -> None:
        with self._axis_lock:
            self._axis = axis

    def stop_monitoring(self) -> None:
        self._stop_event.set()

    def run(self) -> None:
        previous_error = ""
        while not self._stop_event.is_set():
            with self._axis_lock:
                axis = self._axis

            if (
                axis
                and hasattr(self._backend, "read_telemetry")
                and self._backend.is_connected()
            ):
                try:
                    sample = self._backend.read_telemetry(axis)  # type: ignore[attr-defined]
                    self.sample_ready.emit(sample)
                    previous_error = ""
                except Exception as exc:
                    message = str(exc)
                    if message != previous_error:
                        self.poll_failed.emit(message)
                        previous_error = message
            self._stop_event.wait(self._poll_interval_s)


class DCMotorDialog(QtWidgets.QDialog):
    """In-process DC motor control dialog used from rapid_main diagnostics."""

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
        "torque_raw_count",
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
        "motor_command",
        "setpoint_position",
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
    _VALUE_GRID_COLUMNS = 3
    _VALUE_GRID_COMPACT_COLUMNS = 2
    _VALUE_GRID_NARROW_COLUMNS = 1
    _COMPACT_SPLIT_WIDTH = 1250
    _COMPACT_SPLIT_HEIGHT = 700
    _NARROW_SPLIT_WIDTH = 560
    _LOG_EVERY_N_SAMPLES = 12
    _MIN_WINDOW_SIZE = (500, 500)
    _MOTOR_NAMES = {
        "Changer (X)": "X · tray left–right (Changer X)",
        "Changer (Y)": "Y · tray front–back (Changer Y)",
        "Up/Down": "Z · tube lift (Up/Down)",
        "Turning": "Turning · sample rotation (Turning)",
    }

    def __init__(
        self,
        parent: QtWidgets.QWidget | None = None,
        *,
        backend: DCMotorBackend | None = None,
        port: str = "COM3",
        baud: int = 9600,
        recovery_only: bool = False,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("glassDialog")
        self.setWindowTitle("DC Motor Control")
        self.setAccessibleName("QuickSilver DC motor diagnostics and control")
        self.setMinimumWidth(self._MIN_WINDOW_SIZE[0])
        self.setMinimumHeight(self._MIN_WINDOW_SIZE[1])
        self.resize(1414, 828)
        self.setWindowFlags(self.windowFlags() & ~QtCore.Qt.WindowContextHelpButtonHint)

        # Hardware mode fails closed: a missing adapter becomes a visible
        # "unavailable" backend, never a silent simulator.
        self._backend = backend or build_backend_or_unavailable(
            "DC motors",
            build_dcmotor_backend,
            port=port,
            baud=int(baud),
            nocomm=False,
        )
        availability_check = getattr(self._backend, "is_available", None)
        self._backend_available = (
            bool(availability_check()) if callable(availability_check) else True
        )
        self._recovery_only = recovery_only
        self._axes = self._discover_axes()
        wiring = getattr(self._backend, 'wiring_summary', '')
        self._fixed_wiring = isinstance(wiring, str) and bool(wiring)
        self._lift_counts_per_cm = abs(getattr(self._backend, "_lift_counts_per_cm", 0) or 961)
        self._chain_station = getattr(self._backend, 'use_xy_table', None) is False
        slots = getattr(self._backend, 'slot_range', None)
        self._station_slots = slots if isinstance(slots, tuple) else None
        self._connected = False
        self._default_port = port
        self._default_baud = baud
        self._torque_seen = False
        self._trace_origin: float | None = None
        self._sample_tick = 0
        self._last_render_tick = 0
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

        self._plot_timer = QtCore.QTimer(self)
        self._command_thread = None
        self._command_worker = None
        self._close_after_cleanup = False
        self._last_command_error = ''
        self._close_timer = QtCore.QTimer(self)
        self._close_timer.setSingleShot(True)
        self._close_timer.timeout.connect(self._resume_close)
        self._command_settle_timer = QtCore.QTimer(self)
        self._command_settle_timer.setSingleShot(True)
        self._command_settle_timer.timeout.connect(self._command_settled)
        self._plot_timer.setInterval(100)
        self._plot_timer.timeout.connect(self._refresh_plots)
        self._values_per_row = self._VALUE_GRID_COLUMNS
        self._build_ui()
        self._control_panel.widget().installEventFilter(self)
        self._update_panel_width()

        self._telemetry_thread = TelemetryThread(self._backend, self)
        self._telemetry_thread.sample_ready.connect(self._on_telemetry)
        self._telemetry_thread.poll_failed.connect(self._on_poll_error)
        self._telemetry_thread.finished.connect(self._resume_close)
        self._telemetry_thread.start()
        self._plot_timer.start()

        self._telemetry_thread.set_axis(self._selected_axis())

    def _discover_axes(self) -> tuple[str, ...]:
        try:
            axes = tuple(self._backend.available_axes())
        except Exception:
            return ()
        known = tuple(key for key in self._MOTOR_NAMES if key in axes)
        return known + tuple(key for key in axes if key not in self._MOTOR_NAMES)

    def _build_ui(self) -> None:
        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(10)

        header = QtWidgets.QVBoxLayout()
        title = QtWidgets.QLabel("QuickSilver Motor Control")
        title.setObjectName("dialogTitle")
        title.setAccessibleName("QuickSilver motor control")
        header.addWidget(title)
        summary = QtWidgets.QHBoxLayout()
        self._status = QtWidgets.QLabel()
        self._status.setWordWrap(True)
        self._status.setMaximumHeight(64)
        self._axis_summary = QtWidgets.QLabel()
        self._axis_summary.setWordWrap(True)
        self._axis_summary.setObjectName("valuePill")
        self._axis_summary.setAccessibleName("Monitored motor axis")
        summary.addWidget(self._status, 1)
        summary.addWidget(self._axis_summary, 1)
        header.addLayout(summary)
        root.addLayout(header)
        safety = QtWidgets.QHBoxLayout()
        self.stop_motion_btn = QtWidgets.QPushButton('Stop Active Motion')
        self.stop_motion_btn.setEnabled(False)
        self.stop_motion_btn.clicked.connect(self._stop_command)
        self.recover_stop_btn = QtWidgets.QPushButton('Recover: Verify Stopped')
        self.recover_stop_btn.clicked.connect(self._recover_stop)
        safety.addWidget(self.stop_motion_btn)
        safety.addWidget(self.recover_stop_btn)
        root.addLayout(safety)

        splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)
        splitter.setHandleWidth(6)
        self._control_panel = self._build_control_panel()
        self._telemetry_panel = self._build_telemetry_panel()
        splitter.addWidget(self._control_panel)
        splitter.addWidget(self._telemetry_panel)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        self._splitter = splitter
        self._workspace_stack = QtWidgets.QStackedWidget()
        self._compact_tabs = QtWidgets.QTabWidget()
        self._workspace_stack.addWidget(splitter)
        self._workspace_stack.addWidget(self._compact_tabs)
        root.addWidget(self._workspace_stack, 1)

        self.connect_btn.clicked.connect(self._connect)
        self.disconnect_btn.clicked.connect(self._disconnect)
        self.axis_combo.currentIndexChanged.connect(self._axis_changed)
        self.pos_spin.valueChanged.connect(self._update_depth)
        self.speed_spin.valueChanged.connect(self._remember_speed)
        self._show_speed()
        self.move_btn.clicked.connect(self._move_axis)
        self.spin_btn.clicked.connect(self._spin_turning)
        self.goto_hole_btn.clicked.connect(self._goto_hole)
        self.read_hole_btn.clicked.connect(self._read_hole)
        self.reference_chain_btn.clicked.connect(self._reference_chain_slot)
        self.home_top_btn.clicked.connect(self._home_to_top)
        self.home_xy_btn.clicked.connect(self._home_xy_to_center)
        self.corner_btn.clicked.connect(self._move_xy_to_corner)
        self.pickup_btn.clicked.connect(self._sample_pickup)
        self.dropoff_btn.clicked.connect(self._sample_dropoff)
        self.clear_plot_btn.clicked.connect(self._clear_traces)
        self._configure_accessibility()

    def _configure_accessibility(self) -> None:
        controls = (
            (self.stop_motion_btn, 'Stop active motor motion', 'Requests cancellation and waits for acknowledged stop and zero velocity readback.'),
            (self.recover_stop_btn, 'Recover motor stopped state', 'Verifies the original axes stopped in place; never homes or replays motion.'),
            (self.port_edit, "Motor controller serial port", "Serial port used only when Connect is pressed."),
            (self.baud_combo, "Motor controller baud rate", "Baud rate used only when Connect is pressed."),
            (self.connect_btn, "Connect all motors" if self._fixed_wiring else "Connect motor controller",
             "Opens the configured connections without moving a motor."),
            (self.disconnect_btn, "Disconnect motor controller", "Stops live telemetry and closes the motor-controller connection."),
            (self.axis_combo, "Active motor axis", "Choose the motor to move and monitor."),
            (self.pos_spin, "Target motor position", "Target position in counts for the selected motor."),
            (self.depth_label, "Lift target in millimetres below top", "Negative counts lower the tube."),
            (self.speed_spin, "Motor velocity", "Requested controller velocity for Move Axis."),
            (self.move_btn, self.move_btn.text(), "Moves physical hardware to the target when connected."),
            (self.spin_rps, "Turning motor rotations per second", "Requested turning speed."),
            (self.spin_btn, "Spin turning motor", "Moves physical turning hardware for the configured duration when connected."),
            (self.hole_spin, "Target sample changer hole", "Select a target from the displayed changer slot range."),
            (self.goto_hole_btn, "Move changer to target hole", "Moves physical changer hardware when connected."),
            (self.read_hole_btn, "Read current changer hole", "Reads changer encoder position without commanding motion."),
            (self.reference_chain_btn, "Set the physical chain reference", "Records the marked slot under the empty rod."),
            (self.home_top_btn, "Home Z to Top", "Raises the tube to the top when connected."),
            (self.home_xy_btn, "Home XY axes to center", "Homes physical XY hardware when connected."),
            (self.corner_btn, "Move XY axes to corner", "Moves physical XY hardware when connected."),
            (self.pickup_btn, "Run sample pickup", "Runs the connected vertical sample-pickup motion."),
            (self.dropoff_btn, "Run sample dropoff", "Runs the connected sample-dropoff motion."),
            (self.pause_plot, "Pause motor telemetry plots", "Pauses plot rendering without stopping telemetry acquisition."),
            (self.history_combo, "Motor telemetry history duration", "Selects the visible trace duration."),
            (self.clear_plot_btn, "Clear motor telemetry", "Clears current traces and live readouts."),
            (self._console, "Motor connection and motion event log", "Read-only diagnostic events; not proof of hardware acceptance by itself."),
        )
        for widget, name, description in controls:
            widget.setAccessibleName(name)
            widget.setAccessibleDescription(description)

        readouts = {
            self.target_value: "Motor input command",
            self.actual_value: "Motor output feedback",
            self.io_delta_value: "Motor input-output delta",
            self.error_value: "Motor position error",
            self.velocity_value: "Motor velocity filter one",
            self.velocity2_value: "Motor velocity filter two",
            self.torque_value: "Motor torque feedback",
        }
        for widget, name in readouts.items():
            widget.setAccessibleName(name)

    def showEvent(self, event: QtGui.QShowEvent) -> None:
        super().showEvent(event)
        QtCore.QTimer.singleShot(0, self._fit_to_screen)
        handle = self.windowHandle()
        if handle is not None and not getattr(self, "_screen_signal_connected", False):
            if handle.screen() is not None:
                handle.screen().availableGeometryChanged.connect(
                    lambda *_sig_args: self._fit_to_screen(),
                )
            handle.screenChanged.connect(self._fit_to_screen)
            self._screen_signal_connected = True

    def resizeEvent(self, event: QtGui.QResizeEvent) -> None:
        super().resizeEvent(event)
        if hasattr(self, '_workspace_stack') and not getattr(self, '_fitting_geometry', False):
            self._fitting_geometry = True
            try:
                self._fit_to_screen()
            finally:
                self._fitting_geometry = False

    @QtCore.Slot(object)
    def _fit_to_screen(self, screen: QtGui.QScreen | None = None) -> None:
        active_screen = screen or self.screen() or QtWidgets.QApplication.primaryScreen()
        if active_screen is None:
            return

        available = active_screen.availableGeometry()
        max_w = min(self.width(), max(1, available.width() - 32))
        max_h = min(self.height(), max(1, available.height() - 32))
        min_size = self.minimumSize()
        if min_size.isValid() and not min_size.isNull():
            self.setMinimumSize(min(min_size.width(), max_w), min(min_size.height(), max_h))
        compact = (
            max_w < self._COMPACT_SPLIT_WIDTH
            or max_h < self._COMPACT_SPLIT_HEIGHT
        )
        if max_w < self._NARROW_SPLIT_WIDTH:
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

        if compact and self._workspace_stack.currentWidget() != self._compact_tabs:
            self._compact_tabs.addTab(self._control_panel, 'Controls')
            self._compact_tabs.addTab(self._telemetry_panel, 'Feedback and Plots')
            self._workspace_stack.setCurrentWidget(self._compact_tabs)
        elif not compact and self._workspace_stack.currentWidget() != self._splitter:
            while self._compact_tabs.count():
                self._compact_tabs.removeTab(0)
            self._splitter.addWidget(self._control_panel)
            self._splitter.addWidget(self._telemetry_panel)
            self._control_panel.show()
            self._telemetry_panel.show()
            self._splitter.setStretchFactor(0, 0)
            self._splitter.setStretchFactor(1, 1)
            self._workspace_stack.setCurrentWidget(self._splitter)
            left = self._control_panel.minimumWidth()
            self._splitter.setSizes([left, max(1, max_w - left)])

        self.resize(
            min(self.width(), max_w),
            min(self.height(), max_h),
        )

        frame = self.frameGeometry()
        if frame.width() > available.width() or frame.height() > available.height():
            frame.moveCenter(available.center())
            self.move(frame.topLeft())
        else:
            new_x = max(available.left(), min(frame.left(), available.right() - frame.width() + 1))
            new_y = max(available.top(), min(frame.top(), available.bottom() - frame.height() + 1))
            frame.moveTopLeft(QtCore.QPoint(new_x, new_y))
            self.move(frame.topLeft())

    def eventFilter(self, watched, event) -> bool:
        if event.type() == QtCore.QEvent.Type.LayoutRequest and watched is self._control_panel.widget():
            self._update_panel_width()
        return super().eventFilter(watched, event)

    def _update_panel_width(self) -> None:
        panel = self._control_panel
        width = panel.widget().sizeHint().width()
        panel.setMinimumWidth(width + panel.verticalScrollBar().sizeHint().width())

    def _build_control_panel(self) -> QtWidgets.QScrollArea:
        scroll = QtWidgets.QScrollArea()
        scroll.setObjectName("panelScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)

        left = QtWidgets.QFrame()
        left.setObjectName("card")
        left.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Preferred,
            QtWidgets.QSizePolicy.Policy.Expanding,
        )
        l = QtWidgets.QVBoxLayout(left)
        l.setContentsMargins(8, 8, 8, 8)
        l.setSpacing(10)

        conn_card = self._build_section_card("Motor")
        conn_layout = conn_card.layout()
        if conn_layout is None:
            return scroll

        motion_card = self._build_section_card("Turning and Changer")
        motion_layout = motion_card.layout()
        if motion_layout is None:
            return scroll

        sample_card = self._build_section_card("Sample Transport")
        sample_layout = sample_card.layout()
        if sample_layout is None:
            return scroll

        self.port_edit = QtWidgets.QLineEdit(self._default_port, conn_card)
        self.baud_combo = ContentComboBox(conn_card)
        self.baud_combo.addItems(["9600", "19200", "38400", "57600", "115200"])
        self.baud_combo.setCurrentText(str(self._default_baud))
        if self._fixed_wiring:
            self.port_edit.hide()
            self.baud_combo.hide()
        else:
            serial_row = QtWidgets.QHBoxLayout()
            conn_layout.addLayout(serial_row)
            serial_row.addWidget(QtWidgets.QLabel("Serial port"))
            serial_row.addWidget(self.port_edit, 1)
            serial_row.addWidget(QtWidgets.QLabel("Baud"))
            serial_row.addWidget(self.baud_combo)

        conn_row = QtWidgets.QHBoxLayout()
        self.connect_btn = QtWidgets.QPushButton("Connect all motors" if self._fixed_wiring else "Connect")
        self.connect_btn.setObjectName("accent")
        self.disconnect_btn = QtWidgets.QPushButton("Disconnect")
        conn_row.addWidget(self.connect_btn)
        conn_row.addWidget(self.disconnect_btn)
        conn_layout.addLayout(conn_row)

        self.axis_combo = ContentComboBox()
        self._populate_axes()
        conn_layout.addWidget(self.axis_combo)
        self.home_top_btn = QtWidgets.QPushButton("Home Z to Top")
        conn_layout.addWidget(self.home_top_btn)
        self.pos_spin = QtWidgets.QSpinBox()
        self.pos_spin.setRange(-5_000_000, 5_000_000)
        self.depth_label = QtWidgets.QLabel()
        target = QtWidgets.QHBoxLayout()
        target.addWidget(self.pos_spin, 1)
        target.addWidget(self.depth_label)
        # Speeds are shown in cm/s, counts/s or rotations/s and sent as the drive's raw velocity.
        self.speed_spin = QtWidgets.QDoubleSpinBox()
        self.speed_note = QtWidgets.QLabel()
        self.speed_note.setWordWrap(True)
        self._speeds = {}
        self.move_btn = QtWidgets.QPushButton("Move Axis")
        self.move_btn.setObjectName("accent")

        form = QtWidgets.QFormLayout()
        form.setFieldGrowthPolicy(QtWidgets.QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        form.addRow("Target (counts)", target)
        form.addRow("Speed", self.speed_spin)
        form.addRow("", self.speed_note)
        conn_layout.addLayout(form)
        conn_layout.addWidget(self.move_btn)

        self.spin_rps = QtWidgets.QDoubleSpinBox()
        self.spin_rps.setRange(0.01, 20.0)
        self.spin_rps.setValue(1.0)
        self.spin_btn = QtWidgets.QPushButton("Spin Turning Motor")
        spin_form = QtWidgets.QFormLayout()
        spin_form.addRow("Spin (rps)", self.spin_rps)
        spin_form.addRow(self.spin_btn)
        motion_layout.addLayout(spin_form)

        self.hole_spin = QtWidgets.QDoubleSpinBox()
        self.hole_spin.setRange(*(self._station_slots or (1, 101)))
        self.hole_spin.setDecimals(0 if self._station_slots else 1)
        self.goto_hole_btn = QtWidgets.QPushButton("Move Changer to Hole")
        self.read_hole_btn = QtWidgets.QPushButton("Read Changer Hole")
        self.reference_chain_btn = QtWidgets.QPushButton('Set Chain Reference')
        self.reference_chain_btn.setVisible(self._chain_station)
        hole_form = QtWidgets.QFormLayout()
        hole_form.addRow("Target Hole", self.hole_spin)
        hole_form.addRow(self.goto_hole_btn)
        hole_form.addRow(self.read_hole_btn)
        hole_form.addRow(self.reference_chain_btn)
        motion_layout.addLayout(hole_form)

        self.home_xy_btn = QtWidgets.QPushButton("Home XY to Center")
        self.corner_btn = QtWidgets.QPushButton("Move XY to Corner")
        self.home_xy_btn.setVisible(not self._chain_station)
        self.corner_btn.setVisible(not self._chain_station)
        self.pickup_btn = QtWidgets.QPushButton("Sample Pickup")
        self.dropoff_btn = QtWidgets.QPushButton("Sample Dropoff")

        ops = QtWidgets.QGridLayout()
        ops.addWidget(self.home_xy_btn, 0, 0)
        ops.addWidget(self.corner_btn, 0, 1)
        ops.addWidget(self.pickup_btn, 1, 0)
        ops.addWidget(self.dropoff_btn, 1, 1)
        sample_layout.addLayout(ops)
        l.addWidget(conn_card)
        l.addWidget(motion_card)
        l.addWidget(sample_card)
        l.addStretch(1)

        scroll.setWidget(left)
        return scroll

    def _build_telemetry_panel(self) -> QtWidgets.QScrollArea:
        panel = QtWidgets.QFrame()
        panel.setObjectName("card")
        panel.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Expanding,
            QtWidgets.QSizePolicy.Policy.Expanding,
        )
        r = QtWidgets.QVBoxLayout(panel)
        r.setContentsMargins(16, 16, 16, 16)
        r.setSpacing(10)

        self._feedback_title = QtWidgets.QLabel()
        self._feedback_title.setObjectName("dialogTitle")
        self._feedback_title.setWordWrap(True)
        r.addWidget(self._feedback_title)

        trace_controls = QtWidgets.QHBoxLayout()
        trace_controls.addStretch(1)
        self.pause_plot = QtWidgets.QCheckBox("Pause traces")
        self.history_combo = ContentComboBox()
        self.history_combo.addItems(["30 s", "60 s", "120 s", "240 s"])
        self.history_combo.setCurrentText("60 s")
        self.clear_plot_btn = QtWidgets.QPushButton("Clear")
        trace_controls.addWidget(self.pause_plot)
        trace_controls.addWidget(self.history_combo)
        trace_controls.addWidget(self.clear_plot_btn)
        r.addLayout(trace_controls)

        values = QtWidgets.QGridLayout()
        values.setHorizontalSpacing(8)
        values.setVerticalSpacing(8)
        self._values_grid = values
        self.target_value = self._make_value("Input command --")
        self.actual_value = self._make_value("Output actual --")
        self.io_delta_value = self._make_value("Input-output delta --")
        self.error_value = self._make_value("Error --")
        self.velocity_value = self._make_value("Velocity1 --")
        self.velocity2_value = self._make_value("Velocity2 --")
        self.torque_value = self._make_value("Torque -- (N/A)")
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
        r.addLayout(values)

        self._build_plots(r)

        self._console = QtWidgets.QPlainTextEdit()
        self._console.setObjectName("console")
        self._console.setReadOnly(True)
        self._console.setMaximumBlockCount(300)
        self._console.setMaximumHeight(125)
        self._console.setPlaceholderText("Connection, telemetry, and motion events")
        r.addWidget(self._console)

        self._refresh_connection_state()
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        scroll.setWidget(panel)
        return scroll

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

        for index, widget in enumerate(self._value_grid_tiles):
            layout.addWidget(widget, index // columns, index % columns)

        self._values_grid = layout

    def _build_section_card(self, title: str) -> QtWidgets.QGroupBox:
        card = QtWidgets.QGroupBox(title)
        card.setObjectName("card")
        layout = QtWidgets.QVBoxLayout(card)
        layout.setContentsMargins(10, 5, 10, 5)
        layout.setSpacing(6)
        return card

    @staticmethod
    def _make_value(text: str) -> QtWidgets.QLabel:
        label = QtWidgets.QLabel(text)
        label.setObjectName("valuePill")
        label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        label.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Expanding,
            QtWidgets.QSizePolicy.Policy.Fixed,
        )
        return label

    def _build_plots(self, layout: QtWidgets.QVBoxLayout) -> None:
        self._curves: dict[str, object] = {}
        self._plots: list[object] = []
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
        graph.setBackground("#fffdf8")
        graph.setMinimumHeight(650)

        position_plot = graph.addPlot(row=0, col=0, title="Input command vs output feedback")
        error_plot = graph.addPlot(row=1, col=0, title="Position error")
        velocity_plot = graph.addPlot(row=2, col=0, title="Velocity filters")
        delta_plot = graph.addPlot(row=3, col=0, title="Input-output residual")
        torque_plot = graph.addPlot(row=4, col=0, title="Torque feedback")
        self._plots = [position_plot, error_plot, velocity_plot, delta_plot, torque_plot]
        for plot in self._plots:
            plot.showGrid(x=True, y=True, alpha=0.16)
            plot.setDownsampling(auto=True, mode="peak")
            plot.setClipToView(True)
            plot.getAxis("left").setTextPen("#61534d")
            plot.getAxis("bottom").setTextPen("#61534d")
        for plot in self._plots[:-1]:
            plot.hideAxis("bottom")
        torque_plot.setLabel("bottom", "Elapsed", units="s")
        position_plot.setLabel("left", "Position", units="counts")
        error_plot.setLabel("left", "Error", units="counts")
        velocity_plot.setLabel("left", "Velocity", units="SAV")
        delta_plot.setLabel("left", "Input-Output", units="counts")
        torque_plot.setLabel("left", "Torque", units="controller")
        error_plot.setXLink(position_plot)
        velocity_plot.setXLink(position_plot)
        delta_plot.setXLink(position_plot)
        torque_plot.setXLink(position_plot)

        position_plot.addLegend(offset=(8, 8))
        velocity_plot.addLegend(offset=(8, 8))
        delta_plot.addLegend(offset=(8, 8))
        self._curves["target"] = position_plot.plot(
            pen=pg.mkPen("#d69f00", width=2),
            name="Target / input command",
        )
        self._curves["actual"] = position_plot.plot(
            pen=pg.mkPen("#7a0219", width=2),
            name="Actual / output feedback",
        )
        self._curves["error"] = error_plot.plot(pen=pg.mkPen("#d05f2d", width=2))
        self._curves["velocity_1"] = velocity_plot.plot(
            pen=pg.mkPen("#31566d", width=2),
            name="Filter 1",
        )
        self._curves["velocity_2"] = velocity_plot.plot(
            pen=pg.mkPen("#70a2b8", width=1),
            name="Filter 2",
        )
        self._curves["io_delta"] = delta_plot.plot(
            pen=pg.mkPen("#8f4ba8", width=2),
            name="Actual - Command",
        )
        self._curves["torque"] = torque_plot.plot(pen=pg.mkPen("#28755f", width=2))
        layout.addWidget(graph, 1)
        self._graph = graph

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
        if math.isnan(value_float):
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
        return self._axis_token(self._selected_axis())

    def _axis_matches(self, sample: object) -> bool:
        return self._extract_axis_token(sample) == self._axis_token(self._selected_axis())

    @classmethod
    def _extract_timestamp(cls, sample: object) -> float | None:
        for field in cls._TIMESTAMP_FIELD_ALIASES:
            value = cls._coerce_float(cls._read_sample_field(sample, field))
            if value is not None:
                return value / 1000.0 if field == "time_ms" else value
        return None

    def _extract_torque(self, sample: object) -> float | None:
        for field in self._TORQUE_FIELD_ALIASES:
            value = self._coerce_float(self._read_sample_field(sample, field))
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

    def _annotate_status(self, text: str) -> str:
        status = text.strip()
        if self._backend.simulated and "sim" not in status.lower():
            status = f"{status} (simulated)"
        return status

    def _set_status(self, text: str, level: str | None = None) -> None:
        annotated = self._annotate_status(text)
        normalized = annotated.lower()
        if level is None:
            if not self._backend_available:
                level = "unavailable"
            elif self._backend.simulated:
                level = "simulated"
            elif "error" in normalized or "failed" in normalized:
                level = "error"
            elif self._connected and self._backend.is_connected():
                level = "ready"
            else:
                level = "neutral"
        set_semantic_status(
            self._status,
            annotated,
            level,
            accessible_name="DC motor connection status",
        )

    def _selected_axis(self) -> str:
        return self.axis_combo.currentData() or ""

    def _select_axis(self, axis: str) -> None:
        index = self.axis_combo.findData(axis)
        if index >= 0:
            self.axis_combo.setCurrentIndex(index)

    def _populate_axes(self) -> None:
        selected = self._selected_axis()
        with QtCore.QSignalBlocker(self.axis_combo):
            self.axis_combo.clear()
            for index, axis in enumerate(self._axes):
                self.axis_combo.addItem(self._MOTOR_NAMES.get(axis, axis), axis)
                if self._fixed_wiring:
                    motor = self._backend._axes[axis]
                    wiring = f"{motor.port}, address {motor.address}"
                    self.axis_combo.setItemData(index, wiring, QtCore.Qt.ItemDataRole.ToolTipRole)
            self._select_axis(selected)

    def _axis_changed(self) -> None:
        self._show_speed()
        self._telemetry_thread.set_axis(self._selected_axis())
        self._clear_traces()
        self._console.appendPlainText(f"Selected {self.axis_combo.currentText()}")
        self._refresh_axis_summary()

    def _beside_stopped_queue(self):
        try:
            return getattr(self._backend, 'can_control_stopped_queue', False) is True
        except Exception:  # an unreadable safety file is reported by the command itself
            return False

    def _start_command(self, label, action, *, requires_connected=True, recovery=False):
        if self._recovery_only and not recovery:
            self._log('Only stopped-state recovery is available while calibration is blocked.')
            return
        if self._close_after_cleanup or self._command_thread is not None:
            self._log('Wait for the active motor command to settle.')
            return
        if requires_connected and not self._connected_required():
            return
        worker = MotorCommandWorker(self._backend, label, action)
        thread = QtCore.QThread(self)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.succeeded.connect(self._command_succeeded)
        worker.failed.connect(self._command_failed)
        worker.settled.connect(worker.deleteLater)
        worker.settled.connect(thread.quit)
        thread.finished.connect(self._command_settled)
        self._command_worker, self._command_thread = worker, thread
        self._log(label + ' running; Stop remains available.')
        self._refresh_connection_state()
        thread.start()

    def _stop_command(self):
        if self._command_worker is not None:
            self._command_worker.stop()
        elif getattr(self._backend, 'operation_active', False) is True:
            self._backend.request_stop()

    def _recover_stop(self):
        action = getattr(self._backend, 'recover_stop', None)
        if not callable(action):
            self._log('No-comm diagnostics have no physical stop recovery.')
            return
        self._start_command('Stop all motors' if self._beside_stopped_queue() else 'Verify stopped recovery',
                            action, recovery=True)

    def _command_succeeded(self, label, result):
        self._last_command_error = ''
        self._connected = bool(self._backend.is_connected())
        if label == 'Connect':
            self._axes = self._discover_axes()
            self._populate_axes()
            self._axis_changed()
        self._log(label + ' finished after cleanup' + (': ' + str(result) if result is not None else '.'))

    def _command_failed(self, label, message):
        self._last_command_error = message
        self._connected = bool(self._backend.is_connected())
        self._log(label + ' failed or stopped: ' + message)
        self._set_status(message, 'error')

    @QtCore.Slot()
    def _command_settled(self):
        if self._command_thread is not None and self._command_thread.isRunning():
            self._command_settle_timer.start(10)
            return
        self._command_settle_timer.stop()
        if self._command_thread is not None:
            self._command_thread.deleteLater()
        self._command_thread = None
        self._command_worker = None
        self._refresh_connection_state()
        self._resume_close()

    @QtCore.Slot()
    def _resume_close(self):
        if self._close_after_cleanup:
            if (self._command_thread is not None
                    or self._telemetry_thread.isRunning() or getattr(self._backend, 'operation_active', False) is True):
                self._close_timer.start(100)
            else:
                self.close()

    def _connect(self) -> None:
        if (self._recovery_only and getattr(self._backend, 'can_recover_pending', False) is not True
                and not self._beside_stopped_queue()):
            self._log('The stopped-state recovery has already settled.')
            return
        if self._fixed_wiring:
            port, baud = self._default_port, self._backend._station_baud
        else:
            port, baud = self.port_edit.text().strip(), int(self.baud_combo.currentText())
        self._start_command('Connect', lambda: self._backend.connect(port, baud), requires_connected=False, recovery=True)

    def _disconnect(self) -> None:
        if self._close_after_cleanup:
            if self._backend.is_connected():
                self._backend.disconnect()
            self._connected = False
            return
        self._start_command('Disconnect', self._backend.disconnect, requires_connected=False, recovery=True)

    def _log(self, text: str) -> None:
        self._console.appendPlainText(text)
        self._set_status(text)

    def _connected_required(self) -> bool:
        if not self._connected or not self._backend.is_connected():
            self._log("Not connected to motor controller.")
            return False
        return True

    def _refresh_connection_state(self) -> None:
        self.connect_btn.setEnabled(self._backend_available and not self._connected)
        self.disconnect_btn.setEnabled(self._connected)
        edit_serial = self._backend_available and not self._connected and not self._fixed_wiring
        self.port_edit.setEnabled(edit_serial)
        self.baud_combo.setEnabled(edit_serial)
        self.axis_combo.setEnabled(bool(self._axes))
        self.move_btn.setEnabled(self._connected and bool(self._selected_axis()))
        self.spin_btn.setEnabled(self._connected and "Turning" in self._axes)
        self.home_top_btn.setEnabled(self._connected and "Up/Down" in self._axes)
        slot_ok = self._connected and getattr(self._backend, 'can_address_slots', True) is True
        for widget in (self.goto_hole_btn, self.read_hole_btn, self.pickup_btn, self.dropoff_btn):
            widget.setEnabled(slot_ok)
        xy_controls = self._connected and not self._chain_station and (not self._fixed_wiring or self._station_slots is not None)
        self.home_xy_btn.setEnabled(xy_controls)
        self.corner_btn.setEnabled(xy_controls and slot_ok)
        self.reference_chain_btn.setEnabled(self._connected and self._chain_station and self._station_slots is not None)
        if not self._backend_available:
            self._set_status(self._backend.status(), "unavailable")
        elif self._connected and self._backend.is_connected():
            status = self._backend.status()
            if self._fixed_wiring:
                wiring = f"Connected to {self._backend.wiring_summary}"
                if status.startswith(wiring):
                    detail = status.removeprefix(wiring).removeprefix(f":{self._backend._station_baud}")
                    status = "Connected to all motors" + detail
            self._set_status(status)
        else:
            self._set_status("Disconnected")
        active = getattr(self._backend, 'operation_active', False) is True
        recovery_required = getattr(self._backend, 'can_recover_pending', False) is True
        busy = self._command_thread is not None or self._close_after_cleanup or active
        if busy:
            for widget in (self.connect_btn, self.disconnect_btn, self.port_edit, self.baud_combo,
                           self.axis_combo, self.move_btn, self.spin_btn, self.goto_hole_btn,
                           self.read_hole_btn, self.home_top_btn, self.home_xy_btn, self.corner_btn,
                           self.pickup_btn, self.dropoff_btn, self.reference_chain_btn):
                widget.setEnabled(False)
        if recovery_required or self._recovery_only:
            for widget in (self.move_btn, self.spin_btn, self.goto_hole_btn, self.home_top_btn,
                           self.home_xy_btn, self.corner_btn, self.pickup_btn, self.dropoff_btn, self.reference_chain_btn):
                widget.setEnabled(False)
        if self._recovery_only:
            self.connect_btn.setEnabled(self.connect_btn.isEnabled() and recovery_required)
            self.read_hole_btn.setEnabled(False)
        stopped_queue = self._beside_stopped_queue()
        self.recover_stop_btn.setText('Stop All Motors' if stopped_queue else 'Recover: Verify Stopped')
        if stopped_queue:
            for widget in (self.move_btn, self.spin_btn, self.goto_hole_btn, self.home_xy_btn, self.corner_btn,
                           self.pickup_btn, self.dropoff_btn, self.reference_chain_btn):
                widget.setEnabled(False)
            self.connect_btn.setEnabled(self._backend_available and not self._connected and not busy)
            self.home_top_btn.setEnabled(self._connected and not busy and 'Up/Down' in self._axes)
            if not busy:
                self._set_status('A stopped run is still open. Stop All Motors and Home Z to Top work now. '
                                 'The other moves return after Diagnostics > Shut Down Interrupted Queue.')
        self.stop_motion_btn.setEnabled(self._command_thread is not None or active)
        self.recover_stop_btn.setEnabled(self._connected and not busy)
        if self._last_command_error:
            self._set_status(self._last_command_error, 'error')
        elif recovery_required:
            self._set_status(self._backend.status(), 'error')
        self._refresh_axis_summary()

    def _refresh_axis_summary(self) -> None:
        name = self.axis_combo.currentText()
        self.axis_combo.setToolTip(self.axis_combo.currentData(QtCore.Qt.ItemDataRole.ToolTipRole) or "")
        self._axis_summary.setText(name or "No motor available")
        self._axis_summary.setAccessibleDescription(self._axis_summary.text())
        self._feedback_title.setText(f"Live feedback · {name}" if name else "Live feedback")
        self.move_btn.setText(f"Move {name}" if name else "Move Axis")
        self.move_btn.setAccessibleName(self.move_btn.text())
        lift = self._selected_axis() == "Up/Down"
        self.home_top_btn.setVisible(lift or self._beside_stopped_queue())
        self.depth_label.setVisible(lift)
        self._update_depth()

    def _update_depth(self) -> None:
        if self._selected_axis() == "Up/Down":
            depth = -self.pos_spin.value() * 10 / self._lift_counts_per_cm
            self.depth_label.setText(f"{depth:.2f} mm below top")

    def _motor_config(self):
        client = getattr(self._backend, '_client', None)
        config = getattr(client, 'config', None) or getattr(self._backend, '_controller', None)
        return config if isinstance(config, MotorControllerConfig) else MotorControllerConfig()

    def _speed_scale(self, axis):
        """Unit, raw velocity per unit, decimals, VB6 default and maximum in units."""
        config = self._motor_config()
        rotation, one_rps = abs(config.turning_motor_full_rotation), abs(config.turning_motor_1rps)
        per_count = one_rps / rotation if rotation and one_rps else 2000.  # raw velocity per count/s
        if axis == 'Turning':
            return 'rotations/s', one_rps or 1, 2, config.turner_speed, max(config.turner_speed, 20 * one_rps)
        if axis == 'Up/Down':
            return ('cm/s', per_count * self._lift_counts_per_cm, 1, config.lift_speed_slow,
                    max(config.lift_speed_slow, config.lift_speed_fast))
        return 'counts/s', per_count, 0, config.changer_speed, config.changer_speed

    def _show_speed(self) -> None:
        axis = self._selected_axis()
        unit, scale, decimals, default, maximum = self._speed_scale(axis)
        with QtCore.QSignalBlocker(self.speed_spin):
            self.speed_spin.setDecimals(decimals)
            self.speed_spin.setSuffix(' ' + unit)
            self.speed_spin.setRange(10 ** -decimals, maximum / scale)
            self.speed_spin.setValue(self._speeds.get(axis, default) / scale)
        self.speed_note.setText(f'VB6 speed {default / scale:,.{decimals}f} {unit}, '
                                f'up to {maximum / scale:,.{decimals}f}.')

    def _remember_speed(self, value) -> None:
        # Kept as the drive's own value, so an untouched speed is exactly VB6's.
        axis = self._selected_axis()
        self._speeds[axis] = round(value * self._speed_scale(axis)[1])

    def _raw_speed(self) -> int:
        axis = self._selected_axis()
        _unit, _scale, _decimals, default, maximum = self._speed_scale(axis)
        return max(1, min(int(maximum), int(self._speeds.get(axis, default))))

    def _move_axis(self) -> None:
        axis, target, speed = self._selected_axis(), self.pos_spin.value(), self._raw_speed()
        self._start_command(self.move_btn.text(), lambda: self._backend.move_motor(
            axis, target=target, speed=speed, wait_for_stop=True))

    def _spin_turning(self) -> None:
        self._select_axis('Turning')
        rps = self.spin_rps.value()
        self._start_command('Turning spin', lambda: self._backend.spin_turning(speed_rps=rps, duration_s=60.))

    def _goto_hole(self) -> None:
        hole = self.hole_spin.value()
        self._select_axis('Changer (X)')
        self._start_command('Go to changer hole', lambda: self._backend.goto_hole(hole=hole))

    def _read_hole(self) -> None:
        self._select_axis('Changer (X)')
        self._start_command('Read changer hole', lambda: self._backend.read_hole('Changer (X)'))

    def _reference_chain_slot(self) -> None:
        hole = int(self.hole_spin.value())
        if QtWidgets.QMessageBox.question(self, 'Set Chain Reference',
                f'Confirm that the rod is empty and clear and that marked chain slot {hole} is physically under it.',
                QtWidgets.QMessageBox.StandardButton.Yes | QtWidgets.QMessageBox.StandardButton.No,
                QtWidgets.QMessageBox.StandardButton.No) != QtWidgets.QMessageBox.StandardButton.Yes:
            return
        self._start_command('Set chain reference',
            lambda: self._backend.reference_chain_slot(hole=hole, empty_rod_confirmed=True))

    def _home_to_top(self) -> None:
        stopped_queue = self._beside_stopped_queue()
        if stopped_queue and QtWidgets.QMessageBox.question(
                self, 'Raise the tube', 'Raise the glass tube to its top switch?\n\n'
                'If the vacuum is on, the tube lifts the specimen with it. If it is off, check that the specimen '
                'is resting in its cup. Keep your hands clear.') != QtWidgets.QMessageBox.StandardButton.Yes:
            return
        self._select_axis('Up/Down')
        self._start_command('Home to top', self._backend.home_to_top, recovery=stopped_queue)

    def _home_xy_to_center(self) -> None:
        action = self._backend.home_xy_to_center
        if self._fixed_wiring:
            if QtWidgets.QMessageBox.question(self, 'Home the XY Station',
                    'Confirm that the rod is empty and the changer is mechanically clear.',
                    QtWidgets.QMessageBox.StandardButton.Yes | QtWidgets.QMessageBox.StandardButton.No,
                    QtWidgets.QMessageBox.StandardButton.No) != QtWidgets.QMessageBox.StandardButton.Yes:
                return
            self._start_command('Home XY to center', lambda: action(empty_rod_confirmed=True))
        else:
            self._start_command('Home XY to center', action)

    def _move_xy_to_corner(self) -> None:
        self._start_command('Move XY to corner', self._backend.move_xy_to_corner)

    def _sample_pickup(self) -> None:
        self._start_command('Sample pickup', self._backend.sample_pickup)

    def _sample_dropoff(self) -> None:
        self._start_command('Sample dropoff', self._backend.sample_dropoff)

    @QtCore.Slot(object)
    def _on_telemetry(self, sample: object) -> None:
        if not self._axis_matches(sample):
            return
        timestamp = self._extract_timestamp(sample)
        if timestamp is None:
            timestamp = time.monotonic()
        target_position = self._extract_signal_position(sample, self._INPUT_SIGNAL_FIELD_ALIASES)
        actual_position = self._extract_signal_position(sample, self._OUTPUT_SIGNAL_FIELD_ALIASES)
        position_error = self._coerce_int(self._read_sample_field(sample, "position_error"))
        velocity_1 = self._coerce_int(self._read_sample_field(sample, "velocity_1"))
        velocity_2 = self._coerce_int(self._read_sample_field(sample, "velocity_2"))
        if target_position is None or actual_position is None:
            return

        if position_error is None:
            self.error_value.setText("Error --")
        else:
            self.error_value.setText(f"Error {position_error:+,}")

        if velocity_1 is None:
            self.velocity_value.setText("Velocity1 --")
        else:
            self.velocity_value.setText(f"Velocity1 {velocity_1:+,} SAV")

        if velocity_2 is None:
            self.velocity2_value.setText("Velocity2 --")
        else:
            self.velocity2_value.setText(f"Velocity2 {velocity_2:+,} SAV")

        self._trace_origin = self._trace_origin or timestamp
        elapsed = timestamp - self._trace_origin
        self._sample_tick += 1
        io_delta = int(actual_position - target_position)
        self.target_value.setText(f"Input command {target_position:,}")
        self.actual_value.setText(f"Output feedback {actual_position:,}")
        self.io_delta_value.setText(f"Input-output delta {io_delta:+,}")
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

        self._traces["time"].append(elapsed)
        self._traces["target"].append(float(target_position))
        self._traces["actual"].append(float(actual_position))
        self._traces["io_delta"].append(float(io_delta))
        if position_error is None:
            self._traces["error"].append(float("nan"))
        else:
            self._traces["error"].append(float(position_error))
        if velocity_1 is None:
            self._traces["velocity_1"].append(float("nan"))
        else:
            self._traces["velocity_1"].append(float(velocity_1))
        if velocity_2 is None:
            self._traces["velocity_2"].append(float("nan"))
        else:
            self._traces["velocity_2"].append(float(velocity_2))
        if self._sample_tick % self._LOG_EVERY_N_SAMPLES == 0:
            self._log(
                f"Live {self.axis_combo.currentText()} | "
                f"in={target_position:,} out={actual_position:,}"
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
            curve.setData(times, list(trace), skipFiniteCheck=True)
        if latest > history and self._plots:
            for plot in self._plots:
                plot.setXRange(latest - history, latest, padding=0.01)

    def _clear_traces(self) -> None:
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
        self.actual_value.setText("Output feedback --")
        self.io_delta_value.setText("Input-output delta --")
        self.error_value.setText("Error --")
        self.velocity_value.setText("Velocity1 --")
        self.velocity2_value.setText("Velocity2 --")
        self.torque_value.setText("Torque -- (N/A)")

    def closeEvent(self, event: QtGui.QCloseEvent) -> None:
        self._close_after_cleanup = True
        self._plot_timer.stop()
        self._stop_command()
        self._telemetry_thread.stop_monitoring()
        if (self._command_thread is not None
                or self._telemetry_thread.isRunning() or getattr(self._backend, 'operation_active', False) is True):
            event.ignore()
            self._close_timer.start(100)
            return
        self._close_timer.stop()
        self._disconnect()
        super().closeEvent(event)
