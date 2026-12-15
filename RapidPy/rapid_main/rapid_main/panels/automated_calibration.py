"""Automated AF coil calibration and verification operator surface."""
from __future__ import annotations

from datetime import datetime, timezone
import math
from pathlib import Path
import threading
import time
from typing import Callable

from PySide6 import QtCore, QtGui, QtWidgets

from rapid_main.autocal import (
    ActiveCurve,
    Activity,
    AttemptStatus,
    CalibrationPreconditionError,
    CalibrationRegistryError,
    CalibrationService,
    Coil,
    CoilRecords,
    CurveFit,
    MeterChoice,
    Mode,
    MountConfirmation,
    Operation,
    PointResult,
    ProcedureId,
    ProcedureInfo,
    Quality,
    QualityCheck,
    RecordView,
    RepeatAttempt,
    RunEvent,
    RunPlan,
    RunReport,
    RunState,
    Stage,
    StationState,
    Sweep,
    SweepRequest,
)
from rapid_main.config import AppConfig
from rapid_main.glass_theme import TOKENS, set_semantic_status
from rapidpy_common.glass import style_glass_plot
from rapidpy_common.widgets import ContentComboBox

try:
    import numpy as np
    from rapidpy_common.plots import pg
except ImportError:  # pragma: no cover - optional fallback
    np = None
    pg = None


_TWO_COLUMN_BREAKPOINT = 940
_PROCEDURE_LIST_WIDTH = 248
_LAYOUT_GUTTER = 16
_PROGRESS_COALESCE_MS = 100


_AUTOCAL_QSS = f"""
QWidget#autocalSurface {{
    color: {TOKENS.ink};
    background: transparent;
}}
QWidget#autocalSurface QFrame#autocalCard,
QWidget#autocalSurface QFrame#autocalListCard,
QWidget#autocalSurface QFrame#autocalHeaderCard {{
    background: {TOKENS.surface};
    border: 1px solid {TOKENS.border};
    border-bottom-color: {TOKENS.outline};
    border-radius: 14px;
}}
QWidget#autocalSurface QFrame#autocalSubCard {{
    background: {TOKENS.surface_strong};
    border: 1px solid rgba(122, 2, 25, 34);
    border-radius: 10px;
}}
QWidget#autocalSurface QFrame#autocalRecoveryBanner {{
    background: rgba(254, 226, 226, 232);
    border: 1px solid rgba(185, 28, 28, 130);
    border-left: 5px solid #991B1B;
    border-radius: 12px;
}}
QWidget#autocalSurface QFrame#autocalWarningBanner {{
    background: rgba(255, 237, 213, 224);
    border: 1px solid rgba(180, 83, 9, 115);
    border-left: 4px solid #B45309;
    border-radius: 10px;
}}
QWidget#autocalSurface QFrame#autocalInfoBanner {{
    background: rgba(255, 255, 255, 210);
    border: 1px solid rgba(122, 2, 25, 45);
    border-left: 4px solid {TOKENS.gold};
    border-radius: 10px;
}}
QWidget#autocalSurface QLabel#autocalTitle {{
    color: {TOKENS.maroon};
    font-size: 17px;
    font-weight: 750;
}}
QWidget#autocalSurface QLabel#autocalCardTitle {{
    color: {TOKENS.maroon};
    font-size: 13px;
    font-weight: 700;
}}
QWidget#autocalSurface QLabel#autocalSubtitle,
QWidget#autocalSurface QLabel#autocalMuted {{
    color: {TOKENS.muted};
    font-size: 11px;
}}
QWidget#autocalSurface QLabel#autocalMono,
QWidget#autocalSurface QLineEdit#autocalMono {{
    font-family: Consolas, "Cascadia Mono", monospace;
    font-size: 11px;
}}
QWidget#autocalSurface QLabel#statusText {{
    color: #493b3e;
    background: rgba(255, 255, 255, 190);
    border: 1px solid rgba(73, 59, 62, 55);
    border-radius: 9px;
    padding: 4px 9px;
    font-size: 11px;
    font-weight: 680;
}}
QWidget#autocalSurface QLabel#statusText[status="ready"] {{
    color: #14532d;
    background: rgba(220, 252, 231, 215);
    border-color: rgba(21, 128, 61, 95);
}}
QWidget#autocalSurface QLabel#statusText[status="active"] {{
    color: #713f12;
    background: rgba(254, 249, 195, 220);
    border-color: rgba(202, 138, 4, 100);
}}
QWidget#autocalSurface QLabel#statusText[status="warning"] {{
    color: #7c2d12;
    background: rgba(255, 237, 213, 220);
    border-color: rgba(180, 83, 9, 105);
}}
QWidget#autocalSurface QLabel#statusText[status="error"],
QWidget#autocalSurface QLabel#statusText[status="unavailable"] {{
    color: #7f1d1d;
    background: rgba(254, 226, 226, 225);
    border-color: rgba(185, 28, 28, 115);
}}
QWidget#autocalSurface QLabel#statusText[status="simulated"] {{
    color: #4c1d95;
    background: rgba(237, 233, 254, 225);
    border-color: rgba(109, 40, 217, 105);
}}
QWidget#autocalSurface QPushButton#stepBtn {{
    min-height: 28px;
    padding: 4px 12px;
    border-radius: 9px;
    background: rgba(255, 255, 255, 185);
    border: 1px solid rgba(122, 2, 25, 38);
    color: {TOKENS.muted};
    font-size: 12px;
    font-weight: 620;
}}
QWidget#autocalSurface QPushButton#stepBtn[current="true"] {{
    background: {TOKENS.maroon};
    border: 1px solid {TOKENS.maroon_dark};
    border-bottom: 3px solid {TOKENS.gold};
    color: white;
    font-weight: 720;
}}
QWidget#autocalSurface QPushButton#stepBtn[completed="true"] {{
    background: rgba(255, 255, 255, 225);
    border: 1px solid rgba(122, 2, 25, 78);
    color: {TOKENS.maroon};
    font-weight: 650;
}}
QWidget#autocalSurface QPushButton#stepBtn:disabled {{
    background: rgba(255, 255, 255, 95);
    border-color: rgba(80, 60, 65, 28);
    color: rgba(111, 98, 101, 130);
}}
QWidget#autocalSurface QPushButton#dangerBtn {{
    color: white;
    font-weight: 700;
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #C81E1E, stop:1 #991B1B);
    border: 1px solid #7F1D1D;
    border-radius: 9px;
    padding: 6px 14px;
}}
QWidget#autocalSurface QPushButton#dangerBtn:hover {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #DC2626, stop:1 #B91C1C);
}}
QWidget#autocalSurface QPushButton#dangerBtn:disabled {{
    color: rgba(127, 29, 29, 115);
    background: rgba(254, 226, 226, 125);
    border-color: rgba(185, 28, 28, 55);
}}
QWidget#autocalSurface QPushButton#procRowBtn {{
    text-align: left;
    padding: 8px 10px;
    border-radius: 10px;
    background: rgba(255, 255, 255, 175);
    border: 1px solid rgba(122, 2, 25, 32);
}}
QWidget#autocalSurface QPushButton#procRowBtn:hover {{
    background: rgba(255, 255, 255, 232);
    border-color: rgba(122, 2, 25, 80);
}}
QWidget#autocalSurface QPushButton#procRowBtn[selected="true"] {{
    background: rgba(255, 255, 255, 245);
    border: 1.5px solid {TOKENS.maroon};
    border-left: 4px solid {TOKENS.maroon};
}}
QWidget#autocalSurface QPushButton#accent:disabled {{
    color: rgba(255, 255, 255, 175);
    background: rgba(122, 2, 25, 86);
    border: 1px solid rgba(122, 2, 25, 45);
}}
QWidget#autocalSurface QTableWidget {{
    font-size: 11px;
    selection-background-color: rgba(122, 2, 25, 28);
    selection-color: {TOKENS.ink};
}}
QWidget#autocalSurface QHeaderView::section {{
    font-size: 10.5px;
    padding: 4px 5px;
}}
QWidget#autocalSurface QFrame#procRowCard {{
    background: rgba(255, 255, 255, 175);
    border: 1px solid rgba(122, 2, 25, 32);
    border-radius: 10px;
}}
QWidget#autocalSurface QFrame#procRowCard[selected="true"] {{
    background: rgba(255, 255, 255, 245);
    border: 1.5px solid {TOKENS.maroon};
    border-left: 4px solid {TOKENS.maroon};
}}
"""


def _format_coil(coil: Coil) -> str:
    return "Axial (Z)" if coil == Coil.AXIAL else "Transverse"


def _format_quality_word(quality: Quality) -> str:
    if quality == Quality.PASS:
        return "Pass"
    if quality == Quality.WARN:
        return "Warning"
    return "Fail"


def _quality_level(quality: Quality) -> str:
    if quality == Quality.PASS:
        return "ready"
    if quality == Quality.WARN:
        return "warning"
    return "error"


def _point_worst_quality(point: PointResult) -> Quality:
    order = (Quality.PASS, Quality.WARN, Quality.FAIL)
    return max((check.quality for check in point.checks), default=Quality.PASS, key=order.index)


def _format_local_timestamp_and_age(iso_utc: str | None) -> str:
    if not iso_utc:
        return "No runs yet"
    try:
        dt = datetime.fromisoformat(iso_utc.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        local_dt = dt.astimezone()
        now = datetime.now(timezone.utc)
        delta_s = max(0.0, (now - dt.astimezone(timezone.utc)).total_seconds())
        if delta_s < 60:
            age = "just now"
        elif delta_s < 3600:
            age = f"{int(delta_s // 60)}m ago"
        elif delta_s < 86400:
            age = f"{int(delta_s // 3600)}h ago"
        else:
            age = f"{int(delta_s // 86400)}d ago"
        return f"{local_dt.strftime('%Y-%m-%d %H:%M')} · {age}"
    except ValueError:
        return iso_utc


def _compute_linear_residuals(points: list[PointResult]) -> tuple[CurveFit | None, dict[int, float]]:
    up = [pt for pt in points if pt.sweep == Sweep.UP]
    if len(up) < 2:
        return None, {}
    xs = [pt.monitor_mean_v for pt in up]
    ys = [pt.field_mean_mT for pt in up]
    xc = sum(xs) / len(xs)
    yc = sum(ys) / len(ys)
    var = sum((x - xc) ** 2 for x in xs)
    if var <= 0:
        return None, {}
    slope = sum((x - xc) * (y - yc) for x, y in zip(xs, ys)) / var
    intercept = yc - slope * xc
    residuals = tuple(y - (slope * x + intercept) for x, y in zip(xs, ys))
    rmse = math.sqrt(sum(r * r for r in residuals) / len(residuals))
    fit = CurveFit(slope, intercept, rmse, residuals)
    by_idx = {pt.point_index: res for pt, res in zip(up, residuals)}
    return fit, by_idx


class _NumericItem(QtWidgets.QTableWidgetItem):
    """Table item that sorts by an attached numeric key when available."""

    def __init__(self, text: str, sort_key: float | str | None = None) -> None:
        super().__init__(text)
        self._sort_key = sort_key

    def __lt__(self, other: QtWidgets.QTableWidgetItem) -> bool:
        if isinstance(other, _NumericItem):
            a, b = self._sort_key, other._sort_key
            if isinstance(a, (int, float)) and isinstance(b, (int, float)):
                return a < b
            if a is None and b is not None:
                return False
            if a is not None and b is None:
                return True
        return super().__lt__(other)


class _AutocalWorker(QtCore.QThread):
    """Single UI-owned QThread adapter relaying immutable service events and outcomes."""

    event_emitted = QtCore.Signal(object)
    completed = QtCore.Signal(object, object)

    def __init__(
        self,
        kind: str,
        fn: Callable[..., object],
        *,
        cancel: threading.Event | None = None,
        parent: QtCore.QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.kind = kind
        self._fn = fn
        self.cancel = cancel if cancel is not None else threading.Event()
        self.result: object = None
        self.error: BaseException | None = None

    def run(self) -> None:
        try:
            self.result = self._fn(self.cancel, self.event_emitted.emit)
        except BaseException as exc:  # noqa: BLE001 - relay typed & unexpected failures to GUI
            self.error = exc
        self.completed.emit(self.result, self.error)


class _FallbackPlotWidget(QtWidgets.QWidget):
    """Dependency-free QPainter fallback when pyqtgraph is unavailable."""

    def __init__(self, title: str, x_label: str, y_label: str, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self._title = title
        self._x_label = x_label
        self._y_label = y_label
        self._summary = f"{title}: no data"
        self.setMinimumHeight(140)
        self.setFocusPolicy(QtCore.Qt.FocusPolicy.StrongFocus)

    def set_summary(self, summary: str) -> None:
        self._summary = summary
        self.setAccessibleDescription(summary)
        self.update()

    def paintEvent(self, event: QtGui.QPaintEvent) -> None:  # type: ignore[override]
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
        rect = QtCore.QRectF(self.rect()).adjusted(1, 1, -1, -1)
        painter.setPen(QtGui.QPen(QtGui.QColor(122, 2, 25, 48), 1))
        painter.setBrush(QtGui.QColor(255, 255, 255, 195))
        painter.drawRoundedRect(rect, 10, 10)
        painter.setPen(QtGui.QColor(TOKENS.ink))
        painter.drawText(rect.adjusted(12, 10, -12, -10), QtCore.Qt.AlignmentFlag.AlignCenter | QtCore.Qt.TextFlag.TextWordWrap, self._summary)
        painter.end()


class _AfCurvePlots(QtWidgets.QWidget):
    """Live AF curve plot (with prior curve overlay & SD whiskers) plus residual plot."""

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self._curve_summary = "AF curve plot: no points plotted yet."
        self._residual_summary = "Residual plot: no residuals plotted yet."
        self._last_point_count = 0
        self._has_prior = False
        self._build_ui()

    def _build_ui(self) -> None:
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        legend_row = QtWidgets.QHBoxLayout()
        legend_row.setContentsMargins(2, 0, 2, 0)
        legend_row.setSpacing(12)
        self._legend_label = QtWidgets.QLabel(
            f"<span style='color:{TOKENS.maroon}; font-weight:700;'>━━ UP</span>"
            f"&nbsp;&nbsp;<span style='color:#B7791F; font-weight:700;'>┄┄ DOWN</span>"
            f"&nbsp;&nbsp;<span style='color:{TOKENS.muted}; font-weight:600;'>┄┄ Prior curve</span>"
        )
        self._legend_label.setTextFormat(QtCore.Qt.TextFormat.RichText)
        legend_row.addWidget(self._legend_label)
        legend_row.addStretch(1)
        self._fit_summary = QtWidgets.QLabel("Linear fit: pending")
        self._fit_summary.setObjectName("autocalMuted")
        legend_row.addWidget(self._fit_summary)
        layout.addLayout(legend_row)

        if pg is not None:
            self.curve_plot = pg.PlotWidget()
            self.curve_plot.setMinimumHeight(175)
            self.curve_plot.setMaximumHeight(195)
            self.curve_plot.setSizePolicy(
                QtWidgets.QSizePolicy.Policy.Expanding,
                QtWidgets.QSizePolicy.Policy.Fixed,
            )
            self.curve_plot.setFocusPolicy(QtCore.Qt.FocusPolicy.StrongFocus)
            self.curve_plot.setAccessibleName("AF curve plot")
            self.curve_plot.setAccessibleDescription(self._curve_summary)
            self.curve_plot.viewport().setAccessibleName("AF curve plot")
            self.curve_plot.viewport().setAccessibleDescription(self._curve_summary)
            style_glass_plot(self.curve_plot, x_label="Monitor peak (V)", y_label="Field (mT)")
            self.curve_plot.getPlotItem().getAxis("left").setWidth(54)
            self.curve_plot.getPlotItem().setContentsMargins(4, 4, 10, 4)
            self.curve_plot.setMenuEnabled(False)
            self.curve_plot.setMouseEnabled(x=False, y=False)
            self.curve_plot.hideButtons()

            self._prior_item = self.curve_plot.plot(
                [], [],
                pen=pg.mkPen(color=TOKENS.muted, width=1.8, style=QtCore.Qt.PenStyle.DashLine),
                symbol="o",
                symbolSize=5,
                symbolPen=pg.mkPen(TOKENS.muted),
                symbolBrush=pg.mkBrush(255, 255, 255, 220),
                name="Prior curve",
            )
            self._up_item = self.curve_plot.plot(
                [], [],
                pen=pg.mkPen(color=TOKENS.maroon, width=2.4),
                symbol="o",
                symbolSize=8,
                symbolPen=pg.mkPen(TOKENS.maroon_dark, width=1.4),
                symbolBrush=pg.mkBrush(TOKENS.maroon),
                name="UP sweep",
            )
            self._up_err = pg.ErrorBarItem(
                x=np.asarray([], dtype=float),
                y=np.asarray([], dtype=float),
                top=np.asarray([], dtype=float),
                bottom=np.asarray([], dtype=float),
                left=np.asarray([], dtype=float),
                right=np.asarray([], dtype=float),
                beam=0.012,
                pen=pg.mkPen(TOKENS.maroon_dark, width=1.4),
            )
            self.curve_plot.addItem(self._up_err)

            self._down_item = self.curve_plot.plot(
                [], [],
                pen=pg.mkPen(color=TOKENS.gold, width=2.4, style=QtCore.Qt.PenStyle.DashLine),
                symbol="d",
                symbolSize=8,
                symbolPen=pg.mkPen("#9A6700", width=1.4),
                symbolBrush=pg.mkBrush(TOKENS.gold),
                name="DOWN sweep",
            )
            self._down_err = pg.ErrorBarItem(
                x=np.asarray([], dtype=float),
                y=np.asarray([], dtype=float),
                top=np.asarray([], dtype=float),
                bottom=np.asarray([], dtype=float),
                left=np.asarray([], dtype=float),
                right=np.asarray([], dtype=float),
                beam=0.012,
                pen=pg.mkPen("#9A6700", width=1.3),
            )
            self.curve_plot.addItem(self._down_err)

            self._verify_item = self.curve_plot.plot(
                [], [],
                pen=None,
                symbol="s",
                symbolSize=9,
                symbolPen=pg.mkPen(TOKENS.maroon_dark, width=1.5),
                symbolBrush=pg.mkBrush(TOKENS.maroon),
                name="Verification",
            )
            self._verify_err = pg.ErrorBarItem(
                x=np.asarray([], dtype=float),
                y=np.asarray([], dtype=float),
                top=np.asarray([], dtype=float),
                bottom=np.asarray([], dtype=float),
                beam=0.012,
                pen=pg.mkPen(TOKENS.maroon_dark, width=1.4),
            )
            self.curve_plot.addItem(self._verify_err)

            self.residual_plot = pg.PlotWidget()
            self.residual_plot.setMinimumHeight(105)
            self.residual_plot.setMaximumHeight(120)
            self.residual_plot.setSizePolicy(
                QtWidgets.QSizePolicy.Policy.Expanding,
                QtWidgets.QSizePolicy.Policy.Fixed,
            )
            self.residual_plot.setFocusPolicy(QtCore.Qt.FocusPolicy.StrongFocus)
            self.residual_plot.setAccessibleName("Residual plot")
            self.residual_plot.setAccessibleDescription(self._residual_summary)
            self.residual_plot.viewport().setAccessibleName("Residual plot")
            self.residual_plot.viewport().setAccessibleDescription(self._residual_summary)
            style_glass_plot(self.residual_plot, x_label="Monitor peak (V)", y_label="Res (mT)")
            self.residual_plot.getPlotItem().getAxis("left").setWidth(54)
            self.residual_plot.getPlotItem().setContentsMargins(4, 4, 10, 4)
            self.residual_plot.setXLink(self.curve_plot)
            self.residual_plot.setMenuEnabled(False)
            self.residual_plot.setMouseEnabled(x=False, y=False)
            self.residual_plot.hideButtons()

            self._res_zero = pg.InfiniteLine(
                pos=0.0,
                angle=0,
                pen=pg.mkPen(color=TOKENS.muted, width=1.2, style=QtCore.Qt.PenStyle.DashLine),
            )
            self.residual_plot.addItem(self._res_zero)
            self._res_item = self.residual_plot.plot(
                [], [],
                pen=pg.mkPen(color=TOKENS.maroon, width=1.6),
                symbol="o",
                symbolSize=8,
                symbolPen=pg.mkPen(TOKENS.maroon_dark, width=1.2),
                symbolBrush=pg.mkBrush(TOKENS.maroon),
            )
        else:
            self.curve_plot = _FallbackPlotWidget("AF curve plot", "Monitor peak (V)", "Field peak (mT)")
            self.curve_plot.setAccessibleName("AF curve plot")
            self.residual_plot = _FallbackPlotWidget("Residual plot", "Monitor peak (V)", "Residual (mT)")
            self.residual_plot.setAccessibleName("Residual plot")

        layout.addWidget(self.curve_plot, 3)
        layout.addWidget(self.residual_plot, 2)

        self.curve_summary_label = QtWidgets.QLabel(self._curve_summary)
        self.curve_summary_label.setObjectName("autocalMuted")
        self.curve_summary_label.setWordWrap(True)
        self.curve_summary_label.setAccessibleName("AF curve plot summary")
        layout.addWidget(self.curve_summary_label)

        self.residual_summary_label = QtWidgets.QLabel(self._residual_summary)
        self.residual_summary_label.setObjectName("autocalMuted")
        self.residual_summary_label.setWordWrap(True)
        self.residual_summary_label.setAccessibleName("Residual plot summary")
        layout.addWidget(self.residual_summary_label)

    def clear_plots(self) -> None:
        self.update_data(None, [], None)

    def update_data(
        self,
        active_curve: ActiveCurve | None,
        points: list[PointResult] | tuple[PointResult, ...],
        fit: CurveFit | None = None,
        *,
        verifies: bool = False,
    ) -> None:
        pts = list(points)
        self._last_point_count = len(pts)
        self._has_prior = active_curve is not None and len(active_curve.knots) >= 2

        up_pts = [pt for pt in pts if pt.sweep == Sweep.UP]
        down_pts = [pt for pt in pts if pt.sweep == Sweep.DOWN]
        verify_pts = [pt for pt in pts if pt.sweep == Sweep.VERIFY]

        computed_fit = fit
        residuals_by_idx: dict[int, float] = {}
        if verifies:
            for pt in verify_pts:
                if pt.active_expected_mT is not None:
                    residuals_by_idx[pt.point_index] = pt.field_mean_mT - pt.active_expected_mT
        else:
            if computed_fit is not None and len(computed_fit.residuals_mT) == len(up_pts):
                for pt, res in zip(up_pts, computed_fit.residuals_mT):
                    residuals_by_idx[pt.point_index] = res
            else:
                computed_fit, residuals_by_idx = _compute_linear_residuals(pts)
            for pt in up_pts:
                if pt.residual_mT is not None:
                    residuals_by_idx[pt.point_index] = pt.residual_mT

        if verifies:
            self._fit_summary.setText(
                f"Verification points: {len(verify_pts)}"
                if verify_pts
                else "Verification targets overlaid on active curve"
            )
        elif computed_fit is not None:
            self._fit_summary.setText(
                f"Fit: {computed_fit.slope_mT_per_v:.3f} mT/V · intercept {computed_fit.intercept_mT:+.3f} mT · RMSE {computed_fit.rmse_mT:.4f} mT"
            )
        else:
            self._fit_summary.setText("Linear fit: requires at least 2 UP points")

        if pg is not None:
            empty = np.asarray([], dtype=float)
            # Prior/active curve overlay
            if active_curve is not None and active_curve.knots:
                px = [k[0] for k in active_curve.knots]
                py = [k[1] for k in active_curve.knots]
                self._prior_item.setData(px, py)
            else:
                self._prior_item.setData([], [])

            # UP points (solid maroon + SD whiskers)
            if up_pts:
                ux = np.asarray([pt.monitor_mean_v for pt in up_pts], dtype=float)
                uy = np.asarray([pt.field_mean_mT for pt in up_pts], dtype=float)
                usy = np.asarray([pt.field_sd_mT for pt in up_pts], dtype=float)
                usx = np.asarray([pt.monitor_sd_v for pt in up_pts], dtype=float)
                self._up_item.setData(ux, uy)
                self._up_err.setData(x=ux, y=uy, top=usy, bottom=usy, left=usx, right=usx, beam=0.012)
            else:
                self._up_item.setData([], [])
                self._up_err.setData(x=empty, y=empty, top=empty, bottom=empty, left=empty, right=empty)

            # DOWN points (gold dashed + SD whiskers)
            if down_pts:
                dx = np.asarray([pt.monitor_mean_v for pt in down_pts], dtype=float)
                dy = np.asarray([pt.field_mean_mT for pt in down_pts], dtype=float)
                dsy = np.asarray([pt.field_sd_mT for pt in down_pts], dtype=float)
                dsx = np.asarray([pt.monitor_sd_v for pt in down_pts], dtype=float)
                self._down_item.setData(dx, dy)
                self._down_err.setData(x=dx, y=dy, top=dsy, bottom=dsy, left=dsx, right=dsx, beam=0.012)
            else:
                self._down_item.setData([], [])
                self._down_err.setData(x=empty, y=empty, top=empty, bottom=empty, left=empty, right=empty)

            # VERIFY points (maroon markers + SD whiskers)
            if verify_pts:
                vx = np.asarray([pt.monitor_mean_v for pt in verify_pts], dtype=float)
                vy = np.asarray([pt.field_mean_mT for pt in verify_pts], dtype=float)
                vsy = np.asarray([pt.field_sd_mT for pt in verify_pts], dtype=float)
                self._verify_item.setData(vx, vy)
                self._verify_err.setData(x=vx, y=vy, top=vsy, bottom=vsy, beam=0.012)
            else:
                self._verify_item.setData([], [])
                self._verify_err.setData(x=empty, y=empty, top=empty, bottom=empty)

            # Residual plot points
            res_pts = verify_pts if verifies else up_pts
            rx = [pt.monitor_mean_v for pt in res_pts if pt.point_index in residuals_by_idx]
            ry = [residuals_by_idx[pt.point_index] for pt in res_pts if pt.point_index in residuals_by_idx]
            if rx:
                brushes = []
                for pt in res_pts:
                    if pt.point_index not in residuals_by_idx:
                        continue
                    q = _point_worst_quality(pt)
                    if q == Quality.FAIL:
                        brushes.append(pg.mkBrush("#B91C1C"))
                    elif q == Quality.WARN:
                        brushes.append(pg.mkBrush("#D97706"))
                    else:
                        brushes.append(pg.mkBrush(TOKENS.maroon))
                self._res_item.setData(rx, ry, symbolBrush=brushes)
                max_abs = max((abs(v) for v in ry), default=0.05)
                pad = max(max_abs * 1.35, 0.05)
                self.residual_plot.setYRange(-pad, pad, padding=0.05)
            else:
                self._res_item.setData([], [])
                self.residual_plot.setYRange(-0.1, 0.1)

        # Accessible & visible summaries
        parts = []
        if up_pts:
            parts.append(
                f"{len(up_pts)} UP point(s) ({up_pts[0].field_mean_mT:.2f}–{up_pts[-1].field_mean_mT:.2f} mT)"
            )
        if down_pts:
            parts.append(f"{len(down_pts)} DOWN point(s)")
        if verify_pts:
            parts.append(f"{len(verify_pts)} verification point(s)")
        if self._has_prior and active_curve is not None:
            parts.append(f"prior curve overlaid ({active_curve.min_mT:.2f}–{active_curve.max_mT:.2f} mT)")
        else:
            parts.append("no prior curve")
        self._curve_summary = "AF curve: " + (", ".join(parts) if parts else "no points plotted yet.")
        self.curve_plot.setAccessibleDescription(self._curve_summary)
        if pg is not None:
            self.curve_plot.viewport().setAccessibleDescription(self._curve_summary)
        self.curve_summary_label.setText(self._curve_summary)

        if residuals_by_idx:
            vals = list(residuals_by_idx.values())
            max_r = max(vals, key=abs)
            if verifies:
                self._residual_summary = f"Verification deviation from target: max {max_r:+.4f} mT across {len(vals)} point(s)."
            elif computed_fit is not None:
                self._residual_summary = f"Linear fit residuals: RMSE {computed_fit.rmse_mT:.4f} mT, max {max_r:+.4f} mT."
            else:
                self._residual_summary = f"Residuals: max {max_r:+.4f} mT."
        else:
            self._residual_summary = "Residual plot: awaiting points for residual comparison against zero."
        self.residual_plot.setAccessibleDescription(self._residual_summary)
        if pg is not None:
            self.residual_plot.viewport().setAccessibleDescription(self._residual_summary)
        self.residual_summary_label.setText(self._residual_summary)
        if pg is None:
            self.curve_plot.set_summary(self._curve_summary)
            self.residual_plot.set_summary(self._residual_summary)


class MountConfirmationDialog(QtWidgets.QDialog):
    """Local one-shot confirmation dialog gating live Start/Resume and local Simulated Start."""

    def __init__(
        self,
        plan: RunPlan,
        *,
        probe_id: str,
        resume_id: str | None = None,
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("glassDialog")
        self.setModal(True)
        self._plan = plan
        self._probe_id = probe_id.strip()
        self._resume_id = resume_id
        self._is_simulated = plan.mode == Mode.SIMULATED
        action_title = "Confirm probe and resume sweep" if resume_id else "Confirm probe and start sweep"
        self.setWindowTitle(action_title)
        self.setMinimumWidth(460)
        self._build_ui()
        self._sync_accept_enabled()

    def _build_ui(self) -> None:
        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(12)

        card = QtWidgets.QFrame()
        card.setObjectName("dialogCard")
        card_layout = QtWidgets.QVBoxLayout(card)
        card_layout.setContentsMargins(16, 14, 16, 14)
        card_layout.setSpacing(10)

        title = QtWidgets.QLabel(
            "Resume AF calibration sweep" if self._resume_id else "Start AF calibration sweep"
        )
        title.setObjectName("dialogTitle")
        card_layout.addWidget(title)

        guidance_text = (
            "No-Communication practice. Simulated points cannot become a station calibration. "
            "Confirm locally below to start the simulated sweep."
            if self._is_simulated
            else (
                "Connect the qualified gaussmeter and mount the aligned Hall probe at the accepted AF coil center. "
                "Verify degausser cooling is active, stay clear during the sweep, and confirm every check below."
            )
        )
        guidance = QtWidgets.QLabel(guidance_text)
        guidance.setObjectName("guidanceText")
        guidance.setWordWrap(True)
        card_layout.addWidget(guidance)

        meta = QtWidgets.QFormLayout()
        meta.setSpacing(6)
        proc_name = "Verify AF curve" if self._plan.request.procedure_id.verifies else "AF coil curve"
        meter_name = (
            f"Hirst 908A (COM{self._plan.request.serial_port})"
            if self._plan.request.meter_choice == MeterChoice.HIRST_SERIAL
            else "USB (auto-detect)"
        )
        meta.addRow("Procedure:", QtWidgets.QLabel(f"{proc_name} · {_format_coil(self._plan.coil)}"))
        meta.addRow("Mode:", QtWidgets.QLabel("SIMULATED (No-Comm)" if self._is_simulated else "LIVE"))
        meta.addRow("Meter:", QtWidgets.QLabel(meter_name))
        meta.addRow("Probe ID:", QtWidgets.QLabel(self._probe_id or "—"))
        meta.addRow(
            "Plan:",
            QtWidgets.QLabel(
                f"{len(self._plan.points)} point(s) × {self._plan.request.repeats} repeat(s) · "
                f"cap {self._plan.field_limit_mT:.3g} mT"
            ),
        )
        if self._resume_id:
            meta.addRow("Resuming run:", QtWidgets.QLabel(self._resume_id))
        card_layout.addLayout(meta)

        self.mounted_check = QtWidgets.QCheckBox("Hall probe mounted and aligned at AF coil center")
        self.mounted_check.setAccessibleName("Mounted and aligned")
        self.cooling_check = QtWidgets.QCheckBox("AF coil cooling active and verified")
        self.cooling_check.setAccessibleName("Cooling active")
        self.area_check = QtWidgets.QCheckBox("Work area clear and drive interval confirmed for this coil")
        self.area_check.setAccessibleName("Work area clear")

        for cb in (self.mounted_check, self.cooling_check, self.area_check):
            cb.toggled.connect(self._sync_accept_enabled)
            cb.setVisible(not self._is_simulated)
            card_layout.addWidget(cb)

        self._hint = QtWidgets.QLabel()
        self._hint.setObjectName("dialogSubtitle")
        self._hint.setWordWrap(True)
        card_layout.addWidget(self._hint)
        root.addWidget(card)

        buttons = QtWidgets.QHBoxLayout()
        buttons.addStretch(1)
        start_label = "Resume sweep" if self._resume_id else "Start sweep"
        self.confirm_btn = QtWidgets.QPushButton(start_label)
        self.confirm_btn.setObjectName("accent")
        self.confirm_btn.setAccessibleName(start_label)
        self.confirm_btn.setAutoDefault(False)
        self.confirm_btn.setDefault(False)
        self.confirm_btn.clicked.connect(self.accept)

        self.cancel_btn = QtWidgets.QPushButton("Cancel")
        self.cancel_btn.setAccessibleName("Cancel")
        self.cancel_btn.setAutoDefault(False)
        self.cancel_btn.clicked.connect(self.reject)

        buttons.addWidget(self.confirm_btn)
        buttons.addWidget(self.cancel_btn)
        root.addLayout(buttons)

        # Explicit tab order: Mounted and aligned -> Cooling active -> Work area clear -> Start/Resume -> Cancel
        self.setTabOrder(self.mounted_check, self.cooling_check)
        self.setTabOrder(self.cooling_check, self.area_check)
        self.setTabOrder(self.area_check, self.confirm_btn)
        self.setTabOrder(self.confirm_btn, self.cancel_btn)

    def _sync_accept_enabled(self) -> None:
        if self._is_simulated:
            self.confirm_btn.setEnabled(True)
            self._hint.setText("Physical mount checks are bypassed in Simulated mode; local Start click is required.")
            return
        all_checked = (
            self.mounted_check.isChecked()
            and self.cooling_check.isChecked()
            and self.area_check.isChecked()
        )
        has_probe = bool(self._probe_id)
        self.confirm_btn.setEnabled(all_checked and has_probe)
        if not has_probe:
            self._hint.setText("Enter a Probe ID in Prepare before starting a live sweep.")
        elif not all_checked:
            self._hint.setText("Check all three physical safety attestations to enable Start.")
        else:
            self._hint.setText("Ready to energize according to the inspected point plan.")

    def confirmation(self, challenge_id: str) -> MountConfirmation:
        return MountConfirmation(
            challenge_id=challenge_id,
            operator=self._plan.operator,
            plan_sha256=self._plan.plan_sha256,
            confirmed_utc=datetime.now(timezone.utc).isoformat(),
            probe_id=self._probe_id,
            probe_mounted_aligned=bool(self.mounted_check.isChecked()),
            cooling_active=bool(self.cooling_check.isChecked()),
            work_area_clear=bool(self.area_check.isChecked()),
        )


class _ProcedureRowWidget(QtWidgets.QFrame):
    """Accessible selectable card row in the 248 px procedure list."""

    clicked = QtCore.Signal()

    def __init__(self, info: ProcedureInfo, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self.info = info
        self.setObjectName("procRowCard")
        self.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(QtCore.Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Maximum)

        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(10, 9, 10, 9)
        outer.setSpacing(5)

        top = QtWidgets.QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(6)
        self._title_lbl = QtWidgets.QLabel(info.title)
        self._title_lbl.setStyleSheet(f"color: {TOKENS.ink}; font-weight: 700; font-size: 12px;")
        top.addWidget(self._title_lbl, 1)

        self._coil_lbl = QtWidgets.QLabel(_format_coil(info.coil))
        self._coil_lbl.setStyleSheet(
            f"color: {TOKENS.maroon}; background: rgba(122, 2, 25, 18); "
            "border-radius: 6px; padding: 2px 6px; font-size: 10px; font-weight: 700;"
        )
        self._coil_lbl.setSizePolicy(QtWidgets.QSizePolicy.Policy.Fixed, QtWidgets.QSizePolicy.Policy.Fixed)
        top.addWidget(self._coil_lbl)
        outer.addLayout(top)

        mid = QtWidgets.QHBoxLayout()
        mid.setContentsMargins(0, 0, 0, 0)
        mid.setSpacing(6)
        self._quality_chip = QtWidgets.QLabel()
        self._quality_chip.setSizePolicy(QtWidgets.QSizePolicy.Policy.Fixed, QtWidgets.QSizePolicy.Policy.Fixed)
        if info.last_run_id and info.last_quality is not None:
            chip_word = "Check flagged" if info.last_quality == Quality.WARN else _format_quality_word(info.last_quality)
            set_semantic_status(
                self._quality_chip,
                chip_word,
                _quality_level(info.last_quality),
                accessible_name=f"{info.title} {_format_coil(info.coil)} quality",
                show_prefix=True,
            )
        else:
            set_semantic_status(
                self._quality_chip,
                "No runs yet",
                "neutral",
                accessible_name=f"{info.title} {_format_coil(info.coil)} status",
                show_prefix=False,
            )
            self._quality_chip.setObjectName("statusText")
        mid.addWidget(self._quality_chip)

        if info.last_mode == Mode.SIMULATED:
            sim = QtWidgets.QLabel()
            sim.setSizePolicy(QtWidgets.QSizePolicy.Policy.Fixed, QtWidgets.QSizePolicy.Policy.Fixed)
            set_semantic_status(sim, "SIMULATED", "simulated", show_prefix=False)
            sim.setObjectName("statusText")
            mid.addWidget(sim)
        mid.addStretch(1)
        outer.addLayout(mid)

        ts_text = _format_local_timestamp_and_age(info.last_completed_utc) if info.last_run_id else ""
        self._time_lbl = QtWidgets.QLabel(ts_text)
        self._time_lbl.setObjectName("autocalMuted")
        self._time_lbl.setWordWrap(True)
        self._time_lbl.setVisible(bool(ts_text))
        outer.addWidget(self._time_lbl)

        quality_desc = _format_quality_word(info.last_quality) if info.last_quality else "No runs yet"
        sim_desc = ", simulated" if info.last_mode == Mode.SIMULATED else ""
        self.setAccessibleName(f"{info.title} — {_format_coil(info.coil)}")
        self.setAccessibleDescription(f"{quality_desc}{sim_desc}. {ts_text or 'No runs yet'}")

    def mouseReleaseEvent(self, event: QtGui.QMouseEvent) -> None:  # type: ignore[override]
        if self.isEnabled() and event.button() == QtCore.Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event: QtGui.QKeyEvent) -> None:  # type: ignore[override]
        if self.isEnabled() and event.key() in (QtCore.Qt.Key.Key_Return, QtCore.Qt.Key.Key_Enter, QtCore.Qt.Key.Key_Space):
            self.clicked.emit()
            return
        super().keyPressEvent(event)

    def set_selected(self, selected: bool) -> None:
        self.setProperty("selected", selected)
        style = self.style()
        style.unpolish(self)
        style.polish(self)
        self.update()


class AutomatedCalibrationPanel(QtWidgets.QWidget):
    """Operator surface for AF coil curve calibration and verification."""

    active_changed = QtCore.Signal(bool)
    stage_changed = QtCore.Signal(str)

    def __init__(
        self,
        service: CalibrationService,
        *,
        close_with_config: Callable[[AppConfig], bool] | None = None,
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("autocalSurface")
        self.setStyleSheet(_AUTOCAL_QSS)
        self._service = service
        self._close_with_config = close_with_config

        self._stage: Stage = Stage.PREPARE
        self._station_state: StationState = StationState(False, Operation.NONE, False, False, "")
        self._procedures: tuple[ProcedureInfo, ...] = ()
        self._current_plan: RunPlan | None = None
        self._preview_error: str = ""
        self._resumable_ids: tuple[str, ...] = ()
        self._active_challenge_id: str | None = None
        self._worker: _AutocalWorker | None = None
        self._stop_requested: bool = False

        # Live sweep / review state
        self._sweep_plan: RunPlan | None = None
        self._sweep_points: list[PointResult] = []
        self._sweep_current_point: int = 0
        self._sweep_total_points: int = 0
        self._sweep_state: RunState = RunState.READY
        self._current_report: RunReport | None = None
        self._coil_records: CoilRecords | None = None
        self._records_error: str = ""
        self._awaiting_apply_banner: str = ""
        self._lifecycle_message: str = ""
        self._lifecycle_level: str = "neutral"

        # Progress coalescing (<= 10 Hz)
        self._pending_progress_event: RunEvent | None = None
        self._last_progress_render: float = 0.0
        self._progress_timer = QtCore.QTimer(self)
        self._progress_timer.setSingleShot(True)
        self._progress_timer.setInterval(_PROGRESS_COALESCE_MS)
        self._progress_timer.timeout.connect(self._flush_pending_progress)

        self._suppress_input_signals = False
        self._layout_mode = "two-column"
        self._proc_rows: dict[ProcedureId, _ProcedureRowWidget] = {}

        self._build_ui()
        self._apply_responsive_layout(max(self.width(), _TWO_COLUMN_BREAKPOINT))
        self.refresh_all()

    # ── Public API delegated from CalibrationCenterPanel ────────────────────

    def is_active(self) -> bool:
        return self._worker is not None

    def stop_sweep(self) -> None:
        """Idempotently request stop of an active sweep without blocking."""
        if self._worker is None or self._worker.kind != "run":
            return
        self._worker.cancel.set()
        if not self._stop_requested:
            self._stop_requested = True
            self._sweep_state = RunState.STOPPING
            self.stop_btn.setEnabled(False)
            self._set_sweep_status("Stopping and verifying field is off…", "warning")

    def can_stop_sweep(self) -> bool:
        return self._worker is not None and self._worker.kind == "run" and not self._stop_requested

    def companion_status(self) -> dict[str, object] | None:
        """Publish instrument.af_calibration snapshot on the GUI thread."""
        # Active sweep continues publishing even when panel is hidden
        if self._worker is not None and self._worker.kind == "run" and self._sweep_plan is not None:
            if self._sweep_plan.request.procedure_id.verifies:
                return None
            return {
                "coil": self._sweep_plan.coil.value.lower(),
                "state": "stopping" if self._stop_requested or self._sweep_state == RunState.STOPPING else "sweeping",
                "simulated": self._sweep_plan.mode == Mode.SIMULATED,
                "point": int(self._sweep_current_point),
                "total": len(self._sweep_plan.points),
                "points": [
                    [pt.target_drive_v, pt.monitor_mean_v, pt.field_mean_mT]
                    for pt in self._sweep_points
                    if pt.sweep == Sweep.UP
                ],
            }
        # Terminal review state for a curve run
        if self._stage == Stage.REVIEW and self._current_report is not None:
            plan = self._current_report.plan
            if plan.request.procedure_id.verifies:
                return None
            committed_up = [pt for pt in self._current_report.points if pt.sweep == Sweep.UP]
            return {
                "coil": plan.coil.value.lower(),
                "state": "review",
                "simulated": plan.mode == Mode.SIMULATED,
                "point": len(self._current_report.points),
                "total": len(plan.points),
                "points": [
                    [pt.target_drive_v, pt.monitor_mean_v, pt.field_mean_mT]
                    for pt in committed_up
                ],
            }
        return None

    @property
    def layout_mode(self) -> str:
        return self._layout_mode

    @property
    def current_stage(self) -> Stage:
        return self._stage

    def refresh_all(self) -> None:
        self._revoke_active_challenge()
        self._refresh_station_state()
        self._refresh_procedures()
        self._refresh_preview()
        self._refresh_records()
        self._sync_controls()

    # ── UI Construction ─────────────────────────────────────────────────────

    def _build_ui(self) -> None:
        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self._page_scroll = QtWidgets.QScrollArea()
        self._page_scroll.setObjectName("autocalScroll")
        self._page_scroll.setWidgetResizable(True)
        self._page_scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)

        self._page_body = QtWidgets.QWidget()
        self._responsive_layout = QtWidgets.QBoxLayout(QtWidgets.QBoxLayout.Direction.LeftToRight, self._page_body)
        self._responsive_layout.setContentsMargins(0, 0, 0, 0)
        self._responsive_layout.setSpacing(_LAYOUT_GUTTER)

        # Left/top procedure list panel (248 px at >= 940 px)
        self.procedure_list_card = QtWidgets.QFrame()
        self.procedure_list_card.setObjectName("autocalListCard")
        self.procedure_list_card.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Fixed,
            QtWidgets.QSizePolicy.Policy.Preferred,
        )
        list_layout = QtWidgets.QVBoxLayout(self.procedure_list_card)
        list_layout.setContentsMargins(12, 12, 12, 12)
        list_layout.setSpacing(8)

        list_hdr = QtWidgets.QLabel("PROCEDURES")
        list_hdr.setObjectName("sectionHdr")
        list_layout.addWidget(list_hdr)

        self._proc_list_container = QtWidgets.QVBoxLayout()
        self._proc_list_container.setContentsMargins(0, 0, 0, 0)
        self._proc_list_container.setSpacing(8)
        list_layout.addLayout(self._proc_list_container)

        self._inspect_last_btn = QtWidgets.QPushButton("Inspect latest run")
        self._inspect_last_btn.setAccessibleName("Inspect latest run")
        self._inspect_last_btn.setEnabled(False)
        self._inspect_last_btn.clicked.connect(self._on_inspect_latest)
        list_layout.addWidget(self._inspect_last_btn)
        list_layout.addStretch(1)

        self._responsive_layout.addWidget(self.procedure_list_card, 0)

        # Right/bottom expanding detail column
        self.detail_container = QtWidgets.QWidget()
        self.detail_container.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Expanding,
            QtWidgets.QSizePolicy.Policy.Expanding,
        )
        detail_layout = QtWidgets.QVBoxLayout(self.detail_container)
        detail_layout.setContentsMargins(0, 0, 0, 0)
        detail_layout.setSpacing(12)

        detail_layout.addWidget(self._build_header_and_stepper())
        detail_layout.addWidget(self._build_recovery_banner())

        # Stage pages
        self._prepare_page = self._build_prepare_stage()
        self._sweep_page = self._build_sweep_stage()
        self._plots_card = self._build_shared_plots_card()
        self._review_page = self._build_review_stage()
        self._approve_page = self._build_approve_stage()

        detail_layout.addWidget(self._prepare_page)
        detail_layout.addWidget(self._sweep_page)
        detail_layout.addWidget(self._plots_card)
        detail_layout.addWidget(self._review_page)
        detail_layout.addWidget(self._approve_page)
        detail_layout.addStretch(1)

        self._responsive_layout.addWidget(self.detail_container, 1)

        self._page_scroll.setWidget(self._page_body)
        outer.addWidget(self._page_scroll)

        self._wire_tab_orders()
        self._set_stage(Stage.PREPARE, force=True)

    def _build_header_and_stepper(self) -> QtWidgets.QFrame:
        card = QtWidgets.QFrame()
        card.setObjectName("autocalHeaderCard")
        layout = QtWidgets.QVBoxLayout(card)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(10)

        top = QtWidgets.QHBoxLayout()
        top.setSpacing(10)

        title_col = QtWidgets.QVBoxLayout()
        title_col.setSpacing(2)
        self._header_title = QtWidgets.QLabel("AF Coil Calibration")
        self._header_title.setObjectName("autocalTitle")
        self._header_subtitle = QtWidgets.QLabel("Prepare point plan, run automated sweep, review quality, and approve.")
        self._header_subtitle.setObjectName("autocalSubtitle")
        self._header_subtitle.setWordWrap(True)
        title_col.addWidget(self._header_title)
        title_col.addWidget(self._header_subtitle)
        top.addLayout(title_col, 1)

        fixed = (QtWidgets.QSizePolicy.Policy.Fixed, QtWidgets.QSizePolicy.Policy.Fixed)
        self.mode_chip = QtWidgets.QLabel()
        self.mode_chip.setSizePolicy(*fixed)
        set_semantic_status(self.mode_chip, "LIVE", "neutral", accessible_name="Operating mode", show_prefix=False)
        self.mode_chip.setObjectName("statusText")
        top.addWidget(self.mode_chip, 0, QtCore.Qt.AlignmentFlag.AlignVCenter)

        self.station_chip = QtWidgets.QLabel()
        self.station_chip.setSizePolicy(*fixed)
        set_semantic_status(self.station_chip, "Station ready", "ready", accessible_name="Station state")
        top.addWidget(self.station_chip, 0, QtCore.Qt.AlignmentFlag.AlignVCenter)

        # Always-reachable Stop sweep button pinned in header
        self.stop_btn = QtWidgets.QPushButton("Stop sweep")
        self.stop_btn.setObjectName("dangerBtn")
        self.stop_btn.setAccessibleName("Stop sweep")
        self.stop_btn.setSizePolicy(*fixed)
        self.stop_btn.setEnabled(False)
        self.stop_btn.setAutoDefault(False)
        self.stop_btn.clicked.connect(self.stop_sweep)
        top.addWidget(self.stop_btn, 0, QtCore.Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(top)

        # Horizontal Stepper: Prepare / Sweep / Review / Approve
        stepper_row = QtWidgets.QHBoxLayout()
        stepper_row.setSpacing(8)
        self._step_buttons: dict[Stage, QtWidgets.QPushButton] = {}
        for idx, (stage, label) in enumerate(
            (
                (Stage.PREPARE, "Prepare"),
                (Stage.SWEEP, "Sweep"),
                (Stage.REVIEW, "Review"),
                (Stage.APPROVE, "Approve"),
            ),
            start=1,
        ):
            btn = QtWidgets.QPushButton(f"{idx} · {label}")
            btn.setObjectName("stepBtn")
            btn.setAccessibleName(f"Step {idx}: {label}")
            btn.setAutoDefault(False)
            btn.clicked.connect(lambda _checked=False, s=stage: self._on_stepper_clicked(s))
            self._step_buttons[stage] = btn
            stepper_row.addWidget(btn, 1)
        layout.addLayout(stepper_row)

        self.stepper_status_label = QtWidgets.QLabel("Current step: Step 1 of 4 — Prepare")
        self.stepper_status_label.setObjectName("autocalMuted")
        self.stepper_status_label.setAccessibleName("Current calibration step")
        layout.addWidget(self.stepper_status_label)
        return card

    def _build_recovery_banner(self) -> QtWidgets.QFrame:
        self.recovery_banner = QtWidgets.QFrame()
        self.recovery_banner.setObjectName("autocalRecoveryBanner")
        layout = QtWidgets.QHBoxLayout(self.recovery_banner)
        layout.setContentsMargins(14, 10, 14, 10)
        layout.setSpacing(12)

        text_col = QtWidgets.QVBoxLayout()
        text_col.setSpacing(4)
        self.recovery_chip = QtWidgets.QLabel()
        set_semantic_status(
            self.recovery_chip,
            "Recovery required — AF energization and lifecycle actions locked",
            "error",
            accessible_name="Recovery status",
        )
        text_col.addWidget(self.recovery_chip)

        self.recovery_reason_label = QtWidgets.QLabel(
            "Verify field-off and stationary motors before starting, resuming, approving, or applying."
        )
        self.recovery_reason_label.setWordWrap(True)
        self.recovery_reason_label.setStyleSheet("color: #7F1D1D; font-size: 12px;")
        text_col.addWidget(self.recovery_reason_label)
        layout.addLayout(text_col, 1)

        self.verify_safe_btn = QtWidgets.QPushButton("Verify safe state")
        self.verify_safe_btn.setObjectName("dangerBtn")
        self.verify_safe_btn.setAccessibleName("Verify safe state")
        self.verify_safe_btn.setAutoDefault(False)
        self.verify_safe_btn.clicked.connect(self._on_verify_safe_state)
        layout.addWidget(self.verify_safe_btn)

        self.recovery_banner.setVisible(False)
        return self.recovery_banner

    def _build_prepare_stage(self) -> QtWidgets.QFrame:
        card = QtWidgets.QFrame()
        card.setObjectName("autocalCard")
        layout = QtWidgets.QVBoxLayout(card)
        layout.setContentsMargins(14, 12, 14, 14)
        layout.setSpacing(10)

        title = QtWidgets.QLabel("1 · Prepare sweep plan")
        title.setObjectName("autocalCardTitle")
        layout.addWidget(title)

        grid = QtWidgets.QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(8)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)

        def _lbl(text: str) -> QtWidgets.QLabel:
            w = QtWidgets.QLabel(text)
            w.setStyleSheet(f"color: {TOKENS.muted}; font-weight: 600;")
            w.setAlignment(QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter)
            return w

        self.procedure_combo = ContentComboBox()
        self.procedure_combo.setAccessibleName("Procedure")
        self.procedure_combo.addItem("AF coil curve", "curve")
        self.procedure_combo.addItem("Verify AF curve", "verify")
        self.procedure_combo.currentIndexChanged.connect(self._on_procedure_or_coil_changed)
        grid.addWidget(_lbl("Procedure:"), 0, 0)
        grid.addWidget(self.procedure_combo, 0, 1)

        self.coil_combo = ContentComboBox()
        self.coil_combo.setAccessibleName("Coil")
        self.coil_combo.addItem("Axial (Z)", Coil.AXIAL)
        self.coil_combo.addItem("Transverse", Coil.TRANSVERSE)
        self.coil_combo.currentIndexChanged.connect(self._on_procedure_or_coil_changed)
        grid.addWidget(_lbl("Coil:"), 0, 2)
        grid.addWidget(self.coil_combo, 0, 3)

        self.meter_combo = ContentComboBox()
        self.meter_combo.setAccessibleName("Meter")
        self.meter_combo.addItem("USB (auto-detect)", MeterChoice.AUTO_USB)
        self.meter_combo.addItem("Hirst 908A (serial)", MeterChoice.HIRST_SERIAL)
        self.meter_combo.currentIndexChanged.connect(self._on_meter_changed)
        grid.addWidget(_lbl("Meter:"), 1, 0)
        grid.addWidget(self.meter_combo, 1, 1)

        self._serial_port_label = _lbl("Serial port:")
        self.serial_port_combo = ContentComboBox()
        self.serial_port_combo.setAccessibleName("Serial port")
        self.serial_port_combo.addItem("Select COM port", None)
        for port in range(1, 257):
            self.serial_port_combo.addItem(f"COM{port}", port)
        self.serial_port_combo.currentIndexChanged.connect(self._on_prepare_input_changed)
        grid.addWidget(self._serial_port_label, 1, 2)
        grid.addWidget(self.serial_port_combo, 1, 3)

        self.probe_id_edit = QtWidgets.QLineEdit()
        self.probe_id_edit.setAccessibleName("Probe ID")
        self.probe_id_edit.setPlaceholderText("Installed Hall probe ID (e.g. Hirst-AF-01)")
        self.probe_id_edit.textChanged.connect(self._on_prepare_input_changed)
        grid.addWidget(_lbl("Probe ID:"), 2, 0)
        grid.addWidget(self.probe_id_edit, 2, 1, 1, 3)

        self._min_drive_label = _lbl("Min drive:")
        self.min_drive_spin = QtWidgets.QDoubleSpinBox()
        self.min_drive_spin.setAccessibleName("Minimum drive")
        self.min_drive_spin.setRange(0.001, 10.0)
        self.min_drive_spin.setDecimals(3)
        self.min_drive_spin.setSingleStep(0.05)
        self.min_drive_spin.setSuffix(" V")
        self.min_drive_spin.setValue(0.100)
        self.min_drive_spin.valueChanged.connect(self._on_prepare_input_changed)
        grid.addWidget(self._min_drive_label, 3, 0)
        grid.addWidget(self.min_drive_spin, 3, 1)

        self._max_drive_label = _lbl("Max drive:")
        self.max_drive_spin = QtWidgets.QDoubleSpinBox()
        self.max_drive_spin.setAccessibleName("Maximum drive")
        self.max_drive_spin.setRange(0.001, 10.0)
        self.max_drive_spin.setDecimals(3)
        self.max_drive_spin.setSingleStep(0.05)
        self.max_drive_spin.setSuffix(" V")
        self.max_drive_spin.setValue(0.500)
        self.max_drive_spin.valueChanged.connect(self._on_prepare_input_changed)
        grid.addWidget(self._max_drive_label, 3, 2)
        grid.addWidget(self.max_drive_spin, 3, 3)

        self._point_count_label = _lbl("Point count:")
        self.point_count_spin = QtWidgets.QSpinBox()
        self.point_count_spin.setAccessibleName("Point count")
        self.point_count_spin.setRange(3, 12)
        self.point_count_spin.setValue(5)
        self.point_count_spin.valueChanged.connect(self._on_prepare_input_changed)
        grid.addWidget(self._point_count_label, 4, 0)
        grid.addWidget(self.point_count_spin, 4, 1)

        self.repeats_spin = QtWidgets.QSpinBox()
        self.repeats_spin.setAccessibleName("Repeats")
        self.repeats_spin.setRange(2, 5)
        self.repeats_spin.setValue(3)
        self.repeats_spin.valueChanged.connect(self._on_prepare_input_changed)
        grid.addWidget(_lbl("Repeats:"), 4, 2)
        grid.addWidget(self.repeats_spin, 4, 3)

        self.include_down_check = QtWidgets.QCheckBox("Include down-sweep (checks hysteresis)")
        self.include_down_check.setAccessibleName("Include down-sweep")
        self.include_down_check.toggled.connect(self._on_prepare_input_changed)
        grid.addWidget(self.include_down_check, 5, 1, 1, 3)

        layout.addLayout(grid)

        # Plan, limits, cooling, thermal, active curve summary card
        summary_card = QtWidgets.QFrame()
        summary_card.setObjectName("autocalSubCard")
        summary_layout = QtWidgets.QVBoxLayout(summary_card)
        summary_layout.setContentsMargins(12, 10, 12, 10)
        summary_layout.setSpacing(6)

        self.plan_status_chip = QtWidgets.QLabel()
        set_semantic_status(self.plan_status_chip, "Validating plan…", "neutral", accessible_name="Plan status")
        summary_layout.addWidget(self.plan_status_chip)

        self.plan_limits_label = QtWidgets.QLabel()
        self.plan_limits_label.setWordWrap(True)
        summary_layout.addWidget(self.plan_limits_label)

        self.thermal_status_label = QtWidgets.QLabel("Temperature unavailable · configured cooling pauses")
        self.thermal_status_label.setObjectName("autocalMuted")
        self.thermal_status_label.setWordWrap(True)
        summary_layout.addWidget(self.thermal_status_label)

        self.active_curve_label = QtWidgets.QLabel("Prior curve: No prior curve")
        self.active_curve_label.setWordWrap(True)
        summary_layout.addWidget(self.active_curve_label)

        self.plan_points_label = QtWidgets.QLabel()
        self.plan_points_label.setObjectName("autocalMono")
        self.plan_points_label.setWordWrap(True)
        summary_layout.addWidget(self.plan_points_label)

        layout.addWidget(summary_card)

        # Action buttons row
        btn_row = QtWidgets.QHBoxLayout()
        btn_row.setSpacing(10)

        self.start_btn = QtWidgets.QPushButton("Confirm probe and start")
        self.start_btn.setObjectName("accent")
        self.start_btn.setAccessibleName("Confirm probe and start")
        self.start_btn.setAutoDefault(False)
        self.start_btn.clicked.connect(lambda: self._open_mount_confirmation(resume_id=None))
        btn_row.addWidget(self.start_btn)

        self.resume_btn = QtWidgets.QPushButton("Confirm probe and resume")
        self.resume_btn.setAccessibleName("Confirm probe and resume")
        self.resume_btn.setAutoDefault(False)
        self.resume_btn.setVisible(False)
        self.resume_btn.clicked.connect(self._on_resume_clicked)
        btn_row.addWidget(self.resume_btn)

        btn_row.addStretch(1)
        layout.addLayout(btn_row)

        self.prepare_notice_label = QtWidgets.QLabel()
        self.prepare_notice_label.setObjectName("autocalMuted")
        self.prepare_notice_label.setWordWrap(True)
        self.prepare_notice_label.setVisible(False)
        layout.addWidget(self.prepare_notice_label)

        return card

    def _build_sweep_stage(self) -> QtWidgets.QFrame:
        card = QtWidgets.QFrame()
        card.setObjectName("autocalCard")
        layout = QtWidgets.QVBoxLayout(card)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(10)

        top = QtWidgets.QHBoxLayout()
        top.setSpacing(10)
        title = QtWidgets.QLabel("2 · Automated sweep in progress")
        title.setObjectName("autocalCardTitle")
        top.addWidget(title)
        top.addStretch(1)
        self.sweep_point_label = QtWidgets.QLabel("Preparing station…")
        self.sweep_point_label.setStyleSheet(f"color: {TOKENS.ink}; font-weight: 700; font-size: 12px;")
        top.addWidget(self.sweep_point_label)
        layout.addLayout(top)

        self.sweep_frozen_label = QtWidgets.QLabel()
        self.sweep_frozen_label.setObjectName("autocalMuted")
        self.sweep_frozen_label.setWordWrap(True)
        layout.addWidget(self.sweep_frozen_label)

        self.sweep_progress = QtWidgets.QProgressBar()
        self.sweep_progress.setAccessibleName("Sweep progress")
        self.sweep_progress.setFocusPolicy(QtCore.Qt.FocusPolicy.TabFocus)
        self.sweep_progress.setRange(0, 100)
        self.sweep_progress.setValue(0)
        self.sweep_progress.setFormat("%v / %m steps (%p%)")
        layout.addWidget(self.sweep_progress)

        status_row = QtWidgets.QHBoxLayout()
        status_row.setSpacing(10)
        self.sweep_activity_chip = QtWidgets.QLabel()
        set_semantic_status(self.sweep_activity_chip, "Initializing sweep", "active", accessible_name="Sweep activity")
        status_row.addWidget(self.sweep_activity_chip)
        self.sweep_detail_label = QtWidgets.QLabel()
        self.sweep_detail_label.setObjectName("autocalMuted")
        self.sweep_detail_label.setWordWrap(True)
        status_row.addWidget(self.sweep_detail_label, 1)
        layout.addLayout(status_row)

        return card

    def _build_shared_plots_card(self) -> QtWidgets.QFrame:
        card = QtWidgets.QFrame()
        card.setObjectName("autocalCard")
        layout = QtWidgets.QVBoxLayout(card)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(8)

        hdr = QtWidgets.QLabel("AF curve & residuals")
        hdr.setObjectName("autocalCardTitle")
        layout.addWidget(hdr)

        self.plots = _AfCurvePlots()
        layout.addWidget(self.plots)
        return card

    def _build_review_stage(self) -> QtWidgets.QFrame:
        card = QtWidgets.QFrame()
        card.setObjectName("autocalCard")
        layout = QtWidgets.QVBoxLayout(card)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(10)

        top = QtWidgets.QHBoxLayout()
        top.setSpacing(10)
        title = QtWidgets.QLabel("3 · Review measured results")
        title.setObjectName("autocalCardTitle")
        top.addWidget(title)
        top.addStretch(1)
        self.review_quality_chip = QtWidgets.QLabel()
        set_semantic_status(self.review_quality_chip, "Pass", "ready", accessible_name="Run quality")
        top.addWidget(self.review_quality_chip)
        self.review_sim_chip = QtWidgets.QLabel()
        set_semantic_status(self.review_sim_chip, "SIMULATED", "simulated", show_prefix=False)
        self.review_sim_chip.setObjectName("statusText")
        self.review_sim_chip.setVisible(False)
        top.addWidget(self.review_sim_chip)
        layout.addLayout(top)

        self.review_headline_label = QtWidgets.QLabel()
        self.review_headline_label.setWordWrap(True)
        self.review_headline_label.setStyleSheet(f"color: {TOKENS.ink}; font-weight: 650;")
        layout.addWidget(self.review_headline_label)

        self.review_checks_label = QtWidgets.QLabel()
        self.review_checks_label.setObjectName("autocalMuted")
        self.review_checks_label.setWordWrap(True)
        layout.addWidget(self.review_checks_label)

        # Read-only sortable point table
        self.points_table = QtWidgets.QTableWidget(0, 11)
        self.points_table.setAccessibleName("Point results")
        self.points_table.setHorizontalHeaderLabels(
            [
                "#",
                "Dir",
                "Drive V",
                "Monitor (V)",
                "Field (mT)",
                "Range",
                "N",
                "Δ Act %",
                "Res mT",
                "Hyst %",
                "Quality",
            ]
        )
        self.points_table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.points_table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.points_table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)
        self.points_table.setAlternatingRowColors(True)
        self.points_table.setSortingEnabled(True)
        self.points_table.verticalHeader().setVisible(False)
        self.points_table.verticalHeader().setDefaultSectionSize(24)
        self.points_table.setMinimumHeight(165)
        self.points_table.setMaximumHeight(235)
        header = self.points_table.horizontalHeader()
        header.setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.Interactive)
        header.setMinimumSectionSize(24)
        header.setStretchLastSection(True)
        for col, width in enumerate((26, 48, 48, 84, 78, 48, 24, 56, 52, 48, 56)):
            self.points_table.setColumnWidth(col, width)
        self.points_table.itemSelectionChanged.connect(self._on_point_row_selected)
        self.points_table.itemActivated.connect(lambda _item: self._show_repeat_details(open_drawer=True))
        layout.addWidget(self.points_table)

        # Repeat details button + collapsible inline drawer
        detail_bar = QtWidgets.QHBoxLayout()
        detail_bar.setSpacing(8)
        self.repeat_details_btn = QtWidgets.QPushButton("Repeat details")
        self.repeat_details_btn.setAccessibleName("Repeat details")
        self.repeat_details_btn.setAutoDefault(False)
        self.repeat_details_btn.clicked.connect(self._toggle_repeat_details)
        detail_bar.addWidget(self.repeat_details_btn)
        self._repeat_hint = QtWidgets.QLabel("Select a point row to inspect individual repeats and rejected attempts.")
        self._repeat_hint.setObjectName("autocalMuted")
        detail_bar.addWidget(self._repeat_hint, 1)
        layout.addLayout(detail_bar)

        self.repeat_drawer = QtWidgets.QFrame()
        self.repeat_drawer.setObjectName("autocalSubCard")
        drawer_layout = QtWidgets.QVBoxLayout(self.repeat_drawer)
        drawer_layout.setContentsMargins(10, 8, 10, 8)
        drawer_layout.setSpacing(6)
        self.repeat_drawer_title = QtWidgets.QLabel("Repeat attempts")
        self.repeat_drawer_title.setObjectName("autocalCardTitle")
        drawer_layout.addWidget(self.repeat_drawer_title)

        self.attempts_table = QtWidgets.QTableWidget(0, 8)
        self.attempts_table.setAccessibleName("Repeat attempts detail")
        self.attempts_table.setHorizontalHeaderLabels(
            ["Attempt", "Repeat", "Status", "Drive (V)", "Monitor (V)", "Peak (mT)", "Off proof", "Detail"]
        )
        self.attempts_table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.attempts_table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.attempts_table.verticalHeader().setVisible(False)
        self.attempts_table.setMinimumHeight(110)
        self.attempts_table.setMaximumHeight(200)
        a_hdr = self.attempts_table.horizontalHeader()
        a_hdr.setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        a_hdr.setStretchLastSection(True)
        drawer_layout.addWidget(self.attempts_table)
        self.repeat_drawer.setVisible(False)
        layout.addWidget(self.repeat_drawer)

        # Evidence path + Copy / Open folder
        ev_card = QtWidgets.QFrame()
        ev_card.setObjectName("autocalSubCard")
        ev_layout = QtWidgets.QHBoxLayout(ev_card)
        ev_layout.setContentsMargins(10, 8, 10, 8)
        ev_layout.setSpacing(8)
        ev_lbl = QtWidgets.QLabel("Evidence:")
        ev_lbl.setStyleSheet(f"color: {TOKENS.muted}; font-weight: 650;")
        ev_layout.addWidget(ev_lbl)

        self.evidence_path_edit = QtWidgets.QLineEdit()
        self.evidence_path_edit.setObjectName("autocalMono")
        self.evidence_path_edit.setReadOnly(True)
        self.evidence_path_edit.setAccessibleName("Evidence path")
        ev_layout.addWidget(self.evidence_path_edit, 1)

        self.copy_path_btn = QtWidgets.QPushButton("Copy path")
        self.copy_path_btn.setAccessibleName("Copy path")
        self.copy_path_btn.setAutoDefault(False)
        self.copy_path_btn.clicked.connect(self._on_copy_evidence_path)
        ev_layout.addWidget(self.copy_path_btn)

        self.open_folder_btn = QtWidgets.QPushButton("Open evidence folder")
        self.open_folder_btn.setAccessibleName("Open evidence folder")
        self.open_folder_btn.setAutoDefault(False)
        self.open_folder_btn.clicked.connect(self._on_open_evidence_folder)
        ev_layout.addWidget(self.open_folder_btn)
        layout.addWidget(ev_card)

        # Footer navigation hint
        nav_row = QtWidgets.QHBoxLayout()
        self.review_footer_label = QtWidgets.QLabel()
        self.review_footer_label.setObjectName("autocalMuted")
        self.review_footer_label.setWordWrap(True)
        nav_row.addWidget(self.review_footer_label, 1)
        self.to_approve_btn = QtWidgets.QPushButton("Proceed to Approve →")
        self.to_approve_btn.setObjectName("accent")
        self.to_approve_btn.setAccessibleName("Proceed to Approve")
        self.to_approve_btn.setAutoDefault(False)
        self.to_approve_btn.clicked.connect(lambda: self._set_stage(Stage.APPROVE))
        nav_row.addWidget(self.to_approve_btn)
        layout.addLayout(nav_row)

        return card

    def _build_approve_stage(self) -> QtWidgets.QFrame:
        card = QtWidgets.QFrame()
        card.setObjectName("autocalCard")
        layout = QtWidgets.QVBoxLayout(card)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(12)

        top = QtWidgets.QHBoxLayout()
        title = QtWidgets.QLabel("4 · Approve & manage AF curve lifecycle")
        title.setObjectName("autocalCardTitle")
        top.addWidget(title)
        top.addStretch(1)
        self.approve_status_chip = QtWidgets.QLabel()
        set_semantic_status(self.approve_status_chip, "Awaiting action", "neutral", accessible_name="Approval status")
        top.addWidget(self.approve_status_chip)
        layout.addLayout(top)

        self.approve_unavailable_banner = QtWidgets.QFrame()
        self.approve_unavailable_banner.setObjectName("autocalWarningBanner")
        ub_layout = QtWidgets.QVBoxLayout(self.approve_unavailable_banner)
        ub_layout.setContentsMargins(12, 8, 12, 8)
        self.approve_unavailable_label = QtWidgets.QLabel()
        self.approve_unavailable_label.setWordWrap(True)
        ub_layout.addWidget(self.approve_unavailable_label)
        self.approve_unavailable_banner.setVisible(False)
        layout.addWidget(self.approve_unavailable_banner)

        # Lifecycle summary box
        lifecycle_card = QtWidgets.QFrame()
        lifecycle_card.setObjectName("autocalSubCard")
        lc_layout = QtWidgets.QVBoxLayout(lifecycle_card)
        lc_layout.setContentsMargins(12, 10, 12, 10)
        lc_layout.setSpacing(6)

        self.lifecycle_active_label = QtWidgets.QLabel("Active curve record: None")
        self.lifecycle_active_label.setWordWrap(True)
        lc_layout.addWidget(self.lifecycle_active_label)

        self.lifecycle_awaiting_label = QtWidgets.QLabel("Awaiting apply: None")
        self.lifecycle_awaiting_label.setWordWrap(True)
        lc_layout.addWidget(self.lifecycle_awaiting_label)

        self.lifecycle_prior_label = QtWidgets.QLabel("Prior approved curves: None")
        self.lifecycle_prior_label.setWordWrap(True)
        lc_layout.addWidget(self.lifecycle_prior_label)

        self.approve_evidence_label = QtWidgets.QLabel()
        self.approve_evidence_label.setObjectName("autocalMono")
        self.approve_evidence_label.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        self.approve_evidence_label.setWordWrap(True)
        lc_layout.addWidget(self.approve_evidence_label)
        layout.addWidget(lifecycle_card)

        # Approval / lifecycle form
        form = QtWidgets.QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        form.setSpacing(8)
        form.setLabelAlignment(QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter)
        form.setRowWrapPolicy(QtWidgets.QFormLayout.RowWrapPolicy.WrapLongRows)

        self.valid_days_spin = QtWidgets.QSpinBox()
        self.valid_days_spin.setAccessibleName("Valid days")
        self.valid_days_spin.setRange(0, 3650)
        self.valid_days_spin.setValue(365)
        self.valid_days_spin.setSuffix(" days")
        self.valid_days_spin.setSpecialValueText("No expiry")
        form.addRow("Valid days:", self.valid_days_spin)

        self.ack_warn_check = QtWidgets.QCheckBox("Acknowledge warning checks and approve this curve")
        self.ack_warn_check.setAccessibleName("Acknowledge warning")
        self.ack_warn_check.toggled.connect(self._sync_approve_controls)
        self.ack_warn_check.setVisible(False)
        form.addRow("", self.ack_warn_check)

        self.reason_edit = QtWidgets.QLineEdit()
        self.reason_edit.setAccessibleName("Approval or action reason")
        self.reason_edit.setPlaceholderText("Notes (required for WARN approval, apply, rollback, or invalidation)")
        self.reason_edit.textChanged.connect(self._sync_approve_controls)
        form.addRow("Approval or action reason:", self.reason_edit)

        layout.addLayout(form)

        # Action buttons
        btn_row = QtWidgets.QHBoxLayout()
        btn_row.setSpacing(8)

        self.approve_btn = QtWidgets.QPushButton("Approve curve")
        self.approve_btn.setObjectName("accent")
        self.approve_btn.setAccessibleName("Approve curve")
        self.approve_btn.setAutoDefault(False)
        self.approve_btn.clicked.connect(self._on_approve_curve)
        btn_row.addWidget(self.approve_btn)

        self.apply_btn = QtWidgets.QPushButton("Apply curve and close RAPID")
        self.apply_btn.setObjectName("accent")
        self.apply_btn.setAccessibleName("Apply curve and close RAPID")
        self.apply_btn.setAutoDefault(False)
        self.apply_btn.clicked.connect(lambda: self._on_apply_curve(rollback=False))
        btn_row.addWidget(self.apply_btn)

        self.invalidate_btn = QtWidgets.QPushButton("Invalidate record")
        self.invalidate_btn.setObjectName("dangerBtn")
        self.invalidate_btn.setAccessibleName("Invalidate record")
        self.invalidate_btn.setAutoDefault(False)
        self.invalidate_btn.clicked.connect(self._on_invalidate_record)
        btn_row.addWidget(self.invalidate_btn)

        self.rollback_btn = QtWidgets.QPushButton("Apply prior approved curve")
        self.rollback_btn.setAccessibleName("Apply prior approved curve")
        self.rollback_btn.setAutoDefault(False)
        self.rollback_btn.clicked.connect(lambda: self._on_apply_curve(rollback=True))
        btn_row.addWidget(self.rollback_btn)

        btn_row.addStretch(1)
        layout.addLayout(btn_row)

        self.lifecycle_feedback_label = QtWidgets.QLabel()
        self.lifecycle_feedback_label.setWordWrap(True)
        self.lifecycle_feedback_label.setVisible(False)
        layout.addWidget(self.lifecycle_feedback_label)

        return card

    def _wire_tab_orders(self) -> None:
        # Prepare tab order
        prepare_chain = [
            self.procedure_combo,
            self.coil_combo,
            self.meter_combo,
            self.serial_port_combo,
            self.probe_id_edit,
            self.min_drive_spin,
            self.max_drive_spin,
            self.point_count_spin,
            self.repeats_spin,
            self.include_down_check,
            self.start_btn,
            self.resume_btn,
            self.verify_safe_btn,
        ]
        for a, b in zip(prepare_chain, prepare_chain[1:]):
            self.setTabOrder(a, b)

        # Sweep tab order
        sweep_chain = [
            self.stop_btn,
            self.sweep_progress,
            self.plots.curve_plot,
            self.plots.residual_plot,
        ]
        for a, b in zip(sweep_chain, sweep_chain[1:]):
            self.setTabOrder(a, b)

        # Review tab order
        review_chain = [
            self.points_table,
            self.repeat_details_btn,
            self.copy_path_btn,
            self.open_folder_btn,
        ]
        for a, b in zip(review_chain, review_chain[1:]):
            self.setTabOrder(a, b)

        # Approve tab order
        approve_chain = [
            self.valid_days_spin,
            self.ack_warn_check,
            self.reason_edit,
            self.approve_btn,
            self.apply_btn,
            self.invalidate_btn,
            self.rollback_btn,
        ]
        for a, b in zip(approve_chain, approve_chain[1:]):
            self.setTabOrder(a, b)

    # ── Responsive layout (>= 940 px two-column, < 940 px stacked) ──────────

    def resizeEvent(self, event: QtGui.QResizeEvent) -> None:  # type: ignore[override]
        super().resizeEvent(event)
        self._apply_responsive_layout(event.size().width())

    def _apply_responsive_layout(self, width: int) -> None:
        two_col = width >= _TWO_COLUMN_BREAKPOINT
        new_mode = "two-column" if two_col else "stacked"
        if two_col:
            self._responsive_layout.setDirection(QtWidgets.QBoxLayout.Direction.LeftToRight)
            self.procedure_list_card.setMinimumWidth(_PROCEDURE_LIST_WIDTH)
            self.procedure_list_card.setMaximumWidth(_PROCEDURE_LIST_WIDTH)
            self.procedure_list_card.setSizePolicy(
                QtWidgets.QSizePolicy.Policy.Fixed,
                QtWidgets.QSizePolicy.Policy.Preferred,
            )
        else:
            self._responsive_layout.setDirection(QtWidgets.QBoxLayout.Direction.TopToBottom)
            self.procedure_list_card.setMinimumWidth(0)
            self.procedure_list_card.setMaximumWidth(16777215)
            self.procedure_list_card.setSizePolicy(
                QtWidgets.QSizePolicy.Policy.Expanding,
                QtWidgets.QSizePolicy.Policy.Maximum,
            )
        self._layout_mode = new_mode

    # ── Procedure / Request helpers ─────────────────────────────────────────

    def _selected_coil(self) -> Coil:
        raw = self.coil_combo.currentData()
        return raw if isinstance(raw, Coil) else Coil(str(raw or Coil.AXIAL.value))

    def _selected_meter(self) -> MeterChoice:
        raw = self.meter_combo.currentData()
        return raw if isinstance(raw, MeterChoice) else MeterChoice(str(raw or MeterChoice.AUTO_USB.value))

    def _selected_procedure_id(self) -> ProcedureId:
        verifies = self.procedure_combo.currentData() == "verify"
        coil = self._selected_coil()
        if verifies:
            return ProcedureId.AF_VERIFY_AXIAL if coil == Coil.AXIAL else ProcedureId.AF_VERIFY_TRANSVERSE
        return ProcedureId.AF_CURVE_AXIAL if coil == Coil.AXIAL else ProcedureId.AF_CURVE_TRANSVERSE

    def _build_request(self) -> SweepRequest:
        pid = self._selected_procedure_id()
        meter = self._selected_meter()
        serial_port = self.serial_port_combo.currentData() if meter == MeterChoice.HIRST_SERIAL else None
        if serial_port is not None:
            serial_port = int(serial_port)
        if pid.verifies:
            return SweepRequest(
                procedure_id=pid,
                meter_choice=meter,
                serial_port=serial_port,
                min_drive_v=None,
                max_drive_v=None,
                point_count=3,
                repeats=self.repeats_spin.value(),
                include_down=False,
            )
        return SweepRequest(
            procedure_id=pid,
            meter_choice=meter,
            serial_port=serial_port,
            min_drive_v=self.min_drive_spin.value(),
            max_drive_v=self.max_drive_spin.value(),
            point_count=self.point_count_spin.value(),
            repeats=self.repeats_spin.value(),
            include_down=self.include_down_check.isChecked(),
        )

    def _revoke_active_challenge(self) -> None:
        if self._active_challenge_id:
            cid = self._active_challenge_id
            self._active_challenge_id = None
            try:
                self._service.revoke_challenge(cid)
            except Exception:
                pass

    # ── Data refreshes ──────────────────────────────────────────────────────

    def _refresh_station_state(self) -> None:
        try:
            refresh = getattr(self._service, "refresh_station_state", self._service.station_state)
            self._station_state = refresh()
        except Exception as exc:
            self._station_state = StationState(True, Operation.NONE, False, False, str(exc))

    def _refresh_procedures(self) -> None:
        try:
            self._procedures = tuple(self._service.procedures())
        except Exception:
            self._procedures = ()

        while self._proc_list_container.count():
            item = self._proc_list_container.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()
        self._proc_rows.clear()

        selected_pid = self._selected_procedure_id()
        for info in self._procedures:
            row = _ProcedureRowWidget(info)
            row.set_selected(info.procedure_id == selected_pid)
            row.clicked.connect(lambda _checked=False, pid=info.procedure_id: self._select_procedure_row(pid))
            self._proc_rows[info.procedure_id] = row
            self._proc_list_container.addWidget(row)

        selected_info = next((p for p in self._procedures if p.procedure_id == selected_pid), None)
        self._inspect_last_btn.setEnabled(
            not self.is_active() and selected_info is not None and bool(selected_info.last_run_id)
        )

    def _refresh_preview(self) -> None:
        self._current_plan = None
        self._preview_error = ""
        self._resumable_ids = ()
        request = self._build_request()
        try:
            plan = self._service.preview(request)
            self._current_plan = plan
            try:
                self._resumable_ids = tuple(self._service.resumable(plan))
            except (CalibrationPreconditionError, CalibrationRegistryError, OSError):
                self._resumable_ids = ()
        except CalibrationPreconditionError as exc:
            self._preview_error = exc.message
        except (CalibrationRegistryError, ValueError, OSError) as exc:
            self._preview_error = str(exc)
        self._render_plan_summary()

    def _refresh_records(self) -> None:
        coil = self._selected_procedure_id().coil
        if self._current_report is not None:
            coil = self._current_report.plan.coil
        self._records_error = ""
        try:
            self._coil_records = self._service.records(coil)
        except (CalibrationRegistryError, OSError, ValueError) as exc:
            self._coil_records = None
            self._records_error = str(exc)

    # ── Input handlers ──────────────────────────────────────────────────────

    def _select_procedure_row(self, pid: ProcedureId) -> None:
        if self.is_active():
            return
        self._suppress_input_signals = True
        try:
            self.procedure_combo.setCurrentIndex(1 if pid.verifies else 0)
            self.coil_combo.setCurrentIndex(1 if pid.coil == Coil.TRANSVERSE else 0)
            self.repeats_spin.setValue(2 if pid.verifies else 3)
        finally:
            self._suppress_input_signals = False
        self._on_procedure_or_coil_changed()
        if self._stage != Stage.PREPARE:
            self._set_stage(Stage.PREPARE)

    def _on_procedure_or_coil_changed(self) -> None:
        if self._suppress_input_signals:
            return
        pid = self._selected_procedure_id()
        self._suppress_input_signals = True
        try:
            if pid.verifies and self.repeats_spin.value() == 3:
                self.repeats_spin.setValue(2)
            elif not pid.verifies and self.repeats_spin.value() == 2:
                self.repeats_spin.setValue(3)
        finally:
            self._suppress_input_signals = False
        self._on_prepare_input_changed()
        for row_pid, widget in self._proc_rows.items():
            widget.set_selected(row_pid == pid)
        selected_info = next((p for p in self._procedures if p.procedure_id == pid), None)
        self._inspect_last_btn.setEnabled(
            not self.is_active() and selected_info is not None and bool(selected_info.last_run_id)
        )
        self._refresh_records()
        self._sync_controls()

    def _on_meter_changed(self) -> None:
        self._on_prepare_input_changed()

    def _on_prepare_input_changed(self) -> None:
        if self._suppress_input_signals:
            return
        self._revoke_active_challenge()
        self.prepare_notice_label.setVisible(False)
        self._refresh_station_state()
        self._refresh_preview()
        self._sync_controls()

    # ── Rendering Prepare & Header ──────────────────────────────────────────

    def _render_plan_summary(self) -> None:
        plan = self._current_plan
        pid = self._selected_procedure_id()
        self._header_title.setText(
            f"{'Verify AF curve' if pid.verifies else 'AF coil curve'} · {_format_coil(pid.coil)}"
        )

        if plan is None:
            set_semantic_status(
                self.plan_status_chip,
                self._preview_error or "Plan unavailable",
                "error",
                accessible_name="Plan status",
            )
            self.plan_limits_label.setText("Resolve settings or precondition above before starting.")
            self.active_curve_label.setText("Prior curve: unavailable")
            self.plan_points_label.setText("")
            return

        mode_level = "simulated" if plan.mode == Mode.SIMULATED else "ready"
        mode_text = "SIMULATED" if plan.mode == Mode.SIMULATED else "LIVE"
        set_semantic_status(self.mode_chip, mode_text, mode_level, accessible_name="Operating mode", show_prefix=False)
        self.mode_chip.setObjectName("statusText")

        plan_desc = (
            f"Verification plan ready ({len(plan.points)} targets × {plan.request.repeats} repeats)"
            if pid.verifies
            else f"Sweep plan ready ({len(plan.points)} points × {plan.request.repeats} repeats)"
        )
        set_semantic_status(
            self.plan_status_chip,
            plan_desc,
            "simulated" if plan.mode == Mode.SIMULATED else "ready",
            accessible_name="Plan status",
        )
        self.plan_limits_label.setText(
            f"Limits: field cap {plan.field_limit_mT:.3g} mT · monitor limit {plan.monitor_limit_v:.3g} V · "
            f"cooling {plan.cool_min_s:.0f}–{plan.cool_max_s:.0f} s (settle {plan.settle_s:.1f} s)"
        )
        self.thermal_status_label.setText("Temperature unavailable · configured cooling pauses")

        if plan.active is not None:
            self.active_curve_label.setText(
                f"Prior curve: {len(plan.active.knots)} knots · {plan.active.min_mT:.2f}–{plan.active.max_mT:.2f} mT · "
                f"source {plan.active.source}"
            )
        else:
            self.active_curve_label.setText("Prior curve: No prior curve")

        if pid.verifies:
            lines = [
                f"Target {pt.index}: {pt.target_field_mT:.3f} mT (expected monitor {pt.expected_monitor_v:.4f} V, drive {pt.target_drive_v:.3f} V)"
                for pt in plan.points
                if pt.target_field_mT is not None and pt.expected_monitor_v is not None
            ]
            self.plan_points_label.setText("Read-only verification targets:\n" + "\n".join(lines))
        else:
            up_drives = [f"{pt.target_drive_v:.3f} V" for pt in plan.points if pt.sweep == Sweep.UP]
            down_drives = [f"{pt.target_drive_v:.3f} V" for pt in plan.points if pt.sweep == Sweep.DOWN]
            txt = f"UP grid ({len(up_drives)}): " + ", ".join(up_drives)
            if down_drives:
                txt += f"\nDOWN grid ({len(down_drives)}): " + ", ".join(down_drives)
            self.plan_points_label.setText(txt)

    # ── Stage transitions & eligibility ─────────────────────────────────────

    def _can_enter_stage(self, stage: Stage) -> bool:
        if self.is_active():
            return stage == Stage.SWEEP if self._worker and self._worker.kind == "run" else stage == self._stage
        if stage == Stage.PREPARE:
            return True
        if stage == Stage.SWEEP:
            return False
        if stage == Stage.REVIEW:
            return self._current_report is not None
        if stage == Stage.APPROVE:
            return (
                self._current_report is not None
                and not self._current_report.plan.request.procedure_id.verifies
            )
        return False

    def _on_stepper_clicked(self, stage: Stage) -> None:
        if self._can_enter_stage(stage):
            self._set_stage(stage)

    def _set_stage(self, stage: Stage, *, force: bool = False) -> None:
        if not force and stage != self._stage and not self._can_enter_stage(stage) and not (
            stage == Stage.SWEEP and self._worker is not None and self._worker.kind == "run"
        ):
            return
        self._stage = stage
        self._prepare_page.setVisible(stage == Stage.PREPARE)
        self._sweep_page.setVisible(stage == Stage.SWEEP)
        self._plots_card.setVisible(stage in (Stage.SWEEP, Stage.REVIEW))
        self._review_page.setVisible(stage == Stage.REVIEW)
        self._approve_page.setVisible(stage == Stage.APPROVE)

        if stage == Stage.APPROVE:
            self._refresh_station_state()
            self._refresh_records()
            self._render_approve_stage()
        elif stage == Stage.PREPARE:
            self._refresh_station_state()
            self._refresh_preview()

        self._sync_controls()
        self.stage_changed.emit(stage.value)

    def _sync_controls(self) -> None:
        active = self.is_active()
        recovery = bool(self._station_state.recovery_required)
        pid = self._selected_procedure_id()
        verifies = pid.verifies
        is_serial = self._selected_meter() == MeterChoice.HIRST_SERIAL

        # Station chip + recovery banner
        if recovery:
            set_semantic_status(self.station_chip, "Recovery required", "error", accessible_name="Station state")
            self.recovery_banner.setVisible(True)
            self.recovery_reason_label.setText(
                self._station_state.reason
                or "Verify station safe state before starting, resuming, approving, or applying."
            )
            self.verify_safe_btn.setEnabled(not active)
        elif active or self._stage == Stage.SWEEP:
            set_semantic_status(self.station_chip, "Sweep running" if self._stage == Stage.SWEEP else "Operation active", "active", accessible_name="Station state")
            self.recovery_banner.setVisible(False)
            self.verify_safe_btn.setEnabled(False)
        elif not self._station_state.start_allowed:
            set_semantic_status(
                self.station_chip,
                self._station_state.reason or "Station busy",
                "warning",
                accessible_name="Station state",
            )
            self.recovery_banner.setVisible(False)
            self.verify_safe_btn.setEnabled(False)
        else:
            set_semantic_status(self.station_chip, "Station ready", "ready", accessible_name="Station state")
            self.recovery_banner.setVisible(False)
            self.verify_safe_btn.setEnabled(False)

        # Stop button always visible, enabled during active sweep until first stop request
        sweep_running = self._worker is not None and self._worker.kind == "run"
        self.stop_btn.setEnabled(sweep_running and not self._stop_requested)

        # Prepare form visibility & enablement
        self._serial_port_label.setVisible(is_serial)
        self.serial_port_combo.setVisible(is_serial)
        self._min_drive_label.setVisible(not verifies)
        self.min_drive_spin.setVisible(not verifies)
        self._max_drive_label.setVisible(not verifies)
        self.max_drive_spin.setVisible(not verifies)
        self._point_count_label.setVisible(not verifies)
        self.point_count_spin.setVisible(not verifies)
        self.include_down_check.setVisible(not verifies)

        inputs_enabled = not active and not recovery
        for widget in (
            self.procedure_combo,
            self.coil_combo,
            self.meter_combo,
            self.serial_port_combo,
            self.probe_id_edit,
            self.min_drive_spin,
            self.max_drive_spin,
            self.point_count_spin,
            self.repeats_spin,
            self.include_down_check,
        ):
            widget.setEnabled(inputs_enabled)

        for row in self._proc_rows.values():
            row.setEnabled(not active)

        can_start = (
            not active
            and not recovery
            and self._station_state.start_allowed
            and self._current_plan is not None
        )
        self.start_btn.setEnabled(can_start)
        has_resumable = bool(self._resumable_ids)
        self.resume_btn.setVisible(has_resumable)
        self.resume_btn.setEnabled(can_start and has_resumable)
        if has_resumable:
            self.resume_btn.setToolTip(f"Resume interrupted run {self._resumable_ids[0]}")

        # Stepper state and accessible text
        order = (Stage.PREPARE, Stage.SWEEP, Stage.REVIEW, Stage.APPROVE)
        labels = {
            Stage.PREPARE: "Prepare",
            Stage.SWEEP: "Sweep",
            Stage.REVIEW: "Review",
            Stage.APPROVE: "Approve",
        }
        cur_idx = order.index(self._stage)
        for idx, st in enumerate(order):
            btn = self._step_buttons[st]
            is_cur = st == self._stage
            completed = idx < cur_idx and not (st == Stage.SWEEP and self._current_report is None)
            btn.setProperty("current", is_cur)
            btn.setProperty("completed", completed and not is_cur)
            btn.setEnabled(is_cur or self._can_enter_stage(st))
            suffix = " (current)" if is_cur else (" (completed)" if completed else "")
            btn.setAccessibleName(f"Step {idx + 1}: {labels[st]}{suffix}")
            style = btn.style()
            style.unpolish(btn)
            style.polish(btn)
        self.stepper_status_label.setText(
            f"Current step: Step {cur_idx + 1} of 4 — {labels[self._stage]}"
        )

        if self._stage == Stage.APPROVE:
            self._sync_approve_controls()

    # ── Start / Resume / Recover / Inspect actions ──────────────────────────

    def _on_resume_clicked(self) -> None:
        if not self._resumable_ids:
            return
        self._open_mount_confirmation(resume_id=self._resumable_ids[0])

    def _open_mount_confirmation(self, *, resume_id: str | None) -> None:
        if self.is_active() or self._current_plan is None:
            return
        plan = self._current_plan
        probe_id = self.probe_id_edit.text().strip()
        if plan.mode == Mode.LIVE and not probe_id:
            self._show_prepare_notice("Enter the installed Probe ID before confirming mount.", "warning")
            self.probe_id_edit.setFocus()
            return
        self._revoke_active_challenge()
        try:
            challenge_id = self._service.mount_challenge(plan, resume_id=resume_id)
        except CalibrationPreconditionError as exc:
            self._refresh_station_state()
            self._show_prepare_notice(exc.message, "error")
            self._sync_controls()
            return
        except (CalibrationRegistryError, ValueError, OSError) as exc:
            self._show_prepare_notice(str(exc), "error")
            return

        self._active_challenge_id = challenge_id
        dialog = MountConfirmationDialog(plan, probe_id=probe_id, resume_id=resume_id, parent=self)
        accepted = dialog.exec() == QtWidgets.QDialog.DialogCode.Accepted
        if not accepted:
            self._revoke_active_challenge()
            return

        # Re-check challenge was not revoked while dialog was open
        if self._active_challenge_id != challenge_id:
            return
        self._active_challenge_id = None
        confirmation = dialog.confirmation(challenge_id)
        self._launch_sweep(plan, confirmation, resume_id=resume_id)

    def _show_prepare_notice(self, message: str, level: str) -> None:
        self.prepare_notice_label.setText(message)
        color = "#7F1D1D" if level == "error" else ("#7C2D12" if level == "warning" else TOKENS.ink)
        self.prepare_notice_label.setStyleSheet(f"color: {color}; font-weight: 600;")
        self.prepare_notice_label.setVisible(True)

    def _launch_sweep(self, plan: RunPlan, confirmation: MountConfirmation, *, resume_id: str | None) -> None:
        if self.is_active():
            return
        self._stop_requested = False
        self._sweep_plan = plan
        self._sweep_points = []
        self._sweep_current_point = 0
        self._sweep_total_points = len(plan.points)
        self._sweep_state = RunState.RUNNING
        self._current_report = None
        self._awaiting_apply_banner = ""
        self._lifecycle_message = ""

        # Initialize sweep display & plot with prior curve overlaid
        proc_name = "Verify AF curve" if plan.request.procedure_id.verifies else "AF coil curve"
        meter_str = (
            f"Hirst 908A COM{plan.request.serial_port}"
            if plan.request.meter_choice == MeterChoice.HIRST_SERIAL
            else "USB (auto-detect)"
        )
        self.sweep_frozen_label.setText(
            f"{proc_name} · {_format_coil(plan.coil)} · {plan.mode.value} · {meter_str} · "
            f"Probe {confirmation.probe_id or 'simulated'} · Cap {plan.field_limit_mT:.3g} mT"
        )
        self.sweep_progress.setRange(0, max(1, len(plan.points) * plan.request.repeats))
        self.sweep_progress.setValue(0)
        self.sweep_point_label.setText(f"Point 1 of {len(plan.points)} · Repeat 1 of {plan.request.repeats}")
        self._set_sweep_status("Starting sweep and verifying safe state…", "active")
        self.sweep_detail_label.setText("")
        self.plots.update_data(plan.active, [], None, verifies=plan.request.procedure_id.verifies)

        def task(cancel: threading.Event, emit: Callable[[RunEvent], None]) -> RunReport:
            return self._service.run(plan, confirmation, cancel=cancel, emit=emit, resume_id=resume_id)

        self._start_worker("run", task)
        self._set_stage(Stage.SWEEP, force=True)

    def _on_verify_safe_state(self) -> None:
        if self.is_active():
            return
        self._revoke_active_challenge()
        self.verify_safe_btn.setEnabled(False)
        set_semantic_status(
            self.recovery_chip,
            "Verifying field-off and stationary motors…",
            "active",
            accessible_name="Recovery status",
        )

        def task(_cancel: threading.Event, emit: Callable[[RunEvent], None]) -> bool:
            return self._service.recover(emit=emit)

        self._start_worker("recover", task)

    def _on_inspect_latest(self) -> None:
        if self.is_active():
            return
        pid = self._selected_procedure_id()
        info = next((p for p in self._procedures if p.procedure_id == pid), None)
        if info is None or not info.last_run_id:
            return
        run_id = info.last_run_id

        def task(_cancel: threading.Event, _emit: Callable[[RunEvent], None]) -> RunReport:
            return self._service.inspect(run_id)

        self._start_worker("inspect", task)

    def _start_worker(self, kind: str, fn: Callable[..., object]) -> None:
        worker = _AutocalWorker(kind, fn, parent=self)
        worker.event_emitted.connect(self._on_worker_event, QtCore.Qt.ConnectionType.QueuedConnection)
        worker.completed.connect(self._on_worker_completed, QtCore.Qt.ConnectionType.QueuedConnection)
        self._worker = worker
        self.active_changed.emit(True)
        self._sync_controls()
        worker.start()

    # ── Worker Event Handling (<= 10 Hz coalescing for progress) ────────────

    @QtCore.Slot(object)
    def _on_worker_event(self, event: RunEvent) -> None:
        if not isinstance(event, RunEvent):
            return
        if event.point is not None:
            self._sweep_points.append(event.point)
            if self._sweep_plan is not None:
                self.plots.update_data(
                    self._sweep_plan.active,
                    self._sweep_points,
                    None,
                    verifies=self._sweep_plan.request.procedure_id.verifies,
                )
        if event.point_index is not None:
            self._sweep_current_point = event.point_index
        if event.total_points:
            self._sweep_total_points = event.total_points
        self._sweep_state = event.state

        immediate = (
            event.point is not None
            or event.report is not None
            or event.activity in (Activity.STOPPING, Activity.RANGE_CHANGE, Activity.RECOVERING)
            or event.state in (RunState.STOPPING, RunState.COMPLETE, RunState.CANCELLED, RunState.FAILED, RunState.RECOVERY_REQUIRED)
        )
        now = time.monotonic()
        if immediate or (now - self._last_progress_render) >= (_PROGRESS_COALESCE_MS / 1000.0):
            self._pending_progress_event = None
            self._progress_timer.stop()
            self._render_progress_event(event)
            self._last_progress_render = now
        else:
            self._pending_progress_event = event
            if not self._progress_timer.isActive():
                self._progress_timer.start()

    def _flush_pending_progress(self) -> None:
        event = self._pending_progress_event
        self._pending_progress_event = None
        if event is not None:
            self._render_progress_event(event)
            self._last_progress_render = time.monotonic()

    def _render_progress_event(self, event: RunEvent) -> None:
        if event.activity == Activity.RECOVERING:
            set_semantic_status(
                self.recovery_chip,
                event.text or "Verifying field-off and stationary motors…",
                "active",
                accessible_name="Recovery status",
            )
            return

        total_pts = event.total_points or self._sweep_total_points
        if event.point_index is not None and total_pts:
            if event.repeat_index is not None and event.repeat_total:
                self.sweep_point_label.setText(
                    f"Point {event.point_index} of {total_pts} · Repeat {event.repeat_index} of {event.repeat_total}"
                )
            else:
                self.sweep_point_label.setText(f"Point {event.point_index} of {total_pts}")

        # Progress bar calculation
        repeats = event.repeat_total or (self._sweep_plan.request.repeats if self._sweep_plan else 1)
        total_steps = max(1, total_pts * max(1, repeats))
        done_steps = len(self._sweep_points) * max(1, repeats)
        if event.repeat_index is not None and event.point is None:
            done_steps = min(total_steps, done_steps + max(0, event.repeat_index - 1))
        self.sweep_progress.setRange(0, total_steps)
        self.sweep_progress.setValue(min(done_steps, total_steps))

        if event.activity == Activity.STOPPING or event.state == RunState.STOPPING or self._stop_requested:
            self._set_sweep_status("Stopping and verifying field is off…", "warning")
            self.sweep_detail_label.setText(event.text or "")
        elif event.activity == Activity.COOLING:
            secs = math.ceil(event.remaining_s) if event.remaining_s is not None else 0
            self._set_sweep_status(f"Cooling · {secs}s", "active")
            self.sweep_detail_label.setText("Coil cooling pause (field off verified)")
        elif event.activity == Activity.RANGE_CHANGE:
            self._set_sweep_status("Changing meter range", "active")
            self.sweep_detail_label.setText(event.text or "Adjusting fixed gaussmeter range and re-zeroing")
        elif event.activity == Activity.ZEROING:
            self._set_sweep_status("Zeroing gaussmeter", "active")
            self.sweep_detail_label.setText(event.text or "")
        elif event.activity == Activity.RAMPING:
            self._set_sweep_status("Applying AF ramp", "active")
            self.sweep_detail_label.setText(event.text or "")
        elif event.activity == Activity.READING:
            self._set_sweep_status("Reading peak field", "active")
            self.sweep_detail_label.setText(event.text or "")
        else:
            self._set_sweep_status(event.text or "Running sweep", "active")
            self.sweep_detail_label.setText("")

    def _set_sweep_status(self, text: str, level: str) -> None:
        set_semantic_status(self.sweep_activity_chip, text, level, accessible_name="Sweep activity")

    # ── Worker Completion Handling ──────────────────────────────────────────

    @QtCore.Slot(object, object)
    def _on_worker_completed(self, result: object, error: BaseException | None) -> None:
        worker = self._worker
        if worker is None:
            return
        if not worker.wait(50):
            QtCore.QTimer.singleShot(10, lambda: self._on_worker_completed(result, error))
            return
        kind = worker.kind
        self._worker = None
        worker.deleteLater()
        self._progress_timer.stop()
        self._pending_progress_event = None
        self._stop_requested = False
        self.active_changed.emit(False)

        self._refresh_station_state()
        self._refresh_procedures()

        if kind == "run":
            self._handle_run_finished(result, error)
        elif kind == "recover":
            self._handle_recover_finished(result, error)
        elif kind == "inspect":
            self._handle_inspect_finished(result, error)
        elif kind == "approve":
            self._handle_approve_finished(result, error)
        elif kind == "prepare_apply":
            self._handle_prepare_apply_finished(result, error)
        elif kind == "invalidate":
            self._handle_invalidate_finished(result, error)

        self._sync_controls()

    def _handle_run_finished(self, result: object, error: BaseException | None) -> None:
        if error is not None:
            # Precondition error raised before journal creation -> return to Prepare with exact reason
            self._sweep_plan = None
            self._sweep_points = []
            self._refresh_preview()
            self._set_stage(Stage.PREPARE, force=True)
            self._show_prepare_notice(str(error), "error")
            return
        if isinstance(result, RunReport):
            self._current_report = result
            self._sweep_plan = None
            self._sweep_points = list(result.points)
            self._refresh_preview()
            self._refresh_records()
            self._render_review_stage(result)
            self._set_stage(Stage.REVIEW, force=True)

    def _handle_recover_finished(self, result: object, error: BaseException | None) -> None:
        if error is not None:
            self._show_prepare_notice(f"Recovery failed: {error}", "error")
            set_semantic_status(
                self.recovery_chip,
                f"Recovery failed: {error}",
                "error",
                accessible_name="Recovery status",
            )
        elif result is True:
            self._show_prepare_notice("Safe state verified. Field-off and stationary motors confirmed.", "ready")
            self._refresh_preview()
            self._refresh_records()
            if self._stage == Stage.APPROVE:
                self._render_approve_stage()
        else:
            set_semantic_status(
                self.recovery_chip,
                "Recovery proof failed — station remains locked",
                "error",
                accessible_name="Recovery status",
            )
            self._show_prepare_notice("Station safe state could not be confirmed; recovery remains required.", "error")

    def _handle_inspect_finished(self, result: object, error: BaseException | None) -> None:
        if error is not None:
            self._show_prepare_notice(f"Could not inspect run: {error}", "error")
            return
        if isinstance(result, RunReport):
            self._current_report = result
            self._refresh_records()
            self._render_review_stage(result)
            self._set_stage(Stage.REVIEW, force=True)

    # ── Stage 3: Review rendering & interactions ────────────────────────────

    def _render_review_stage(self, report: RunReport) -> None:
        verifies = report.plan.request.procedure_id.verifies
        self.plots.update_data(report.plan.active, report.points, report.fit, verifies=verifies)

        q_word = _format_quality_word(report.quality)
        chip_msg = "Check flagged" if report.quality == Quality.WARN else q_word
        set_semantic_status(
            self.review_quality_chip,
            chip_msg,
            _quality_level(report.quality),
            accessible_name="Run quality",
        )
        self.review_sim_chip.setVisible(report.plan.mode == Mode.SIMULATED)

        if report.state == RunState.RECOVERY_REQUIRED:
            headline = f"Recovery required — {report.error or 'Safe state was not confirmed.'}"
        elif report.state != RunState.COMPLETE:
            headline = f"Run {report.state.value.lower()} ({len(report.points)} of {len(report.plan.points)} points captured) — {report.error or 'Incomplete run.'}"
        elif verifies:
            if report.quality == Quality.PASS:
                headline = "Active curve verified"
            else:
                devs = [
                    f"P{pt.point_index}: {pt.active_delta_pct:+.2f}%"
                    for pt in report.points
                    if pt.active_delta_pct is not None
                ]
                dev_str = ", ".join(devs) if devs else "acquisition error"
                headline = f"Drift flagged ({dev_str})"
                if report.error:
                    headline += f" — {report.error}"
        else:
            headline = f"{q_word} — {len(report.points)} of {len(report.plan.points)} points committed for {_format_coil(report.plan.coil)} coil."
        self.review_headline_label.setText(headline)

        # Subordinate check summary text
        notable = [c for c in report.checks if c.quality in (Quality.WARN, Quality.FAIL)]
        if notable:
            lines = []
            for c in notable:
                pt_prefix = f"Point {c.point_index}: " if c.point_index is not None else ""
                obs = f" ({c.observed:+.2f}{c.unit})" if c.observed is not None else ""
                thresh = ""
                if c.warn_at is not None and c.fail_at is not None:
                    thresh = f" [warn ≥{c.warn_at:g}{c.unit}, fail ≥{c.fail_at:g}{c.unit}]"
                lines.append(f"[{_format_quality_word(c.quality).upper()}] {pt_prefix}{c.message}{obs}{thresh}")
            self.review_checks_label.setText("\n".join(lines))
        elif report.checks:
            self.review_checks_label.setText(f"All {len(report.checks)} quality checks passed.")
        else:
            self.review_checks_label.setText("No quality checks recorded.")

        # Populate sortable point results table
        self.points_table.setSortingEnabled(False)
        self.points_table.setRowCount(len(report.points))
        for row_idx, pt in enumerate(report.points):
            worst = _point_worst_quality(pt)
            no_prior = any(c.code == "no_prior_curve" for c in pt.checks)
            no_overlap = any(c.code == "no_overlap" for c in pt.checks)
            if pt.active_delta_pct is not None:
                delta_str = f"{pt.active_delta_pct:+.2f}%"
                delta_key: float | None = pt.active_delta_pct
            elif no_prior:
                delta_str = "No prior curve"
                delta_key = None
            elif no_overlap:
                delta_str = "No overlap"
                delta_key = None
            else:
                delta_str = "—"
                delta_key = None

            res_str = f"{pt.residual_mT:+.4f}" if pt.residual_mT is not None else "—"
            hyst_str = f"{pt.hysteresis_pct:.2f}%" if pt.hysteresis_pct is not None else "—"

            items = [
                _NumericItem(str(pt.point_index), pt.point_index),
                _NumericItem(pt.sweep.value, pt.sweep.value),
                _NumericItem(f"{pt.target_drive_v:.3f}", pt.target_drive_v),
                _NumericItem(f"{pt.monitor_mean_v:.3f}±{pt.monitor_sd_v:.3f}", pt.monitor_mean_v),
                _NumericItem(f"{pt.field_mean_mT:.2f}±{pt.field_sd_mT:.2f}", pt.field_mean_mT),
                _NumericItem(f"R{pt.range_index}/{pt.full_scale_mT:g}", pt.full_scale_mT),
                _NumericItem(str(pt.accepted_n), pt.accepted_n),
                _NumericItem(delta_str, delta_key),
                _NumericItem(res_str, pt.residual_mT),
                _NumericItem(hyst_str, pt.hysteresis_pct),
                _NumericItem(_format_quality_word(worst), worst.value),
            ]
            for col_idx, item in enumerate(items):
                item.setData(QtCore.Qt.ItemDataRole.UserRole, pt.point_index)
                if col_idx in (0, 2, 3, 4, 6, 7, 8, 9):
                    item.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter)
                if col_idx == 10:
                    if worst == Quality.FAIL:
                        item.setForeground(QtGui.QBrush(QtGui.QColor("#991B1B")))
                        item.setBackground(QtGui.QBrush(QtGui.QColor(254, 226, 226, 175)))
                    elif worst == Quality.WARN:
                        item.setForeground(QtGui.QBrush(QtGui.QColor("#9A3412")))
                        item.setBackground(QtGui.QBrush(QtGui.QColor(255, 237, 213, 185)))
                    else:
                        item.setForeground(QtGui.QBrush(QtGui.QColor("#14532D")))
                        item.setBackground(QtGui.QBrush(QtGui.QColor(220, 252, 231, 165)))
                self.points_table.setItem(row_idx, col_idx, item)
        self.points_table.setSortingEnabled(True)
        self.points_table.sortItems(0, QtCore.Qt.SortOrder.AscendingOrder)
        if report.points:
            self.points_table.selectRow(0)

        self.repeat_drawer.setVisible(False)
        self._populate_attempts_for_selection()

        self.evidence_path_edit.setText(str(report.evidence_path))
        has_evidence = bool(str(report.evidence_path))
        self.copy_path_btn.setEnabled(has_evidence)
        self.open_folder_btn.setEnabled(has_evidence)

        if verifies:
            self.review_footer_label.setText(
                "Verification ends here. Settings, active curve, and registry lifecycle state are unchanged."
            )
            self.to_approve_btn.setVisible(False)
        else:
            self.to_approve_btn.setVisible(True)
            self.to_approve_btn.setEnabled(True)
            if report.plan.mode == Mode.SIMULATED:
                self.review_footer_label.setText(
                    "Simulated run — you may open Approve to inspect status, but simulated curves cannot be approved."
                )
            elif report.state != RunState.COMPLETE or report.quality == Quality.FAIL:
                self.review_footer_label.setText(
                    "Run is not eligible for approval. Evidence is preserved for diagnosis."
                )
            else:
                self.review_footer_label.setText("Curve is ready for review in Approve.")

    def _selected_point_index(self) -> int | None:
        row = self.points_table.currentRow()
        if row < 0:
            return None
        item = self.points_table.item(row, 0)
        if item is None:
            return None
        val = item.data(QtCore.Qt.ItemDataRole.UserRole)
        return int(val) if val is not None else None

    def _on_point_row_selected(self) -> None:
        if self.repeat_drawer.isVisible():
            self._populate_attempts_for_selection()

    def _toggle_repeat_details(self) -> None:
        self._show_repeat_details(open_drawer=not self.repeat_drawer.isVisible())

    def _show_repeat_details(self, *, open_drawer: bool) -> None:
        self.repeat_drawer.setVisible(open_drawer)
        if open_drawer:
            self._populate_attempts_for_selection()
            self.attempts_table.setFocus()

    def _populate_attempts_for_selection(self) -> None:
        report = self._current_report
        if report is None:
            self.attempts_table.setRowCount(0)
            return
        pt_idx = self._selected_point_index()
        if pt_idx is not None:
            attempts = [a for a in report.attempts if a.point_index == pt_idx]
            self.repeat_drawer_title.setText(f"Point {pt_idx} — {len(attempts)} attempt(s) (including rejected/range retries)")
        else:
            attempts = list(report.attempts)
            self.repeat_drawer_title.setText(f"All recorded attempts ({len(attempts)})")

        self.attempts_table.setRowCount(len(attempts))
        for r, att in enumerate(attempts):
            peak_val = (
                f"{att.peak.signed_mT:+.3f}"
                if att.peak is not None and att.peak.signed_mT is not None
                else ("OVER" if att.peak is not None and att.peak.over_range else "—")
            )
            vals = (
                str(att.attempt_index),
                str(att.repeat_index),
                att.status.value,
                f"{att.ramp_peak_v:.3f}" if att.ramp_peak_v is not None else "—",
                f"{att.monitor_peak_v:.4f}" if att.monitor_peak_v is not None else "—",
                peak_val,
                "Verified" if att.outputs_off_verified else "Unverified",
                att.detail or "—",
            )
            for c, val in enumerate(vals):
                item = QtWidgets.QTableWidgetItem(val)
                if c == 2 and att.status != AttemptStatus.ACCEPTED:
                    item.setForeground(QtGui.QBrush(QtGui.QColor("#9A3412")))
                self.attempts_table.setItem(r, c, item)

    def _on_copy_evidence_path(self) -> None:
        path_text = self.evidence_path_edit.text().strip()
        if not path_text:
            return
        clipboard = QtWidgets.QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(path_text)
        self.review_footer_label.setText(f"Copied evidence path to clipboard: {path_text}")

    def _on_open_evidence_folder(self) -> None:
        path_text = self.evidence_path_edit.text().strip()
        if not path_text:
            return
        folder = Path(path_text).parent
        QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(folder)))

    # ── Stage 4: Approve & Lifecycle ────────────────────────────────────────

    def _approved_record_for_current_run(self) -> RecordView | None:
        if self._current_report is None or self._coil_records is None:
            return None
        mapping = dict(self._coil_records.run_to_record)
        rec_id = mapping.get(self._current_report.run_id)
        if not rec_id:
            return None
        for rec in (
            *self._coil_records.awaiting_apply,
            *(
                (self._coil_records.active,)
                if self._coil_records.active is not None
                else ()
            ),
            *self._coil_records.prior_approved,
        ):
            if rec.record_id == rec_id:
                return rec
        return None

    def _target_apply_record(self) -> RecordView | None:
        if self._coil_records is None:
            return None
        if self._current_report is not None:
            mapping = dict(self._coil_records.run_to_record)
            rec_id = mapping.get(self._current_report.run_id)
            for rec in self._coil_records.awaiting_apply:
                if rec.record_id == rec_id:
                    return rec
        return self._coil_records.awaiting_apply[0] if self._coil_records.awaiting_apply else None

    def _target_invalidate_record(self) -> RecordView | None:
        if self._coil_records is None:
            return None
        for rec in (
            *(
                (self._coil_records.active,)
                if self._coil_records.active is not None
                else ()
            ),
            *self._coil_records.awaiting_apply,
            *self._coil_records.prior_approved,
        ):
            if rec.can_invalidate:
                return rec
        return None

    def _render_approve_stage(self) -> None:
        report = self._current_report
        records = self._coil_records

        if report is not None:
            self.approve_evidence_label.setText(f"Evidence: {report.evidence_path}")
        else:
            self.approve_evidence_label.setText("Evidence: —")

        if self._records_error:
            self.lifecycle_active_label.setText(f"Registry unavailable: {self._records_error}")
            self.lifecycle_awaiting_label.setText("")
            self.lifecycle_prior_label.setText("")
        elif records is not None:
            if records.active is not None:
                a = records.active
                exp = a.valid_until_utc or "No expiry"
                self.lifecycle_active_label.setText(
                    f"Active curve record: {a.record_id} ({_format_quality_word(a.quality)}, approved {a.approved_utc}, expires {exp})"
                )
            else:
                self.lifecycle_active_label.setText("Active curve record: None")

            if records.awaiting_apply:
                names = ", ".join(f"{r.record_id} ({_format_quality_word(r.quality)})" for r in records.awaiting_apply)
                self.lifecycle_awaiting_label.setText(f"Approved · awaiting apply: {names}")
            else:
                self.lifecycle_awaiting_label.setText("Awaiting apply: None")

            if records.prior_approved:
                names = ", ".join(f"{r.record_id} ({_format_quality_word(r.quality)})" for r in records.prior_approved)
                self.lifecycle_prior_label.setText(f"Prior approved (rollback eligible): {names}")
            else:
                self.lifecycle_prior_label.setText("Prior approved curves: None")

        self._sync_approve_controls()

    def _sync_approve_controls(self) -> None:
        active = self.is_active()
        recovery = bool(self._station_state.recovery_required)
        report = self._current_report
        records = self._coil_records

        reasons: list[str] = []
        eligible_live_curve = False
        is_warn = False

        if report is None:
            reasons.append("No calibration report loaded.")
        elif report.plan.request.procedure_id.verifies:
            reasons.append("Verification runs cannot be approved or applied.")
        elif report.plan.mode == Mode.SIMULATED:
            reasons.append("Simulated runs cannot be approved or applied to station settings. Evidence remains accessible.")
        elif report.state != RunState.COMPLETE or not report.safe_state_confirmed:
            reasons.append(f"Incomplete or unsafe run ({report.state.value}) cannot be approved. Evidence remains accessible.")
        elif report.quality == Quality.FAIL or report.proposal is None:
            reasons.append("Failed runs cannot be approved. Evidence remains accessible.")
        else:
            eligible_live_curve = True
            is_warn = report.quality == Quality.WARN

        if recovery:
            reasons.append(self._station_state.reason or "Station recovery is required before approval or apply.")
        elif not self._station_state.apply_allowed and self._station_state.reason:
            reasons.append(self._station_state.reason)

        already_approved = self._approved_record_for_current_run() is not None
        awaiting_rec = self._target_apply_record()
        prior_rec = records.prior_approved[0] if (records is not None and records.prior_approved) else None
        inv_rec = self._target_invalidate_record()

        # Chip status
        if self._awaiting_apply_banner:
            set_semantic_status(self.approve_status_chip, self._awaiting_apply_banner, "active", accessible_name="Approval status")
        elif awaiting_rec is not None:
            set_semantic_status(self.approve_status_chip, "Approved · awaiting apply", "active", accessible_name="Approval status")
        elif recovery:
            set_semantic_status(self.approve_status_chip, "Locked — recovery required", "error", accessible_name="Approval status")
        elif report is not None and report.plan.mode == Mode.SIMULATED:
            set_semantic_status(self.approve_status_chip, "SIMULATED — approval unavailable", "simulated", accessible_name="Approval status")
        elif eligible_live_curve:
            set_semantic_status(
                self.approve_status_chip,
                "Warning acknowledgement required" if is_warn else "Eligible for approval",
                "warning" if is_warn else "ready",
                accessible_name="Approval status",
            )
        else:
            set_semantic_status(self.approve_status_chip, "Approval unavailable", "error", accessible_name="Approval status")

        self.approve_unavailable_banner.setVisible(bool(reasons))
        self.approve_unavailable_label.setText("\n".join(reasons))

        self.ack_warn_check.setVisible(eligible_live_curve and is_warn and not already_approved)
        self.ack_warn_check.setEnabled(not active and not recovery and self._station_state.apply_allowed)
        self.valid_days_spin.setEnabled(
            not active and not recovery and eligible_live_curve and not already_approved and self._station_state.apply_allowed
        )
        self.reason_edit.setEnabled(not active and not recovery and self._station_state.apply_allowed)

        reason_text = self.reason_edit.text().strip()
        warn_ok = (not is_warn) or (self.ack_warn_check.isChecked() and bool(reason_text))
        self.approve_btn.setEnabled(
            not active
            and not recovery
            and self._station_state.apply_allowed
            and eligible_live_curve
            and not already_approved
            and warn_ok
        )
        self.apply_btn.setEnabled(
            not active
            and not recovery
            and self._station_state.apply_allowed
            and awaiting_rec is not None
        )
        self.invalidate_btn.setEnabled(
            not active
            and not recovery
            and self._station_state.apply_allowed
            and inv_rec is not None
        )
        self.rollback_btn.setEnabled(
            not active
            and not recovery
            and self._station_state.apply_allowed
            and prior_rec is not None
        )

        if self._lifecycle_message:
            self.lifecycle_feedback_label.setText(self._lifecycle_message)
            color = "#7F1D1D" if self._lifecycle_level == "error" else (
                "#7C2D12" if self._lifecycle_level == "warning" else "#14532D"
            )
            self.lifecycle_feedback_label.setStyleSheet(f"color: {color}; font-weight: 600;")
            self.lifecycle_feedback_label.setVisible(True)
        else:
            self.lifecycle_feedback_label.setVisible(False)

    def _on_approve_curve(self) -> None:
        if self.is_active() or self._current_report is None:
            return
        report = self._current_report
        notes = self.reason_edit.text().strip()
        ack_warn = self.ack_warn_check.isChecked()
        valid_days = self.valid_days_spin.value() or None
        if report.quality == Quality.WARN and (not ack_warn or not notes):
            self._set_lifecycle_feedback("WARN approval requires checking Acknowledge warning and entering a reason.", "warning")
            return
        self._set_lifecycle_feedback("", "neutral")

        def task(_cancel: threading.Event, _emit: Callable[[RunEvent], None]):
            return self._service.approve(
                report.run_id,
                notes=notes,
                acknowledge_warn=ack_warn,
                valid_days=valid_days,
            )

        self._start_worker("approve", task)

    def _handle_approve_finished(self, result: object, error: BaseException | None) -> None:
        self._refresh_records()
        if error is not None:
            self._set_lifecycle_feedback(f"Approval refused: {error}", "error")
        else:
            rec_id = getattr(result, "record_id", "record")
            self._awaiting_apply_banner = "Approved · awaiting apply"
            self._set_lifecycle_feedback(
                f"Approved {rec_id}. Apply curve and close RAPID to activate it on next restart.",
                "ready",
            )
        self._render_approve_stage()

    def _on_apply_curve(self, *, rollback: bool) -> None:
        if self.is_active() or self._coil_records is None:
            return
        target = (
            self._coil_records.prior_approved[0]
            if rollback and self._coil_records.prior_approved
            else self._target_apply_record()
        )
        if target is None:
            return
        reason = self.reason_edit.text().strip()
        if not reason:
            self._set_lifecycle_feedback("Enter an apply or rollback reason before continuing.", "warning")
            self.reason_edit.setFocus()
            return

        action_name = "Apply prior approved curve and close RAPID" if rollback else "Apply curve and close RAPID"
        reply = QtWidgets.QMessageBox.question(
            self,
            action_name,
            (
                f"Apply AF curve record {target.record_id} and close RAPID?\n\n"
                "RAPID will save the updated AF calibration settings through its shutdown flow. "
                "Reopen RAPID for the new curve to take effect."
            ),
            QtWidgets.QMessageBox.StandardButton.Yes | QtWidgets.QMessageBox.StandardButton.Cancel,
            QtWidgets.QMessageBox.StandardButton.Cancel,
        )
        if reply != QtWidgets.QMessageBox.StandardButton.Yes:
            return

        self._set_lifecycle_feedback("", "neutral")

        def task(_cancel: threading.Event, _emit: Callable[[RunEvent], None]) -> AppConfig:
            return self._service.prepare_apply(target.record_id, reason=reason, rollback=rollback)

        self._start_worker("prepare_apply", task)

    def _handle_prepare_apply_finished(self, result: object, error: BaseException | None) -> None:
        if error is not None:
            self._refresh_records()
            self._set_lifecycle_feedback(f"Apply refused: {error}", "error")
            self._render_approve_stage()
            return
        if not isinstance(result, AppConfig):
            self._refresh_records()
            self._set_lifecycle_feedback("Apply returned no settings snapshot.", "error")
            self._render_approve_stage()
            return
        if self._close_with_config is None:
            self._refresh_records()
            self._awaiting_apply_banner = "Approved · awaiting apply"
            self._set_lifecycle_feedback("Settings prepared, but close-and-save callback is not connected.", "warning")
            self._render_approve_stage()
            return

        closed = bool(self._close_with_config(result))
        if not closed:
            # Cancelled shutdown: remain on approved record with "Approved · awaiting apply"
            self._refresh_station_state()
            self._refresh_records()
            self._awaiting_apply_banner = "Approved · awaiting apply"
            self._set_lifecycle_feedback(
                "Shutdown cancelled. Record remains Approved · awaiting apply.",
                "warning",
            )
            self._render_approve_stage()

    def _on_invalidate_record(self) -> None:
        if self.is_active():
            return
        target = self._target_invalidate_record()
        if target is None:
            return
        reason = self.reason_edit.text().strip()
        if not reason:
            self._set_lifecycle_feedback("Enter an invalidation reason before invalidating a record.", "warning")
            self.reason_edit.setFocus()
            return
        self._set_lifecycle_feedback("", "neutral")

        def task(_cancel: threading.Event, _emit: Callable[[RunEvent], None]):
            return self._service.invalidate(target.record_id, reason=reason)

        self._start_worker("invalidate", task)

    def _handle_invalidate_finished(self, result: object, error: BaseException | None) -> None:
        self._refresh_records()
        if error is not None:
            self._set_lifecycle_feedback(f"Invalidation refused: {error}", "error")
        else:
            rec_id = getattr(result, "record_id", "record")
            self._awaiting_apply_banner = ""
            self._set_lifecycle_feedback(f"Invalidated {rec_id}.", "ready")
        self._render_approve_stage()

    def _set_lifecycle_feedback(self, message: str, level: str) -> None:
        self._lifecycle_message = message
        self._lifecycle_level = level
        self._sync_approve_controls()
