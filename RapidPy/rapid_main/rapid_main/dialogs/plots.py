from __future__ import annotations

import csv
import math
from pathlib import Path
from typing import Sequence

try:
    import numpy as np
except ImportError:
    np = None  # type: ignore[assignment]

from PySide6 import QtCore, QtGui, QtWidgets
from rapidpy_common.ui import clamp_window_geometry
from rapid_main.quicklook import _atomic_write_text, build_quicklook_summary, write_quicklook_json
from rapid_main.glass_theme import set_semantic_status

try:
    from rapidpy_common.plots import pg
    _HAS_PG = True
except ImportError:
    _HAS_PG = False


# ── Geometry helpers ──────────────────────────────────────────────────────────
def _equal_area(inc_deg: float, dec_deg: float) -> tuple[float, float]:
    """Lambert equal-area projection.  Returns (x, y) in unit-disk coords."""
    inc = math.radians(abs(inc_deg))
    dec = math.radians(dec_deg)
    r = math.sqrt(2.0) * math.sin((math.pi / 2.0 - inc) / 2.0)
    return r * math.sin(dec), r * math.cos(dec)


def write_quicklook_csv(path: str | Path, summary: dict[str, object]) -> Path:
    """Write validated plot vectors and provenance as deterministic CSV."""

    labels = list(summary.get("labels", []))
    vectors = summary.get("vectors", {})
    if not isinstance(vectors, dict):
        raise ValueError("Quicklook vectors must be a mapping.")
    fields = {
        "north": list(vectors.get("north", [])),
        "east": list(vectors.get("east", [])),
        "up": list(vectors.get("up", [])),
        "down": list(vectors.get("down", [])),
        "intensity": list(summary.get("intensity", [])),
        "declination": list(summary.get("declination", [])),
        "inclination": list(summary.get("inclination", [])),
    }
    lengths = {len(labels), *(len(values) for values in fields.values())}
    if len(lengths) != 1:
        raise ValueError("Quicklook CSV fields must have equal lengths.")

    provenance = summary.get("provenance", {})
    provenance = provenance if isinstance(provenance, dict) else {}
    simulated = bool(provenance.get("simulated", False))
    statement = str(provenance.get("statement", ""))
    analysis = summary.get("analysis", {})
    analysis = analysis if isinstance(analysis, dict) else {}
    principal = analysis.get("principal_axis", {})
    principal = principal if isinstance(principal, dict) else {}
    decay = analysis.get("decay", {})
    decay = decay if isinstance(decay, dict) else {}

    from io import StringIO

    output = StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(
        [
            "label",
            "north",
            "east",
            "up",
            "down",
            "intensity",
            "declination_deg",
            "inclination_deg",
            "simulated",
            "provenance_statement",
            "pca_declination_deg",
            "pca_inclination_deg",
            "pca_variance_fraction",
            "pca_rms_perpendicular",
            "decay_final_ratio",
            "decay_percent_loss",
            "decay_monotonic_nonincreasing",
            "log_decay_slope",
            "coordinate_frame",
            "pca_mad_deg",
            "pca_dang_deg",
        ]
    )
    for index, label in enumerate(labels):
        writer.writerow(
            [
                label,
                fields["north"][index],
                fields["east"][index],
                fields["up"][index],
                fields["down"][index],
                fields["intensity"][index],
                fields["declination"][index],
                fields["inclination"][index],
                "true" if simulated else "false",
                statement,
                principal.get("declination_deg", ""),
                principal.get("inclination_deg", ""),
                principal.get("variance_fraction", ""),
                principal.get("rms_perpendicular", ""),
                decay.get("final_ratio", ""),
                decay.get("percent_loss", ""),
                decay.get("monotonic_nonincreasing", ""),
                decay.get("log_decay_slope", ""),
                principal.get("coordinate_frame", ""),
                principal.get("mad_deg", ""),
                principal.get("dang_deg", ""),
            ]
        )
    return _atomic_write_text(Path(path), output.getvalue())


def _format_analysis_value(value: object, suffix: str = "") -> str:
    if value is None:
        return "N/A"
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    if not math.isfinite(number):
        return "N/A"
    return f"{number:.6g}{suffix}"


def _format_analysis_percent(value: object) -> str:
    if value is None:
        return "N/A"
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    if not math.isfinite(number):
        return "N/A"
    return f"{number * 100.0:.2f}%"


# ── Stereonet widget (custom QPainter, no pyqtgraph dependency) ───────────────
class _StereonetWidget(QtWidgets.QWidget):
    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumSize(260, 260)
        self._lower: list[tuple[float, float]] = []  # (x, y) projected, lower hemi
        self._upper: list[tuple[float, float]] = []  # upper hemi
        self._labels: list[str] = []

    def set_data(
        self,
        inc: Sequence[float],
        dec: Sequence[float],
        labels: Sequence[str],
    ) -> None:
        self._lower.clear()
        self._upper.clear()
        self._labels = list(labels)
        for i, d in zip(inc, dec):
            x, y = _equal_area(i, d)
            if i >= 0:
                self._lower.append((x, y))
                self._upper.append((None, None))  # type: ignore[arg-type]
            else:
                self._lower.append((None, None))  # type: ignore[arg-type]
                self._upper.append((x, y))
        self.update()

    def paintEvent(self, _event: QtGui.QPaintEvent) -> None:
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        w, h = self.width(), self.height()
        r = min(w, h) / 2.0 - 8
        cx, cy = w / 2.0, h / 2.0

        # Outer circle + cardinal ticks
        p.setPen(QtGui.QPen(QtGui.QColor(180, 160, 155), 1.5))
        p.setBrush(QtGui.QBrush(QtGui.QColor(250, 248, 244)))
        p.drawEllipse(QtCore.QPointF(cx, cy), r, r)

        # Grid lines (two diameters)
        p.setPen(QtGui.QPen(QtGui.QColor(200, 185, 180), 1))
        p.drawLine(QtCore.QPointF(cx - r, cy), QtCore.QPointF(cx + r, cy))
        p.drawLine(QtCore.QPointF(cx, cy - r), QtCore.QPointF(cx, cy + r))

        # Cardinal labels
        p.setPen(QtGui.QPen(QtGui.QColor(155, 135, 130)))
        font = p.font()
        font.setPointSize(8)
        p.setFont(font)
        p.drawText(QtCore.QPointF(cx - 4, cy - r - 4), "N")
        p.drawText(QtCore.QPointF(cx + r + 4, cy + 4), "E")

        # Plot points
        dot_r = 5.0
        for idx, (xl, yl) in enumerate(self._lower):
            if xl is None:
                continue
            px = cx + xl * r
            py = cy - yl * r  # flip y
            p.setPen(QtGui.QPen(QtGui.QColor(122, 2, 25), 1.5))
            p.setBrush(QtGui.QBrush(QtGui.QColor(122, 2, 25)))
            p.drawEllipse(QtCore.QPointF(px, py), dot_r, dot_r)

        for idx, (xu, yu) in enumerate(self._upper):
            if xu is None:
                continue
            px = cx + xu * r
            py = cy - yu * r
            p.setPen(QtGui.QPen(QtGui.QColor(122, 2, 25), 1.5))
            p.setBrush(QtCore.Qt.NoBrush)
            p.drawEllipse(QtCore.QPointF(px, py), dot_r, dot_r)

        p.end()


# ── Zijderveld widget ─────────────────────────────────────────────────────────
class _ZijderveldWidget(QtWidgets.QWidget):
    """Zijderveld demagnetisation diagram using pyqtgraph if available."""

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        vl = QtWidgets.QVBoxLayout(self)
        vl.setContentsMargins(0, 0, 0, 0)

        if _HAS_PG:
            pg.setConfigOption("background", "#faf8f4")
            pg.setConfigOption("foreground", "#2f2827")
            self._plot = pg.PlotWidget()
            self._plot.setAspectLocked(True)
            self._plot.showGrid(x=True, y=True, alpha=0.2)
            self._plot.getAxis("bottom").setLabel("North (N)")
            self._plot.getAxis("left").setLabel("East / Down")
            # Two scatter series
            self._horiz = self._plot.plot(
                [], [],
                pen=pg.mkPen("#7A0219", width=1),
                symbol="o",
                symbolBrush=pg.mkBrush(None),
                symbolPen=pg.mkPen("#7A0219", width=1.5),
                symbolSize=8,
                name="Horizontal (open)",
            )
            self._vert = self._plot.plot(
                [], [],
                pen=pg.mkPen("#7A0219", width=1, style=QtCore.Qt.DashLine),
                symbol="o",
                symbolBrush=pg.mkBrush("#7A0219"),
                symbolPen=pg.mkPen("#7A0219", width=1.5),
                symbolSize=8,
                name="Vertical (filled)",
            )
            vl.addWidget(self._plot)
        else:
            lbl = QtWidgets.QLabel("pyqtgraph not installed — pip install pyqtgraph")
            lbl.setAlignment(QtCore.Qt.AlignCenter)
            lbl.setObjectName("dialogSubtitle")
            vl.addWidget(lbl)

    def set_data(
        self,
        north: Sequence[float],
        east: Sequence[float],
        down: Sequence[float],
    ) -> None:
        if not _HAS_PG:
            return
        n = list(north)
        e = list(east)
        d = list(down)
        self._horiz.setData(n, e)   # horizontal: N vs E
        self._vert.setData(n, d)    # vertical: N vs Down


# ── Intensity decay widget ────────────────────────────────────────────────────
class _IntensityWidget(QtWidgets.QWidget):
    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        vl = QtWidgets.QVBoxLayout(self)
        vl.setContentsMargins(0, 0, 0, 0)

        if _HAS_PG:
            pg.setConfigOption("background", "#faf8f4")
            pg.setConfigOption("foreground", "#2f2827")
            self._plot = pg.PlotWidget()
            self._plot.showGrid(x=True, y=True, alpha=0.2)
            self._plot.getAxis("bottom").setLabel("Step")
            self._plot.getAxis("left").setLabel("Magnitude (recorded units)")
            self._curve = self._plot.plot(
                [], [],
                pen=pg.mkPen("#7A0219", width=2),
                symbol="o",
                symbolBrush=pg.mkBrush("#7A0219"),
                symbolPen=pg.mkPen("#7A0219"),
                symbolSize=7,
            )
            vl.addWidget(self._plot)
        else:
            lbl = QtWidgets.QLabel("pyqtgraph not installed")
            lbl.setAlignment(QtCore.Qt.AlignCenter)
            vl.addWidget(lbl)

    def set_data(self, steps: Sequence[int], intensity: Sequence[float]) -> None:
        if not _HAS_PG:
            return
        self._curve.setData(list(steps), list(intensity))


# ── Main dialog ───────────────────────────────────────────────────────────────
class PlotsDialog(QtWidgets.QDialog):
    """Zijderveld + equal-area + intensity plots — replaces VB6 frmPlots."""

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("glassDialog")
        self.setWindowTitle("Demagnetisation Plots")
        self.setAccessibleName("Demagnetisation plots and quicklook review")
        self.resize(860, 560)
        self.setWindowFlags(
            self.windowFlags()
            & ~QtCore.Qt.WindowContextHelpButtonHint
            | QtCore.Qt.WindowMaximizeButtonHint
        )
        self._last_plot_data: dict[str, object] = {}
        self._provenance: dict[str, object] = {
            "kind": "empty",
            "simulated": False,
            "statement": "No plot data loaded.",
        }
        self._build_ui()

    def showEvent(self, event: QtCore.QShowEvent) -> None:  # type: ignore[override]
        super().showEvent(event)
        QtCore.QTimer.singleShot(0, self._fit_to_screen)
        handle = self.windowHandle()
        if handle is not None and not getattr(self, "_screen_signal_connected", False):
            if handle.screen() is not None:
                handle.screen().availableGeometryChanged.connect(self._fit_to_screen)
            handle.screenChanged.connect(self._fit_to_screen)
            self._screen_signal_connected = True

    def _fit_to_screen(self, screen: QtCore.QObject | None = None) -> None:
        active_screen = (
            screen
            if isinstance(screen, QtGui.QScreen)
            else (self.screen() or QtWidgets.QApplication.primaryScreen())
        )
        if active_screen is None:
            return
        available = active_screen.availableGeometry()
        max_w, max_h = clamp_window_geometry(available, (self.width(), self.height()))
        min_size = self.minimumSize()
        if min_size.isValid() and not min_size.isNull():
            self.setMinimumSize(min(min_size.width(), max_w), min(min_size.height(), max_h))
        self.resize(min(self.width(), max_w), min(self.height(), max_h))
        frame = self.frameGeometry()
        frame.setSize(
            QtCore.QSize(
                min(frame.width(), max_w),
                min(frame.height(), max_h),
            )
        )
        if frame.width() > available.width() or frame.height() > available.height():
            frame.moveCenter(available.center())
        else:
            new_x = max(
                available.left(),
                min(frame.left(), available.right() - frame.width() + 1),
            )
            new_y = max(
                available.top(),
                min(frame.top(), available.bottom() - frame.height() + 1),
            )
            frame.moveTopLeft(QtCore.QPoint(new_x, new_y))
        self.setGeometry(frame)

    # ── Public API ─────────────────────────────────────────────────────────
    def set_data(
        self,
        north: Sequence[float],
        east: Sequence[float],
        up: Sequence[float],
        labels: Sequence[str],
        *,
        simulated: bool = False,
        provenance_statement: str = "",
        coordinate_frame: str = "unspecified",
    ) -> None:
        """Update the three plots using North/East/Up vectors in the input units."""
        summary = build_quicklook_summary(north, east, up, labels, coordinate_frame=coordinate_frame)
        vectors = summary["vectors"]
        self._zij.set_data(vectors["north"], vectors["east"], vectors["down"])
        self._int_plot.set_data(
            list(range(len(summary["intensity"]))),
            summary["intensity"],
        )
        self._stereo.set_data(
            summary["inclination"],
            summary["declination"],
            summary["labels"],
        )
        self._last_plot_data = {
            "north": vectors["north"],
            "east": vectors["east"],
            "up": vectors["up"],
            "down": vectors["down"],
            "labels": summary["labels"],
            "intensity": summary["intensity"],
            "inclination": summary["inclination"],
            "declination": summary["declination"],
            "analysis": summary["analysis"],
        }
        self._update_analysis_view(summary["analysis"])
        if simulated:
            statement = provenance_statement.strip() or (
                "Example plot data; not hardware evidence"
            )
            self._provenance = {
                "kind": "simulated",
                "simulated": True,
                "statement": statement,
            }
            set_semantic_status(
                self._demo_lbl,
                statement,
                "simulated",
                accessible_name="Plot data provenance status",
            )
        else:
            statement = provenance_statement.strip() or "Measurement quicklook data."
            self._provenance = {
                "kind": "measurement",
                "simulated": False,
                "statement": statement,
            }
            set_semantic_status(
                self._demo_lbl,
                f"Measurement data: {len(summary['labels'])} step"
                f"{'s' if len(summary['labels']) != 1 else ''}",
                "ready",
                accessible_name="Plot data provenance status",
            )
        self._export_btn.setEnabled(bool(summary["labels"]))

    def quicklook_summary(self) -> dict[str, object]:
        """Return a reproducible summary of the current quicklook data."""

        data = getattr(self, "_last_plot_data", {})
        labels = list(data.get("labels", []))
        return {
            "step_count": len(labels),
            "labels": labels,
            "vectors": {
                "north": list(data.get("north", [])),
                "east": list(data.get("east", [])),
                "up": list(data.get("up", [])),
                "down": list(data.get("down", [])),
            },
            "intensity": list(data.get("intensity", [])),
            "inclination": list(data.get("inclination", [])),
            "declination": list(data.get("declination", [])),
            "analysis": dict(data.get("analysis", {})),
            "provenance": dict(self._provenance),
        }

    def write_quicklook_json(self, path: str | Path) -> Path:
        """Write the current quicklook summary as a JSON sidecar artifact."""

        return write_quicklook_json(path, self.quicklook_summary())

    def write_quicklook_csv(self, path: str | Path) -> Path:
        """Write the current quicklook data and provenance as CSV."""

        return write_quicklook_csv(path, self.quicklook_summary())

    # ── UI ─────────────────────────────────────────────────────────────────
    def _build_ui(self) -> None:
        vl = QtWidgets.QVBoxLayout(self)
        vl.setContentsMargins(12, 12, 12, 12)
        vl.setSpacing(8)

        hdr_row = QtWidgets.QHBoxLayout()
        hdr = QtWidgets.QLabel("Demagnetisation Plots")
        hdr.setObjectName("dialogTitle")
        hdr.setAccessibleName("Demagnetisation plots title")
        hdr_row.addWidget(hdr)
        hdr_row.addStretch()

        self._demo_lbl = QtWidgets.QLabel()
        self._demo_lbl.setWordWrap(True)
        set_semantic_status(
            self._demo_lbl,
            "No measurement data loaded",
            "neutral",
            accessible_name="Plot data provenance status",
        )
        hdr_row.addWidget(self._demo_lbl)
        vl.addLayout(hdr_row)

        self._tabs = QtWidgets.QTabWidget()
        self._tabs.setAccessibleName("Demagnetisation plot views")

        # Zijderveld
        zij_wrap = QtWidgets.QWidget()
        self._zij = _ZijderveldWidget()
        QtWidgets.QVBoxLayout(zij_wrap).addWidget(self._zij)
        self._tabs.addTab(zij_wrap, "Zijderveld")

        # Equal-area stereonet
        stereo_wrap = QtWidgets.QWidget()
        sl = QtWidgets.QHBoxLayout(stereo_wrap)
        sl.setAlignment(QtCore.Qt.AlignCenter)
        self._stereo = _StereonetWidget()
        self._stereo.setMinimumSize(220, 220)
        self._stereo.setAccessibleName("Equal-area stereonet")
        sl.addWidget(self._stereo)
        self._tabs.addTab(stereo_wrap, "Equal-Area")

        # Intensity decay
        int_wrap = QtWidgets.QWidget()
        self._int_plot = _IntensityWidget()
        QtWidgets.QVBoxLayout(int_wrap).addWidget(self._int_plot)
        self._tabs.addTab(int_wrap, "Intensity Decay")

        # Reproducible analysis summary
        analysis_wrap = QtWidgets.QWidget()
        analysis_layout = QtWidgets.QVBoxLayout(analysis_wrap)
        self._analysis_status = QtWidgets.QLabel()
        self._analysis_status.setWordWrap(True)
        set_semantic_status(
            self._analysis_status,
            "Load at least two measurement steps for principal-axis evidence",
            "neutral",
            accessible_name="Plot analysis status",
        )
        analysis_layout.addWidget(self._analysis_status)
        self._analysis_table = QtWidgets.QTableWidget(0, 2)
        self._analysis_table.setHorizontalHeaderLabels(["Metric", "Value"])
        self._analysis_table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self._analysis_table.setSelectionMode(QtWidgets.QAbstractItemView.NoSelection)
        self._analysis_table.verticalHeader().setVisible(False)
        self._analysis_table.horizontalHeader().setStretchLastSection(True)
        self._analysis_table.setAccessibleName("Principal-axis and decay analysis")
        analysis_layout.addWidget(self._analysis_table, 1)
        self._tabs.addTab(analysis_wrap, "Analysis")

        vl.addWidget(self._tabs, 1)

        # Buttons
        self._close_btn = QtWidgets.QPushButton("Close")
        self._close_btn.setAccessibleName("Close demagnetisation plots")
        self._close_btn.clicked.connect(self.close)
        self._demo_btn = QtWidgets.QPushButton("Load SIMULATED example")
        self._demo_btn.setAccessibleName("Load simulated plot example")
        self._demo_btn.setAccessibleDescription(
            "Loads synthetic values for interface review only; not hardware evidence."
        )
        self._demo_btn.setToolTip(
            "Load synthetic values for UI demonstration only; not hardware evidence"
        )
        self._demo_btn.clicked.connect(self._load_demo)
        self._export_btn = QtWidgets.QPushButton("Export Data…")
        self._export_btn.setAccessibleName("Export current plot data")
        self._export_btn.setAccessibleDescription(
            "Writes atomic JSON or CSV quicklook data with explicit provenance."
        )
        self._export_btn.setEnabled(False)
        self._export_btn.clicked.connect(self._export_data)
        btn_row = QtWidgets.QHBoxLayout()
        btn_row.addWidget(self._demo_btn)
        btn_row.addStretch()
        btn_row.addWidget(self._export_btn)
        btn_row.addWidget(self._close_btn)
        vl.addLayout(btn_row)

    def _update_analysis_view(self, analysis: object) -> None:
        payload = analysis if isinstance(analysis, dict) else {}
        principal = payload.get("principal_axis", {})
        principal = principal if isinstance(principal, dict) else {}
        stats = payload.get("moment_statistics", {})
        stats = stats if isinstance(stats, dict) else {}
        decay = payload.get("decay", {})
        decay = decay if isinstance(decay, dict) else {}

        rows = [
            ("Step count", stats.get("count")),
            ("Coordinate frame", str(principal.get("coordinate_frame", "unspecified")).capitalize()),
            ("Principal declination", _format_analysis_value(principal.get("declination_deg"), "°")),
            ("Principal inclination", _format_analysis_value(principal.get("inclination_deg"), "°")),
            ("PCA variance explained", _format_analysis_percent(principal.get("variance_fraction"))),
            ("PCA RMS perpendicular", _format_analysis_value(principal.get("rms_perpendicular"))),
            ("PCA MAD", _format_analysis_value(principal.get("mad_deg"), "°")),
            ("PCA DANG", _format_analysis_value(principal.get("dang_deg"), "°")),
            ("Initial intensity", _format_analysis_value(decay.get("initial"))),
            ("Final intensity", _format_analysis_value(decay.get("final"))),
            ("Final / initial", _format_analysis_value(decay.get("final_ratio"))),
            ("Moment loss", _format_analysis_value(decay.get("percent_loss"), "%")),
            ("Monotonic non-increasing", "Yes" if decay.get("monotonic_nonincreasing") else "No"),
            ("Log-decay slope", _format_analysis_value(decay.get("log_decay_slope"))),
        ]
        self._analysis_table.setRowCount(len(rows))
        for row, (metric, value) in enumerate(rows):
            self._analysis_table.setItem(row, 0, QtWidgets.QTableWidgetItem(str(metric)))
            self._analysis_table.setItem(row, 1, QtWidgets.QTableWidgetItem(str(value)))
        self._analysis_table.resizeRowsToContents()

        count = int(principal.get("count", 0) or 0)
        if count < 2 or bool(principal.get("degenerate", True)):
            set_semantic_status(
                self._analysis_status,
                "Principal-axis fit is degenerate; review the available vectors",
                "warning" if count else "neutral",
                accessible_name="Plot analysis status",
            )
        elif not bool(decay.get("monotonic_nonincreasing", False)):
            set_semantic_status(
                self._analysis_status,
                "Principal-axis fit available; moment sequence is not monotonic",
                "warning",
                accessible_name="Plot analysis status",
            )
        else:
            set_semantic_status(
                self._analysis_status,
                "Principal-axis and monotonic decay evidence available",
                "ready",
                accessible_name="Plot analysis status",
            )

    def _load_demo(self) -> None:
        """Load an explicit, unmistakably simulated UI example."""
        if np is not None:
            rng = np.random.default_rng(42)
            nrm = np.array([0.85, 0.45, -0.12])
            decay = 0.76
            steps = [nrm]
            for _ in range(8):
                prev = steps[-1]
                noise = rng.normal(0, 0.008, 3)
                steps.append(prev * decay + noise)
            steps_arr = np.array(steps)
            labels = ["NRM", "5", "10", "15", "20", "25", "30", "40", "50"]
            self.set_data(
                steps_arr[:, 0].tolist(),
                steps_arr[:, 1].tolist(),
                steps_arr[:, 2].tolist(),
                labels,
                simulated=True,
                provenance_statement="Example plot data; not hardware evidence",
            )
            return

        import random

        rng = random.Random(42)
        nrm = [0.85, 0.45, -0.12]
        decay = 0.76
        steps = [nrm]
        for _ in range(8):
            prev = steps[-1]
            noise = [rng.gauss(0, 0.008) for _ in range(3)]
            steps.append([prev[i] * decay + noise[i] for i in range(3)])
        labels = ["NRM", "5", "10", "15", "20", "25", "30", "40", "50"]
        self.set_data(
            [row[0] for row in steps],
            [row[1] for row in steps],
            [row[2] for row in steps],
            labels,
            simulated=True,
            provenance_statement="Example plot data; not hardware evidence",
        )

    def _export_data(self) -> None:
        if not self.quicklook_summary()["step_count"]:
            return
        path, selected_filter = QtWidgets.QFileDialog.getSaveFileName(
            self,
            "Export Plot Data",
            "quicklook.json",
            "JSON quicklook (*.json);;CSV table (*.csv)",
        )
        if not path:
            return
        target = Path(path)
        try:
            if target.suffix.lower() == ".csv" or selected_filter.startswith("CSV"):
                if target.suffix.lower() != ".csv":
                    target = target.with_suffix(".csv")
                written = self.write_quicklook_csv(target)
            else:
                if target.suffix.lower() != ".json":
                    target = target.with_suffix(".json")
                written = self.write_quicklook_json(target)
        except Exception as exc:
            QtWidgets.QMessageBox.critical(
                self,
                "Export Plot Data",
                f"Could not export plot data:\n{exc}",
            )
            return
        QtWidgets.QMessageBox.information(
            self,
            "Export Plot Data",
            f"Plot data exported to:\n{written}",
        )
