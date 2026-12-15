"""Operator-controlled MS2/MS2B console and logger."""
from __future__ import annotations

from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
from datetime import datetime
from pathlib import Path
import sys
from threading import Event
from time import monotonic

from PySide6 import QtCore, QtGui, QtWidgets
from serial.tools import list_ports

from rapid_main.glass_theme import TOKENS, apply_main_glass_theme, set_semantic_status
from rapid_main.susceptibility_transport import SusceptibilitySerialClient
from rapidpy_common.bartington import MS2_COMMAND_END
from rapidpy_common.ui import apply_liquid_glass_theme, apply_window_bounds_guard, set_app_icon
from rapidpy_common.safety_ui import ask_close_unverified
from rapidpy_common.widgets import ContentComboBox
from .diagnostics import MODEM_INPUTS, MeterDiagnostics
from .port_probe import DiagnosticReleaseError, probe_ms2
from .meter import (
    CGS_UNITS, SI_UNITS, Measurement, MeasurementCsv, MeterSettings,
    port_options, read_meter, zero_settle_timeout,
)


TITLE = "RAPID · Bartington Susceptibility Meter"
ASSETS = Path(__file__).resolve().parent / "assets"
STYLE = f"""
QWidget#meterWindow {{ background: #f6efed; }}
QFrame#meterCard {{ background: #fffbfa; border: 1px solid #e5d8d9; border-radius: 10px; }}
QLabel#meterTitle {{ color: {TOKENS.maroon_dark}; font-size: 23px; font-weight: 700; }}
QLabel#meterSection {{ color: {TOKENS.maroon_dark}; font-size: 14px; font-weight: 700; }}
QLabel#meterReading {{ color: {TOKENS.maroon_dark}; font-size: 26px; font-weight: 700; }}
QLabel#meterDetail {{ color: {TOKENS.muted}; }}
QLabel#meterStatus {{ padding: 6px 9px; border-radius: 7px; background: #efe5e6; }}
QLabel#meterStatus[status="ready"] {{ background: #e9f1e9; color: #24502e; }}
QLabel#meterStatus[status="active"] {{ background: #f4e0e5; color: {TOKENS.maroon_dark}; }}
QLabel#meterStatus[status="warning"] {{ background: #fff1cf; color: #51360d; }}
QLabel#meterStatus[status="error"] {{ background: #f9e1e3; color: #791525; }}
QPlainTextEdit#meterConsole {{ background: #22191C; color: #FFF3D6; border: 1px solid rgba(255, 255, 255, 0.14); border-radius: 8px; padding: 6px 8px; }}
"""


class ReadingPlot(QtWidgets.QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.readings = deque(maxlen=300)
        self.setMinimumSize(300, 134)
        self.setAccessibleName("Live plot of moment susceptibility in CGS over time")

    def add(self, reading: Measurement) -> None:
        self.readings.append((reading.sample.timestamp, reading.value_cgs))
        self.update()

    def clear(self) -> None:
        self.readings.clear()
        self.update()

    def paintEvent(self, event) -> None:
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        painter.setPen(QtGui.QColor(TOKENS.muted))
        axes = QtCore.QRectF(self.rect()).adjusted(84, 12, -15, -26)
        if not self.readings:
            painter.drawText(self.rect(), QtCore.Qt.AlignmentFlag.AlignCenter, "Waiting for a measurement")
            return

        times, values = zip(*self.readings)
        elapsed = [(time - times[0]).total_seconds() for time in times]
        duration = max(1.0, max(elapsed))
        low, high = min(values), max(values)
        if low == high:
            padding = max(abs(low) * 0.05, 1e-10)
            low, high = low - padding, high + padding
        for value, y in ((high, axes.top()), (low, axes.bottom())):
            painter.setPen(QtGui.QColor("#e5d8d9"))
            painter.drawLine(QtCore.QLineF(axes.left(), y, axes.right(), y))
            painter.setPen(QtGui.QColor(TOKENS.muted))
            painter.drawText(QtCore.QPointF(3, y + 4), f"{value:.3g}")
        painter.drawText(axes.adjusted(0, 0, 0, 24), QtCore.Qt.AlignmentFlag.AlignBottom,
                         f"0–{max(elapsed):g} s  ·  {CGS_UNITS}")

        points = QtGui.QPolygonF([
            QtCore.QPointF(axes.left() + (x / duration) * axes.width(),
                           axes.bottom() - ((y - low) / (high - low)) * axes.height())
            for x, y in zip(elapsed, values)
        ])
        painter.setPen(QtGui.QPen(QtGui.QColor(TOKENS.maroon), 2))
        painter.drawPolyline(points)
        painter.setBrush(QtGui.QColor(TOKENS.gold))
        painter.drawEllipse(points[-1], 4, 4)


class MeterWindow(QtWidgets.QWidget):
    _completed = QtCore.Signal(object, object)
    _traffic = QtCore.Signal(str, str, object)
    _modem = QtCore.Signal(object)

    def __init__(self, preferences: QtCore.QSettings | None = None, *, enumerate_ports=list_ports.comports,
                 client_factory=SusceptibilitySerialClient) -> None:
        super().__init__()
        self.preferences = preferences if preferences is not None else QtCore.QSettings("RapidPy", "SusceptibilityMeter")
        self._enumerate_ports = enumerate_ports
        self._client_factory = client_factory
        self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="MS2 serial")
        self._client = None
        self._csv = None
        self._busy = self._closing = self._faulted = self._logging = False
        self._listen_stop = None
        self._diagnostic_stop = None
        self._diagnostic_release = None
        self._close_confirmed = False
        self._drift_step = ""
        self._sample = None
        self._next_reading = QtCore.QTimer(self, singleShot=True)
        self._next_reading.timeout.connect(self._log_next)
        self._end_logging = QtCore.QTimer(self, singleShot=True)
        self._end_logging.timeout.connect(self._stop_logging)
        self._completed.connect(self._finish, QtCore.Qt.ConnectionType.QueuedConnection)
        self._traffic.connect(self._show_traffic, QtCore.Qt.ConnectionType.QueuedConnection)
        self._modem.connect(self._show_modem, QtCore.Qt.ConnectionType.QueuedConnection)

        self.setWindowTitle(TITLE)
        self.setObjectName("meterWindow")
        self.setStyleSheet(STYLE)
        self.resize(1020, 800)
        self._build()
        self._load_settings(self._stored_settings())
        self.meter_units.setCurrentText(self.preferences.value("meter_units", "CGS", type=str))
        self.meter_range.setCurrentText(self.preferences.value("meter_range", "1.0", type=str))
        self.port.activated.connect(self._save_port)
        self.meter_units.currentTextChanged.connect(self._meter_setting_changed)
        self.meter_range.currentTextChanged.connect(self._meter_setting_changed)
        self._status("Disconnected. Select the meter’s COM port and click Test MS2 to verify communication.")
        self._sync_controls()

    def _build(self) -> None:
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(19, 17, 19, 17)
        layout.setSpacing(10)
        title = QtWidgets.QLabel("Bartington MS2 / MS2B")
        title.setObjectName("meterTitle")
        layout.addWidget(title)

        connection = self._card(layout, "Connection")
        row = QtWidgets.QHBoxLayout()
        self.port = ContentComboBox()
        self.port.setAccessibleName("Serial port")
        self.framing = QtWidgets.QLineEdit()
        self.framing.setAccessibleName("Baud, parity, data bits, stop bits")
        self.framing.setMaximumWidth(128)
        self.import_button = QtWidgets.QPushButton("Import VB6 INI…")
        self.import_button.clicked.connect(self._import_ini)
        self.connect_button = QtWidgets.QPushButton("Connect")
        self.connect_button.clicked.connect(self._toggle_connection)
        self.test_button = QtWidgets.QPushButton("Test MS2")
        self.test_button.clicked.connect(self._test_connection)
        row.addWidget(QtWidgets.QLabel("Serial port"))
        row.addWidget(self.port, 1)
        row.addWidget(QtWidgets.QLabel("Serial settings"))
        row.addWidget(self.framing)
        row.addWidget(self.import_button)
        row.addWidget(self.test_button)
        row.addWidget(self.connect_button)
        connection.addLayout(row)
        self.status = QtWidgets.QLabel()
        self.status.setObjectName("meterStatus")
        self.status.setWordWrap(True)
        self.status.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        connection.addWidget(self.status)

        diagnostics = self._card(layout, "Diagnostics")
        row = QtWidgets.QHBoxLayout()
        self.dtr = QtWidgets.QCheckBox("DTR high")
        self.dtr.setChecked(True)
        self.rts = QtWidgets.QCheckBox("RTS high")
        self.listen_button = QtWidgets.QPushButton("Passive Listen")
        self.listen_button.clicked.connect(self._toggle_listen)
        self.loopback_button = QtWidgets.QPushButton("Loopback test…")
        self.loopback_button.clicked.connect(self._test_loopback)
        self.probe_command = ContentComboBox()
        self.probe_command.addItem("M (measure)", "M")
        self.probe_command.addItem("Z (zero in air)", "Z")
        self.probe_command.setAccessibleName("Single probe command")
        self.probe_terminator = ContentComboBox()
        self.probe_terminator.addItem("CR", MS2_COMMAND_END)
        self.probe_terminator.addItem("CRLF", b"\r\n")
        self.probe_terminator.setAccessibleName("Probe command terminator")
        self.probe_button = QtWidgets.QPushButton("Send one probe")
        self.probe_button.setToolTip("Uses the selected port and serial settings above, including stop bits.")
        self.probe_button.clicked.connect(self._send_probe)
        for widget in (self.dtr, self.rts, self.listen_button, self.loopback_button,
                       self.probe_command, self.probe_terminator, self.probe_button):
            row.addWidget(widget)
        row.addStretch()
        diagnostics.addLayout(row)
        self.modem_status = QtWidgets.QLabel()
        self.modem_status.setObjectName("meterDetail")
        self._show_modem(None)
        diagnostics.addWidget(self.modem_status)

        actions = self._card(layout, "Measurements")
        row = QtWidgets.QHBoxLayout()
        self.zero_button = QtWidgets.QPushButton("Zero / air")
        self.zero_button.clicked.connect(self._zero)
        self.measure_button = QtWidgets.QPushButton("Measure")
        self.measure_button.clicked.connect(self._measure)
        self.lag_button = QtWidgets.QPushButton("Calibrate lag time")
        self.lag_button.clicked.connect(self._calibrate)
        self.drift_button = QtWidgets.QPushButton("Drift correction…")
        self.drift_button.clicked.connect(self._advance_drift)
        self.cancel_drift = QtWidgets.QPushButton("Cancel drift run")
        self.cancel_drift.clicked.connect(self._cancel_drift)
        for button in (self.zero_button, self.measure_button, self.lag_button, self.drift_button, self.cancel_drift):
            row.addWidget(button)
        actions.addLayout(row)
        row = QtWidgets.QHBoxLayout()
        self.meter_units = ContentComboBox()
        self.meter_units.addItems(["CGS", "SI"])
        self.meter_units.setAccessibleName("Meter front-panel units")
        self.meter_range = ContentComboBox()
        self.meter_range.addItems(["1.0", "0.1"])
        self.meter_range.setAccessibleName("Meter front-panel range multiplier")
        row.addWidget(QtWidgets.QLabel("Match the meter switches"))
        row.addWidget(self.meter_units)
        row.addWidget(QtWidgets.QLabel("Range ×"))
        row.addWidget(self.meter_range)
        row.addStretch()
        self.factors = QtWidgets.QLabel()
        self.factors.setObjectName("meterDetail")
        row.addWidget(self.factors)
        actions.addLayout(row)
        self.reading = QtWidgets.QLabel("—")
        self.reading.setObjectName("meterReading")
        self.reading.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.reading.setWordWrap(True)
        actions.addWidget(self.reading)

        logging = self._card(layout, "CSV logging")
        row = QtWidgets.QHBoxLayout()
        self.csv_button = QtWidgets.QPushButton("Choose CSV…")
        self.csv_button.clicked.connect(self._choose_csv)
        self.csv_name = QtWidgets.QLabel("No file selected")
        self.csv_name.setObjectName("meterDetail")
        self.csv_name.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.csv_name.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Preferred)
        self.log_mode = ContentComboBox()
        self.log_mode.addItems(["Continuous", "Timed"])
        self.log_mode.setAccessibleName("Logging mode")
        self.log_mode.currentIndexChanged.connect(self._sync_controls)
        self.interval = QtWidgets.QDoubleSpinBox()
        self.interval.setRange(0, 3600)
        self.interval.setDecimals(1)
        self.interval.setSpecialValueText("Back to back")
        self.interval.setSuffix(" s")
        self.interval.setValue(2)
        self.interval.setAccessibleName("Logging interval")
        self.duration = QtWidgets.QSpinBox()
        self.duration.setRange(1, 86400)
        self.duration.setValue(60)
        self.duration.setSuffix(" s")
        self.duration.setAccessibleName("Timed logging duration")
        self.log_button = QtWidgets.QPushButton("Start logging")
        self.log_button.clicked.connect(self._toggle_logging)
        row.addWidget(self.csv_button)
        row.addWidget(self.csv_name, 1)
        row.addWidget(self.log_mode)
        row.addWidget(QtWidgets.QLabel("Interval"))
        row.addWidget(self.interval)
        row.addWidget(QtWidgets.QLabel("Duration"))
        row.addWidget(self.duration)
        row.addWidget(self.log_button)
        logging.addLayout(row)

        split = QtWidgets.QSplitter(QtCore.Qt.Orientation.Vertical)
        layout.addWidget(split, 1)
        chart = self._card(split, "Live plot")
        self.plot = ReadingPlot()
        chart.addWidget(self.plot, 1)
        trace = self._card(split, "Serial console · raw TX / RX")
        self.console = QtWidgets.QPlainTextEdit()
        self.console.setObjectName("meterConsole")
        self.console.setReadOnly(True)
        self.console.setAccessibleName("Raw serial TX and RX")
        self.console.setFont(QtGui.QFontDatabase.systemFont(QtGui.QFontDatabase.SystemFont.FixedFont))
        trace.addWidget(self.console)
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 1)
        split.setChildrenCollapsible(False)

    @staticmethod
    def _card(parent, title: str) -> QtWidgets.QVBoxLayout:
        frame = QtWidgets.QFrame()
        frame.setObjectName("meterCard")
        parent.addWidget(frame)
        layout = QtWidgets.QVBoxLayout(frame)
        layout.setContentsMargins(12, 9, 12, 9)
        caption = QtWidgets.QLabel(title)
        caption.setObjectName("meterSection")
        layout.addWidget(caption)
        return layout

    def _stored_settings(self) -> MeterSettings:
        try:
            values = {key: self.preferences.value(key, value, type=type(value))
                      for key, value in asdict(MeterSettings()).items()}
            settings = MeterSettings(**values)
            settings.transport_config()
            return settings
        except (ValueError, TypeError, RuntimeError):
            return MeterSettings()

    def _load_settings(self, settings: MeterSettings) -> None:
        self._settings = settings
        self.port.clear()
        try:
            detected = self._enumerate_ports()
        except OSError as exc:
            detected = []
            self.console.appendPlainText(f"Port enumeration failed: {exc}")
        for port, label in port_options(detected, settings.port):
            self.port.addItem(label, port)
        self.port.setCurrentIndex(self.port.findData(settings.port))
        self.framing.setText(settings.framing)
        self.factors.setText(f"Scale {settings.scale_factor:g}  ·  CGS moment factor {settings.moment_factor_cgs:g}")

    def _save_port(self) -> None:
        self.preferences.setValue("port", self.port.currentData())
        self.preferences.sync()

    def _save_settings(self, settings: MeterSettings) -> None:
        for key, value in asdict(settings).items():
            self.preferences.setValue(key, value)
        self.preferences.sync()

    def _import_ini(self) -> None:
        path, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Import VB6 station settings", "", "INI files (*.ini)")
        if not path:
            return
        try:
            settings = MeterSettings.from_ini(path)
        except Exception as exc:
            self._status(f"Could not import {Path(path).name}: {exc}", "error")
            return
        self._load_settings(settings)
        self._save_settings(settings)
        self._status(f"Imported {Path(path).name}. Verify the port before connecting.", "ready")

    def _meter_setting_changed(self) -> None:
        self.preferences.setValue("meter_units", self.meter_units.currentText())
        self.preferences.setValue("meter_range", self.meter_range.currentText())
        if self._client is not None:
            self._client.measurement_lag_s = None
        self.reading.setText("—")
        self.plot.clear()

    def _status(self, text: str, level: str = "neutral") -> None:
        set_semantic_status(self.status, text, level, show_prefix=False)

    def _sync_controls(self) -> None:
        connected = self._client is not None and self._client.is_connected
        idle = not self._busy and not self._closing
        available = idle and not self._logging and not self._faulted and connected
        normal = available and not self._drift_step
        needs_release = self._client is not None or self._diagnostic_release is not None
        for widget in (self.port, self.framing, self.import_button, self.test_button):
            widget.setEnabled(idle and not needs_release)
        self.connect_button.setText("Disconnect" if needs_release else "Connect")
        self.connect_button.setEnabled(idle and not self._logging)
        diagnostic_ready = idle and not needs_release
        for widget in (self.dtr, self.rts, self.loopback_button, self.probe_command,
                       self.probe_terminator, self.probe_button):
            widget.setEnabled(diagnostic_ready)
        self.listen_button.setText("Stop listening" if self._listen_stop is not None else "Passive Listen")
        listening = self._listen_stop is not None and not self._listen_stop.is_set()
        self.listen_button.setEnabled(diagnostic_ready or (listening and not self._closing))
        for widget in (self.zero_button, self.measure_button, self.lag_button):
            widget.setEnabled(normal)
        self.drift_button.setEnabled(available)
        self.cancel_drift.setVisible(bool(self._drift_step))
        self.cancel_drift.setEnabled(available)
        editable = idle and not self._logging and not self._drift_step
        for widget in (self.meter_units, self.meter_range, self.csv_button, self.log_mode, self.interval):
            widget.setEnabled(editable)
        self.duration.setEnabled(editable and self.log_mode.currentText() == "Timed")
        self.log_button.setText("Stop logging" if self._logging else "Start logging")
        self.log_button.setEnabled(self._logging or (normal and self._csv is not None))

    def _submit(self, message, operation, callback) -> None:
        self._busy = True
        self._status(message, "active")
        self._sync_controls()
        self._worker.submit(operation).add_done_callback(lambda future: self._completed.emit(future, callback))

    @QtCore.Slot(object, object)
    def _finish(self, future, callback) -> None:
        self._busy = False
        self._diagnostic_stop = None
        if self._listen_stop is not None:
            self._listen_stop = None
            self._show_modem(None)
        try:
            callback(future.result())
        except Exception as exc:
            message = str(exc)
            if isinstance(exc, DiagnosticReleaseError):
                self._diagnostic_release = exc
            if self._client is not None:
                self._faulted = True
                self._stop_logging()
                self._clear_drift()
                self.reading.setText("—")
                if callback != self._disconnected:
                    message += " Disconnect before retrying."
            self._report_error(message)
            if callback == self._disconnected and self._closing:
                self._busy = True
                choice = ask_close_unverified(self, f"Could not close the serial port. {message}")
                self._busy = False
                self._close_confirmed = choice == "close_anyway"
                self._closing = choice != "cancel"
        self._sync_controls()
        if self._closing:
            self.close()

    def _report_error(self, message: str) -> None:
        self.console.appendPlainText(f"ERROR {message}")
        self._status(message, "error")

    def _prepare_diagnostics(self) -> MeterDiagnostics | None:
        if self._busy or self._closing or self._client is not None or self._diagnostic_release is not None:
            return None
        settings = replace(self._settings, port=self.port.currentData(), framing=self.framing.text().strip())
        try:
            self._diagnostic_stop = Event()
            return MeterDiagnostics(settings.transport_config(), dtr=self.dtr.isChecked(),
                                    rts=self.rts.isChecked(), raw_trace=self._trace, stop=self._diagnostic_stop)
        except (ValueError, TypeError, RuntimeError) as exc:
            self._report_error(str(exc))
            return None

    def _submit_diagnostic(self, diagnostic, action, operation, callback) -> None:
        config = diagnostic.config
        framing = f"{config.baud},{config.parity},{config.bytesize},{config.stopbits:g}"
        self.console.appendPlainText(
            f"{action} on {config.port}  {framing}  DTR={int(diagnostic.dtr)} RTS={int(diagnostic.rts)}"
        )
        self._submit(f"{action} on {config.port}…", operation, callback)

    def _toggle_listen(self) -> None:
        if self._listen_stop is not None:
            self._listen_stop.set()
            self._sync_controls()
            return
        diagnostic = self._prepare_diagnostics()
        if diagnostic is None:
            return
        stop = self._listen_stop = Event()
        self._submit_diagnostic(diagnostic, "Listening", lambda: diagnostic.listen(stop, self._modem.emit),
                                lambda _: self._status("Passive listen stopped.", "ready"))

    @QtCore.Slot(object)
    def _show_modem(self, states) -> None:
        values = ("—",) * len(MODEM_INPUTS) if states is None else tuple("High" if state else "Low" for state in states)
        self.modem_status.setText("   ".join(f"{name} {value}" for name, value in zip(MODEM_INPUTS, values)))

    def _test_loopback(self) -> None:
        diagnostic = self._prepare_diagnostics()
        if diagnostic is None:
            return
        port = diagnostic.config.port
        answer = QtWidgets.QMessageBox.question(
            self, "Confirm loopback plug",
            f"Is the instrument disconnected and a loopback plug or paper clip joining only pins 2 and 3 "
            f"on the octopus connector you selected as {port}?",
            QtWidgets.QMessageBox.StandardButton.Yes | QtWidgets.QMessageBox.StandardButton.No,
            QtWidgets.QMessageBox.StandardButton.No,
        )
        if answer != QtWidgets.QMessageBox.StandardButton.Yes:
            return
        self._submit_diagnostic(diagnostic, "Testing loopback", diagnostic.loopback, self._loopback_result)

    def _loopback_result(self, passed: bool) -> None:
        if passed:
            self._status("Loopback passed. The test string echoed exactly.", "ready")
        else:
            self._status("Loopback failed. No exact echo. Check the pin short and COM mapping.", "warning")

    def _send_probe(self) -> None:
        diagnostic = self._prepare_diagnostics()
        if diagnostic is None:
            return
        command = self.probe_command.currentData()
        terminator = self.probe_terminator.currentData()
        timeout = zero_settle_timeout(self.meter_units.currentText(), self.meter_range.currentText())
        self._submit_diagnostic(
            diagnostic, f"Waiting up to {timeout:g} s for {command} probe",
            lambda: diagnostic.probe(command, terminator, timeout_s=timeout),
            lambda reply: self._probe_result(command, reply),
        )

    def _probe_result(self, command: str, reply: bytes) -> None:
        if reply:
            self._status(f"{command} probe received {len(reply)} bytes. See the serial console.", "ready")
        elif command == "Z":
            self._status("Z sent. Silence is expected. Check the meter display for zero.", "ready")
        else:
            self._status("M probe received no bytes before timeout.", "warning")

    def _test_connection(self) -> None:
        port = self.port.currentData()
        framing = self.framing.text().upper().replace(" ", "")
        stop = self._diagnostic_stop = Event()
        self._submit(
            f"Testing {port} in the three MS2 serial modes. This can take up to 51 seconds…",
            lambda: probe_ms2(port, preferred=framing, raw_trace=self._trace, stop_requested=stop.is_set),
            self._connection_tested,
        )

    def _connection_tested(self, result) -> None:
        port = self.port.currentData()
        if result is None:
            self._status(
                f"No MS2 reading on {port}. Check the rear RS-232 cable and center the Measure/Zero toggle.",
                "warning",
            )
            return
        self.framing.setText(result.framing)
        self._settings = replace(self._settings, port=port, framing=result.framing)
        self._save_settings(self._settings)
        self._status(f"MS2 replied on {port} at {result.framing}. Click Connect to start measuring.", "ready")

    def _toggle_connection(self) -> None:
        if self._client is not None or self._diagnostic_release is not None:
            self._disconnect()
            return
        settings = replace(self._settings, port=self.port.currentData(), framing=self.framing.text().strip())
        try:
            config = settings.transport_config()
            self._client = self._client_factory(config, raw_trace=self._trace)
        except (ValueError, TypeError, RuntimeError) as exc:
            self._status(str(exc), "error")
            return
        self._settings = settings
        self._save_settings(settings)
        self._submit(f"Opening {settings.port}…", self._client.connect, self._connected)

    def _connected(self, _result) -> None:
        self.plot.clear()
        self.reading.setText("—")
        self._status(f"{self._settings.port} open. Match the front-panel settings, then zero in air or measure.", "ready")

    def _disconnect(self) -> None:
        self._stop_logging()
        self._clear_drift()
        release = self._diagnostic_release
        action = release.retry if release is not None else self._client.close
        self._submit("Closing the serial port…", action, self._disconnected)

    def _disconnected(self, _result) -> None:
        self._client = None
        self._diagnostic_release = None
        self._faulted = False
        self.reading.setText("—")
        self._status("Disconnected.")

    def _trace(self, direction: str, payload: bytes) -> None:
        self._traffic.emit(datetime.now().isoformat(timespec="milliseconds"), direction, payload)

    @QtCore.Slot(str, str, object)
    def _show_traffic(self, timestamp, direction, payload) -> None:
        for offset in range(0, len(payload), 16):
            chunk = payload[offset:offset + 16]
            self.console.appendPlainText(f"{timestamp}  {direction}  {chunk.hex(' ').upper()}  {chunk!r}")

    def _calibrate(self) -> None:
        self._submit("Calibrating lag with one measurement (up to 31 s)…",
                     self._client.calibrate_lag, self._lag_calibrated)

    def _lag_calibrated(self, seconds) -> None:
        self._status(f"Measurement lag {seconds:.2f} s. Reply timeout {seconds + 1:.2f} s.", "ready")

    def _send_zero(self, callback) -> None:
        settle = zero_settle_timeout(self.meter_units.currentText(), self.meter_range.currentText())
        client = self._client
        self._submit("Zeroing in air…", lambda: client.zero(settle_timeout_s=settle), callback)

    def _zero(self) -> None:
        self._send_zero(self._zeroed)

    def _zeroed(self, reply) -> None:
        self.reading.setText("—")
        self._status("Zero complete." if reply else "Zero sent. Confirm zeros on the meter display.", "ready")

    def _read(self, message, callback) -> None:
        client = self._client
        if client.measurement_lag_s is None:
            message += " The first reading includes a lag calibration."
        self._submit(message, lambda: read_meter(client), callback)

    def _measure(self) -> None:
        self._read("Measuring…", self._measured)

    def _measured(self, sample) -> None:
        self._publish(sample)

    def _publish(self, sample, final_air=None) -> bool:
        reading = Measurement.from_readings(
            sample, self._settings, self.meter_units.currentText(), self.meter_range.currentText(), final_air,
        )
        self.reading.setText(f"{reading.value_cgs:.8g} {CGS_UNITS}   ·   {reading.value_si:.8g} {SI_UNITS}")
        self.plot.add(reading)
        if self._csv is not None:
            try:
                self._csv.write(reading)
            except (OSError, ValueError) as exc:
                self._close_csv()
                self._stop_logging()
                self._status(f"CSV write failed. Choose a new file before resuming logging. {exc}", "error")
                return False
        if final_air is not None:
            self._status(f"Corrected reading. Drift subtracted: {reading.drift_cgs:.8g} {CGS_UNITS}.", "ready")
        else:
            self._status("Logging measurements." if self._logging else "Measurement received.", "ready")
        return True

    def _advance_drift(self) -> None:
        if self._drift_step == "air before":
            self._send_zero(self._drift_zeroed)
        elif self._drift_step == "sample":
            self._read("Measuring sample…", self._drift_sampled)
        elif self._drift_step == "air after":
            self._read("Measuring final air…", self._drift_finished)
        else:
            self._drift_step = "air before"
            self.drift_button.setText("Zero in air")
            self._status("Remove the sample and click Zero in air.", "warning")
            self._sync_controls()

    def _drift_zeroed(self, _reply) -> None:
        self._drift_step = "sample"
        self.drift_button.setText("Measure sample")
        self._status("Confirm zeros on the meter, insert the sample, then click Measure sample.", "warning")

    def _drift_sampled(self, sample) -> None:
        self._sample = sample
        self._drift_step = "air after"
        self.drift_button.setText("Measure final air")
        self._status("Remove the sample, then click Measure final air.", "warning")

    def _drift_finished(self, final_air) -> None:
        sample = self._sample
        self._clear_drift()
        self._publish(sample, final_air)

    def _clear_drift(self) -> None:
        self._drift_step = ""
        self._sample = None
        self.drift_button.setText("Drift correction…")

    def _cancel_drift(self) -> None:
        self._clear_drift()
        self._status("Drift run cancelled.", "ready")
        self._sync_controls()

    def _choose_csv(self) -> None:
        path, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Choose measurement CSV", "susceptibility.csv", "CSV (*.csv)")
        if not path:
            return
        if not Path(path).suffix:
            path += ".csv"
        if self._csv is not None and self._csv.path.resolve() == Path(path).resolve():
            return
        try:
            csv_file = MeasurementCsv(path)
        except OSError as exc:
            self._status(f"Could not create CSV: {exc}", "error")
            return
        self._close_csv()
        self._csv = csv_file
        self.csv_name.setText(Path(path).name)
        self.csv_name.setToolTip(path)
        self._sync_controls()

    def _close_csv(self) -> None:
        if self._csv is not None:
            try:
                self._csv.close()
            except OSError as exc:
                self.console.appendPlainText(f"ERROR closing CSV: {exc}")
            self._csv = None
        self.csv_name.setText("No file selected")
        self.csv_name.setToolTip("")

    def _toggle_logging(self) -> None:
        if self._logging:
            self._stop_logging()
            return
        self._logging = True
        if self.log_mode.currentText() == "Timed":
            self._end_logging.start(1000 * self.duration.value())
        self._log_next()

    def _log_next(self) -> None:
        if self._logging:
            self._read_started = monotonic()
            self._read("Logging measurement…", self._logged)

    def _logged(self, sample) -> None:
        if self._publish(sample) and self._logging:
            delay = self.interval.value() - (monotonic() - self._read_started)
            self._next_reading.start(max(0, round(delay * 1000)))

    def _stop_logging(self) -> None:
        if self._logging:
            self._logging = False
            self._next_reading.stop()
            self._end_logging.stop()
            self._status("Logging stopped. A measurement in progress will finish.", "ready")
            self._sync_controls()

    def closeEvent(self, event) -> None:
        self._closing = True
        self._stop_logging()
        self._next_reading.stop()
        self._end_logging.stop()
        if self._listen_stop is not None:
            self._listen_stop.set()
        if self._diagnostic_stop is not None:
            self._diagnostic_stop.set()
        if self._busy:
            self._status("Waiting for the current serial command to finish.", "warning")
            self._sync_controls()
            event.ignore()
            return
        if not self._close_confirmed and (self._client is not None or self._diagnostic_release is not None):
            self._disconnect()
            event.ignore()
            return
        self._close_csv()
        self._worker.shutdown(wait=False)
        super().closeEvent(event)


def main() -> int:
    if sys.platform == "win32":
        import ctypes

        ctypes.windll.kernel32.SetErrorMode(0x8003)
    app = QtWidgets.QApplication([TITLE])
    apply_window_bounds_guard(app)
    set_app_icon(app, "susceptibility_meter.png", ASSETS, app_id="UMN.IRM.RAPID.SusceptibilityMeter")
    apply_liquid_glass_theme(app)
    apply_main_glass_theme(app)
    window = MeterWindow()
    window.show()
    return app.exec()
