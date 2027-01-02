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
from rapidpy_common.config import DEFAULT_CSD_LIMIT_DEG
from rapidpy_common.io.sample_files import PENDING_DIRECTORY, SampleFiles
from rapid_main.magnetometer import csd_over_limit
from rapid_main.measurement_worker import MeasurementWorker, StepResult
from rapid_main.measurement_checkpoint import discard_checkpoint, pending_checkpoint
from rapid_main.manual_run_recovery import acknowledge_interruption, reconcile_manual_run
from rapid_main.live_block import LiveBlock, direction, quality
from rapid_main.panels.live_measurement import (AXIS_COLORS, BlockTable, ChangeTable, HolderCard, HolderNotice, LiveMeasurement,
                                                NoteLabel, PositionPlot, ResultsTable, Stereonet, Tile, Zijderveld, sci)
from rapid_main.panels.command_queue import RunTabs
from rapid_main.panels.live_panels import LivePanels
from rapid_main.run_record import RunRecord
from rapid_main.printing import print_widget_snapshot
from rapid_main.specimen_orientation import specimen_directions
from rapid_main.step_history import read_saved_steps, same_step, step_changes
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

    Layout, after VB6's window:
        Top strip  — sample, cup, step, direction, block, height
        Left       — live twin: lift cutaway and sample tray
        Middle     — the block being read, then VB6's averages and signal ratios
        Right      — directions, this sample's steps, and the run's results
        Bottom     — flow controls and quality warnings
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
        self._meta = None  # orientation of the sample being measured
        self._shown_block: tuple[LiveBlock, bool] | None = None
        self._saved_steps: list[MeasurementStep] = []  # earlier steps from the sample's own file
        self._plot_curves: dict[str, object] = {}
        self._plot_graph: object | None = None
        self._plot_fallback: MeasurementTraceWidget | None = None
        self._last_run_error = False
        self._live_context = dict
        self._run_steps: list[MeasurementStep] = []  # every finished step since the changer started
        self._live_shown = False
        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self._holder_notice = HolderNotice()
        notice = QtWidgets.QHBoxLayout()
        notice.setContentsMargins(14, 0, 14, 0)
        notice.addWidget(self._holder_notice)
        root.addLayout(notice)

        self._live = LiveMeasurement(self)
        self._live.block_changed.connect(self._show_live_block)
        # VB6's Measurement Window: readings and averages, the equal-area plot, then the Zijderveld plot.
        # Each part is a panel the operator can move and resize.
        self._panels = LivePanels()
        self._build_readings_panels()
        self._build_direction_panels()
        self._build_zijderveld_panels()
        self._panels.reset()
        root.addWidget(self._panels, 1)

        root.addWidget(self._build_warning_strip())
        self._backups.pending_changed.connect(self._set_pending_backups)
        QtCore.QTimer.singleShot(0, self, self._backups.refresh_pending)

    # ── Sample, controls, readings, averages, holder ──────────────────────────
    def _build_readings_panels(self) -> None:
        column = self._panels.add("live_sample", "SAMPLE")
        column.addLayout(self._build_sample_grid())
        column.addLayout(self._build_controls())
        column.addStretch(1)

        column = self._panels.add("live_readings", "READINGS")
        self._block_title = self._panels.title("live_readings")
        self._block_table = BlockTable()
        self._block_table.setToolTip("Zeros are as read. Positions have the baseline removed and are turned back to 0°. "
                                     "The holder is subtracted in the result below.")
        column.addWidget(self._block_table, 1)
        self._squid_x, self._squid_y, self._squid_z = self._block_table.mean
        self._block_note = NoteLabel()
        self._block_note.setObjectName("warnOrange")
        self._block_note.hide()
        column.addWidget(self._block_note)

        column = self._panels.add("live_result", "RESULT")
        self._result_title = self._panels.title("live_result")
        tiles = QtWidgets.QGridLayout()
        tiles.setSpacing(6)
        self._tiles = {}
        for row, place, span, caption_text, attr, tip in (
                (0, 0, 5, "Moment", "_avg_moment", "Mean moment"),
                (0, 5, 2, "Dec", "_avg_dec", "Declination in the chosen coordinates"),
                (0, 7, 2, "Inc", "_avg_inc", "Inclination in the chosen coordinates"),
                (0, 9, 3, "CSD", "_avg_csd", "Circular standard deviation of the four positions"),
                (1, 0, 4, "Signal / Drift", "_sig_drift", "Moment divided by the change between the two zeros"),
                (1, 4, 4, "Signal / Holder", "_sig_holder", "Moment divided by the holder's moment"),
                (1, 8, 4, "Signal / Induced", "_sig_induced",
                 "Moment divided by the part that does not turn with the sample")):
            tile = Tile(caption_text, tip, size=16)
            tiles.addWidget(tile, row, place, 1, span)
            self._tiles[attr] = tile
            setattr(self, attr, tile.value)
        for place in range(12):
            tiles.setColumnStretch(place, 1)
        column.addLayout(tiles)
        column.addStretch(1)

        column = self._panels.add("live_holder", "HOLDER")
        self._holder_card = HolderCard()
        self._holder_id = self._holder_card.identity.value
        self._holder_moment = self._holder_card.moment.value
        self._holder_age = self._holder_card.age.value
        self._holder_summary = self._holder_card.summary
        column.addWidget(self._holder_card)
        column.addStretch(1)

    def _build_sample_grid(self) -> QtWidgets.QGridLayout:
        grid = QtWidgets.QGridLayout()
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(3)

        def field(name: str, attr: str, row: int, place: int, span: int = 1) -> None:
            label = QtWidgets.QLabel(name)
            label.setStyleSheet("font-size: 12px; color: #6b5a5e;")
            value = QtWidgets.QLabel("—")
            value.setStyleSheet("font-size: 13px; font-weight: 700;")
            value.setAccessibleName(name.rstrip(":"))
            value.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Preferred)
            grid.addWidget(label, row, 2 * place)
            grid.addWidget(value, row, 2 * place + 1, 1, span)
            setattr(self, attr, value)

        field("Sample:", "_meas_sample", 0, 0)
        field("Block:", "_meas_block", 0, 1)
        field("Demag:", "_meas_treat", 0, 2)
        field("File path:", "_meas_file", 1, 0, 5)
        field("Measuring:", "_meas_direction", 2, 0)
        field("Step:", "_meas_step", 2, 1)
        field("Height:", "_meas_height", 2, 2)
        field("Cup #:", "_meas_cup", 3, 0)
        field("Depth:", "_meas_depth", 3, 1)
        for place, stretch in ((1, 4), (3, 3), (5, 3)):
            grid.setColumnStretch(place, stretch)
        return grid

    def _build_controls(self) -> QtWidgets.QGridLayout:
        grid = QtWidgets.QGridLayout()
        grid.setSpacing(6)
        self._start_btn = QtWidgets.QPushButton("▶  Start / Resume")
        self._start_btn.setObjectName("accent")
        self._halt_btn = QtWidgets.QPushButton("■  Halt Run")
        self._pause_btn = QtWidgets.QPushButton("⏸  Pause Run")
        self._save_run_btn = QtWidgets.QPushButton("Save and Stop After Step")
        self._save_run_btn.setEnabled(False)
        self._halt_btn.setStyleSheet(
            "QPushButton { color: #b91c1c; }"
            "QPushButton:hover { background: rgba(220,38,38,0.10); }"
        )
        self._start_btn.clicked.connect(self._on_start)
        self._pause_btn.clicked.connect(self._on_pause)
        self._halt_btn.clicked.connect(self._on_halt)
        self._save_run_btn.clicked.connect(self._request_checkpoint)

        self._twin_button = QtWidgets.QPushButton("Digital Twin")
        self._twin_button.setCheckable(True)
        self._twin_button.setToolTip("Open or close a floating view of the lift and tray. Drag it anywhere in the window.")
        self._twin_button.hide()  # shown once the instrument panel is attached

        more = QtWidgets.QToolButton()
        more.setText("More")
        more.setPopupMode(QtWidgets.QToolButton.ToolButtonPopupMode.InstantPopup)
        more.setMinimumHeight(30)
        more.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Fixed)
        menu = QtWidgets.QMenu(more)
        self._continue_run_btn = menu.addAction("Continue Saved Run", self._continue_saved_run)
        self._review_run_btn = menu.addAction("Review Interrupted Run", self._review_interrupted_run)
        menu.addSeparator()
        self._plots_btn = menu.addAction("Show Plots", self._show_plots)
        self._print_btn = menu.addAction("Print", self._print_current_view)
        menu.addAction("Open DataViewer", lambda: getattr(self.window(), "_launch_data_viewer", lambda: None)())
        menu.addSeparator()
        menu.addAction("Reset Panels", self.reset_panels)
        menu.addAction("Back to Dashboard", lambda: self._goto("dashboard"))
        more.setMenu(menu)
        for button, row, place, span in (
                (self._start_btn, 0, 0, 2), (self._halt_btn, 0, 2, 2), (self._pause_btn, 0, 4, 2),
                (self._save_run_btn, 1, 0, 3), (self._twin_button, 1, 3, 2), (more, 1, 5, 1)):
            grid.addWidget(button, row, place, 1, span)
        for place in range(6):
            grid.setColumnStretch(place, 1)
        return grid

    def _axis_rows(self, rows) -> QtWidgets.QGridLayout:
        """X, Y and Z values under one another, as on VB6's window."""
        grid = QtWidgets.QGridLayout()
        grid.setHorizontalSpacing(4)
        grid.setVerticalSpacing(2)
        for place, (axis, color) in enumerate(zip("XYZ", AXIS_COLORS), start=1):
            head = QtWidgets.QLabel(axis)
            head.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
            head.setStyleSheet(f"font-size: 12px; font-weight: 700; color: {color};")
            grid.addWidget(head, 0, place)
        for row, (title, prefix, tip) in enumerate(rows, start=1):
            name = QtWidgets.QLabel(title)
            name.setMinimumWidth(62)
            name.setStyleSheet("font-size: 12px; font-weight: 600; color: #6b5a5e;")
            grid.addWidget(name, row, 0)
            for place, axis in enumerate("xyz", start=1):
                value = QtWidgets.QLabel("—")
                value.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
                value.setStyleSheet("font-size: 12px;")
                value.setToolTip(tip)
                grid.addWidget(value, row, place)
                grid.setColumnStretch(place, 1)
                setattr(self, f"{prefix}{axis}", value)
        return grid

    # ── Equal-area plot, moment ───────────────────────────────────────────────
    def _build_direction_panels(self) -> None:
        column = self._panels.add("live_equal_area", "EQUAL AREA, CORE")
        self._net = Stereonet()
        self._net.pointed.connect(self._light_step)
        column.addWidget(self._net, 1)
        key = QtWidgets.QLabel("Pink: this sample's earlier steps. Filled: down. Open: up.")
        key.setStyleSheet("font-size: 11px; color: #6b5a5e;")
        key.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Preferred)
        key.setToolTip("Red: the mean direction, with its CSD circle. Pink: this sample's earlier steps, in order, from its "
                       "own file and this run. Blue: the positions in the block being read. Point at a step for its values.")
        column.addWidget(key)
        column = self._panels.add("live_moment", "MOMENT")
        if pg is None:
            self._plot_fallback = MeasurementTraceWidget()
            column.addWidget(self._plot_fallback, 1)
        else:
            self._plot_graph = pg.PlotWidget()
            self._plot_graph.setMinimumSize(200, 130)
            self._plot_graph.setBackground(None)
            self._plot_graph.setStyleSheet("background: transparent; border: none;")
            self._plot_graph.setAntialiasing(True)
            self._plot_graph.showGrid(x=True, y=True, alpha=0.16)
            self._plot_graph.setLabel("left", "Moment, A·m²")
            self._plot_curves["moment"] = self._plot_graph.plot(
                pen=pg.mkPen("#7a0219", width=2), symbol="o", symbolSize=7, symbolBrush="#7a0219", symbolPen=None)
            # Never drawn: it keeps zero in view, so one step alone gets a scale that fits its moment,
            # and leaves room at the sides for the first and last step's names.
            self._plot_scale = pg.PlotCurveItem(pen=pg.mkPen(None))
            self._plot_graph.addItem(self._plot_scale)
            self._plot_ring = pg.ScatterPlotItem(size=16, pen=pg.mkPen("#C98A00", width=2.4), brush=None)
            self._plot_graph.addItem(self._plot_ring, ignoreBounds=True)
            self._plot_graph.scene().sigMouseMoved.connect(self._point_at_moment)
            column.addWidget(self._plot_graph, 1)

    # ── Zijderveld with its coordinates, position ranges, changes, results ─────
    def _build_zijderveld_panels(self) -> None:
        column = self._panels.add("live_zijderveld", "ZIJDERVELD, CORE")
        self._zijderveld = Zijderveld()
        self._zijderveld.pointed.connect(self._light_step)
        column.addWidget(self._zijderveld, 1)

        row = QtWidgets.QHBoxLayout()
        row.setSpacing(8)
        self._coord_core = QtWidgets.QRadioButton("Core")
        self._coord_geo = QtWidgets.QRadioButton("Geographic")
        self._coord_bed = QtWidgets.QRadioButton("Bedding")
        self._coord_core.setChecked(True)
        for choice in (self._coord_core, self._coord_geo, self._coord_bed):
            choice.setToolTip(f"{choice.text()} coordinates, for both plots, the result and the table")
            choice.toggled.connect(self._on_coordinate_changed)
            row.addWidget(choice)
        row.addStretch(1)
        column.addLayout(row)

        column = self._panels.add("live_positions", "FOUR POSITIONS, emu")
        column.addLayout(self._axis_rows((
            ("Range", "_delta_", "Largest minus smallest position, in emu"),
            ("Range ÷ M", "_ratio_", "Range divided by the moment. Above 1, the noise is larger than the signal."))))
        self._position_plot = PositionPlot()
        column.addWidget(self._position_plot, 1)
        column = self._panels.add("live_change", "CHANGE")
        self._changes = ChangeTable()
        column.addWidget(self._changes)
        column.addStretch(1)
        self._run_column = self._panels.add("live_results", "THIS RUN")
        self._results = ResultsTable()
        self._run_record = None
        self.attach_run(RunRecord(self))

    def attach_run(self, record: RunRecord) -> None:
        """Follow the changer's command queue and add each result to its log."""
        previous = getattr(self, "_run_tabs", None)
        self._run_record = record
        self._run_tabs = RunTabs(record, self._results)
        self._run_column.addWidget(self._run_tabs, 1)
        if previous is not None:
            self._run_column.removeWidget(previous)
            previous.setParent(None)
            previous.deleteLater()

    def use_settings(self, settings) -> None:
        """Restore the operator's panel arrangement, and save it whenever it changes."""
        self._panels.use_settings(settings)
        self._run_tabs.use_settings(settings)

    def reset_panels(self) -> None:
        self._panels.reset()
        self._panels.save()

    def attach_live(self, monitor, context, instrument=None) -> None:
        """Follow the SQUID reading by reading. ``instrument`` holds the floating digital twin."""
        self._live_context = context
        self._live.attach(monitor, context)
        if instrument is None:
            return
        self._twin_button.clicked.connect(lambda on: instrument.show_pane("twin", on))
        instrument.panes["twin"].visibility_changed.connect(self._twin_button.setChecked)
        self._twin_button.show()

    def begin_queue_run(self) -> None:
        """Start a fresh results list when the changer starts."""
        self._results.setRowCount(0)
        self._net.set_directions(path=())
        self._run_steps.clear()
        self._holder_notice.hide()
        self._live.block = None
        self._block_table.show_block(None, False)
        self._position_plot.set_block(None)
        self._clear_result("WAITING FOR THE FIRST READING")

    def _clear_result(self, title: str) -> None:
        self._result_title.setText(title)
        for attr, tile in self._tiles.items():
            tile.value.setText("—")
            tile.set_quality("")
        for axis in "xyz":
            for prefix in ("_squid_", "_delta_", "_ratio_"):
                getattr(self, prefix + axis).setText("—")
        self._block_note.hide()
        self.set_warning("")

    @QtCore.Slot(object, bool)
    def _show_live_block(self, block: LiveBlock, measuring: bool) -> None:
        """Show one more reading. Values stay preliminary until the step finishes."""
        name = "HOLDER" if block.is_holder else block.name or "SPECIMEN"
        if len(block.readings) == 1 and self._live.count == 1:
            self._clear_result("RESULT SO FAR")
        self._block_title.setText(f"READING {name}, emu" if measuring else f"{name}, emu")
        context = self._live_context()
        self._meas_cup.setText(str(context.get("cup") or "—"))
        self._meas_direction.setText("Up" if block.is_up else "Down")
        cycles = context.get("cycles")
        self._meas_block.setText(f"{self._live.count} / {cycles}" if cycles and self._live.count <= cycles
                                 else str(self._live.count))
        height = context.get("height_cm")
        self._meas_height.setText("—" if height is None else f"{height:.1f} cm")
        if block.is_holder:
            self._meas_sample.setText("Holder")
        self._show_block(block, measuring)

    def _show_ranges(self, spread, moment: float) -> None:
        for axis, value in zip("xyz", spread or (None,) * 3):
            getattr(self, f"_delta_{axis}").setText(sci(value))
            getattr(self, f"_ratio_{axis}").setText("—" if value is None or moment <= 0 else f"{value / moment:.2f}")

    def _show_block(self, block: LiveBlock, measuring: bool) -> None:
        self._block_table.show_block(block, measuring)
        self._position_plot.set_block(block)
        mean, spread = block.mean(), block.spread()
        if mean is None:
            return
        moment = sum(value * value for value in mean) ** .5
        for axis, value in zip("xyz", mean):
            getattr(self, f"_squid_{axis}").setText(sci(value))
        self._show_ranges(spread, moment)
        result = block.reduce()
        self._block_note.setText(block.problem)
        self._block_note.setVisible(bool(block.problem))
        self._shown_block = block, measuring
        where = self._live_direction(mean, block)
        positions = [self._live_direction(vector, block) for vector in map(block.corrected, range(4)) if vector is not None]
        self._live_shown = True
        self._net.set_directions(path=() if block.is_holder else self._directions(self._sample_steps()),
                                 positions=positions, current=where,
                                 spread=None if result is None else result.fischer_sd_deg)
        self._result_title.setText("HOLDER RESULT" if block.is_holder else "RESULT SO FAR, BEFORE HOLDER")
        self._avg_moment.setText(f"{moment:.3e} emu")
        self._avg_dec.setText(f"{where[0]:.1f} deg")
        self._avg_inc.setText(f"{where[1]:.1f} deg")
        if result is not None:
            self._set_ratio("_sig_drift", result.sig_drift)
            self._set_ratio("_sig_induced", result.sig_induced)
            self._show_csd(result.fischer_sd_deg, limited=not block.is_holder)
        if block.is_holder:
            self._holder_card.show_axes(mean)
            self._sig_holder.setText("—")
            self._tiles["_sig_holder"].set_quality("")

    def _live_direction(self, vector, block: LiveBlock) -> tuple[float, float]:
        """A direction still being read, in the chosen coordinates. The holder has only core ones."""
        if block.is_holder or self._meta is None:
            return direction(vector)
        found = specimen_directions(vector, self._meta)
        chosen = (found.geographic if self._coord_geo.isChecked() else found.structural if self._coord_bed.isChecked()
                  else found.core)
        return chosen.dec, chosen.inc

    def _allow_orientation(self, available: bool) -> None:
        """Geographic and bedding coordinates need the sample's orientation."""
        if not available:
            self._coord_core.setChecked(True)
        for control in (self._coord_geo, self._coord_bed):
            control.setEnabled(available)
            control.setToolTip(f'{control.text()} coordinates, for both plots, the result and the table' if available
                               else 'Requires a specimen orientation header.')

    def _csd_limit(self) -> float:
        """The limit of the sample being measured, or the saved one between samples."""
        limit = getattr(self._worker, "csd_limit_deg", None)
        if limit is None:
            config = getattr(self.window(), "config", None)
            limit = getattr(getattr(config, "measurement_checks", None), "csd_limit_deg", DEFAULT_CSD_LIMIT_DEG)
        return limit

    def _show_csd(self, csd: float, *, limited: bool = True) -> None:
        self._avg_csd.setText(f"{csd:.2f} deg")
        self._tiles["_avg_csd"].set_quality("poor" if limited and csd_over_limit(csd, self._csd_limit()) else "")

    def _set_ratio(self, attr: str, ratio: float) -> None:
        getattr(self, attr).setText(f"{ratio:.2f}" if ratio < 1e4 else f"{ratio:.1e}")
        # A weak holder or no drift is not a fault, and the holder itself has no required strength.
        self._tiles[attr].set_quality(quality(ratio))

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
                csd_limit_deg=self._csd_limit(),
                parent=self,
            )
        except (OSError, ValueError) as exc:
            self._release_measurement_ownership()
            QtWidgets.QMessageBox.warning(self, "Measurement Setup", str(exc))
            return False
        self._worker.step_started.connect(self._on_step_started)
        self._worker.step_complete.connect(self._on_step_complete)
        self._worker.checkpoint_loaded.connect(self._load_saved_steps)
        self._worker.squid_note.connect(self._on_squid_note)
        self._worker.run_finished.connect(self._on_run_finished)
        self._worker.finished.connect(self._settle_measurement_worker)
        self._worker.preflight_warning.connect(self._on_preflight_warning)
        self._worker.error_occurred.connect(self._on_error)
        self._worker.phase_changed.connect(self._on_phase_changed)
        self._save_run_btn.setEnabled(bool(checkpoint_profile) and len(labels) > 1)
        self._continue_run_btn.setEnabled(False)
        self._review_run_btn.setEnabled(False)
        self._meta = meta
        self._allow_orientation(meta.has_core_orientation)
        self._load_step_history(None if self._current_run_simulated else sample_folder, meta.name)
        source = queue_source[0] if queue_source else None if sample_folder is None else sample_folder / meta.name
        self._meas_file.setText("—" if source is None else str(source))
        self._meas_file.setToolTip(self._meas_file.text())
        self._worker.start()

        if hasattr(mw, "start_run"):
            mw.start_run(labels)
        if hasattr(mw, "set_flow_state"):
            mw.set_flow_state("running")
        return True

    @QtCore.Slot(object)
    def _load_saved_steps(self, steps) -> None:
        steps = list(steps)
        # A continued run's finished steps may already be in the sample's file.
        self._saved_steps = [old for old in self._saved_steps if not any(same_step(old, step) for step in steps)]
        self._completed_steps.extend(steps)
        self._refresh_measurement_plot()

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
        self._allow_orientation(step.core_orientation_available is not False)
        self._completed_steps.append(step)
        moment_Am2 = step.magn_moment_Am2()
        block = getattr(getattr(result, "block_result", None), "block", None)
        if block is not None:
            live = LiveBlock.from_block(block, self._current_sample)
            self._block_title.setText(f"{self._current_sample or 'SPECIMEN'}, emu, last block")
            self._block_table.show_block(live, False)
            self._position_plot.set_block(live)
        for axis, value in zip("xyz", (step.sdx, step.sdy, step.sdz)):
            getattr(self, f"_squid_{axis}").setText(sci(value))
        self._update_measurement_stats(
            step,
            result.cycle_stats,
            block_result=getattr(result, "block_result", None),
            holder_status=getattr(result, "holder_status", None),
            collection_stats=getattr(result, "collection_stats", None),
        )
        if block is not None:
            self._show_ranges(live.spread(), float(step.moment))  # of the plotted positions, not of whole blocks
        action = getattr(result, "holder_action", "")
        if action:
            line = f"{step.demag_label}: {action}"
            self._holder_card.set_summary(f"{self._holder_summary.text()}\n{line}".strip())
            if result.block_result and not any(result.block_result.holder_average_raw):
                self._sig_holder.setText("N/A")
                self._sig_holder.setToolTip("No magnetic holder moment was subtracted.")
            log = getattr(self.window(), "log_event", None)
            if callable(log):
                log(line)
        self._plot_step_complete(result, moment_Am2=moment_Am2)
        dec, inc = self._selected_direction(step)
        self._result_title.setText(f"RESULT, {step.demag_label}")
        self._results.add(self._current_sample, step.demag_label, f"{float(step.moment):.3e}", f"{dec:.1f}", f"{inc:.1f}",
                          self._avg_csd.text().removesuffix(" deg"))
        collected = getattr(result, "collection_stats", None)
        limit = self._csd_limit()
        over = collected is not None and csd_over_limit(collected.fischer_sd_deg, limit)
        if over:
            self._results.mark_csd(f"Over the {limit:g}° CSD limit")
        self._run_record.log(f"{self._current_sample} {step.demag_label}: {float(step.moment):.3e} emu, Dec {dec:.1f}, "
                             f"Inc {inc:.1f}, CSD {self._avg_csd.text()}"
                             + (f", over the {limit:g} deg limit" if over else ""))
        self._run_steps.append(step)
        self._changes.show_changes(step_changes(self._sample_steps()), len(self._saved_steps))
        self._live_shown = False
        self._net.set_directions(path=self._directions(self._sample_steps()[:-1]), current=(dec, inc),
                                 spread=None if collected is None else collected.fischer_sd_deg)

    def _step_text(self, step: MeasurementStep) -> str:
        dec, inc = self._selected_direction(step)
        return (f"{step.demag_label}\nMoment {step.moment:.3e} emu\nDec {dec:.1f}°, Inc {inc:.1f}°\n"
                f"{step.timestamp:%Y-%m-%d %H:%M}")

    @QtCore.Slot(int)
    def _light_step(self, place: int) -> None:
        """Ring the step being pointed at on all three plots."""
        self._net.light(place)
        self._zijderveld.light(place)
        if pg is not None:
            steps = self._sample_steps()
            self._plot_ring.setData([place + 1] if 0 <= place < len(steps) else [],
                                    [steps[place].magn_moment_Am2()] if 0 <= place < len(steps) else [])

    def _point_at_moment(self, where) -> None:
        steps, view = self._sample_steps(), self._plot_graph.getViewBox()
        place = -1
        if steps and view.sceneBoundingRect().contains(where):
            near = min(max(round(view.mapSceneToView(where).x()), 1), len(steps)) - 1
            spot = view.mapViewToScene(QtCore.QPointF(near + 1, steps[near].magn_moment_Am2()))
            if QtCore.QLineF(spot, where).length() <= 14:
                place = near
        self._light_step(place)
        QtWidgets.QToolTip.showText(QtGui.QCursor.pos(), self._step_text(steps[place]) if place >= 0 else "",
                                    self._plot_graph)

    def _sample_steps(self) -> list[MeasurementStep]:
        """This sample's steps in order: those in its file, then this run's."""
        return self._saved_steps + self._completed_steps

    def _directions(self, steps) -> list[tuple[float, float]]:
        return [self._selected_direction(step) for step in steps]

    @property
    def record_folder(self) -> Path | None:
        """Where the latest run kept its detailed record."""
        return self._current_output_dir

    def unfinished_backup_sources(self) -> list[Path]:
        return self._backups.unfinished_sources()

    def _load_step_history(self, folder: Path | None, name: str) -> None:
        """Read the sample's earlier steps before this run adds to them. They are only displayed."""
        try:
            self._saved_steps = read_saved_steps(folder, name)
        except (OSError, ValueError) as exc:
            self._saved_steps = []
            self._on_preflight_warning(f"Earlier steps of {name} can't be shown: {exc}")
        self._changes.show_changes(None, len(self._saved_steps))
        self._net.set_directions(path=self._directions(self._saved_steps))
        self._refresh_measurement_plot()

    def _selected_direction(self, step: MeasurementStep) -> tuple[float, float]:
        if self._coord_geo.isChecked():
            return step.gdec, step.ginc
        if self._coord_bed.isChecked():
            return step.sdec, step.sinc
        return step.crdec, step.crinc

    @QtCore.Slot(bool)
    def _on_coordinate_changed(self, checked: bool) -> None:
        if not checked:
            return
        for row, step in enumerate(self._run_steps):
            for column, value in enumerate(self._selected_direction(step), start=3):
                self._results.item(row, column).setText(f'{value:.1f}')
        name = next(choice.text().upper() for choice in (self._coord_core, self._coord_geo, self._coord_bed)
                    if choice.isChecked())
        self._panels.title("live_equal_area").setText(f"EQUAL AREA, {name}")
        self._panels.title("live_zijderveld").setText(f"ZIJDERVELD, {name}")
        self._refresh_measurement_plot()
        if self._live_shown and self._shown_block is not None:
            self._show_block(*self._shown_block)
        elif not self._completed_steps:
            self._net.set_directions(path=self._directions(self._saved_steps))
        if not self._completed_steps:
            return
        if not self._live_shown:
            dec, inc = self._selected_direction(self._completed_steps[-1])
            self._net.set_directions(path=self._directions(self._sample_steps()[:-1]),
                                     current=(dec, inc), spread=self._net.spread)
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
        self._tiles["_avg_csd"].set_quality("")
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
            self._set_ratio("_sig_drift", stats.signal_to_drift)

        self._update_holder_stats(collection_stats or block_result, holder_status)
        if collection_stats is not None:
            self._avg_csd.setToolTip(f"Fischer circular SD across {collection_stats.position_count} positions "
                                   f"in {collection_stats.block_count} accepted blocks. "
                                   f"Red when over the {self._csd_limit():g}° limit in Settings, SQUID.")
            self._show_csd(collection_stats.fischer_sd_deg)
            self._set_ratio("_sig_drift", collection_stats.sig_drift)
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
            self._set_ratio("_sig_holder", float(block_result.sig_holder))
            self._sig_holder.setToolTip("Average moment / holder moment for the last block.")
            self._set_ratio("_sig_induced", float(block_result.sig_induced))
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

    def announce_holder(self, outcome) -> None:
        """Explain an accepted holder measurement on the page, without stopping the run."""
        self._holder_notice.show_result(getattr(outcome.correction, "fit", None), outcome.recovery_attempts)

    def announce_done(self) -> None:
        """VB6 said this in a message box. Here it stays on the page until it is closed."""
        count = self._run_record.measured
        self._holder_notice.show_message("Measurements are done.", f"{count} sample{'' if count == 1 else 's'} measured.")

    def show_holder_status(self, holder_status: object | None) -> None:
        self._holder_card.set_summary(getattr(holder_status, "summary", ""))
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
        history = self._sample_steps()
        self._net.texts = self._zijderveld.texts = [self._step_text(step) for step in history]
        places = list(range(1, len(history) + 1))
        self._plot_curves["moment"].setData(places, [step.magn_moment_Am2() for step in history])
        top = 1.1 * max((step.magn_moment_Am2() for step in history), default=0.)
        self._plot_scale.setData([.6, len(history) + .4] if history else [], [0., top] if history else [])
        # Name as many steps as fit; the newest is always named.
        every = max(1, -(-len(history) // 7))
        self._plot_graph.getAxis("bottom").setTicks([[
            (place, step.demag_label) for place, step in zip(places, history) if (len(history) - place) % every == 0]])
        self._zijderveld.set_vectors([
            (vector.x, vector.y, -vector.z) for vector in (
                angular3d_to_viewer_cartesian3d(Angular3D(*self._selected_direction(step), step.moment))
                for step in history)], saved=len(self._saved_steps))

    def _clear_measurement_plot(self) -> None:
        self._completed_steps.clear()
        self._saved_steps = []
        self._changes.show_changes(None)
        self._zijderveld.set_vectors(())
        self._net.set_directions(path=())
        self._meta = None
        self._allow_orientation(True)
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
        note_kept = getattr(self.window(), 'note_kept_blocks', None)
        if callable(note_kept):
            note_kept(sample_name, getattr(self._worker, 'kept_rejections', ()))
        note_jumps = getattr(self.window(), 'note_large_jumps', None)
        if callable(note_jumps):
            note_jumps(sample_name, getattr(self._worker, 'large_jumps', ()))
        note_csd = getattr(self.window(), 'note_high_csd', None)
        if callable(note_csd):
            note_csd(sample_name, getattr(self._worker, 'high_csd', ()))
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

    @QtCore.Slot(str)
    def _on_squid_note(self, text: str) -> None:
        if self._run_record is not None:
            self._run_record.log(f"{self._current_sample} {text}")

    # ── Public update API ─────────────────────────────────────────────────────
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


