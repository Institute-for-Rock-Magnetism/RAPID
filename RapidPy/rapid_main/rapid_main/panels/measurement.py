from __future__ import annotations

from collections import deque
from datetime import datetime
import uuid
from pathlib import Path
from typing import Optional

from PySide6 import QtCore, QtGui, QtWidgets

from rapid_main.analysis import ReadingCycleStatistics, reading_cycle_statistics
from rapid_main.backup_tasks import MeasurementBackups
from rapid_main.queue_compiler import validate_average_count
from rapid_main.calibration_registry import CalibrationRegistry, CalibrationRegistryError
from rapid_main.data_model import MeasurementStep, SpecimenMeta
from rapid_main.specimen_metadata import resolve_specimen_meta, validate_specimen_provenance
from rapid_main.device_ownership import DeviceOwnershipError
from rapid_main.dialogs.external_thermal import ExternalThermalDialog
from rapid_main.geometry import Angular3D, angular3d_to_viewer_cartesian3d
from rapid_main.hardware_contracts import MeasurementBackend, NoCommBackend, config_fingerprint
from rapid_main.io.measurement_bundle import SIMULATED_SUBDIR, validate_measurement_output
from rapid_main.specimen_paths import contained_path, specimen_run_directory
from rapidpy_common.io.sample_files import PENDING_DIRECTORY, SampleFiles
from rapid_main.measurement_worker import MeasurementWorker, StepResult
from rapid_main.measurement_checkpoint import discard_checkpoint, pending_checkpoint
from rapid_main.manual_run_recovery import acknowledge_interruption, reconcile_manual_run
from rapid_main.printing import print_widget_snapshot
from rapidpy_common.hardware_safety import HardwareSafetyError

try:
    from rapidpy_common.plots import pg
except ImportError:  # pragma: no cover - optional dependency on operator environment
    pg = None


class MeasurementTraceWidget(QtWidgets.QWidget):
    """Dependency-free quicklook used when pyqtgraph is unavailable."""

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("measurementTraceFallback")
        self.setAccessibleName("Live measurement quicklook")
        self.setMinimumHeight(310)
        self._series: dict[str, list[float]] = {
            "step": [],
            "moment": [],
            "dec": [],
            "inc": [],
        }

    def set_series(
        self,
        steps: list[float],
        moments: list[float],
        declinations: list[float],
        inclinations: list[float],
    ) -> None:
        self._series = {
            "step": list(steps),
            "moment": list(moments),
            "dec": list(declinations),
            "inc": list(inclinations),
        }
        self.update()

    def clear(self) -> None:
        self.set_series([], [], [], [])

    @staticmethod
    def _points(values: list[float], rect: QtCore.QRectF) -> list[QtCore.QPointF]:
        if not values:
            return []
        low = min(values)
        high = max(values)
        span = high - low
        if span <= 0.0:
            span = 1.0
            low -= 0.5
        divisor = max(1, len(values) - 1)
        return [
            QtCore.QPointF(
                rect.left() + (idx / divisor) * rect.width(),
                rect.bottom() - ((value - low) / span) * rect.height(),
            )
            for idx, value in enumerate(values)
        ]

    def paintEvent(self, event: QtGui.QPaintEvent) -> None:  # type: ignore[override]
        super().paintEvent(event)
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
        painter.setPen(QtCore.Qt.PenStyle.NoPen)
        painter.setBrush(QtGui.QColor(255, 255, 255, 150))
        painter.drawRoundedRect(QtCore.QRectF(self.rect()).adjusted(1, 1, -1, -1), 14, 14)

        bounds = QtCore.QRectF(self.rect()).adjusted(42, 28, -18, -32)
        upper = QtCore.QRectF(bounds.left(), bounds.top(), bounds.width(), bounds.height() * 0.44)
        lower = QtCore.QRectF(
            bounds.left(),
            bounds.top() + bounds.height() * 0.56,
            bounds.width(),
            bounds.height() * 0.44,
        )
        grid_pen = QtGui.QPen(QtGui.QColor(122, 2, 25, 34), 1)
        painter.setPen(grid_pen)
        for rect in (upper, lower):
            painter.drawRect(rect)
            for index in range(1, 4):
                y = rect.top() + rect.height() * index / 4
                painter.drawLine(QtCore.QPointF(rect.left(), y), QtCore.QPointF(rect.right(), y))

        painter.setPen(QtGui.QColor("#6F6265"))
        painter.drawText(QtCore.QRectF(8, upper.top(), 32, 24), QtCore.Qt.AlignmentFlag.AlignRight, "|M|")
        painter.drawText(QtCore.QRectF(8, lower.top(), 32, 24), QtCore.Qt.AlignmentFlag.AlignRight, "°")
        painter.drawText(
            QtCore.QRectF(bounds.left(), bounds.bottom() + 5, bounds.width(), 22),
            QtCore.Qt.AlignmentFlag.AlignCenter,
            "Treatment step",
        )

        if not self._series["step"]:
            painter.setPen(QtGui.QColor("#887A7D"))
            painter.drawText(self.rect(), QtCore.Qt.AlignmentFlag.AlignCenter, "Waiting for accepted measurement steps")
            painter.end()
            return

        for key, rect, color in (
            ("moment", upper, "#7A0219"),
            ("dec", lower, "#31566D"),
            ("inc", lower, "#D69F00"),
        ):
            points = self._points(self._series[key], rect)
            painter.setPen(QtGui.QPen(QtGui.QColor(color), 2.2))
            if len(points) == 1:
                painter.drawEllipse(points[0], 3.5, 3.5)
            elif points:
                painter.drawPolyline(QtGui.QPolygonF(points))
        painter.end()


class MeasurementPanel(QtWidgets.QWidget):
    """Live measurement display panel.

    Maps to: frmMeasure (Measurement Window) in VB6.

    Layout:
        Top strip  — current sample, depth, step, coordinates selector
        Col A (22%) — flow controls, coordinate frame selector
        Col B (42%) — live SQUID readings card + measurement stats card
        Col C (36%) — live moment and direction quicklook
        Bottom     — quality warning banners (hidden until data arrives)
    """

    sample_run_finished = QtCore.Signal(bool, str)
    _TRACE_LIMIT = 1200

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self._worker: Optional[MeasurementWorker] = None
        self._pending_run_finished: bool | None = None
        self._worker_settle_timer = QtCore.QTimer(self)
        self._worker_settle_timer.setSingleShot(True)
        self._worker_settle_timer.timeout.connect(self._settle_measurement_worker)
        self._leases: list[object] = []
        self._current_sample = "UNKNOWN"
        self._current_depth = "—"
        self._current_treatment = "—"
        self._current_output_dir: Path | None = None
        self._current_backup_dir = ""
        self._backups = MeasurementBackups(self)
        self._backups.status_changed.connect(self._set_backup_status)
        self._current_run_simulated = False
        self._plot_traces: dict[str, deque[float]] = {
            "step": deque(maxlen=self._TRACE_LIMIT),
            "moment": deque(maxlen=self._TRACE_LIMIT),
            "dec": deque(maxlen=self._TRACE_LIMIT),
            "inc": deque(maxlen=self._TRACE_LIMIT),
            "susceptibility": deque(maxlen=self._TRACE_LIMIT),
        }
        self._completed_steps: list[MeasurementStep] = []
        self._plot_curves: dict[str, object] = {}
        self._plot_graph: object | None = None
        self._plot_fallback: MeasurementTraceWidget | None = None
        self._last_run_error = False
        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        root.addWidget(self._build_sample_strip())

        body = QtWidgets.QHBoxLayout()
        body.setContentsMargins(14, 10, 14, 10)
        body.setSpacing(10)
        body.addWidget(self._build_controls_card(), 22)
        body.addWidget(self._build_readings_card(), 42)
        body.addWidget(self._build_plot_card(), 36)
        root.addLayout(body, 1)

        root.addWidget(self._build_warning_strip())
        self._backups.pending_changed.connect(self._set_pending_backups)
        QtCore.QTimer.singleShot(0, self, self._backups.refresh_pending)

    # ── Sample info strip ─────────────────────────────────────────────────────
    def _build_sample_strip(self) -> QtWidgets.QFrame:
        strip = QtWidgets.QFrame()
        strip.setObjectName("header")
        strip.setFixedHeight(44)
        hl = QtWidgets.QHBoxLayout(strip)
        hl.setContentsMargins(18, 0, 18, 0)
        hl.setSpacing(16)

        def _pill(name: str, default: str) -> QtWidgets.QLabel:
            lbl = QtWidgets.QLabel(default)
            lbl.setObjectName("valuePill")
            setattr(self, name, lbl)
            return lbl

        for label_text, attr, default in [
            ("Sample:", "_meas_sample", "—"),
            ("Depth:",  "_meas_depth",  "—"),
            ("Step:",   "_meas_step",   "— / —"),
            ("Treatment:", "_meas_treat", "—"),
        ]:
            hl.addWidget(QtWidgets.QLabel(label_text))
            hl.addWidget(_pill(attr, default))
        hl.addStretch()
        return strip

    # ── Controls ──────────────────────────────────────────────────────────────
    def _build_controls_card(self) -> QtWidgets.QFrame:
        card = QtWidgets.QFrame()
        card.setObjectName("card")
        cl = QtWidgets.QVBoxLayout(card)
        cl.setContentsMargins(14, 14, 14, 14)
        cl.setSpacing(8)

        hdr = QtWidgets.QLabel("CONTROLS")
        hdr.setObjectName("sectionHdr")
        cl.addWidget(hdr)

        self._start_btn = QtWidgets.QPushButton("▶  Start / Resume")
        self._start_btn.setObjectName("accent")
        self._pause_btn = QtWidgets.QPushButton("⏸  Pause Run")
        self._halt_btn  = QtWidgets.QPushButton("■  Halt Run")
        self._save_run_btn = QtWidgets.QPushButton("Save and Stop After Step")
        self._save_run_btn.setEnabled(False)
        self._continue_run_btn = QtWidgets.QPushButton("Continue Saved Run")
        self._review_run_btn = QtWidgets.QPushButton('Review Interrupted Run')
        self._halt_btn.setStyleSheet(
            "QPushButton { color: #b91c1c; }"
            "QPushButton:hover { background: rgba(220,38,38,0.10); }"
        )
        self._print_btn = QtWidgets.QPushButton("🖨  Print")
        self._print_btn.clicked.connect(self._print_current_view)
        self._plots_btn = QtWidgets.QPushButton("📈  Show Plots")
        self._plots_btn.clicked.connect(self._show_plots)
        self._start_btn.clicked.connect(self._on_start)
        self._pause_btn.clicked.connect(self._on_pause)
        self._halt_btn.clicked.connect(self._on_halt)
        self._save_run_btn.clicked.connect(self._request_checkpoint)
        self._continue_run_btn.clicked.connect(self._continue_saved_run)
        self._review_run_btn.clicked.connect(self._review_interrupted_run)

        for btn in (self._start_btn, self._pause_btn, self._halt_btn, self._save_run_btn, self._continue_run_btn,
                    self._review_run_btn,
                    self._print_btn, self._plots_btn):
            cl.addWidget(btn)

        cl.addSpacing(10)

        # Coordinate frame
        coord_hdr = QtWidgets.QLabel("COORDINATES")
        coord_hdr.setObjectName("sectionHdr")
        cl.addWidget(coord_hdr)

        self._coord_core = QtWidgets.QRadioButton("Core")
        self._coord_geo  = QtWidgets.QRadioButton("Geographic")
        self._coord_bed  = QtWidgets.QRadioButton("Bedding")
        self._coord_core.setChecked(True)
        for rb in (self._coord_core, self._coord_geo, self._coord_bed):
            cl.addWidget(rb)
            rb.toggled.connect(self._on_coordinate_changed)

        cl.addSpacing(10)
        disp_hdr = QtWidgets.QLabel("DISPLAY")
        disp_hdr.setObjectName("sectionHdr")
        cl.addWidget(disp_hdr)
        self._chk_susc   = QtWidgets.QCheckBox("Susceptibility")
        self._chk_moment = QtWidgets.QCheckBox("Moment magnitude")
        self._chk_moment.setChecked(True)
        cl.addWidget(self._chk_susc)
        cl.addWidget(self._chk_moment)

        cl.addStretch()

        hide_btn = QtWidgets.QPushButton("↩  Back to Dashboard")
        hide_btn.clicked.connect(lambda: self._goto("dashboard"))
        cl.addWidget(hide_btn)
        return card

    # ── Live readings + stats ─────────────────────────────────────────────────
    def _build_readings_card(self) -> QtWidgets.QFrame:
        outer = QtWidgets.QFrame()
        outer.setObjectName("card")
        ov = QtWidgets.QVBoxLayout(outer)
        ov.setContentsMargins(14, 14, 14, 14)
        ov.setSpacing(10)

        # ── Raw SQUID ──
        squid_hdr = QtWidgets.QLabel("RAW SQUID  (A/m × 10⁻⁷)")
        squid_hdr.setObjectName("sectionHdr")
        ov.addWidget(squid_hdr)

        squid_grid = QtWidgets.QGridLayout()
        squid_grid.setSpacing(6)
        for col, axis in enumerate(("X", "Y", "Z")):
            lbl = QtWidgets.QLabel(axis)
            lbl.setObjectName("readLbl")
            lbl.setAlignment(QtCore.Qt.AlignCenter)
            val = QtWidgets.QLabel("—")
            val.setObjectName("valueMonospace")
            val.setAlignment(QtCore.Qt.AlignCenter)
            val.setMinimumWidth(90)
            squid_grid.addWidget(lbl, 0, col)
            squid_grid.addWidget(val, 1, col)
            setattr(self, f"_squid_{axis.lower()}", val)
        ov.addLayout(squid_grid)

        ov.addWidget(_hline())

        # ── Calculated ──
        calc_hdr = QtWidgets.QLabel("CALCULATED VALUES")
        calc_hdr.setObjectName("sectionHdr")
        ov.addWidget(calc_hdr)

        calc_grid = QtWidgets.QGridLayout()
        calc_grid.setSpacing(6)
        calc_fields = [
            ("Dec (°)",       "_calc_dec"),
            ("Inc (°)",       "_calc_inc"),
            ("Moment (A·m²)", "_calc_moment"),
            ("CSD",           "_calc_csd"),
        ]
        for i, (label, attr) in enumerate(calc_fields):
            r, c = divmod(i, 2)
            lbl = QtWidgets.QLabel(label)
            lbl.setObjectName("readLbl")
            val = QtWidgets.QLabel("—")
            val.setObjectName("valueMonospace")
            val.setAlignment(QtCore.Qt.AlignCenter)
            calc_grid.addWidget(lbl, r * 2,     c)
            calc_grid.addWidget(val, r * 2 + 1, c)
            setattr(self, attr, val)
        ov.addLayout(calc_grid)

        ov.addWidget(_hline())

        # ── Stats ──
        stats_hdr = QtWidgets.QLabel("MEASUREMENT STATS")
        stats_hdr.setObjectName("sectionHdr")
        ov.addWidget(stats_hdr)

        stats_grid = QtWidgets.QGridLayout()
        stats_grid.setSpacing(4)
        stats_grid.setColumnMinimumWidth(1, 80)
        stats_grid.setColumnMinimumWidth(3, 80)

        def _stat(r: int, c: int, label: str, attr: str) -> None:
            lbl = QtWidgets.QLabel(label)
            lbl.setObjectName("readLbl")
            val = QtWidgets.QLabel("—")
            val.setObjectName("valuePill")
            val.setAlignment(QtCore.Qt.AlignCenter)
            stats_grid.addWidget(lbl, r, c)
            stats_grid.addWidget(val, r, c + 1)
            setattr(self, attr, val)

        # 4-Position deltas
        for col, axis in enumerate(("X", "Y", "Z")):
            stats_grid.addWidget(_axis_hdr(f"Δ{axis} (emu)"), 0, col * 2, 1, 2)
        for col, axis in enumerate(("X", "Y", "Z")):
            _stat(1, col * 2, "", f"_delta_{axis.lower()}")
        for col, axis in enumerate(("X", "Y", "Z")):
            stats_grid.addWidget(_axis_hdr(f"Δ{axis}/M"), 2, col * 2, 1, 2)
        for col, axis in enumerate(("X", "Y", "Z")):
            _stat(3, col * 2, "", f"_ratio_{axis.lower()}")

        stats_grid.addWidget(_hline_w(), 4, 0, 1, 6)

        _stat(5, 0, "Avg Moment", "_avg_moment")
        _stat(5, 2, "Avg Dec",    "_avg_dec")
        _stat(5, 4, "Avg Inc",    "_avg_inc")
        _stat(6, 0, "CSD",        "_avg_csd")
        _stat(7, 0, "Sig/Drift",  "_sig_drift")
        _stat(7, 2, "Sig/Holder", "_sig_holder")
        _stat(7, 4, "Sig/Induced","_sig_induced")
        _stat(8, 0, "Holder",     "_holder_id")
        _stat(8, 2, "Holder |M|", "_holder_moment")
        _stat(8, 4, "Holder age", "_holder_age")
        self._holder_summary = QtWidgets.QLabel()
        self._holder_summary.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self._holder_summary.setWordWrap(True)
        stats_grid.addWidget(self._holder_summary, 9, 0, 1, 6)

        ov.addLayout(stats_grid)
        ov.addStretch()
        return outer

    # ── Live plot ─────────────────────────────────────────────────────────────
    def _build_plot_card(self) -> QtWidgets.QFrame:
        card = QtWidgets.QFrame()
        card.setObjectName("card")
        cl = QtWidgets.QVBoxLayout(card)
        cl.setContentsMargins(14, 14, 14, 14)
        cl.setSpacing(8)

        hdr = QtWidgets.QLabel("MOMENT vs. TREATMENT STEP")
        hdr.setObjectName("sectionHdr")
        cl.addWidget(hdr)

        if pg is None:
            self._plot_fallback = MeasurementTraceWidget()
            self._plot_fallback.setToolTip(
                "Built-in live quicklook. Install pyqtgraph for interactive pan and zoom."
            )
            cl.addWidget(self._plot_fallback, 1)
        else:
            self._plot_graph = pg.GraphicsLayoutWidget()
            self._plot_graph.setBackground("#fffdf8")
            self._plot_graph.setMinimumHeight(310)
            moment_plot = self._plot_graph.addPlot(row=0, col=0, title="Moment trace")
            zij_plot = self._plot_graph.addPlot(row=1, col=0, title="Live Zijderveld")
            moment_plot.showGrid(x=True, y=True, alpha=0.16)
            zij_plot.showGrid(x=True, y=True, alpha=0.16)
            moment_plot.setLabel("left", "Moment", units="A·m²")
            moment_plot.setLabel("bottom", "Step")
            zij_plot.setLabel("left", "Inc", units="°")
            zij_plot.setLabel("bottom", "Dec", units="°")
            moment_plot.addLegend(offset=(8, 8))
            zij_plot.addLegend(offset=(8, 8))
            self._plot_curves["moment"] = moment_plot.plot(
                pen=pg.mkPen("#7a0219", width=2),
                name="Moment",
            )
            self._plot_curves["susceptibility"] = moment_plot.plot(
                pen=pg.mkPen("#d69f00", width=1, style=QtCore.Qt.PenStyle.DotLine),
                name="Susceptibility",
            )
            self._plot_curves["zij"] = zij_plot.plot(
                pen=pg.mkPen("#31566d", width=2),
                symbol="+",
                symbolSize=8,
                symbolPen=pg.mkPen("#0f766e"),
                symbolBrush=pg.mkBrush("#0f766e"),
            )
            cl.addWidget(self._plot_graph, 1)

        stats_btn = QtWidgets.QPushButton("📊  Show Stats Window")
        stats_btn.clicked.connect(self._show_plots)
        cl.addWidget(stats_btn)
        return card

    # ── Quality warning strip ─────────────────────────────────────────────────
    def _build_warning_strip(self) -> QtWidgets.QWidget:
        w = QtWidgets.QWidget()
        hl = QtWidgets.QVBoxLayout(w)
        hl.setContentsMargins(14, 4, 14, 8)
        hl.setSpacing(8)

        self._warn_orange = QtWidgets.QLabel(
            "⚠  Noise is 1–5× the moment — measurement quality may be poor"
        )
        self._warn_orange.setObjectName("warnOrange")
        self._warn_orange.hide()

        self._warn_red = QtWidgets.QLabel(
            "⛔  Noise > 5× the moment — consider re-measuring manually"
        )
        self._warn_red.setObjectName("warnRed")
        self._warn_red.hide()

        hl.addWidget(self._warn_orange)
        hl.addWidget(self._warn_red)
        self._backup_status = QtWidgets.QLabel()
        self._backup_status.setAccessibleName("Measurement backup status")
        self._backup_status.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self._backup_status.setWordWrap(True)
        self._backup_status.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        self._backup_status.hide()
        hl.addWidget(self._backup_status)
        self._retry_backup_btn = QtWidgets.QPushButton("Retry Pending Backups")
        self._retry_backup_btn.setToolTip("Retry copies for the backup folder configured in Settings")
        self._retry_backup_btn.clicked.connect(self._retry_pending_backups)
        self._retry_backup_btn.hide()
        hl.addWidget(self._retry_backup_btn, alignment=QtCore.Qt.AlignmentFlag.AlignLeft)
        return w

    @QtCore.Slot(int)
    def _set_pending_backups(self, count: int) -> None:
        self._retry_backup_btn.setText(f"Retry Pending Backups ({count})")
        self._retry_backup_btn.setVisible(count > 0)

    @QtCore.Slot()
    def _retry_pending_backups(self) -> None:
        config = getattr(self.window(), "config", None)
        destination = str(getattr(getattr(config, "general", None), "backup_dir", "")).strip()
        self._backups.retry_pending(destination)

    @QtCore.Slot(str, bool)
    def _set_backup_status(self, message: str, warning: bool) -> None:
        self._backup_status.setObjectName("warnOrange" if warning else "")
        self._backup_status.style().unpolish(self._backup_status)
        self._backup_status.style().polish(self._backup_status)
        self._backup_status.setText(message)
        self._backup_status.show()

    # ── Dialog launchers ──────────────────────────────────────────────────────
    def _show_plots(self) -> None:
        from rapid_main.dialogs import PlotsDialog  # avoid circular at module load
        dialog = PlotsDialog(self)
        self._apply_completed_steps_to_plots(dialog)
        dialog.exec()

    def _print_current_view(self) -> bool:
        sample = self._current_sample or "UNKNOWN"
        return print_widget_snapshot(
            self,
            self,
            title=f"RAPID measurement — {sample}",
        )

    def _apply_completed_steps_to_plots(self, dialog: object) -> bool:
        if not self._completed_steps or not hasattr(dialog, "set_data"):
            return False
        vectors = []
        for step in self._completed_steps:
            dec, inc = self._selected_direction(step)
            vectors.append(angular3d_to_viewer_cartesian3d(Angular3D(dec, inc, step.moment)))
        frame = "specimen"
        if self._coord_geo.isChecked():
            frame = "geographic"
        elif self._coord_bed.isChecked():
            frame = "tilt-corrected"
        dialog.set_data(
            [vector.x for vector in vectors],
            [vector.y for vector in vectors],
            [vector.z for vector in vectors],
            [step.demag_label for step in self._completed_steps],
            simulated=self._current_run_simulated,
            coordinate_frame=frame,
            provenance_statement=(
                "Current run used a simulated backend; not hardware evidence."
                if self._current_run_simulated
                else "Current measurement run."
            ),
        )
        return True

    # ── Worker control ────────────────────────────────────────────────────────

    def _on_start(self) -> None:
        self.start_measurement_for_sample(self._current_sample)

    def _continue_saved_run(self) -> None:
        self.start_measurement_for_sample(self._current_sample, continue_saved=True)

    def _review_interrupted_run(self) -> None:
        mw = self.window()
        active = getattr(mw, '_has_active_automation', lambda: False)
        if self._worker is not None or active():
            QtWidgets.QMessageBox.warning(self, 'Interrupted Run', 'Finish current station work before reviewing an interruption.')
            return
        sample = self._current_sample
        cfg = getattr(mw, 'config', None)
        profile = config_fingerprint(cfg) if cfg is not None else ''
        general = getattr(cfg, 'general', None)
        backend = _resolve_measurement_backend(mw, NoCommBackend()) or NoCommBackend()
        simulated = bool(getattr(backend, 'simulated', False))
        operator = str(getattr(general, 'operator', '')).strip()
        if simulated and not operator:
            operator = 'No-Communication operator'
        root = Path(getattr(general, 'data_dir', '') or Path.home() / 'RAPID_data')
        try:
            output = specimen_run_directory(root, sample)
            published = output / SIMULATED_SUBDIR if simulated else output
            attempt = reconcile_manual_run(published, sample)
            if attempt is None:
                QtWidgets.QMessageBox.information(self, 'Interrupted Run', 'There is no unresolved manual run for this specimen and mode.')
                return
            if not operator:
                QtWidgets.QMessageBox.warning(self, 'Interrupted Run', 'Sign in before recording a live interruption review.')
                return
            inspection = QtWidgets.QMessageBox(self)
            inspection.setWindowTitle('Review Interrupted Run')
            inspection.setTextFormat(QtCore.Qt.TextFormat.PlainText)
            inspection.setText(f'Interrupted manual measurement for {sample}')
            inspection.setInformativeText('Inspect the original record and establish the specimen and station disposition before recording your review.')
            inspection.setDetailedText(attempt.describe())
            inspection.setStandardButtons(QtWidgets.QMessageBox.StandardButton.Ok | QtWidgets.QMessageBox.StandardButton.Cancel)
            inspection.setDefaultButton(QtWidgets.QMessageBox.StandardButton.Cancel)
            inspection.button(QtWidgets.QMessageBox.StandardButton.Ok).setText('Record Review…')
            if inspection.exec() != QtWidgets.QMessageBox.StandardButton.Ok:
                return
            notes, confirmed = QtWidgets.QInputDialog.getMultiLineText(self, 'Record Interruption Review',
                'Record the specimen condition, station recovery outcome, and how you will handle this attempt.')
            if not confirmed:
                return
            if (active() or self._worker is not None or sample != self._current_sample
                    or cfg is not getattr(mw, 'config', None)
                    or (cfg is not None and config_fingerprint(cfg) != profile)
                    or bool(getattr(_resolve_measurement_backend(mw, backend), 'simulated', False)) != simulated):
                raise ValueError('The selected specimen, station mode, or operator changed. Open the review again.')
            receipt = acknowledge_interruption(attempt, operator=operator, notes=notes)
            if hasattr(mw, 'set_status'):
                mw.set_status(f'Interrupted run review recorded at {receipt}')
        except (OSError, ValueError, HardwareSafetyError) as exc:
            QtWidgets.QMessageBox.warning(self, 'Interrupted Run', str(exc))

    def _request_checkpoint(self) -> None:
        if self._worker is not None:
            self._worker.request_checkpoint()
            self._save_run_btn.setEnabled(False)
            mw = self.window()
            if hasattr(mw, 'set_status'):
                mw.set_status('Save requested. Resume the paused run to finish this step.' if self._worker.is_paused
                              else 'Save requested. RAPID will finish this step, then return safely.')

    def start_measurement_for_sample(
        self,
        sample: str,
        *,
        queue_run: bool = False,
        owner: str | None = None,
        continue_saved: bool = False,
    ) -> bool:
        """Start a full run for a given specimen name.

        Parameters
        ----------
        sample:
            Specimen name to measure.
        queue_run:
            True when the call originates from queue automation. Queue-driven
            calls should not cancel an active queue run.
        """
        owner = owner or ("queue_workflow" if queue_run else "measurement_panel")
        if self._worker is not None and self._worker.is_paused and not continue_saved:
            self._worker.resume()
            return True
        if self._worker is not None and self._worker.isRunning():
            return False  # already running

        mw = self.window()
        cfg = getattr(mw, "config", None)
        thermal_plan = getattr(mw, "_thermal_routine_plan", None) if not queue_run else None
        external_workflow = thermal_plan is not None and getattr(getattr(cfg, "general", None), "nocomm", None) is False
        active_workflow = getattr(mw, "_has_active_automation", lambda: False)
        if continue_saved and (queue_run or thermal_plan is not None or active_workflow()):
            QtWidgets.QMessageBox.warning(self, 'Saved Run', 'Select the original manual sequence while the station is idle.')
            return False
        if external_workflow and active_workflow():
            QtWidgets.QMessageBox.warning(self, "Station Busy", "Finish the active workflow before measuring an external thermal step.")
            return False
        if hasattr(mw, "cancel_queue_run") and not queue_run and not external_workflow and not continue_saved:
            mw.cancel_queue_run("Manual run started.")

        labels = getattr(mw, "_sequence_labels", [])
        queue_source = None
        queue_metadata = None
        queue_provenance = None
        queue_averages = 1
        queue_side = None
        external_heating = None
        if queue_run and hasattr(mw, 'queue_measurement_labels'):
            try:
                labels = mw.queue_measurement_labels(sample)
                if hasattr(mw, 'queue_measurement_avg_steps'):
                    queue_averages = validate_average_count(mw.queue_measurement_avg_steps(sample))
                if hasattr(mw, 'queue_measurement_source'):
                    queue_source = mw.queue_measurement_source(sample)
                if hasattr(mw, 'queue_measurement_metadata'):
                    queue_metadata = mw.queue_measurement_metadata(sample)
                if hasattr(mw, 'queue_measurement_provenance'):
                    queue_provenance = mw.queue_measurement_provenance(sample)
                if hasattr(mw, 'queue_external_heating'):
                    external_heating = mw.queue_external_heating(sample)
                if hasattr(mw, 'queue_measurement_side'):
                    queue_side = mw.queue_measurement_side(sample)
                if queue_provenance is not None:
                    if queue_metadata is None:
                        raise ValueError('Queue source provenance requires its original resolved metadata.')
                    validate_specimen_provenance(queue_provenance, queue_metadata.meta)
            except Exception as exc:
                mw.set_status('Queue sequence cannot start: ' + str(exc))
                return False
        if not labels:
            QtWidgets.QMessageBox.warning(
                self, "No Sequence",
                "No measurement sequence is loaded.\n"
                "Go to the Sequence panel and generate or load a step list first.",
            )
            return False

        backend = _resolve_measurement_backend(mw, NoCommBackend()) or NoCommBackend()
        self._current_run_simulated = bool(getattr(backend, "simulated", False))
        op = cfg.general.operator if cfg else ""
        out = Path(cfg.general.data_dir) if cfg and cfg.general.data_dir else Path.home() / "RAPID_data"
        try:
            resolution = queue_metadata or resolve_specimen_meta(sample,
                sample_dir=(queue_source[0].parent if queue_source else (cfg.general.sample_dir if cfg else None)),
                data_dir=(None if queue_source else (cfg.general.data_dir if cfg else None)),
                registrations=(queue_source[1] if queue_source else getattr(mw, "sample_registrations", None)))
            meta = resolution.meta
            run_output_dir = specimen_run_directory(out, meta.name, queue_source[0] if queue_source else None)
            validate_measurement_output(run_output_dir, meta.name, simulated=self._current_run_simulated)
            published = run_output_dir / SIMULATED_SUBDIR if self._current_run_simulated else run_output_dir
            if queue_side is not None and queue_side.is_up:
                published = queue_side.up_directory(published)
        except (OSError, ValueError) as exc:
            QtWidgets.QMessageBox.warning(self, "Invalid Specimen Path", str(exc))
            return False
        checkpoint_profile = (config_fingerprint(cfg) if cfg is not None and not queue_run
                              and thermal_plan is None and meta.name != 'UNKNOWN' else '')
        saved = None
        try:
            if not queue_run:
                if reconcile_manual_run(published, meta.name) is not None:
                    QtWidgets.QMessageBox.warning(self, 'Interrupted Run',
                        'Open Review Interrupted Run for this specimen before starting another measurement.')
                    return False
                saved = pending_checkpoint(published)
            if continue_saved:
                if saved is None or not checkpoint_profile:
                    QtWidgets.QMessageBox.information(self, 'Saved Run', 'There is no saved run for this specimen and mode.')
                    return False
                if QtWidgets.QMessageBox.question(self, 'Continue Saved Run',
                        f'Confirm that {meta.name} is the original specimen, has the original orientation, '
                        'and has received no treatment since the saved step.',
                        QtWidgets.QMessageBox.StandardButton.Yes | QtWidgets.QMessageBox.StandardButton.Cancel,
                        QtWidgets.QMessageBox.StandardButton.Cancel) != QtWidgets.QMessageBox.StandardButton.Yes:
                    return False
                if (active_workflow() or self._worker is not None or getattr(mw, 'config', None) is not cfg
                        or config_fingerprint(cfg) != checkpoint_profile or _resolve_measurement_backend(mw, backend) is not backend):
                    raise ValueError('The active station or configuration changed. Review the saved run again.')
            elif saved is not None:
                if QtWidgets.QMessageBox.warning(self, 'Saved Run',
                        f'{meta.name} has a saved sequence. Use Continue Saved Run to keep it, or discard it to start over.',
                        QtWidgets.QMessageBox.StandardButton.Discard | QtWidgets.QMessageBox.StandardButton.Cancel,
                        QtWidgets.QMessageBox.StandardButton.Cancel) != QtWidgets.QMessageBox.StandardButton.Discard:
                    return False
                discard_checkpoint(published, meta.name, saved)
        except (OSError, ValueError, HardwareSafetyError) as exc:
            QtWidgets.QMessageBox.warning(self, 'Saved Run', str(exc))
            return False
        external_thermal = None
        if external_workflow:
            op = op.strip()
            if not op or meta.name == "UNKNOWN" or self._current_run_simulated:
                QtWidgets.QMessageBox.warning(self, "Thermal Measurement",
                    "Sign in, select a named specimen, and verify that live SQUID mode is available.")
                return False
            selected_sample = self._current_sample
            dialog = ExternalThermalDialog(self, thermal_plan, meta.name, op)
            accepted = dialog.exec() == QtWidgets.QDialog.DialogCode.Accepted
            external_thermal = dialog.treatment
            dialog.deleteLater()
            if not accepted:
                return False
            if (getattr(mw, "_thermal_routine_plan", None) is not thermal_plan or active_workflow()
                    or self._current_sample != selected_sample or getattr(mw, "config", None) is not cfg
                    or cfg.general.nocomm is not False or cfg.general.operator.strip() != op
                    or _resolve_measurement_backend(mw, backend) is not backend):
                QtWidgets.QMessageBox.warning(self, "Thermal Measurement",
                    "The station or reviewed plan changed. Start the measurement again.")
                return False
            labels = [external_thermal.label]
        admit = getattr(mw, "admit_treatment_plan", None)
        treated = labels[1:] if external_heating is not None else labels
        if (external_thermal is None and (queue_side is None or queue_side.is_up) and callable(admit)
                and not admit(treated)):
            return False
        if resolution.defaulted_fields:
            self._on_preflight_warning("Specimen metadata defaulted for: "
                + ", ".join(resolution.defaulted_fields)
                + ". Check the specimen header or sample index before archiving.")
        try:
            self._last_run_error = False
            self._clear_measurement_plot()
            if external_thermal is not None:
                self._leases.append(mw.acquire_devices(("measurement", "changer", "af_demag", "squid", "vacuum"),
                                                       owner, allow_reentrant=False))
            else:
                self._acquire_ownerships(mw, owner=owner, queue_run=queue_run,
                                         needs_susceptibility=any(str(label).strip().upper() == "SUSC" for label in labels))
        except DeviceOwnershipError as exc:
            QtWidgets.QMessageBox.warning(self, "Device Busy", str(exc))
            return False

        self.set_specimen_context(sample)

        self._current_output_dir = published
        self._current_backup_dir = (str(getattr(cfg.general, "backup_dir", "")).strip()
                                    if cfg and (queue_side is None or not queue_side.is_up) else "")
        run_id = (queue_side.run_id if queue_side is not None else
                  f"{meta.name}-{datetime.now().strftime('%Y%m%dT%H%M%S')}-{uuid.uuid4().hex}")
        routine_context = None
        thermal_context = None
        rockmag_plan = getattr(mw, "_rockmag_routine_plan", None)
        if rockmag_plan is not None:
            routine_context = rockmag_plan.to_artifact(
                run_context=run_id,
                operator=op,
                notes="Compiled sequence executed by MeasurementWorker.",
            )
        if thermal_plan is not None:
            thermal_context = thermal_plan.to_artifact(
                run_context=run_id,
                operator=op,
                notes=(
                    "Operator-attested furnace treatment for a measured specimen step."
                    if external_thermal is not None else "Reviewed thermal planning context for simulation."
                ),
            )
        try:
            calibration_records = CalibrationRegistry.default().provenance_refs()
        except CalibrationRegistryError as exc:
            calibration_records = []
            self._on_preflight_warning(
                f"Calibration registry could not be verified: {exc}. "
                "The measurement bundle will contain no approved calibration record IDs."
            )
        if not calibration_records:
            self._on_preflight_warning(
                "No active, unexpired calibration records are registered. The measurement "
                "bundle will preserve this as an empty calibration-record list."
            )

        # As in VB6, results join the sample's own files beside its .sam file. Practice runs never touch them.
        sample_folder = (queue_source[0].parent if queue_source
                         else Path(cfg.general.sample_dir) if cfg and cfg.general.sample_dir else None)
        instrument = cfg.general.instrument_name.strip() if cfg else ""
        sample_files = None
        if not self._current_run_simulated and sample_folder is not None and (
                (queue_source and queue_source[0].suffix.lower() == ".sam")
                or contained_path(sample_folder, meta.name).is_file()):
            sample_files = SampleFiles(sample_folder, out / PENDING_DIRECTORY, instrument=instrument,
                                       backup=cfg.general.backup_dir.strip() if cfg else None)

        try:
            self._worker = MeasurementWorker(
                meta=meta,
                labels=labels,
                output_dir=run_output_dir,
                backend=backend,
                operator=op,
                samples_per_position=queue_averages if queue_run else max(
                    1,
                    int(getattr(getattr(cfg, "squid", None), "samples_per_pos", 1)),
                ),
                run_id=run_id,
                calibration_records=calibration_records,
                communication_sources=(
                    getattr(mw, "_vacuum_backend", None),
                    getattr(mw, "_susceptibility_backend", None),
                ),
                routine_context=routine_context,
                thermal_context=thermal_context,
                specimen_provenance=queue_provenance,
                pulse_irm_confirmation=(mw.queue_pulse_confirmation()
                                        if queue_run and hasattr(mw, 'queue_pulse_confirmation') else None),
                queue_side=queue_side,
                external_thermal=external_thermal,
                external_heating=external_heating,
                checkpoint_profile=checkpoint_profile,
                track_manual=cfg is not None and not queue_run and meta.name != 'UNKNOWN',
                continue_from=saved if continue_saved else None,
                sample_files=sample_files,
                instrument=instrument,
                instrument_monitor=getattr(mw, "_instrument_monitor", None),
                twin_feed=getattr(mw, "measurement_twin_feed", lambda: None)(),
                parent=self,
            )
        except (OSError, ValueError) as exc:
            self._release_measurement_ownership()
            QtWidgets.QMessageBox.warning(self, "Measurement Setup", str(exc))
            return False
        self._worker.step_started.connect(self._on_step_started)
        self._worker.step_complete.connect(self._on_step_complete)
        self._worker.checkpoint_loaded.connect(self._load_saved_steps)
        self._worker.run_finished.connect(self._on_run_finished)
        self._worker.finished.connect(self._settle_measurement_worker)
        self._worker.preflight_warning.connect(self._on_preflight_warning)
        self._worker.error_occurred.connect(self._on_error)
        self._worker.phase_changed.connect(self._on_phase_changed)
        self._save_run_btn.setEnabled(bool(checkpoint_profile) and len(labels) > 1)
        self._continue_run_btn.setEnabled(False)
        self._review_run_btn.setEnabled(False)
        self._worker.start()

        if hasattr(mw, "start_run"):
            mw.start_run(labels)
        if hasattr(mw, "set_flow_state"):
            mw.set_flow_state("running")
        return True

    @QtCore.Slot(object)
    def _load_saved_steps(self, steps) -> None:
        self._completed_steps.extend(steps)

    def toggle_pause(self) -> None:
        """Public entrypoint for toolbar/menu pause toggles."""
        self._on_pause()

    def halt_run(self) -> None:
        """Public entrypoint for pause/stop controls from other widgets."""
        self._on_halt()

    def is_active(self) -> bool:
        """Whether a worker exists and is currently running or paused."""
        return self._worker is not None

    def _on_pause(self) -> None:
        if self._worker is not None:
            if self._worker.is_paused:
                self._worker.resume()
                self._pause_btn.setText("⏸  Pause Run")
                if hasattr(self.window(), "set_flow_state"):
                    self.window().set_flow_state("running")
            else:
                self._worker.pause()
                self._pause_btn.setText("▶  Resume Run")
                if hasattr(self.window(), "set_flow_state"):
                    self.window().set_flow_state("paused")

    def _on_halt(self) -> None:
        if self._worker is not None:
            if hasattr(self.window(), "set_flow_state"):
                self.window().set_flow_state("halted")
            self._worker.halt()

    def set_specimen_context(
        self,
        sample: str,
        depth: str = "—",
        treatment: str = "—",
    ) -> None:
        """Update live measurement panel context for the active specimen."""
        self._current_sample = sample or "UNKNOWN"
        self._current_depth = depth or "—"
        self._current_treatment = treatment or "—"
        self._meas_sample.setText(self._current_sample)
        self._meas_depth.setText(self._current_depth)
        self._meas_treat.setText(self._current_treatment)

        mw = self.window()
        if hasattr(mw, "set_current_sample"):
            mw.set_current_sample(self._current_sample)

    @QtCore.Slot(int, str)
    def _on_step_started(self, idx: int, label: str) -> None:
        mw = self.window()
        total = len(self._worker._labels) if self._worker is not None else len(getattr(mw, "_sequence_labels", []))
        self._meas_step.setText(f"{idx + 1} / {total}")
        self._meas_treat.setText(label)
        if hasattr(mw, "set_step"):
            mw.set_step(label)
        if hasattr(mw, "advance_step") and idx > 0:
            mw.advance_step()

    @QtCore.Slot(object)
    def _on_step_complete(self, result: StepResult) -> None:
        step = result.step
        if step.core_orientation_available is False:
            self._coord_core.setChecked(True)
        for control in (self._coord_geo, self._coord_bed):
            available = step.core_orientation_available is not False
            control.setEnabled(available)
            control.setToolTip('' if available else 'Requires a specimen orientation header.')
        self._completed_steps.append(step)
        # Update raw SQUID display (scaled to 1e-7)
        scale = 1e7
        self.update_squid(
            f"{step.sdx * scale:.4f}",
            f"{step.sdy * scale:.4f}",
            f"{step.sdz * scale:.4f}",
        )
        # Update calculated values
        moment_Am2 = step.magn_moment_Am2()
        dec, inc = self._selected_direction(step)
        self.update_calculated(
            dec=f"{dec:.1f}",
            inc=f"{inc:.1f}",
            moment=f"{moment_Am2:.3e}",
            csd=f"{step.error_angle:.1f}°",
        )
        self._update_measurement_stats(
            step,
            result.cycle_stats,
            block_result=getattr(result, "block_result", None),
            holder_status=getattr(result, "holder_status", None),
            collection_stats=getattr(result, "collection_stats", None),
        )
        action = getattr(result, "holder_action", "")
        if action:
            line = f"{step.demag_label}: {action}"
            self._holder_summary.setText(f"{self._holder_summary.text()}\n{line}".strip())
            if result.block_result and not any(result.block_result.holder_average_raw):
                self._sig_holder.setText("N/A")
                self._sig_holder.setToolTip("No magnetic holder moment was subtracted.")
            log = getattr(self.window(), "log_event", None)
            if callable(log):
                log(line)
        self._plot_step_complete(result, moment_Am2=moment_Am2)

    def _selected_direction(self, step: MeasurementStep) -> tuple[float, float]:
        if self._coord_geo.isChecked():
            return step.gdec, step.ginc
        if self._coord_bed.isChecked():
            return step.sdec, step.sinc
        return step.crdec, step.crinc

    @QtCore.Slot(bool)
    def _on_coordinate_changed(self, checked: bool) -> None:
        if not checked or not self._completed_steps:
            return
        dec, inc = self._selected_direction(self._completed_steps[-1])
        self._calc_dec.setText(f'{dec:.1f}')
        self._calc_inc.setText(f'{inc:.1f}')
        self._avg_dec.setText(f'{dec:.1f} deg')
        self._avg_inc.setText(f'{inc:.1f} deg')
        count = len(self._plot_traces['step'])
        if count:
            self._plot_traces['dec'].clear()
            self._plot_traces['inc'].clear()
            for step in self._completed_steps[-count:]:
                dec, inc = self._selected_direction(step)
                self._plot_traces['dec'].append(dec)
                self._plot_traces['inc'].append(inc)
            self._refresh_measurement_plot()

    def _update_measurement_stats(
        self,
        step: MeasurementStep,
        cycle_stats: ReadingCycleStatistics | None,
        block_result: object | None = None,
        holder_status: object | None = None,
        collection_stats: object | None = None,
    ) -> None:
        """Render VB6-style cycle quality values from the current SQUID reads."""

        stats = cycle_stats or reading_cycle_statistics([(step.sdx, step.sdy, step.sdz)])
        moment = float(step.moment)
        self._avg_moment.setText(f"{moment:.3e} emu")
        dec, inc = self._selected_direction(step)
        self._avg_dec.setText(f"{dec:.1f} deg")
        self._avg_inc.setText(f"{inc:.1f} deg")
        self._avg_csd.setText(
            "N/A" if stats.directional_spread_deg is None else f"{stats.directional_spread_deg:.2f} deg"
        )

        ratios: list[float] = []
        for axis, delta in zip(("x", "y", "z"), stats.axis_ranges):
            getattr(self, f"_delta_{axis}").setText(f"{delta:.3e}")
            ratio = None if moment <= 0.0 else delta / moment
            getattr(self, f"_ratio_{axis}").setText("N/A" if ratio is None else f"{ratio:.2f}")
            if ratio is not None:
                ratios.append(ratio)

        if stats.signal_to_drift is None:
            self._sig_drift.setText("N/A")
        elif stats.signal_to_drift == float("inf"):
            self._sig_drift.setText("stable")
        else:
            self._sig_drift.setText(f"{stats.signal_to_drift:.2f}")

        self._update_holder_stats(collection_stats or block_result, holder_status)
        if collection_stats is not None:
            self._avg_csd.setText(f"{collection_stats.fischer_sd_deg:.2f} deg")
            self._avg_csd.setToolTip(f"Fischer circular SD across {collection_stats.position_count} positions "
                                   f"in {collection_stats.block_count} accepted blocks.")
            self._sig_drift.setText(f"{collection_stats.sig_drift:.2f}")
            self._sig_holder.setToolTip("Collection mean moment / mean block holder magnitude.")
            self._sig_induced.setToolTip("Collection mean moment / mean rotational asymmetry magnitude.")
        else:
            self._avg_csd.setToolTip(f"RMS directional spread across {stats.count} SQUID sample(s).")

        worst_ratio = max(ratios, default=0.0)
        self.set_warning("red" if worst_ratio > 5.0 else "orange" if worst_ratio > 1.0 else "")

    def _update_holder_stats(self, block_result: object | None, holder_status: object | None) -> None:
        """Render VB6 Sig/Holder and Sig/Induced plus holder identity and age.

        These stay ``N/A`` until a backend supplies a real bracketed block and
        an installed holder correction, so an operator can never read a stale
        or absent holder as a valid one.
        """

        if block_result is not None:
            self._sig_holder.setText(f"{float(block_result.sig_holder):.2f}")
            self._sig_holder.setToolTip("Average moment / holder moment for the last block.")
            self._sig_induced.setText(f"{float(block_result.sig_induced):.2f}")
            self._sig_induced.setToolTip("Average moment / rotational asymmetry for the last block.")
        else:
            self._sig_holder.setText("N/A")
            self._sig_holder.setToolTip(
                "Requires a bracketed measurement block from the active hardware backend."
            )
            self._sig_induced.setText("N/A")
            self._sig_induced.setToolTip(
                "Requires a bracketed measurement block from the active hardware backend."
            )

        self.show_holder_status(holder_status)

    def show_holder_status(self, holder_status: object | None) -> None:
        self._holder_summary.setText(getattr(holder_status, "summary", ""))
        if holder_status is None or not getattr(holder_status, "present", False):
            self._holder_id.setText("None")
            self._holder_id.setToolTip(
                getattr(holder_status, "reason", "") or "No holder measurement recorded."
            )
            self._holder_moment.setText("N/A")
            self._holder_age.setText("N/A")
            return

        valid = bool(getattr(holder_status, "valid", False))
        identity = str(getattr(holder_status, "holder_id", "") or "unknown")
        self._holder_id.setText(identity if valid else f"{identity} (invalid)")
        tooltip = str(getattr(holder_status, "record_version", "") or identity)
        reason = str(getattr(holder_status, "reason", "") or "")
        if getattr(holder_status, "simulated", False):
            tooltip = f"SIMULATED holder correction. {tooltip}"
        if reason:
            tooltip = f"{tooltip} - {reason}"
        self._holder_id.setToolTip(tooltip)

        magnitude = getattr(holder_status, "magnitude_emu", None)
        self._holder_moment.setText("N/A" if magnitude is None else f"{float(magnitude):.3e} emu")
        asymmetry = getattr(holder_status, "asymmetry_ratio", None)
        if asymmetry is not None:
            self._holder_moment.setToolTip(f"Induced/holder asymmetry ratio {float(asymmetry):.3f}")

        age = getattr(holder_status, "age_seconds", None)
        if age is None:
            self._holder_age.setText("N/A")
        elif age < 3600:
            self._holder_age.setText(f"{float(age) / 60.0:.0f} min")
        else:
            self._holder_age.setText(f"{float(age) / 3600.0:.1f} h")

    def _plot_step_complete(self, result: StepResult, *, moment_Am2: float) -> None:
        self._plot_traces["step"].append(float(result.step_idx + 1))
        self._plot_traces["moment"].append(moment_Am2)
        dec, inc = self._selected_direction(result.step)
        self._plot_traces["dec"].append(float(dec))
        self._plot_traces["inc"].append(float(inc))
        self._plot_traces["susceptibility"].append(float(result.susceptibility))
        self._refresh_measurement_plot()

    def _refresh_measurement_plot(self) -> None:
        steps = list(self._plot_traces["step"])
        if self._plot_fallback is not None:
            self._plot_fallback.set_series(
                steps,
                list(self._plot_traces["moment"]),
                list(self._plot_traces["dec"]),
                list(self._plot_traces["inc"]),
            )
        if not self._plot_curves:
            return
        if not steps:
            for curve in self._plot_curves.values():
                curve.setData([], [])
            return
        self._plot_curves["moment"].setData(
            steps,
            list(self._plot_traces["moment"]),
            skipFiniteCheck=True,
        )
        self._plot_curves["susceptibility"].setData(
            steps,
            list(self._plot_traces["susceptibility"]),
            skipFiniteCheck=True,
        )
        self._plot_curves["zij"].setData(
            list(self._plot_traces["dec"]),
            list(self._plot_traces["inc"]),
            skipFiniteCheck=True,
        )

    def _clear_measurement_plot(self) -> None:
        self._completed_steps.clear()
        for control in (self._coord_geo, self._coord_bed):
            control.setEnabled(True)
            control.setToolTip('')
        for trace in self._plot_traces.values():
            trace.clear()
        for curve in self._plot_curves.values():
            curve.setData([], [])
        if self._plot_fallback is not None:
            self._plot_fallback.clear()

    @QtCore.Slot(bool)
    def _on_run_finished(self, aborted: bool) -> None:
        self._pending_run_finished = aborted
        self._settle_measurement_worker()

    @QtCore.Slot()
    def _settle_measurement_worker(self) -> None:
        if self._pending_run_finished is None:
            return
        if self._worker is not None and self._worker.isRunning():
            self._worker_settle_timer.start(10)
            return
        self._worker_settle_timer.stop()
        aborted, self._pending_run_finished = self._pending_run_finished, None
        sample_name = self._current_sample
        saved_checkpoint = getattr(self._worker, 'checkpoint_saved', False)
        sidecar_error = getattr(self._worker, 'quicklook_error', '')
        if self._worker is not None:
            self._worker.deleteLater()
        self._worker = None
        self._pause_btn.setText("⏸  Pause Run")
        self._save_run_btn.setEnabled(False)
        self._continue_run_btn.setEnabled(True)
        self._review_run_btn.setEnabled(True)
        self._release_measurement_ownership()
        if not aborted and self._current_backup_dir and self._current_output_dir is not None:
            self._backups.submit(sample_name, self._current_output_dir, self._current_backup_dir)
        mw = self.window()
        if hasattr(mw, "stop_run"):
            mw.stop_run()
        msg = ('Run saved. Use Continue Saved Run to start the next step.' if saved_checkpoint
               else 'Run halted.' if aborted else 'Sequence complete!')
        if sidecar_error:
            msg = f"{msg} Quicklook could not be published: {sidecar_error}"
        if hasattr(mw, "set_status"):
            mw.set_status(msg)
        self.sample_run_finished.emit(aborted, sample_name)

    @QtCore.Slot(str)
    def _on_error(self, msg: str) -> None:
        self._last_run_error = True
        QtWidgets.QMessageBox.critical(self, "Measurement Error", msg)

    def take_last_run_error(self) -> bool:
        """Return and clear whether the most recent run reported an error."""
        had_error = self._last_run_error
        self._last_run_error = False
        return had_error

    @QtCore.Slot(str)
    def _on_phase_changed(self, phase: str) -> None:
        mw = self.window()
        if hasattr(mw, "set_flow_state"):
            if phase in {
                "running",
                "paused",
                "halted",
                "idle",
                "preflight",
                "loading",
                "treating",
                "positioning",
                "measuring",
                "validating",
                "saving",
                "returning",
                "complete",
                "error",
            }:
                mw.set_flow_state(phase)

    def _acquire_ownerships(
        self,
        window: object,
        *,
        owner: str,
        queue_run: bool,
        needs_susceptibility: bool = False,
    ) -> None:
        """Acquire runtime ownership for sample measurement and queue movement."""
        try:
            if hasattr(window, "acquire_measurement_device"):
                lease = window.acquire_measurement_device(owner)  # type: ignore[arg-type]
                self._leases.append(lease)

            if queue_run and hasattr(window, "acquire_device"):
                lease = window.acquire_device("changer", owner)  # type: ignore[arg-type]
                self._leases.append(lease)

            if needs_susceptibility and hasattr(window, "acquire_device"):
                lease = window.acquire_device("susceptibility", owner)  # type: ignore[arg-type]
                self._leases.append(lease)
        except Exception:
            self._release_measurement_ownership()
            raise

    def _release_measurement_ownership(self) -> None:
        for lease in reversed(self._leases):
            try:
                lease.release()
            except Exception:
                pass
        self._leases.clear()

    @QtCore.Slot(str)
    def _on_preflight_warning(self, msg: str) -> None:
        mw = self.window()
        if hasattr(mw, "set_status"):
            mw.set_status(f"Preflight warning: {msg}")

    # ── Public update API ─────────────────────────────────────────────────────
    def update_squid(self, x: str, y: str, z: str) -> None:
        self._squid_x.setText(x)
        self._squid_y.setText(y)
        self._squid_z.setText(z)

    def update_calculated(self, dec: str, inc: str, moment: str, csd: str) -> None:
        self._calc_dec.setText(dec)
        self._calc_inc.setText(inc)
        self._calc_moment.setText(moment)
        self._calc_csd.setText(csd)

    def set_warning(self, level: str) -> None:
        """level: '' | 'orange' | 'red'"""
        self._warn_orange.setVisible(level == "orange")
        self._warn_red.setVisible(level == "red")

    # ── Helpers ───────────────────────────────────────────────────────────────
    def _goto(self, key: str) -> None:
        mw = self.window()
        if hasattr(mw, "navigate_to"):
            mw.navigate_to(key)


def _hline() -> QtWidgets.QFrame:
    f = QtWidgets.QFrame()
    f.setFrameShape(QtWidgets.QFrame.HLine)
    f.setStyleSheet("color: rgba(122,2,25,0.12); margin: 2px 0;")
    return f


def _hline_w() -> QtWidgets.QWidget:
    w = QtWidgets.QWidget()
    w.setFixedHeight(1)
    w.setStyleSheet("background: rgba(122,2,25,0.12);")
    return w


def _axis_hdr(text: str) -> QtWidgets.QLabel:
    lbl = QtWidgets.QLabel(text)
    lbl.setObjectName("readLbl")
    lbl.setAlignment(QtCore.Qt.AlignCenter)
    return lbl


def _resolve_measurement_backend(
    window: object | None,
    fallback: MeasurementBackend,
) -> MeasurementBackend:
    """Resolve an active measurement backend from an owning window.

    This safely handles older call patterns and keeps startup flows resilient.
    """
    if window is not None:
        provider = getattr(window, "measurement_backend", None)
        if callable(provider):
            candidate = provider()
            required = ("read_squid", "set_demag_step", "read_susceptibility", "preflight", "is_available")
            if all(hasattr(candidate, attr) for attr in required):
                return candidate
    return fallback


