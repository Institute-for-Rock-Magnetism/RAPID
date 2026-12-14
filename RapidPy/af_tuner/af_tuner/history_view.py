"""Interactive AF firing history viewer for the RapidPy AF Tuner.

Self-contained ``QWidget`` (``AfHistoryView``) displaying recorded AF firings
from :class:`rapidpy_common.af_history.AfHistory` with multi-criteria filters,
a multi-select firing table, an interactive field/voltage waveform plot with
commanded drive envelope and peak markers, chain-drift and peak-tracking trend
plots (distinguishing coil passes, ADwin-loopback runs, and FW Bell 908A peaks),
per-firing telemetry/guard details, CSV export, and background auto-refresh.
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import math
import os
from pathlib import Path
import sys
import warnings
from typing import Any, Callable, Sequence

import numpy as np
from rapidpy_common.plots import pg
from PySide6 import QtCore, QtGui, QtWidgets


def _bootstrap_common_imports() -> None:
    root = Path(__file__).resolve().parents[2]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))


_bootstrap_common_imports()
from rapidpy_common.af_history import AfHistory, FiringTrace  # noqa: E402
from rapidpy_common.dense_plot import DensePlot, DenseSeries, WAVEFORM_HINT, nearest_sample, waveform_curve  # noqa: E402


# UMN shared warm-glass palette tokens (aligned with rapid_main/glass_theme.py & restyled AF Tuner)
_MAROON = "#7A0219"
_MAROON_DARK = "#4C0010"
_GOLD = "#FDB515"
_GOLD_BORDER = "#C48A0C"
_INK = "#261E21"
_MUTED = "#6F6265"
_PLOT_BG = "#FFFAF4"
_AXIS_COLOR = "#6E5E58"

# High-contrast, colorblind-aware overlay palette
_OVERLAY_COLORS: tuple[str, ...] = (
    "#7A0219",  # UMN Maroon
    "#0F766E",  # Deep Teal
    "#1D4ED8",  # Cobalt Blue
    "#B45309",  # Burnt Amber
    "#7C3AED",  # Violet
    "#15803D",  # Forest Green
    "#BE185D",  # Crimson Rose
    "#334155",  # Slate
)

_STATUS_PREFIXES: dict[str, str] = {
    "neutral": "STATUS",
    "ready": "READY",
    "active": "ACTIVE",
    "warning": "WARNING",
    "error": "ERROR",
    "unavailable": "UNAVAILABLE",
    "simulated": "SIMULATED",
}

_HISTORY_VIEW_QSS = f"""
QWidget#afHistoryView {{
    background: transparent;
    color: {_INK};
}}
QWidget#afHistoryView QFrame#historyCard {{
    background: qlineargradient(
        x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 255, 255, 0.90),
        stop:0.15 rgba(255, 253, 251, 0.84),
        stop:1 rgba(255, 250, 246, 0.78)
    );
    border: 1px solid rgba(255, 255, 255, 0.94);
    border-bottom-color: rgba(122, 2, 25, 0.18);
    border-radius: 14px;
}}
QWidget#afHistoryView QLabel#historyTitle {{
    color: {_MAROON};
    font-size: 16px;
    font-weight: 780;
    background: transparent;
}}
QWidget#afHistoryView QLabel#cardTitle {{
    color: {_MAROON};
    font-size: 13px;
    font-weight: 760;
    background: transparent;
}}
QWidget#afHistoryView QLabel#sectionHeader {{
    color: {_MUTED};
    font-size: 10px;
    font-weight: 740;
    letter-spacing: 0.7px;
    background: transparent;
}}
QWidget#afHistoryView QLabel#hintText {{
    color: {_MUTED};
    font-size: 10.5px;
    background: transparent;
}}
QWidget#afHistoryView QLabel#filterLabel {{
    color: {_INK};
    font-size: 11px;
    font-weight: 650;
    background: transparent;
}}
QWidget#afHistoryView QLabel#readoutPill {{
    color: {_MAROON_DARK};
    background: rgba(255, 250, 238, 0.92);
    border: 1px solid rgba(196, 138, 12, 0.42);
    border-radius: 8px;
    padding: 3px 9px;
    font-size: 11px;
    font-weight: 650;
}}
QWidget#afHistoryView QLabel#statusChip {{
    color: #493b3e;
    background: rgba(255, 255, 255, 0.88);
    border: 1px solid rgba(73, 59, 62, 0.26);
    border-radius: 7px;
    padding: 3px 7px;
    min-height: 15px;
    font-size: 10px;
    font-weight: 700;
}}
QWidget#afHistoryView QLabel#statusChip[status="ready"] {{
    color: #14532d;
    background: rgba(220, 252, 231, 0.90);
    border-color: rgba(21, 128, 61, 0.44);
}}
QWidget#afHistoryView QLabel#statusChip[status="active"] {{
    color: #713f12;
    background: rgba(254, 249, 195, 0.94);
    border-color: rgba(202, 138, 4, 0.50);
}}
QWidget#afHistoryView QLabel#statusChip[status="warning"] {{
    color: #7c2d12;
    background: rgba(255, 237, 213, 0.94);
    border-color: rgba(180, 83, 9, 0.50);
}}
QWidget#afHistoryView QLabel#statusChip[status="error"],
QWidget#afHistoryView QLabel#statusChip[status="unavailable"] {{
    color: #7f1d1d;
    background: rgba(254, 226, 226, 0.92);
    border-color: rgba(185, 28, 28, 0.50);
}}
QWidget#afHistoryView QLabel#statusChip[status="simulated"] {{
    color: #4c1d95;
    background: rgba(237, 233, 254, 0.94);
    border-color: rgba(109, 40, 217, 0.45);
}}
QWidget#afHistoryView QFrame#alertBox {{
    background: rgba(254, 242, 242, 0.92);
    border: 1px solid rgba(185, 28, 28, 0.36);
    border-left: 3px solid #B91C1C;
    border-radius: 9px;
}}
QWidget#afHistoryView QFrame#alertBox[level="warning"] {{
    background: rgba(255, 247, 237, 0.94);
    border: 1px solid rgba(180, 83, 9, 0.38);
    border-left: 3px solid #D97706;
}}
QWidget#afHistoryView QFrame#alertBox[level="ok"] {{
    background: rgba(240, 253, 244, 0.90);
    border: 1px solid rgba(21, 128, 61, 0.30);
    border-left: 3px solid #15803D;
}}
QWidget#afHistoryView QFrame#detailGroup {{
    background: rgba(255, 255, 255, 0.72);
    border: 1px solid rgba(122, 2, 25, 0.14);
    border-radius: 10px;
}}
QWidget#afHistoryView QLabel#detailKey {{
    color: {_MUTED};
    font-size: 10.5px;
    font-weight: 650;
    background: transparent;
}}
QWidget#afHistoryView QLabel#detailValue {{
    color: {_INK};
    font-size: 11px;
    font-weight: 560;
    background: transparent;
}}
QWidget#afHistoryView QPushButton {{
    min-height: 24px;
    padding: 4px 11px;
    border-radius: 9px;
    background: rgba(255, 255, 255, 0.92);
    border: 1px solid rgba(122, 2, 25, 0.36);
    color: {_INK};
    font-size: 11px;
    font-weight: 620;
}}
QWidget#afHistoryView QPushButton:hover {{
    background: rgba(255, 252, 246, 1.0);
    border-color: rgba(122, 2, 25, 0.62);
}}
QWidget#afHistoryView QPushButton:pressed {{
    background: rgba(242, 232, 224, 0.98);
}}
QWidget#afHistoryView QPushButton:disabled {{
    color: rgba(111, 98, 101, 0.65);
    background: rgba(245, 241, 236, 0.72);
    border-color: rgba(122, 2, 25, 0.16);
}}
QWidget#afHistoryView QPushButton#accentBtn {{
    color: #FFF9EB;
    font-weight: 700;
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 {_MAROON}, stop:1 {_MAROON_DARK});
    border: 1px solid rgba(76, 0, 16, 0.68);
}}
QWidget#afHistoryView QPushButton#accentBtn:hover {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #930425, stop:1 #5F0014);
}}
QWidget#afHistoryView QPushButton#accentBtn:disabled {{
    background: rgba(122, 2, 25, 0.36);
    color: rgba(255, 249, 235, 0.72);
}}
QWidget#afHistoryView QPushButton#segBtn {{
    min-height: 20px;
    padding: 3px 9px;
    border-radius: 7px;
    font-size: 10.5px;
    font-weight: 640;
    background: rgba(255, 255, 255, 0.76);
    border: 1px solid rgba(122, 2, 25, 0.22);
    color: {_INK};
}}
QWidget#afHistoryView QPushButton#segBtn:checked {{
    background: {_MAROON};
    color: #FFF9EB;
    border-color: {_MAROON_DARK};
}}
QWidget#afHistoryView QLineEdit,
QWidget#afHistoryView QComboBox,
QWidget#afHistoryView QDateEdit {{
    min-height: 22px;
    padding: 3px 7px;
    border-radius: 8px;
    background: rgba(255, 255, 255, 0.96);
    border: 1px solid rgba(122, 2, 25, 0.28);
    color: {_INK};
    font-size: 11px;
    selection-background-color: {_MAROON};
    selection-color: white;
}}
QWidget#afHistoryView QLineEdit:focus,
QWidget#afHistoryView QComboBox:focus,
QWidget#afHistoryView QDateEdit:focus {{
    border: 2px solid {_MAROON};
}}
QWidget#afHistoryView QComboBox:disabled,
QWidget#afHistoryView QDateEdit:disabled {{
    background: rgba(245, 240, 236, 0.72);
    color: rgba(111, 98, 101, 0.72);
    border-color: rgba(122, 2, 25, 0.14);
}}
QWidget#afHistoryView QCheckBox {{
    color: {_INK};
    font-size: 11px;
    font-weight: 600;
    spacing: 6px;
    background: transparent;
}}
QWidget#afHistoryView QCheckBox::indicator {{
    width: 15px;
    height: 15px;
    border-radius: 4px;
    background: rgba(255, 255, 255, 0.96);
    border: 1.5px solid rgba(122, 2, 25, 0.48);
}}
QWidget#afHistoryView QCheckBox::indicator:hover {{
    border-color: {_MAROON};
    background: #FFFFFF;
}}
QWidget#afHistoryView QCheckBox::indicator:checked {{
    background: {_MAROON};
    border: 1.5px solid {_MAROON_DARK};
}}
QWidget#afHistoryView QTableWidget {{
    background: rgba(255, 255, 255, 0.90);
    alternate-background-color: rgba(249, 243, 238, 0.85);
    border: 1px solid rgba(122, 2, 25, 0.18);
    border-radius: 10px;
    gridline-color: rgba(122, 2, 25, 0.10);
    font-size: 11px;
    selection-background-color: rgba(253, 181, 21, 0.34);
    selection-color: {_INK};
}}
QWidget#afHistoryView QTableWidget::item {{
    padding: 3px 6px;
}}
QWidget#afHistoryView QTableWidget::item:selected {{
    background: rgba(253, 181, 21, 0.38);
    color: {_INK};
}}
QWidget#afHistoryView QHeaderView::section {{
    background: rgba(252, 247, 242, 0.96);
    border: none;
    border-right: 1px solid rgba(122, 2, 25, 0.12);
    border-bottom: 1px solid rgba(122, 2, 25, 0.24);
    padding: 5px 7px;
    color: #4D3A39;
    font-size: 10.5px;
    font-weight: 700;
}}
QWidget#afHistoryView QScrollArea#detailsScroll {{
    background: transparent;
    border: none;
}}
QWidget#afHistoryView QScrollArea#detailsScroll > QWidget > QWidget {{
    background: transparent;
}}
QWidget#afHistoryView QSplitter::handle {{
    background: rgba(122, 2, 25, 0.10);
    border-radius: 3px;
}}
QWidget#afHistoryView QSplitter::handle:hover {{
    background: rgba(122, 2, 25, 0.24);
}}
QWidget#afHistoryView QFrame#plotFrame {{
    background: {_PLOT_BG};
    border: 1px solid rgba(122, 2, 25, 0.18);
    border-radius: 10px;
}}
"""


def _apply_subtle_shadow(widget: QtWidgets.QWidget, *, blur: int = 20, offset_y: int = 4, alpha: int = 26) -> None:
    if widget.graphicsEffect() is not None:
        return
    shadow = QtWidgets.QGraphicsDropShadowEffect(widget)
    shadow.setBlurRadius(blur)
    shadow.setOffset(0, offset_y)
    shadow.setColor(QtGui.QColor(48, 28, 32, alpha))
    widget.setGraphicsEffect(shadow)


def _set_chip(label: QtWidgets.QLabel, text: str, level: str = "neutral", *, prefix: str | None = None) -> None:
    """Style a semantic status chip with an accessible text prefix."""
    normalized = level.strip().lower()
    if normalized not in _STATUS_PREFIXES:
        normalized = "neutral"
    tag = prefix if prefix is not None else _STATUS_PREFIXES[normalized]
    visible = f"{tag} — {text}" if tag and text else (tag or text)
    label.setObjectName("statusChip")
    label.setProperty("status", normalized)
    label.setText(visible)
    label.setAccessibleDescription(f"{normalized.title()}: {visible}")
    style = label.style()
    style.unpolish(label)
    style.polish(label)
    label.update()


def _parse_utc(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except (TypeError, ValueError):
        return None


def _format_timestamp(value: str | None) -> str:
    dt = _parse_utc(value)
    if dt is None:
        return "—"
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def _short_timestamp(value: str | None) -> str:
    dt = _parse_utc(value)
    if dt is None:
        return "—"
    return dt.strftime("%m-%d %H:%M:%S")


def _is_loopback(record: dict[str, Any]) -> bool:
    return record.get("chain") == "ADwin loopback" or (
        record.get("source") == "adwin_comms" and record.get("coil") == "off"
    )


def _format_commanded_peak(record: dict[str, Any]) -> str:
    cmd_mt = record.get("commanded_peak_mT")
    if isinstance(cmd_mt, (int, float)) and math.isfinite(cmd_mt):
        return f"{cmd_mt:.2f} mT"
    for key in ("programmed_drive_v", "drive_peak_v"):
        val = record.get(key)
        if isinstance(val, (int, float)) and math.isfinite(val):
            return f"{val:.3f} V"
    ramp = record.get("ramp") or {}
    for key in ("ramp_peak_voltage", "amplitude_v"):
        val = ramp.get(key)
        if isinstance(val, (int, float)) and math.isfinite(val):
            return f"{val:.3f} V"
    return "—"


def _format_measured_peak(record: dict[str, Any]) -> str:
    est_mt = record.get("estimated_peak_mT")
    meter_mt = record.get("gaussmeter_peak_mT")
    if isinstance(est_mt, (int, float)) and math.isfinite(est_mt):
        suffix = f" (908A {abs(meter_mt):.1f})" if isinstance(meter_mt, (int, float)) and math.isfinite(meter_mt) else ""
        return f"{est_mt:.2f} mT{suffix}"
    if isinstance(meter_mt, (int, float)) and math.isfinite(meter_mt):
        return f"908A {abs(meter_mt):.2f} mT"
    peak_v = record.get("measured_peak_v")
    if isinstance(peak_v, (int, float)) and math.isfinite(peak_v):
        return f"{peak_v:.3f} V"
    return "—"


def _format_ratio(record: dict[str, Any]) -> str:
    ratio = record.get("readback_drive_ratio")
    if isinstance(ratio, (int, float)) and math.isfinite(ratio):
        return f"{ratio:.3f}"
    return "—"


def _format_thd(record: dict[str, Any]) -> str:
    diag = record.get("readback_diagnostics") or {}
    thd = diag.get("thd")
    if isinstance(thd, (int, float)) and math.isfinite(thd):
        return f"{thd * 100.0:.2f}%"
    return "—"


def _clipping_badge(record: dict[str, Any]) -> tuple[str, str]:
    """Return (text, level) for the clipping column."""
    diag = record.get("readback_diagnostics")
    if not isinstance(diag, dict):
        return ("—", "neutral")
    if diag.get("clipped"):
        rails = diag.get("adc_rail_samples")
        text = f"CLIP ({rails})" if isinstance(rails, int) and rails > 0 else "CLIPPED"
        return (text, "error")
    if diag.get("flat_top"):
        return ("FLAT TOP", "warning")
    return ("CLEAN", "ready")


def _outcome_badge(record: dict[str, Any]) -> tuple[str, str]:
    outcome = str(record.get("outcome") or "").strip().lower()
    if outcome == "ok":
        return ("OK", "ready")
    if outcome == "aborted":
        return ("ABORTED", "warning")
    if outcome == "fault":
        return ("FAULT", "error")
    return (outcome.upper() or "—", "neutral")


def _guard_badge(record: dict[str, Any]) -> tuple[str, str]:
    mode = str(record.get("guard_mode") or "").strip().lower()
    if mode == "calibrated":
        return ("CALIBRATED", "ready")
    if mode == "commissioning":
        return ("COMMISSIONING", "warning")
    if _is_loopback(record):
        return ("LOOPBACK", "active")
    return ("NONE", "neutral")


def _firing_warnings(record: dict[str, Any]) -> list[tuple[str, str]]:
    """Collect (severity, message) items for a firing record."""
    items: list[tuple[str, str]] = []
    if record.get("guard_trip"):
        items.append(("error", f"GUARD TRIP: {record['guard_trip']}"))
    if record.get("outcome") == "fault" and record.get("message"):
        items.append(("error", f"FAULT: {record['message']}"))
    elif record.get("outcome") == "aborted" and record.get("message") and not record.get("guard_trip"):
        items.append(("warning", f"ABORTED: {record['message']}"))
    for key, prefix in (
        ("guard_warning", "GUARD WARNING"),
        ("monitor_capture_warning", "MONITOR CAPTURE"),
        ("drive_capture_warning", "DRIVE CAPTURE"),
    ):
        val = record.get(key)
        if val:
            items.append(("warning", f"{prefix}: {val}"))
    if record.get("capture_truncated"):
        items.append(("warning", "TRUNCATED: Waveform exceeded 1,000,000-sample ADwin buffer."))
    diag = record.get("readback_diagnostics") or {}
    if diag.get("clipped"):
        rails = diag.get("adc_rail_samples", 0)
        items.append(("error", f"ADC CLIPPED: {rails} rail sample(s) hit 0 or 65535 counts."))
    elif diag.get("flat_top"):
        plateau = diag.get("longest_plateau_samples", 0)
        items.append(("warning", f"FLAT TOP: Repeated near-peak code plateau ({plateau} samples) below ADC rails."))
    if record.get("guard_mode") == "commissioning":
        items.append(("warning", "COMMISSIONING MODE: No accepted drive calibration; relative ratio drift check only."))
    return items


def _elide_path(path: Path, max_chars: int = 44) -> str:
    text = str(path)
    if len(text) <= max_chars:
        return text
    head = max_chars // 2 - 2
    tail = max_chars - head - 1
    return f"{text[:head]}…{text[-tail:]}"


def _smooth_drive_envelope(
    times_s: Sequence[float],
    values_v: Sequence[float],
    freq_hz: float | None,
) -> tuple[list[float], list[float]]:
    """Convert raw bin-extrema drive envelope into a smooth upper amplitude envelope."""
    n = len(times_s)
    if n < 3 or len(values_v) != n:
        return [t * 1000.0 for t in times_s], list(values_v)
    duration = times_s[-1] - times_s[0]
    if duration <= 0:
        return [t * 1000.0 for t in times_s], list(values_v)
    dt_env = duration / max(1, n - 1)
    # Sliding max window spanning ~1.25 carrier cycles eliminates intra-cycle dip artifacts.
    if isinstance(freq_hz, (int, float)) and math.isfinite(freq_hz) and freq_hz > 0:
        half_win = max(1, min(n // 8, int(math.ceil(0.65 / (freq_hz * dt_env)))))
    else:
        half_win = max(1, min(8, n // 32))
    smoothed = [
        max(values_v[max(0, i - half_win) : min(n, i + half_win + 1)])
        for i in range(n)
    ]
    # Preserve exact 0 endpoints when waveform starts/ends near zero
    smoothed[0] = values_v[0]
    smoothed[-1] = values_v[-1]
    return [t * 1000.0 for t in times_s], smoothed


def _directory_fingerprint(root: Path) -> tuple[tuple[str, int, int], ...]:
    """Cheap filesystem stat snapshot of monthly AF history shards and WALs."""
    if not root.is_dir():
        return ()
    entries: list[tuple[str, int, int]] = []
    try:
        with os.scandir(root) as it:
            for entry in it:
                if ".afh.sqlite3" in entry.name:
                    try:
                        st = entry.stat()
                        entries.append((entry.name, st.st_mtime_ns, st.st_size))
                    except OSError:
                        continue
    except OSError:
        return ()
    entries.sort()
    return tuple(entries)


class _GlassCheckBox(QtWidgets.QCheckBox):
    """QCheckBox that draws a crisp white checkmark over the maroon checked indicator."""

    def paintEvent(self, event: QtGui.QPaintEvent) -> None:  # type: ignore[override]
        super().paintEvent(event)
        if not self.isChecked():
            return
        option = QtWidgets.QStyleOptionButton()
        self.initStyleOption(option)
        rect = self.style().subElementRect(
            QtWidgets.QStyle.SubElement.SE_CheckBoxIndicator, option, self
        )
        if not rect.isValid():
            return
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
        pen = QtGui.QPen(QtGui.QColor("#FFFDF9"), 1.8)
        pen.setCapStyle(QtCore.Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(QtCore.Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        cx, cy = rect.left(), rect.top()
        w, h = rect.width(), rect.height()
        painter.drawPolyline(
            QtGui.QPolygonF(
                [
                    QtCore.QPointF(cx + w * 0.24, cy + h * 0.52),
                    QtCore.QPointF(cx + w * 0.43, cy + h * 0.72),
                    QtCore.QPointF(cx + w * 0.77, cy + h * 0.30),
                ]
            )
        )
        painter.end()


class _TimeAxisItem(pg.AxisItem):
    """Compact UTC timestamp axis for trend plots."""

    def tickStrings(self, values: list[float], scale: float, spacing: float) -> list[str]:
        if not values:
            return []
        finite = [v for v in values if math.isfinite(v)]
        span = (max(finite) - min(finite)) if len(finite) >= 2 else 0.0
        labels: list[str] = []
        for value in values:
            if not math.isfinite(value):
                labels.append("")
                continue
            try:
                dt = datetime.fromtimestamp(value, tz=timezone.utc)
            except (OSError, OverflowError, ValueError):
                labels.append("")
                continue
            if span >= 2 * 86400:
                labels.append(dt.strftime("%Y-%m-%d\n%H:%M"))
            elif span >= 600:
                labels.append(dt.strftime("%m-%d\n%H:%M"))
            else:
                labels.append(dt.strftime("%H:%M:%S"))
        return labels


class _WorkerSignals(QtCore.QObject):
    finished = QtCore.Signal(str, int, object)
    failed = QtCore.Signal(str, int, str)


class _HistoryTask(QtCore.QRunnable):
    """Run an AfHistory I/O or decompression call off the UI thread."""

    def __init__(self, kind: str, generation: int, fn: Callable[[], Any], signals: _WorkerSignals) -> None:
        super().__init__()
        self.setAutoDelete(False)
        self.kind = kind
        self.generation = generation
        self._fn = fn
        self._signals = signals

    def run(self) -> None:
        try:
            result = self._fn()
        except Exception as exc:  # noqa: BLE001
            self._signals.failed.emit(self.kind, self.generation, f"{type(exc).__name__}: {exc}")
            return
        self._signals.finished.emit(self.kind, self.generation, result)


@dataclass(frozen=True)
class _FilterSpec:
    start_utc: datetime | None
    end_utc: datetime | None
    source: str | None
    coil: str | None
    outcome: str | None
    guard_mode: str | None
    specimen_text: str
    loopback_only: bool
    limit: int


class _NumericSortItem(QtWidgets.QTableWidgetItem):
    """Table item that sorts by an optional numeric/timestamp key."""

    def __init__(self, text: str, sort_key: Any = None) -> None:
        super().__init__(text)
        self._sort_key = sort_key

    def __lt__(self, other: QtWidgets.QTableWidgetItem) -> bool:  # type: ignore[override]
        if isinstance(other, _NumericSortItem) and self._sort_key is not None and other._sort_key is not None:
            try:
                return bool(self._sort_key < other._sort_key)
            except TypeError:
                pass
        return super().__lt__(other)


class AfHistoryView(QtWidgets.QWidget):
    """Self-contained interactive AF firing history widget for the AF Tuner."""

    COLUMNS: tuple[str, ...] = (
        "Time (UTC)",
        "Source",
        "Coil",
        "Cmd Peak",
        "Meas / Est Peak",
        "Ratio",
        "THD",
        "Clipping",
        "Outcome",
        "Guard Mode",
    )

    DEFAULT_PAGE_SIZE = 500
    MAX_PREVIEW_CACHE = 64
    MAX_FULL_CACHE = 8

    # Emitted whenever a background load finishes (useful for tests & parent status bars)
    firings_loaded = QtCore.Signal(int)
    traces_loaded = QtCore.Signal(int)
    export_finished = QtCore.Signal(str)
    export_failed = QtCore.Signal(str)

    def __init__(
        self,
        history: AfHistory | str | Path | None = None,
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("afHistoryView")

        if isinstance(history, AfHistory):
            self._history = history
        elif history is not None:
            self._history = AfHistory(history)
        else:
            self._history = AfHistory()

        self._pool = QtCore.QThreadPool(self)
        self._pool.setMaxThreadCount(2)
        self._active_tasks: dict[tuple[str, int], _HistoryTask] = {}
        self._task_signals = _WorkerSignals(self)
        self._task_signals.finished.connect(self._on_task_finished, QtCore.Qt.ConnectionType.QueuedConnection)
        self._task_signals.failed.connect(self._on_task_failed, QtCore.Qt.ConnectionType.QueuedConnection)
        self._generations: dict[str, int] = {"list": 0, "trace": 0, "export": 0}
        self._shutting_down = False

        self._records: list[dict[str, Any]] = []
        self._records_by_id: dict[str, dict[str, Any]] = {}
        self._known_sources: set[str] = {"rapid_main", "af_tuner", "af_clip_test", "adwin_comms"}
        self._page_limit = self.DEFAULT_PAGE_SIZE
        self._has_more = False

        self._preview_cache: OrderedDict[str, tuple[FiringTrace, DenseSeries]] = OrderedDict()
        self._full_cache: OrderedDict[str, tuple[FiringTrace, DenseSeries]] = OrderedDict()
        self._current_traces: list[FiringTrace] = []
        self._current_waveforms: list[DenseSeries] = []
        self._drive_readout_times = np.empty(0)
        self._current_full_res = False
        self._current_y_unit = "mT"
        self._last_fingerprint: tuple[tuple[str, int, int], ...] = ()
        self._drive_vb_items: list[Any] = []
        self._trend_mode = "both"
        self._last_wave_bounds: tuple[float, float, int] = (0.0, 0.0, 1)

        self._build_ui()
        self.setStyleSheet(_HISTORY_VIEW_QSS)

        # Auto-refresh watcher + lightweight stat-fingerprint poll for SQLite WAL updates
        self._watcher = QtCore.QFileSystemWatcher(self)
        self._watcher.directoryChanged.connect(self._on_fs_activity)
        self._watcher.fileChanged.connect(self._on_fs_activity)

        self._debounce_timer = QtCore.QTimer(self)
        self._debounce_timer.setSingleShot(True)
        self._debounce_timer.setInterval(250)
        self._debounce_timer.timeout.connect(self._check_and_refresh_if_changed)

        self._poll_timer = QtCore.QTimer(self)
        self._poll_timer.setInterval(2500)
        self._poll_timer.timeout.connect(self._check_and_refresh_if_changed)

        self._sync_fs_watcher()
        self._poll_timer.start()
        self.refresh()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    @property
    def history(self) -> AfHistory:
        return self._history

    def set_history(self, history: AfHistory | str | Path) -> None:
        self._history = history if isinstance(history, AfHistory) else AfHistory(history)
        self._preview_cache.clear()
        self._full_cache.clear()
        self._last_fingerprint = ()
        self._sync_fs_watcher()
        self.refresh()

    def refresh(self) -> None:
        """Reload filtered firings asynchronously off the UI thread."""
        if self._shutting_down:
            return
        self._last_fingerprint = _directory_fingerprint(self._history.root)
        self._sync_fs_watcher()
        spec = self._collect_filter_spec()
        _set_chip(self.status_chip, "Loading firings…", "active")
        self._submit("list", lambda: self._query_firings(spec))

    def wait_for_idle(self, timeout_ms: int = 5000) -> bool:
        """Pump Qt events until background worker tasks complete (helpful in tests/previews)."""
        deadline = QtCore.QElapsedTimer()
        deadline.start()
        while (self._active_tasks or self._pool.activeThreadCount() > 0) and deadline.elapsed() < timeout_ms:
            QtWidgets.QApplication.processEvents(QtCore.QEventLoop.ProcessEventsFlag.AllEvents, 25)
            QtCore.QThread.msleep(10)
        QtWidgets.QApplication.processEvents(QtCore.QEventLoop.ProcessEventsFlag.AllEvents, 25)
        return not self._active_tasks and self._pool.activeThreadCount() == 0

    def selected_firing_ids(self) -> list[str]:
        sel = self.table.selectionModel()
        if sel is None:
            return []
        ids: list[str] = []
        for idx in sorted(sel.selectedRows(), key=lambda i: i.row()):
            item = self.table.item(idx.row(), 0)
            if item is not None:
                fid = item.data(QtCore.Qt.ItemDataRole.UserRole)
                if isinstance(fid, str):
                    ids.append(fid)
        return ids

    def select_firing_ids(self, firing_ids: Sequence[str]) -> None:
        """Programmatically select one or more rows by firing ID."""
        wanted = set(firing_ids)
        sel = self.table.selectionModel()
        model = self.table.model()
        if sel is None or model is None:
            return
        flags = (
            QtCore.QItemSelectionModel.SelectionFlag.Select
            | QtCore.QItemSelectionModel.SelectionFlag.Rows
        )
        self.table.blockSignals(True)
        try:
            sel.clearSelection()
            for row in range(self.table.rowCount()):
                item = self.table.item(row, 0)
                if item is not None and item.data(QtCore.Qt.ItemDataRole.UserRole) in wanted:
                    sel.select(model.index(row, 0), flags)
        finally:
            self.table.blockSignals(False)
        self._on_selection_changed()

    def load_full_resolution(self) -> None:
        """Decompress and plot full-resolution waveform(s) for selected firings on worker thread."""
        ids = self.selected_firing_ids()
        if not ids:
            return
        self._request_traces(ids, full_resolution=True)

    def export_firing_csv(self, firing_id: str, target_path: str | Path, *, overwrite: bool = False) -> None:
        """Export a firing's full waveform + metadata to CSV on the worker thread."""
        path = Path(target_path)
        _set_chip(self.status_chip, f"Exporting {path.name}…", "active")

        def _do_export() -> str:
            if overwrite and path.exists():
                path.unlink()
            self._history.export_csv(firing_id, path)
            return str(path)

        self._submit("export", _do_export)

    def set_trend_mode(self, mode: str) -> None:
        normalized = mode.strip().lower()
        if normalized not in {"both", "ratio", "peak"}:
            return
        self._trend_mode = normalized
        self.btn_trend_both.setChecked(normalized == "both")
        self.btn_trend_ratio.setChecked(normalized == "ratio")
        self.btn_trend_peak.setChecked(normalized == "peak")
        self.ratio_plot_frame.setVisible(normalized in {"both", "ratio"})
        self.peak_plot_frame.setVisible(normalized in {"both", "peak"})

    def shutdown(self) -> None:
        """Stop timers, file watchers, and wait for background workers."""
        if self._shutting_down:
            return
        self._shutting_down = True
        self._poll_timer.stop()
        self._debounce_timer.stop()
        watched_dirs = self._watcher.directories()
        if watched_dirs:
            self._watcher.removePaths(watched_dirs)
        watched_files = self._watcher.files()
        if watched_files:
            self._watcher.removePaths(watched_files)
        self._pool.waitForDone(3000)
        self._active_tasks.clear()
        try:
            with warnings.catch_warnings():
                warnings.filterwarnings("ignore", message="Failed to disconnect", category=RuntimeWarning)
                self._clear_wave_plot()
                self.ratio_plot.clear()
                self.peak_plot.clear()
        except RuntimeError:
            pass

    def closeEvent(self, event: QtGui.QCloseEvent) -> None:  # type: ignore[override]
        self.shutdown()
        super().closeEvent(event)

    # ------------------------------------------------------------------
    # UI Construction
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(10, 8, 10, 8)
        root.setSpacing(8)

        root.addWidget(self._build_filter_card())

        self._main_splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Vertical)
        self._main_splitter.setChildrenCollapsible(False)
        self._main_splitter.setHandleWidth(7)
        root.addWidget(self._main_splitter, stretch=1)

        # Upper pane: Firing table (left) + Per-firing details (right)
        self._top_splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal)
        self._top_splitter.setChildrenCollapsible(False)
        self._top_splitter.setHandleWidth(7)
        self._top_splitter.addWidget(self._build_table_card())
        self._top_splitter.addWidget(self._build_details_card())
        self._top_splitter.setStretchFactor(0, 13)
        self._top_splitter.setStretchFactor(1, 7)
        self._top_splitter.setSizes([960, 500])

        # Lower pane: Main waveform plot (left) + Chain drift & peak trends (right)
        self._bottom_splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal)
        self._bottom_splitter.setChildrenCollapsible(False)
        self._bottom_splitter.setHandleWidth(7)
        self._bottom_splitter.addWidget(self._build_waveform_card())
        self._bottom_splitter.addWidget(self._build_trend_card())
        self._bottom_splitter.setStretchFactor(0, 11)
        self._bottom_splitter.setStretchFactor(1, 9)
        self._bottom_splitter.setSizes([820, 660])

        self._main_splitter.addWidget(self._top_splitter)
        self._main_splitter.addWidget(self._bottom_splitter)
        self._main_splitter.setStretchFactor(0, 5)
        self._main_splitter.setStretchFactor(1, 7)
        self._main_splitter.setSizes([358, 452])

    def _build_filter_card(self) -> QtWidgets.QFrame:
        card = QtWidgets.QFrame()
        card.setObjectName("historyCard")
        _apply_subtle_shadow(card)
        layout = QtWidgets.QVBoxLayout(card)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(7)

        # Top title + action row
        top_row = QtWidgets.QHBoxLayout()
        top_row.setSpacing(8)
        title = QtWidgets.QLabel("AF Firing History")
        title.setObjectName("historyTitle")
        top_row.addWidget(title)

        self.status_chip = QtWidgets.QLabel()
        _set_chip(self.status_chip, "Initializing…", "neutral")
        top_row.addWidget(self.status_chip)

        self.storage_hint = QtWidgets.QLabel(_elide_path(self._history.root))
        self.storage_hint.setObjectName("hintText")
        self.storage_hint.setToolTip(f"AF history storage folder: {self._history.root}")
        self.storage_hint.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        top_row.addWidget(self.storage_hint)
        top_row.addStretch(1)

        self.chk_auto_refresh = _GlassCheckBox("Auto-refresh")
        self.chk_auto_refresh.setChecked(True)
        self.chk_auto_refresh.toggled.connect(self._on_auto_refresh_toggled)
        top_row.addWidget(self.chk_auto_refresh)

        self.btn_clear_filters = QtWidgets.QPushButton("Clear Filters")
        self.btn_clear_filters.clicked.connect(self._clear_filters)
        top_row.addWidget(self.btn_clear_filters)

        self.btn_refresh = QtWidgets.QPushButton("Refresh")
        self.btn_refresh.clicked.connect(self.refresh)
        top_row.addWidget(self.btn_refresh)

        self.btn_export_csv = QtWidgets.QPushButton("Export CSV")
        self.btn_export_csv.setObjectName("accentBtn")
        self.btn_export_csv.setEnabled(False)
        self.btn_export_csv.clicked.connect(self._on_export_clicked)
        top_row.addWidget(self.btn_export_csv)
        layout.addLayout(top_row)

        # Filter controls row
        filter_row = QtWidgets.QHBoxLayout()
        filter_row.setSpacing(8)

        self.chk_date_range = _GlassCheckBox("Date:")
        self.chk_date_range.setToolTip("Filter firings by UTC date range (inclusive)")
        self.chk_date_range.toggled.connect(self._on_date_range_toggled)
        filter_row.addWidget(self.chk_date_range)

        today = QtCore.QDate.currentDate()
        self.start_date_edit = QtWidgets.QDateEdit(today.addDays(-30))
        self.start_date_edit.setCalendarPopup(True)
        self.start_date_edit.setDisplayFormat("yyyy-MM-dd")
        self.start_date_edit.setEnabled(False)
        self.start_date_edit.setFixedWidth(104)
        self.start_date_edit.dateChanged.connect(self._on_filter_changed)
        filter_row.addWidget(self.start_date_edit)

        dash_lbl = QtWidgets.QLabel("to")
        dash_lbl.setObjectName("hintText")
        filter_row.addWidget(dash_lbl)

        self.end_date_edit = QtWidgets.QDateEdit(today)
        self.end_date_edit.setCalendarPopup(True)
        self.end_date_edit.setDisplayFormat("yyyy-MM-dd")
        self.end_date_edit.setEnabled(False)
        self.end_date_edit.setFixedWidth(104)
        self.end_date_edit.dateChanged.connect(self._on_filter_changed)
        filter_row.addWidget(self.end_date_edit)

        self.source_combo = self._make_filter_combo(
            filter_row, "Source:", [("All", None), ("rapid_main", "rapid_main"), ("af_tuner", "af_tuner"),
                                    ("af_clip_test", "af_clip_test"), ("adwin_comms", "adwin_comms")],
            min_width=102,
        )
        self.coil_combo = self._make_filter_combo(
            filter_row, "Coil:", [("All", None), ("Axial", "axial"), ("Transverse", "transverse"), ("Off", "off")],
            min_width=92,
        )
        self.outcome_combo = self._make_filter_combo(
            filter_row, "Outcome:", [("All", None), ("OK", "ok"), ("Aborted", "aborted"), ("Fault", "fault")],
            min_width=86,
        )
        self.guard_combo = self._make_filter_combo(
            filter_row, "Guard:", [("All", None), ("Calibrated", "calibrated"),
                                   ("Commissioning", "commissioning"), ("None", "none")],
            min_width=114,
        )

        spec_lbl = QtWidgets.QLabel("Specimen:")
        spec_lbl.setObjectName("filterLabel")
        filter_row.addWidget(spec_lbl)
        self.specimen_edit = QtWidgets.QLineEdit()
        self.specimen_edit.setPlaceholderText("Filter specimen…")
        self.specimen_edit.setClearButtonEnabled(True)
        self.specimen_edit.setMinimumWidth(115)
        self.specimen_edit.setMaximumWidth(180)
        self.specimen_edit.textChanged.connect(self._on_filter_changed)
        filter_row.addWidget(self.specimen_edit)

        self.chk_loopback_only = _GlassCheckBox("Loopback only")
        self.chk_loopback_only.setToolTip("Show only coils-off ADwin DAC-to-ADC loopback checks")
        self.chk_loopback_only.toggled.connect(self._on_filter_changed)
        filter_row.addWidget(self.chk_loopback_only)

        filter_row.addStretch(1)
        layout.addLayout(filter_row)
        return card

    def _make_filter_combo(
        self,
        parent_layout: QtWidgets.QHBoxLayout,
        label_text: str,
        items: Sequence[tuple[str, str | None]],
        *,
        min_width: int = 90,
    ) -> QtWidgets.QComboBox:
        lbl = QtWidgets.QLabel(label_text)
        lbl.setObjectName("filterLabel")
        parent_layout.addWidget(lbl)
        combo = QtWidgets.QComboBox()
        combo.setMinimumWidth(min_width)
        for text, data in items:
            combo.addItem(text, data)
        combo.currentIndexChanged.connect(self._on_filter_changed)
        parent_layout.addWidget(combo)
        return combo

    def _build_table_card(self) -> QtWidgets.QFrame:
        card = QtWidgets.QFrame()
        card.setObjectName("historyCard")
        _apply_subtle_shadow(card)
        layout = QtWidgets.QVBoxLayout(card)
        layout.setContentsMargins(12, 9, 12, 9)
        layout.setSpacing(6)

        hdr = QtWidgets.QHBoxLayout()
        hdr.setSpacing(8)
        title = QtWidgets.QLabel("Recorded Firings")
        title.setObjectName("cardTitle")
        hdr.addWidget(title)

        self.table_summary = QtWidgets.QLabel("Select multiple rows (Ctrl/Shift-click) to overlay waveforms.")
        self.table_summary.setObjectName("hintText")
        hdr.addWidget(self.table_summary)
        hdr.addStretch(1)

        self.btn_load_more = QtWidgets.QPushButton("Load More")
        self.btn_load_more.hide()
        self.btn_load_more.clicked.connect(self._load_more)
        hdr.addWidget(self.btn_load_more)
        layout.addLayout(hdr)

        self.table = QtWidgets.QTableWidget(0, len(self.COLUMNS))
        self.table.setHorizontalHeaderLabels(self.COLUMNS)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(True)
        self.table.setSortingEnabled(False)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(26)
        header = self.table.horizontalHeader()
        header.setHighlightSections(False)
        header.setStretchLastSection(True)
        header.setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.Interactive)
        self.table.itemSelectionChanged.connect(self._on_selection_changed)
        layout.addWidget(self.table, stretch=1)
        return card

    def _build_details_card(self) -> QtWidgets.QFrame:
        card = QtWidgets.QFrame()
        card.setObjectName("historyCard")
        _apply_subtle_shadow(card)
        layout = QtWidgets.QVBoxLayout(card)
        layout.setContentsMargins(12, 9, 12, 9)
        layout.setSpacing(6)

        hdr = QtWidgets.QHBoxLayout()
        title = QtWidgets.QLabel("Firing Details")
        title.setObjectName("cardTitle")
        hdr.addWidget(title)
        hdr.addStretch(1)
        self.detail_id_lbl = QtWidgets.QLabel("No firing selected")
        self.detail_id_lbl.setObjectName("hintText")
        self.detail_id_lbl.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        hdr.addWidget(self.detail_id_lbl)
        layout.addLayout(hdr)

        # Semantic status chip strip
        chip_row = QtWidgets.QHBoxLayout()
        chip_row.setSpacing(5)
        self.detail_outcome_chip = QtWidgets.QLabel()
        self.detail_guard_chip = QtWidgets.QLabel()
        self.detail_chain_chip = QtWidgets.QLabel()
        self.detail_diag_chip = QtWidgets.QLabel()
        for chip in (self.detail_outcome_chip, self.detail_guard_chip, self.detail_chain_chip, self.detail_diag_chip):
            chip.hide()
            chip_row.addWidget(chip)
        chip_row.addStretch(1)
        layout.addLayout(chip_row)

        scroll = QtWidgets.QScrollArea()
        scroll.setObjectName("detailsScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        layout.addWidget(scroll, stretch=1)

        body = QtWidgets.QWidget()
        self._details_body_layout = QtWidgets.QVBoxLayout(body)
        self._details_body_layout.setContentsMargins(0, 0, 2, 0)
        self._details_body_layout.setSpacing(4)
        scroll.setWidget(body)

        # Warnings & Guard Events banner
        self.alert_box = QtWidgets.QFrame()
        self.alert_box.setObjectName("alertBox")
        alert_layout = QtWidgets.QVBoxLayout(self.alert_box)
        alert_layout.setContentsMargins(8, 4, 8, 4)
        alert_layout.setSpacing(1)
        self.alert_title = QtWidgets.QLabel("WARNINGS & GUARD EVENTS")
        self.alert_title.setObjectName("sectionHeader")
        alert_layout.addWidget(self.alert_title)
        self.alert_text = QtWidgets.QLabel("Select a firing to inspect guard events and warnings.")
        self.alert_text.setObjectName("detailValue")
        self.alert_text.setWordWrap(True)
        self.alert_text.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        alert_layout.addWidget(self.alert_text)
        self._details_body_layout.addWidget(self.alert_box)

        # Ramp & Readback Parameters grid
        self._ramp_group, self._ramp_fields = self._make_detail_group(
            "RAMP & READBACK PARAMETERS",
            (
                ("freq", "Frequency"),
                ("io_rate", "Sample Rate / dt"),
                ("ramp_mode", "Mode / Hold"),
                ("slopes", "Slopes (Up / Down)"),
                ("peaks_mt", "Field Peaks"),
                ("peaks_v", "ADC / DAC Peaks"),
                ("diag", "THD / Harmonics"),
                ("samples", "Captured Samples"),
            ),
        )
        self._details_body_layout.addWidget(self._ramp_group)

        # Calibration, Firmware & Guard Config grid
        self._prov_group, self._prov_fields = self._make_detail_group(
            "CALIBRATION, FIRMWARE & GUARD",
            (
                ("cal_id", "Calibration ID"),
                ("cal_src", "Calibration Source"),
                ("firmware", "Firmware / Process"),
                ("wiring", "Board / DAC / ADC"),
                ("guard_cfg", "Guard Cap / Tol"),
                ("specimen", "Specimen / Op"),
            ),
        )
        self._details_body_layout.addWidget(self._prov_group)
        self._details_body_layout.addStretch(1)
        return card

    def _make_detail_group(
        self, title: str, fields: Sequence[tuple[str, str]]
    ) -> tuple[QtWidgets.QFrame, dict[str, QtWidgets.QLabel]]:
        frame = QtWidgets.QFrame()
        frame.setObjectName("detailGroup")
        outer = QtWidgets.QVBoxLayout(frame)
        outer.setContentsMargins(8, 4, 8, 4)
        outer.setSpacing(2)

        hdr = QtWidgets.QLabel(title)
        hdr.setObjectName("sectionHeader")
        outer.addWidget(hdr)

        grid = QtWidgets.QGridLayout()
        grid.setHorizontalSpacing(7)
        grid.setVerticalSpacing(1)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)
        labels: dict[str, QtWidgets.QLabel] = {}
        for idx, (key, caption) in enumerate(fields):
            row = idx // 2
            col = (idx % 2) * 2
            k_lbl = QtWidgets.QLabel(f"{caption}:")
            k_lbl.setObjectName("detailKey")
            v_lbl = QtWidgets.QLabel("—")
            v_lbl.setObjectName("detailValue")
            v_lbl.setWordWrap(True)
            v_lbl.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
            grid.addWidget(k_lbl, row, col, QtCore.Qt.AlignmentFlag.AlignTop)
            grid.addWidget(v_lbl, row, col + 1, QtCore.Qt.AlignmentFlag.AlignTop)
            labels[key] = v_lbl
        outer.addLayout(grid)
        return frame, labels

    def _build_waveform_card(self) -> QtWidgets.QFrame:
        card = QtWidgets.QFrame()
        card.setObjectName("historyCard")
        _apply_subtle_shadow(card)
        layout = QtWidgets.QVBoxLayout(card)
        layout.setContentsMargins(12, 9, 12, 10)
        layout.setSpacing(6)

        # Header + toolbar
        hdr = QtWidgets.QHBoxLayout()
        hdr.setSpacing(7)
        title = QtWidgets.QLabel("Firing Waveform")
        title.setObjectName("cardTitle")
        hdr.addWidget(title)

        self.wave_mode_chip = QtWidgets.QLabel()
        _set_chip(self.wave_mode_chip, "Preview", "neutral", prefix="TRACE")
        hdr.addWidget(self.wave_mode_chip)

        hdr.addStretch(1)

        self.chk_show_envelope = _GlassCheckBox("Drive Env")
        self.chk_show_envelope.setChecked(True)
        self.chk_show_envelope.setToolTip("Overlay commanded DAC drive envelope on right axis (V)")
        self.chk_show_envelope.toggled.connect(self._replot_waveforms)
        hdr.addWidget(self.chk_show_envelope)

        self.chk_show_peaks = _GlassCheckBox("Peaks")
        self.chk_show_peaks.setChecked(True)
        self.chk_show_peaks.setToolTip("Show commanded, measured/estimated, and 908A peak markers")
        self.chk_show_peaks.toggled.connect(self._replot_waveforms)
        hdr.addWidget(self.chk_show_peaks)

        self.btn_full_res = QtWidgets.QPushButton("Load Full Res")
        self.btn_full_res.setEnabled(False)
        self.btn_full_res.setToolTip("Decompress full sample-rate waveform in a background thread")
        self.btn_full_res.clicked.connect(self.load_full_resolution)
        hdr.addWidget(self.btn_full_res)

        self.btn_reset_wave = QtWidgets.QPushButton("Reset Zoom")
        self.btn_reset_wave.clicked.connect(self._reset_wave_zoom)
        hdr.addWidget(self.btn_reset_wave)
        layout.addLayout(hdr)

        # Crosshair readout strip
        readout_row = QtWidgets.QHBoxLayout()
        readout_row.setSpacing(8)
        self.crosshair_readout = QtWidgets.QLabel("Move cursor over waveform for time, field, and drive envelope readout.")
        self.crosshair_readout.setObjectName("readoutPill")
        readout_row.addWidget(self.crosshair_readout, stretch=1)

        self.wave_unit_chip = QtWidgets.QLabel()
        _set_chip(self.wave_unit_chip, "Field (mT)", "ready", prefix="UNITS")
        readout_row.addWidget(self.wave_unit_chip)
        layout.addLayout(readout_row)

        # Plot container
        plot_frame = QtWidgets.QFrame()
        plot_frame.setObjectName("plotFrame")
        pf_layout = QtWidgets.QVBoxLayout(plot_frame)
        pf_layout.setContentsMargins(4, 4, 4, 4)

        self.wave_plot = self._create_plot_widget("Time", "Field", "ms", "mT")
        self._dense_wave = DensePlot(self.wave_plot, reset=self._reset_wave_zoom)
        self.wave_plot.setMinimumHeight(240)
        plot_item = self.wave_plot.getPlotItem()
        plot_item.showAxis("right")
        right_axis = plot_item.getAxis("right")
        right_pen = pg.mkPen(_GOLD_BORDER, width=1)
        right_axis.setPen(right_pen)
        right_axis.setTextPen(pg.mkPen("#8C5E08"))
        right_axis.enableAutoSIPrefix(False)
        right_axis.setLabel("Drive Env", units="V", color="#8C5E08", **{"font-size": "11px"})

        # Linked ViewBox for commanded drive envelope (V) on the right axis
        self._drive_vb = pg.ViewBox()
        self._drive_vb.setMenuEnabled(False)
        plot_item.scene().addItem(self._drive_vb)
        right_axis.linkToView(self._drive_vb)
        self._drive_vb.setXLink(plot_item.vb)
        plot_item.vb.sigResized.connect(self._sync_drive_viewbox)
        plot_item.vb.sigYRangeChanged.connect(self._sync_drive_voltage_range)

        self._wave_legend = self.wave_plot.addLegend(
            offset=(8, 4), colCount=3, horSpacing=16, verSpacing=1, labelTextSize="8pt"
        )
        self._style_legend(self._wave_legend)

        # Crosshair lines
        cross_pen = pg.mkPen(color=(122, 2, 25, 130), width=1, style=QtCore.Qt.PenStyle.DashLine)
        self._vline = pg.InfiniteLine(angle=90, movable=False, pen=cross_pen)
        self._hline = pg.InfiniteLine(angle=0, movable=False, pen=cross_pen)
        self._vline.hide()
        self._hline.hide()
        self.wave_plot.addItem(self._vline, ignoreBounds=True)
        self.wave_plot.addItem(self._hline, ignoreBounds=True)

        self._wave_mouse_proxy = pg.SignalProxy(
            self.wave_plot.scene().sigMouseMoved, rateLimit=60,
            delay=1 / 60, slot=self._on_wave_mouse_moved, threadSafe=False,
        )
        pf_layout.addWidget(self.wave_plot)
        wave_hint = QtWidgets.QLabel(WAVEFORM_HINT)
        wave_hint.setObjectName("hintText")
        pf_layout.addWidget(wave_hint)
        layout.addWidget(plot_frame, stretch=1)
        return card

    def _build_trend_card(self) -> QtWidgets.QFrame:
        card = QtWidgets.QFrame()
        card.setObjectName("historyCard")
        _apply_subtle_shadow(card)
        layout = QtWidgets.QVBoxLayout(card)
        layout.setContentsMargins(12, 9, 12, 10)
        layout.setSpacing(6)

        hdr = QtWidgets.QHBoxLayout()
        hdr.setSpacing(6)
        title = QtWidgets.QLabel("Chain Drift & Peak Tracking")
        title.setObjectName("cardTitle")
        hdr.addWidget(title)
        hdr.addStretch(1)

        self.btn_trend_both = self._make_seg_button("Both", True, lambda: self.set_trend_mode("both"))
        self.btn_trend_ratio = self._make_seg_button("Transfer Ratio", False, lambda: self.set_trend_mode("ratio"))
        self.btn_trend_peak = self._make_seg_button("Peaks (mT)", False, lambda: self.set_trend_mode("peak"))
        for btn in (self.btn_trend_both, self.btn_trend_ratio, self.btn_trend_peak):
            hdr.addWidget(btn)
        layout.addLayout(hdr)

        hint = QtWidgets.QLabel(
            "Compare coil transfer ratio vs ADwin loopback (triangles) and 908A peaks (gold stars) to separate ADwin vs amp/coupler drift."
        )
        hint.setObjectName("hintText")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        self._trend_splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Vertical)
        self._trend_splitter.setChildrenCollapsible(False)
        self._trend_splitter.setHandleWidth(6)

        # Plot 2A: Transfer Ratio (Monitor / Drive) over time
        self.ratio_plot_frame = QtWidgets.QFrame()
        self.ratio_plot_frame.setObjectName("plotFrame")
        r_layout = QtWidgets.QVBoxLayout(self.ratio_plot_frame)
        r_layout.setContentsMargins(4, 4, 4, 4)
        self.ratio_plot = self._create_plot_widget(
            "", "Readback / Drive", "", "V/V", bottom_axis=_TimeAxisItem(orientation="bottom")
        )
        self.ratio_plot.setMinimumHeight(140)
        self._ratio_legend = self.ratio_plot.addLegend(
            offset=(8, 4), colCount=3, horSpacing=16, verSpacing=1, labelTextSize="8pt"
        )
        self._style_legend(self._ratio_legend)
        r_layout.addWidget(self.ratio_plot)

        # Plot 2B: Measured vs Commanded & 908A Peak over time
        self.peak_plot_frame = QtWidgets.QFrame()
        self.peak_plot_frame.setObjectName("plotFrame")
        p_layout = QtWidgets.QVBoxLayout(self.peak_plot_frame)
        p_layout.setContentsMargins(4, 4, 4, 4)
        self.peak_plot = self._create_plot_widget(
            "Time (UTC)", "Peak Field", "", "mT", bottom_axis=_TimeAxisItem(orientation="bottom")
        )
        self.peak_plot.setMinimumHeight(140)
        self.peak_plot.setXLink(self.ratio_plot)
        self._peak_legend = self.peak_plot.addLegend(
            offset=(8, 4), colCount=3, horSpacing=16, verSpacing=1, labelTextSize="8pt"
        )
        self._style_legend(self._peak_legend)
        p_layout.addWidget(self.peak_plot)

        self._trend_splitter.addWidget(self.ratio_plot_frame)
        self._trend_splitter.addWidget(self.peak_plot_frame)
        self._trend_splitter.setSizes([215, 215])
        layout.addWidget(self._trend_splitter, stretch=1)
        return card

    def _make_seg_button(self, text: str, checked: bool, slot: Callable[[], None]) -> QtWidgets.QPushButton:
        btn = QtWidgets.QPushButton(text)
        btn.setObjectName("segBtn")
        btn.setCheckable(True)
        btn.setChecked(checked)
        btn.clicked.connect(slot)
        return btn

    def _create_plot_widget(
        self,
        bottom_label: str,
        left_label: str,
        bottom_units: str,
        left_units: str,
        *,
        bottom_axis: pg.AxisItem | None = None,
    ) -> pg.PlotWidget:
        axis_items = {"bottom": bottom_axis} if bottom_axis is not None else None
        plot = pg.PlotWidget(axisItems=axis_items)
        plot.setBackground(_PLOT_BG)
        plot.showGrid(x=True, y=True, alpha=0.18)
        plot.setMouseEnabled(x=True, y=True)
        plot.getViewBox().setMouseMode(pg.ViewBox.PanMode)
        plot.getPlotItem().setMenuEnabled(False)
        plot.getPlotItem().setClipToView(True)
        axis_pen = pg.mkPen(_AXIS_COLOR, width=1)
        for axis_name in ("bottom", "left"):
            axis = plot.getAxis(axis_name)
            axis.setPen(axis_pen)
            axis.setTextPen(axis_pen)
            axis.enableAutoSIPrefix(False)
        label_style = {"color": "#4E3E39", "font-size": "11px"}
        if bottom_label:
            plot.setLabel("bottom", bottom_label, units=bottom_units, **label_style)
        else:
            plot.getPlotItem().showLabel("bottom", False)
        plot.setLabel("left", left_label, units=left_units, **label_style)
        return plot

    @staticmethod
    def _style_legend(legend: pg.LegendItem) -> None:
        legend.setBrush(pg.mkBrush(255, 252, 247, 236))
        legend.setPen(pg.mkPen(122, 2, 25, 68))
        legend.setLabelTextColor(_INK)
        legend.layout.setContentsMargins(6, 3, 8, 3)

    def _sync_drive_viewbox(self) -> None:
        vb = self.wave_plot.getPlotItem().vb
        self._drive_vb.setGeometry(vb.sceneBoundingRect())
        self._drive_vb.linkedViewChanged(vb, self._drive_vb.XAxis)

    def _sync_drive_voltage_range(self, _view, limits) -> None:
        max_abs_y, max_drive_v, _ = self._last_wave_bounds
        if max_abs_y > 0 and max_drive_v > 0:
            scale = max_drive_v / max_abs_y
            self._drive_vb.setYRange(limits[0] * scale, limits[1] * scale, padding=0)

    # ------------------------------------------------------------------
    # Background worker coordination
    # ------------------------------------------------------------------

    def _submit(self, kind: str, fn: Callable[[], Any]) -> int:
        gen = self._generations.get(kind, 0) + 1
        self._generations[kind] = gen
        task = _HistoryTask(kind, gen, fn, self._task_signals)
        self._active_tasks[(kind, gen)] = task
        self._pool.start(task)
        return gen

    @QtCore.Slot(str, int, object)
    def _on_task_finished(self, kind: str, generation: int, payload: Any) -> None:
        self._active_tasks.pop((kind, generation), None)
        if self._shutting_down or generation != self._generations.get(kind):
            return
        if kind == "list":
            self._apply_list_result(payload)
        elif kind == "trace":
            self._apply_trace_result(payload)
        elif kind == "export":
            path = str(payload)
            _set_chip(self.status_chip, f"Exported {Path(path).name}", "ready")
            self.export_finished.emit(path)

    @QtCore.Slot(str, int, str)
    def _on_task_failed(self, kind: str, generation: int, error: str) -> None:
        self._active_tasks.pop((kind, generation), None)
        if self._shutting_down or generation != self._generations.get(kind):
            return
        _set_chip(self.status_chip, error, "error")
        if kind == "export":
            self.export_failed.emit(error)

    # ------------------------------------------------------------------
    # Filtering & Querying
    # ------------------------------------------------------------------

    def _collect_filter_spec(self) -> _FilterSpec:
        start_utc: datetime | None = None
        end_utc: datetime | None = None
        if self.chk_date_range.isChecked():
            s_date = self.start_date_edit.date()
            e_date = self.end_date_edit.date()
            start_utc = datetime(s_date.year(), s_date.month(), s_date.day(), tzinfo=timezone.utc)
            end_utc = datetime(e_date.year(), e_date.month(), e_date.day(), tzinfo=timezone.utc) + timedelta(days=1)
        return _FilterSpec(
            start_utc=start_utc,
            end_utc=end_utc,
            source=self.source_combo.currentData(),
            coil=self.coil_combo.currentData(),
            outcome=self.outcome_combo.currentData(),
            guard_mode=self.guard_combo.currentData(),
            specimen_text=self.specimen_edit.text().strip().lower(),
            loopback_only=self.chk_loopback_only.isChecked(),
            limit=self._page_limit,
        )

    def _query_firings(self, spec: _FilterSpec) -> dict[str, Any]:
        # Fetch limit+1 to detect whether more rows exist beyond current page.
        raw_rows = self._history.list_firings(
            start_utc=spec.start_utc,
            end_utc=spec.end_utc,
            source=spec.source,
            coil=spec.coil,
            outcome=spec.outcome,
            chain="ADwin loopback" if spec.loopback_only else None,
            limit=spec.limit + 1 if not (spec.guard_mode or spec.specimen_text) else None,
        )
        filtered: list[dict[str, Any]] = []
        sources: set[str] = set()
        for row in raw_rows:
            src = row.get("source")
            if isinstance(src, str) and src:
                sources.add(src)
            if spec.guard_mode is not None:
                mode = (row.get("guard_mode") or "").strip().lower()
                if spec.guard_mode == "none":
                    if mode:
                        continue
                elif mode != spec.guard_mode:
                    continue
            if spec.specimen_text:
                specimen = str(row.get("specimen") or "").lower()
                if spec.specimen_text not in specimen:
                    continue
            filtered.append(row)
        has_more = len(filtered) > spec.limit
        return {
            "records": filtered[: spec.limit],
            "has_more": has_more,
            "sources": sources,
        }

    def _apply_list_result(self, payload: dict[str, Any]) -> None:
        previous_ids = self.selected_firing_ids()
        self._records = payload["records"]
        self._records_by_id = {row["id"]: row for row in self._records if "id" in row}
        self._has_more = bool(payload["has_more"])
        self._update_source_combo(payload["sources"])

        self._populate_table()
        self._update_trend_plots()

        warn_count = sum(1 for r in self._records if _firing_warnings(r))
        count = len(self._records)
        if count == 0:
            _set_chip(self.status_chip, "No firings match filters", "neutral")
        elif warn_count:
            _set_chip(self.status_chip, f"{count} firing{'s' if count != 1 else ''} · {warn_count} with alerts", "warning")
        else:
            _set_chip(self.status_chip, f"{count} firing{'s' if count != 1 else ''}", "ready")

        self.btn_load_more.setVisible(self._has_more)
        self.storage_hint.setText(_elide_path(self._history.root))
        self.storage_hint.setToolTip(f"AF history storage folder: {self._history.root}")

        # Restore prior selection or default to newest firing
        retained = [fid for fid in previous_ids if fid in self._records_by_id]
        if retained:
            self.select_firing_ids(retained)
        elif self._records:
            self.select_firing_ids([self._records[0]["id"]])
        else:
            self._on_selection_changed()

        self.firings_loaded.emit(count)

    def _update_source_combo(self, discovered: set[str]) -> None:
        new_sources = discovered - self._known_sources
        if not new_sources:
            return
        self._known_sources.update(new_sources)
        self.source_combo.blockSignals(True)
        try:
            for src in sorted(new_sources):
                self.source_combo.addItem(src, src)
        finally:
            self.source_combo.blockSignals(False)

    def _populate_table(self) -> None:
        self.table.blockSignals(True)
        try:
            self.table.setRowCount(len(self._records))
            for row_idx, rec in enumerate(self._records):
                fid = rec.get("id", "")
                dt = _parse_utc(rec.get("utc"))
                ts_key = dt.timestamp() if dt else 0.0
                coil_text = "off (loopback)" if _is_loopback(rec) else str(rec.get("coil") or "—")
                ratio_val = rec.get("readback_drive_ratio")
                thd_val = (rec.get("readback_diagnostics") or {}).get("thd")
                clip_text, clip_lvl = _clipping_badge(rec)
                out_text, out_lvl = _outcome_badge(rec)
                guard_text, guard_lvl = _guard_badge(rec)

                cells: list[tuple[str, Any, str | None, QtCore.Qt.AlignmentFlag]] = [
                    (_format_timestamp(rec.get("utc")), ts_key, None, QtCore.Qt.AlignmentFlag.AlignLeft),
                    (str(rec.get("source") or "—"), None, None, QtCore.Qt.AlignmentFlag.AlignLeft),
                    (coil_text, None, "active" if _is_loopback(rec) else None, QtCore.Qt.AlignmentFlag.AlignLeft),
                    (_format_commanded_peak(rec), rec.get("commanded_peak_mT"), None, QtCore.Qt.AlignmentFlag.AlignRight),
                    (_format_measured_peak(rec), rec.get("estimated_peak_mT"), None, QtCore.Qt.AlignmentFlag.AlignRight),
                    (_format_ratio(rec), ratio_val, None, QtCore.Qt.AlignmentFlag.AlignRight),
                    (_format_thd(rec), thd_val, "warning" if isinstance(thd_val, (int, float)) and thd_val >= 0.05 else None, QtCore.Qt.AlignmentFlag.AlignRight),
                    (clip_text, None, clip_lvl, QtCore.Qt.AlignmentFlag.AlignCenter),
                    (out_text, None, out_lvl, QtCore.Qt.AlignmentFlag.AlignCenter),
                    (guard_text, None, guard_lvl, QtCore.Qt.AlignmentFlag.AlignCenter),
                ]
                for col_idx, (text, sort_key, badge_level, align) in enumerate(cells):
                    item = _NumericSortItem(text, sort_key)
                    item.setTextAlignment(int(align | QtCore.Qt.AlignmentFlag.AlignVCenter))
                    if col_idx == 0:
                        item.setData(QtCore.Qt.ItemDataRole.UserRole, fid)
                        item.setToolTip(f"Firing ID: {fid}")
                    if badge_level in {"error", "warning", "ready", "active"}:
                        self._tint_cell(item, badge_level)
                    self.table.setItem(row_idx, col_idx, item)
            self.table.resizeColumnsToContents()
            # Keep sensible minimum/maximum widths so all 10 columns stay readable
            min_widths = (132, 78, 88, 76, 112, 56, 54, 72, 72, 98)
            for col_idx, min_w in enumerate(min_widths):
                if self.table.columnWidth(col_idx) < min_w:
                    self.table.setColumnWidth(col_idx, min_w)
        finally:
            self.table.blockSignals(False)

    @staticmethod
    def _tint_cell(item: QtWidgets.QTableWidgetItem, level: str) -> None:
        palette = {
            "ready": (QtGui.QColor("#14532D"), QtGui.QColor(220, 252, 231, 140)),
            "warning": (QtGui.QColor("#7C2D12"), QtGui.QColor(255, 237, 213, 175)),
            "error": (QtGui.QColor("#7F1D1D"), QtGui.QColor(254, 226, 226, 185)),
            "active": (QtGui.QColor("#713F12"), QtGui.QColor(254, 249, 195, 170)),
        }
        fg, bg = palette[level]
        item.setForeground(QtGui.QBrush(fg))
        item.setBackground(QtGui.QBrush(bg))
        font = item.font()
        font.setWeight(QtGui.QFont.Weight.DemiBold)
        item.setFont(font)

    def _on_date_range_toggled(self, enabled: bool) -> None:
        self.start_date_edit.setEnabled(enabled)
        self.end_date_edit.setEnabled(enabled)
        self._on_filter_changed()

    def _on_filter_changed(self) -> None:
        self._page_limit = self.DEFAULT_PAGE_SIZE
        self.refresh()

    def _clear_filters(self) -> None:
        widgets = (
            self.chk_date_range,
            self.source_combo,
            self.coil_combo,
            self.outcome_combo,
            self.guard_combo,
            self.specimen_edit,
            self.chk_loopback_only,
        )
        for widget in widgets:
            widget.blockSignals(True)
        try:
            self.chk_date_range.setChecked(False)
            self.start_date_edit.setEnabled(False)
            self.end_date_edit.setEnabled(False)
            self.source_combo.setCurrentIndex(0)
            self.coil_combo.setCurrentIndex(0)
            self.outcome_combo.setCurrentIndex(0)
            self.guard_combo.setCurrentIndex(0)
            self.specimen_edit.clear()
            self.chk_loopback_only.setChecked(False)
        finally:
            for widget in widgets:
                widget.blockSignals(False)
        self._page_limit = self.DEFAULT_PAGE_SIZE
        self.refresh()

    def _load_more(self) -> None:
        self._page_limit += self.DEFAULT_PAGE_SIZE
        self.refresh()

    # ------------------------------------------------------------------
    # Selection, Lazy Loading & Details Panel
    # ------------------------------------------------------------------

    def _on_selection_changed(self) -> None:
        ids = self.selected_firing_ids()
        self.btn_export_csv.setEnabled(len(ids) >= 1)
        self.btn_full_res.setEnabled(len(ids) >= 1)
        if not ids:
            self.table_summary.setText(f"{len(self._records)} firings · none selected")
            self._clear_details()
            self._generations["trace"] += 1
            self._current_traces = []
            self._current_waveforms = []
            self._drive_readout_times = np.empty(0)
            self._replot_waveforms()
            self._update_trend_selection_highlights([])
            return

        self.table_summary.setText(
            f"{len(self._records)} firings · {len(ids)} selected"
            + (" (overlaying)" if len(ids) > 1 else " · Ctrl/Shift-click to overlay")
        )
        primary = self._records_by_id.get(ids[0])
        if primary is not None:
            self._update_details(primary, total_selected=len(ids))
        self._update_trend_selection_highlights(ids)
        self._request_traces(ids, full_resolution=False)

    def _request_traces(self, firing_ids: Sequence[str], *, full_resolution: bool) -> None:
        ids = list(firing_ids)
        cache = self._full_cache if full_resolution else self._preview_cache
        prepared = {fid: cache[fid] for fid in ids if fid in cache}
        if len(prepared) == len(ids):
            self._generations["trace"] += 1
            traces = [prepared[fid] for fid in ids]
            self._apply_trace_result({"traces": traces, "full": full_resolution})
            return

        _set_chip(
            self.wave_mode_chip,
            "Decompressing full…" if full_resolution else "Loading preview…",
            "active",
            prefix="TRACE",
        )

        def _load() -> dict[str, Any]:
            traces = []
            for fid in ids:
                if fid in prepared:
                    traces.append(prepared[fid])
                    continue
                trace = self._history.load_waveform(fid) if full_resolution else self._history.load_preview(fid)
                times = np.asarray(trace.time_s, dtype=float) * 1000
                values = trace.field_mT if trace.field_mT is not None else trace.monitor_v
                traces.append((trace, DenseSeries(times, values)))
            return {"traces": traces, "full": full_resolution}

        self._submit("trace", _load)

    def _apply_trace_result(self, payload: dict[str, Any]) -> None:
        prepared: list[tuple[FiringTrace, DenseSeries]] = payload["traces"]
        traces = [trace for trace, _ in prepared]
        full = bool(payload["full"])
        cache = self._full_cache if full else self._preview_cache
        max_items = self.MAX_FULL_CACHE if full else self.MAX_PREVIEW_CACHE
        for trace, waveform in prepared:
            fid = trace.metadata.get("id")
            if isinstance(fid, str):
                cache[fid] = trace, waveform
                cache.move_to_end(fid)
                while len(cache) > max_items:
                    cache.popitem(last=False)
        self._current_traces = traces
        self._current_waveforms = [waveform for _, waveform in prepared]
        self._drive_readout_times = np.asarray(traces[0].drive_envelope_time_s if traces else [], dtype=float)
        self._current_full_res = full
        if not traces:
            _set_chip(self.wave_mode_chip, "Empty", "neutral", prefix="TRACE")
        elif full:
            pts = sum(len(t.time_s) for t in traces)
            _set_chip(self.wave_mode_chip, f"Full ({pts:,} pts)", "ready", prefix="TRACE")
        else:
            has_wave = any(len(t.time_s) > 0 for t in traces)
            _set_chip(
                self.wave_mode_chip,
                "Down-sampled preview" if has_wave else "Peak-only (no waveform)",
                "ready" if has_wave else "unavailable",
                prefix="TRACE",
            )
        self._replot_waveforms()
        self.traces_loaded.emit(len(traces))

    def _clear_details(self) -> None:
        self.detail_id_lbl.setText("No firing selected")
        for chip in (self.detail_outcome_chip, self.detail_guard_chip, self.detail_chain_chip, self.detail_diag_chip):
            chip.hide()
        self.alert_box.setProperty("level", "ok")
        self._repolish(self.alert_box)
        self.alert_text.setText("Select a firing to inspect ramp parameters, calibration, and guard events.")
        for grp in (self._ramp_fields, self._prov_fields):
            for lbl in grp.values():
                lbl.setText("—")

    def _update_details(self, rec: dict[str, Any], *, total_selected: int = 1) -> None:
        fid = str(rec.get("id") or "—")
        extra = f" (+{total_selected - 1} overlaid)" if total_selected > 1 else ""
        self.detail_id_lbl.setText(f"{fid[:20]}…{extra}" if len(fid) > 22 else f"{fid}{extra}")
        self.detail_id_lbl.setToolTip(f"Full firing ID: {fid}")

        out_text, out_lvl = _outcome_badge(rec)
        guard_text, guard_lvl = _guard_badge(rec)
        clip_text, clip_lvl = _clipping_badge(rec)
        is_lb = _is_loopback(rec)

        _set_chip(self.detail_outcome_chip, out_text, out_lvl, prefix="OUTCOME")
        _set_chip(self.detail_guard_chip, guard_text, guard_lvl, prefix="GUARD")
        _set_chip(
            self.detail_chain_chip,
            "ADwin loopback" if is_lb else f"{rec.get('coil', 'coil')}",
            "active" if is_lb else "neutral",
            prefix="CHAIN",
        )
        _set_chip(self.detail_diag_chip, clip_text, clip_lvl, prefix="ADC")
        for chip in (self.detail_outcome_chip, self.detail_guard_chip, self.detail_chain_chip, self.detail_diag_chip):
            chip.show()

        # Warnings & Guard Events
        warnings = _firing_warnings(rec)
        if warnings:
            has_err = any(sev == "error" for sev, _ in warnings)
            self.alert_box.setProperty("level", "error" if has_err else "warning")
            self.alert_text.setText("\n".join(f"• {msg}" for _, msg in warnings))
        else:
            self.alert_box.setProperty("level", "ok")
            self.alert_text.setText("OK — No guard trips, clipping, or capture warnings recorded.")
        self._repolish(self.alert_box)

        # Ramp & readback fields
        ramp = rec.get("ramp") or {}
        freq = ramp.get("sine_freq_hz")
        self._ramp_fields["freq"].setText(f"{freq:.3f} Hz" if isinstance(freq, (int, float)) else "—")

        dt = rec.get("timestep_s")
        io_rate = ramp.get("io_rate_hz")
        if isinstance(dt, (int, float)) and dt > 0:
            rate_khz = (1.0 / dt) / 1000.0
            self._ramp_fields["io_rate"].setText(f"{rate_khz:.2f} kHz ({dt * 1e6:.1f} µs)")
        elif isinstance(io_rate, (int, float)):
            self._ramp_fields["io_rate"].setText(f"{io_rate / 1000.0:.2f} kHz")
        else:
            self._ramp_fields["io_rate"].setText("—")

        mode = ramp.get("ramp_mode")
        hold = ramp.get("hold_ms")
        dur = ramp.get("duration_s")
        hold_str = f"{hold} ms" if hold is not None else (f"{dur * 1000:.0f} ms" if isinstance(dur, (int, float)) else "—")
        self._ramp_fields["ramp_mode"].setText(f"Mode {mode} · {hold_str}" if mode is not None else hold_str)

        up_s = ramp.get("slope_up", ramp.get("ramp_up_slope_vps"))
        dn_s = ramp.get("slope_down", ramp.get("ramp_down_slope_vps"))
        if isinstance(up_s, (int, float)) and isinstance(dn_s, (int, float)):
            self._ramp_fields["slopes"].setText(f"{up_s:g} / {dn_s:g} V/s")
        else:
            self._ramp_fields["slopes"].setText("—")

        peak_parts = []
        if rec.get("commanded_peak_mT") is not None:
            peak_parts.append(f"Cmd {rec['commanded_peak_mT']:.2f}")
        if rec.get("estimated_peak_mT") is not None:
            peak_parts.append(f"Est {rec['estimated_peak_mT']:.2f}")
        if rec.get("gaussmeter_peak_mT") is not None:
            peak_parts.append(f"908A {abs(rec['gaussmeter_peak_mT']):.2f}")
        self._ramp_fields["peaks_mt"].setText(" · ".join(peak_parts) + " mT" if peak_parts else "Uncalibrated")

        v_parts = []
        if rec.get("measured_peak_v") is not None:
            v_parts.append(f"ADC {rec['measured_peak_v']:.3f} V")
        if rec.get("drive_peak_v") is not None:
            v_parts.append(f"DAC {rec['drive_peak_v']:.3f} V")
        if rec.get("readback_drive_ratio") is not None:
            v_parts.append(f"({rec['readback_drive_ratio']:.3f} V/V)")
        self._ramp_fields["peaks_v"].setText(" ".join(v_parts) if v_parts else "—")

        diag = rec.get("readback_diagnostics") or {}
        thd_str = _format_thd(rec)
        harmonics = diag.get("harmonics") or []
        if len(harmonics) >= 3 and harmonics[0].get("amplitude_v"):
            h3 = harmonics[2]["amplitude_v"] / harmonics[0]["amplitude_v"] * 100.0
            self._ramp_fields["diag"].setText(f"THD {thd_str} · H3 {h3:.2f}%")
        else:
            self._ramp_fields["diag"].setText(f"THD {thd_str}")

        adc_n = rec.get("sample_count", 0) or 0
        dac_n = rec.get("drive_sample_count", 0) or 0
        self._ramp_fields["samples"].setText(f"ADC {adc_n:,} · DAC {dac_n:,} ({rec.get('readback', '—')})")

        # Provenance & guard settings
        cal = rec.get("calibration")
        if isinstance(cal, dict):
            cal_id = str(cal.get("id") or "—")
            self._prov_fields["cal_id"].setText(f"{cal_id[:14]}…" if len(cal_id) > 16 else cal_id)
            self._prov_fields["cal_id"].setToolTip(cal_id)
            self._prov_fields["cal_src"].setText(str(cal.get("source") or "—"))
        else:
            self._prov_fields["cal_id"].setText("None")
            self._prov_fields["cal_id"].setToolTip("")
            self._prov_fields["cal_src"].setText("Uncalibrated")

        fw = rec.get("firmware_version") or "unknown"
        proc = Path(str(rec.get("process_file") or "")).name or "—"
        self._prov_fields["firmware"].setText(f"{fw} ({proc})")

        board = rec.get("board", "—")
        dac_ch = rec.get("ramp_dac_chan", "—")
        adc_ch = rec.get("monitor_adc_chan", "—")
        self._prov_fields["wiring"].setText(f"Board {board} · DAC{dac_ch} / ADC{adc_ch}")

        guard_ev = rec.get("guard") or {}
        if isinstance(guard_ev, dict) and guard_ev:
            cap = guard_ev.get("drive_cap_v")
            tol = guard_ev.get("tolerance")
            parts = []
            if isinstance(cap, (int, float)):
                parts.append(f"Cap {cap:.2f} V")
            if isinstance(tol, (int, float)):
                parts.append(f"±{tol * 100:.0f}%")
            elif guard_ev.get("ratio_drift_tolerance"):
                parts.append(f"Drift ±{guard_ev['ratio_drift_tolerance'] * 100:.0f}%")
            self._prov_fields["guard_cfg"].setText(" · ".join(parts) or "—")
        else:
            self._prov_fields["guard_cfg"].setText("—")

        spec = rec.get("specimen") or "—"
        op = rec.get("operation") or rec.get("source") or "—"
        sim = " [SIM]" if rec.get("simulated") else ""
        self._prov_fields["specimen"].setText(f"{spec} · {op}{sim}")

    @staticmethod
    def _repolish(widget: QtWidgets.QWidget) -> None:
        style = widget.style()
        style.unpolish(widget)
        style.polish(widget)
        widget.update()

    # ------------------------------------------------------------------
    # Main Waveform Plot
    # ------------------------------------------------------------------

    def _clear_wave_plot(self) -> None:
        self._dense_wave.clear()
        with warnings.catch_warnings():
            warnings.filterwarnings("ignore", message="Failed to disconnect", category=RuntimeWarning)
            plot_item = self.wave_plot.getPlotItem()
            for item in list(plot_item.items):
                if item not in (self._vline, self._hline):
                    self.wave_plot.removeItem(item)
            for item in self._drive_vb_items:
                self._drive_vb.removeItem(item)
            self._drive_vb_items.clear()
            self._wave_legend.clear()

    def _replot_waveforms(self) -> None:
        self._clear_wave_plot()
        traces = self._current_traces
        if not traces:
            self._current_y_unit = "mT"
            self.wave_plot.setLabel("left", "Field", units="mT", color="#4E3E39", **{"font-size": "11px"})
            _set_chip(self.wave_unit_chip, "Field (mT)", "neutral", prefix="UNITS")
            self.crosshair_readout.setText("Select one or more firings to plot saved waveforms.")
            return

        any_mt = any(t.field_mT is not None for t in traces)
        use_mt = any_mt
        self._current_y_unit = "mT" if use_mt else "V"
        if use_mt:
            self.wave_plot.setLabel("left", "Field", units="mT", color="#4E3E39", **{"font-size": "11px"})
            mixed = any(t.field_mT is None for t in traces)
            _set_chip(
                self.wave_unit_chip,
                "Field (mT) · uncalibrated skipped" if mixed else "Field (mT)",
                "warning" if mixed else "ready",
                prefix="UNITS",
            )
        else:
            self.wave_plot.setLabel("left", "Monitor", units="V", color="#4E3E39", **{"font-size": "11px"})
            _set_chip(self.wave_unit_chip, "Monitor (V) · no mT cal", "warning", prefix="UNITS")

        show_env = self.chk_show_envelope.isChecked()
        show_peaks = self.chk_show_peaks.isChecked()
        max_abs_y = 0.0
        max_drive_v = 0.0
        plotted_any_drive = False
        visible_waveforms = []

        for idx, (trace, waveform) in enumerate(zip(traces, self._current_waveforms)):
            rec = trace.metadata
            color = _OVERLAY_COLORS[idx % len(_OVERLAY_COLORS)]
            coil_tag = "loopback" if _is_loopback(rec) else str(rec.get("coil") or "coil")
            label_base = f"{_short_timestamp(rec.get('utc'))} {coil_tag}"

            if len(waveform.times) and (not use_mt or trace.field_mT is not None):
                low, high = waveform.extrema(0, len(waveform.times))
                abs_peak = max(abs(waveform.values[low]), abs(waveform.values[high]))
                max_abs_y = max(max_abs_y, abs_peak)
                curve = waveform_curve(
                    self.wave_plot,
                    name=label_base,
                    pen=pg.mkPen(color),
                )
                visible_waveforms.append((curve, waveform))

                if show_peaks and np.isfinite(abs_peak):
                    marker_max = self._add_peak_markers(
                        trace, waveform, high, abs_peak, color, use_mt, is_primary=(idx == 0),
                    )
                    max_abs_y = max(max_abs_y, marker_max)

            # Smoothed commanded drive envelope on right ViewBox (Volts)
            if show_env and trace.drive_envelope_time_s and trace.drive_envelope_v:
                freq_hz = (rec.get("ramp") or {}).get("sine_freq_hz")
                env_ms, env_pos = _smooth_drive_envelope(trace.drive_envelope_time_s, trace.drive_envelope_v, freq_hz)
                env_neg = [-v for v in env_pos]
                max_drive_v = max(max_drive_v, max(env_pos, default=0.0))
                env_color = _GOLD_BORDER if len(traces) == 1 else color
                pen_pos = pg.mkPen(env_color, width=2.0, style=QtCore.Qt.PenStyle.DashLine)
                pen_neg = pg.mkPen(env_color, width=1.4, style=QtCore.Qt.PenStyle.DotLine)
                pos_item = pg.PlotDataItem(env_ms, env_pos, pen=pen_pos, antialias=True)
                neg_item = pg.PlotDataItem(env_ms, env_neg, pen=pen_neg, antialias=True)
                self._drive_vb.addItem(pos_item)
                self._drive_vb.addItem(neg_item)
                self._drive_vb_items.extend((pos_item, neg_item))
                env_name = "Drive env (±V)" if len(traces) == 1 else f"Drive env {idx + 1} (V)"
                self._wave_legend.addItem(pos_item, env_name)
                plotted_any_drive = True

        self._dense_wave.set_series(visible_waveforms)
        self.wave_plot.getPlotItem().getAxis("right").setVisible(plotted_any_drive)
        self._last_wave_bounds = (max_abs_y, max_drive_v if plotted_any_drive else 0.0, len(traces))
        self._reset_wave_zoom()
        self._sync_drive_viewbox()
        self._set_default_crosshair_summary()

    def _set_default_crosshair_summary(self) -> None:
        if not self._current_traces:
            self.crosshair_readout.setText("Move cursor over waveform for time, field, and drive envelope readout.")
            return
        rec = self._current_traces[0].metadata
        summary_parts = [
            f"Meas: {_format_measured_peak(rec)}",
            f"Cmd: {_format_commanded_peak(rec)}",
        ]
        if rec.get("readback_drive_ratio") is not None:
            summary_parts.append(f"Ratio: {rec['readback_drive_ratio']:.3f} V/V")
        self.crosshair_readout.setText("  ·  ".join(summary_parts) + "   (hover waveform for crosshair)")

    def _add_peak_markers(
        self,
        trace: FiringTrace,
        waveform: DenseSeries,
        pos_i: int,
        abs_peak: float,
        color: str,
        use_mt: bool,
        *,
        is_primary: bool,
    ) -> float:
        rec = trace.metadata
        # Anchor positive peak marker on positive half-cycle so it compares cleanly with commanded & 908A peaks
        times_ms = waveform.times
        peak_t = times_ms[pos_i]
        peak_y = waveform.values[pos_i]
        marker_max = abs_peak
        meas_scatter = pg.ScatterPlotItem(
            [peak_t],
            [peak_y],
            symbol="o",
            size=9,
            brush=pg.mkBrush(color),
            pen=pg.mkPen("#FFFFFF", width=1.6),
            name=f"Measured peak ({abs_peak:.2f} {self._current_y_unit})" if is_primary else None,
        )
        meas_scatter.setZValue(8)
        self.wave_plot.addItem(meas_scatter)

        # Commanded peak reference line
        cmd_val = rec.get("commanded_peak_mT") if use_mt else rec.get("programmed_drive_v", rec.get("drive_peak_v"))
        if isinstance(cmd_val, (int, float)) and math.isfinite(cmd_val) and cmd_val > 0:
            marker_max = max(marker_max, abs(cmd_val))
            t0, t1 = times_ms[0], times_ms[-1]
            cmd_line = self.wave_plot.plot(
                [t0, t1],
                [cmd_val, cmd_val],
                pen=pg.mkPen("#1D4ED8" if is_primary else color, width=1.5, style=QtCore.Qt.PenStyle.DashDotLine),
                name=f"Commanded peak ({cmd_val:.2f} {self._current_y_unit})" if is_primary else None,
            )
            cmd_line.setZValue(6)

        # Independent 908A Gaussmeter peak star marker placed near dwell midpoint (clear of legend)
        meter = rec.get("gaussmeter_peak_mT")
        if use_mt and isinstance(meter, (int, float)) and math.isfinite(meter):
            meter_abs = abs(meter)
            marker_max = max(marker_max, meter_abs)
            mid_t = times_ms[len(times_ms) // 2]
            meter_scatter = pg.ScatterPlotItem(
                [mid_t],
                [meter_abs],
                symbol="star",
                size=15,
                brush=pg.mkBrush(_GOLD),
                pen=pg.mkPen(_MAROON_DARK, width=1.5),
                name=f"908A peak ({meter_abs:.2f} mT)" if is_primary else None,
            )
            meter_scatter.setZValue(12)
            self.wave_plot.addItem(meter_scatter)

        return marker_max

    def _reset_wave_zoom(self) -> None:
        if self._dense_wave.series:
            self._dense_wave.fit()
        else:
            self.wave_plot.autoRange(padding=0.06)
        max_abs_y, max_drive_v, overlay_count = self._last_wave_bounds
        bottom_scale = 1.14
        top_scale = 1.84 if overlay_count > 1 else 1.56
        if max_abs_y > 0:
            # Use identical bottom/top scale factors on both Y axes so 0 mT aligns
            # pixel-for-pixel with 0 V while keeping the top legend clear of peaks.
            self.wave_plot.setYRange(-max_abs_y * bottom_scale, max_abs_y * top_scale, padding=0.0)
        if max_drive_v > 0:
            self._drive_vb.setYRange(-max_drive_v * bottom_scale, max_drive_v * top_scale, padding=0.0)

    def _on_wave_mouse_moved(self, event) -> None:
        scene_pos = event[0]
        vb = self.wave_plot.getPlotItem().vb
        if not vb.sceneBoundingRect().contains(scene_pos):
            self._vline.hide()
            self._hline.hide()
            return
        pt = vb.mapSceneToView(scene_pos)
        self._vline.setPos(pt.x())
        self._hline.setPos(pt.y())
        self._vline.show()
        self._hline.show()
        self.update_crosshair_readout(pt.x(), pt.y())

    def update_crosshair_readout(self, time_ms: float, y_val: float) -> str:
        """Update and return the crosshair readout string for a waveform coordinate."""
        parts = [f"t = {time_ms:.2f} ms", f"{'Field' if self._current_y_unit == 'mT' else 'Monitor'} = {y_val:+.3f} {self._current_y_unit}"]
        if self._current_traces:
            primary = self._current_traces[0]
            if primary.drive_envelope_time_s and primary.drive_envelope_v:
                nearest = nearest_sample(self._drive_readout_times, time_ms / 1000.0)
                parts.append(f"Drive env = {primary.drive_envelope_v[nearest]:.3f} V")
        text = "  ·  ".join(parts)
        self.crosshair_readout.setText(text)
        return text

    # ------------------------------------------------------------------
    # Second Plot: Transfer Ratio & Peak Tracking over Time per Coil
    # ------------------------------------------------------------------

    def _update_trend_plots(self) -> None:
        with warnings.catch_warnings():
            warnings.filterwarnings("ignore", message="Failed to disconnect", category=RuntimeWarning)
            self.ratio_plot.clear()
            self._ratio_legend.clear()
            self.peak_plot.clear()
            self._peak_legend.clear()

        # Sort chronologically for clean trend lines
        ordered = sorted(
            (r for r in self._records if _parse_utc(r.get("utc")) is not None),
            key=lambda r: _parse_utc(r.get("utc")) or datetime.min.replace(tzinfo=timezone.utc),
        )
        if not ordered:
            self._ratio_legend.hide()
            self._peak_legend.hide()
            return

        ratio_series: dict[str, tuple[list[float], list[float]]] = {
            "axial": ([], []),
            "transverse": ([], []),
            "loopback": ([], []),
        }
        peak_meas: dict[str, tuple[list[float], list[float]]] = {"axial": ([], []), "transverse": ([], [])}
        peak_cmd: dict[str, tuple[list[float], list[float]]] = {"axial": ([], []), "transverse": ([], [])}
        meter_pts: tuple[list[float], list[float]] = ([], [])

        for rec in ordered:
            dt = _parse_utc(rec.get("utc"))
            if dt is None:
                continue
            ts = dt.timestamp()
            ratio = rec.get("readback_drive_ratio")
            is_lb = _is_loopback(rec)
            coil = str(rec.get("coil") or "").lower()

            if isinstance(ratio, (int, float)) and math.isfinite(ratio):
                bucket = "loopback" if is_lb else (coil if coil in ("axial", "transverse") else None)
                if bucket is not None:
                    ratio_series[bucket][0].append(ts)
                    ratio_series[bucket][1].append(ratio)

            if coil in ("axial", "transverse"):
                est = rec.get("estimated_peak_mT")
                if isinstance(est, (int, float)) and math.isfinite(est):
                    peak_meas[coil][0].append(ts)
                    peak_meas[coil][1].append(est)
                cmd = rec.get("commanded_peak_mT")
                if isinstance(cmd, (int, float)) and math.isfinite(cmd):
                    peak_cmd[coil][0].append(ts)
                    peak_cmd[coil][1].append(cmd)

            meter = rec.get("gaussmeter_peak_mT")
            if isinstance(meter, (int, float)) and math.isfinite(meter):
                meter_pts[0].append(ts)
                meter_pts[1].append(abs(meter))

        # Plot 2A: Transfer ratio (readback/drive) per coil + ADwin loopback
        ratio_specs = (
            ("axial", "Axial coil", _MAROON, "o", QtCore.Qt.PenStyle.SolidLine, 8),
            ("transverse", "Transverse coil", "#0F766E", "s", QtCore.Qt.PenStyle.SolidLine, 8),
            ("loopback", "ADwin loopback", "#D97706", "t", QtCore.Qt.PenStyle.DashLine, 10),
        )
        all_r_y: list[float] = []
        for key, name, color, sym, line_style, sym_size in ratio_specs:
            xs, ys = ratio_series[key]
            if not xs:
                continue
            all_r_y.extend(ys)
            self.ratio_plot.plot(
                xs,
                ys,
                name=name,
                pen=pg.mkPen(color, width=1.8, style=line_style),
                symbol=sym,
                symbolSize=sym_size,
                symbolBrush=pg.mkBrush(color),
                symbolPen=pg.mkPen("#FFFFFF", width=1.0),
                antialias=True,
            )
        self._ratio_legend.setVisible(bool(all_r_y))

        # Plot 2B: Measured vs Commanded peak per coil + 908A Gaussmeter peaks
        coil_peak_specs = (
            ("axial", "Axial", _MAROON, "o"),
            ("transverse", "Transverse", "#0F766E", "s"),
        )
        all_p_y: list[float] = []
        for key, label, color, sym in coil_peak_specs:
            cx, cy = peak_cmd[key]
            if cx:
                all_p_y.extend(cy)
                self.peak_plot.plot(
                    cx,
                    cy,
                    name=f"{label} cmd",
                    pen=pg.mkPen(color, width=1.4, style=QtCore.Qt.PenStyle.DashLine),
                    symbol=sym,
                    symbolSize=7,
                    symbolBrush=pg.mkBrush("#FFFAF4"),
                    symbolPen=pg.mkPen(color, width=1.5),
                    antialias=True,
                )
            mx, my = peak_meas[key]
            if mx:
                all_p_y.extend(my)
                self.peak_plot.plot(
                    mx,
                    my,
                    name=f"{label} est",
                    pen=pg.mkPen(color, width=1.8),
                    symbol=sym,
                    symbolSize=8,
                    symbolBrush=pg.mkBrush(color),
                    symbolPen=pg.mkPen("#FFFFFF", width=1.0),
                    antialias=True,
                )

        if meter_pts[0]:
            all_p_y.extend(meter_pts[1])
            self.peak_plot.plot(
                meter_pts[0],
                meter_pts[1],
                name="908A peak",
                pen=None,
                symbol="star",
                symbolSize=14,
                symbolBrush=pg.mkBrush(_GOLD),
                symbolPen=pg.mkPen(_MAROON_DARK, width=1.3),
            )

        self._peak_legend.setVisible(bool(all_p_y))
        if not all_p_y:
            note = pg.TextItem(
                "No calibrated mT peak data in current filter (transfer ratio plotted above)",
                color=_MUTED,
                anchor=(0.5, 0.5),
            )
            ts_list = [dt.timestamp() for r in ordered if (dt := _parse_utc(r.get("utc"))) is not None]
            mid_x = (min(ts_list) + max(ts_list)) / 2.0 if ts_list else 0.0
            note.setPos(mid_x, 0.5)
            self.peak_plot.addItem(note)
            self.peak_plot.setYRange(0.0, 1.0, padding=0.0)

        self._ratio_sel_scatter = pg.ScatterPlotItem(
            size=14, brush=pg.mkBrush(0, 0, 0, 0), pen=pg.mkPen(_MAROON, width=2.2), symbol="o"
        )
        self._peak_sel_scatter = pg.ScatterPlotItem(
            size=14, brush=pg.mkBrush(0, 0, 0, 0), pen=pg.mkPen(_MAROON, width=2.2), symbol="o"
        )
        self.ratio_plot.addItem(self._ratio_sel_scatter)
        self.peak_plot.addItem(self._peak_sel_scatter)

        self.ratio_plot.autoRange(padding=0.10)
        if all_r_y:
            r_min, r_max = min(all_r_y), max(all_r_y)
            span = max(0.2, r_max - r_min)
            # Leave clear headroom at top for the horizontal legend bar
            self.ratio_plot.setYRange(max(0.0, r_min - 0.14 * span), r_max + 0.36 * span, padding=0.0)
        if all_p_y:
            self.peak_plot.autoRange(padding=0.10)
            p_min, p_max = min(all_p_y), max(all_p_y)
            span = max(2.0, p_max - p_min)
            self.peak_plot.setYRange(max(0.0, p_min - 0.14 * span), p_max + 0.42 * span, padding=0.0)

    def _update_trend_selection_highlights(self, firing_ids: Sequence[str]) -> None:
        if not hasattr(self, "_ratio_sel_scatter"):
            return
        r_xs, r_ys, p_xs, p_ys = [], [], [], []
        for fid in firing_ids:
            rec = self._records_by_id.get(fid)
            if not rec:
                continue
            dt = _parse_utc(rec.get("utc"))
            if dt is None:
                continue
            ts = dt.timestamp()
            ratio = rec.get("readback_drive_ratio")
            if isinstance(ratio, (int, float)) and math.isfinite(ratio):
                r_xs.append(ts)
                r_ys.append(ratio)
            est = rec.get("estimated_peak_mT")
            if isinstance(est, (int, float)) and math.isfinite(est):
                p_xs.append(ts)
                p_ys.append(est)
        self._ratio_sel_scatter.setData(r_xs, r_ys)
        self._peak_sel_scatter.setData(p_xs, p_ys)

    # ------------------------------------------------------------------
    # Export CSV & Auto-refresh
    # ------------------------------------------------------------------

    def _on_export_clicked(self) -> None:
        ids = self.selected_firing_ids()
        if not ids:
            return
        firing_id = ids[0]
        suggested = f"af-firing-{firing_id}.csv"
        target, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, "Export Firing CSV", suggested, "CSV files (*.csv);;All files (*)"
        )
        if not target:
            return
        self.export_firing_csv(firing_id, target, overwrite=True)

    def _on_auto_refresh_toggled(self, enabled: bool) -> None:
        if enabled:
            self._sync_fs_watcher()
            self._poll_timer.start()
        else:
            self._poll_timer.stop()
            self._debounce_timer.stop()

    def _sync_fs_watcher(self) -> None:
        root = self._history.root
        if not root.is_dir():
            return
        desired_dirs = {str(root)}
        existing_dirs = set(self._watcher.directories())
        to_remove_dirs = list(existing_dirs - desired_dirs)
        if to_remove_dirs:
            self._watcher.removePaths(to_remove_dirs)
        to_add_dirs = list(desired_dirs - existing_dirs)
        if to_add_dirs:
            self._watcher.addPaths(to_add_dirs)

        desired_files: set[str] = set()
        try:
            for entry in root.iterdir():
                if ".afh.sqlite3" in entry.name and entry.is_file():
                    desired_files.add(str(entry))
        except OSError:
            pass
        existing_files = set(self._watcher.files())
        to_remove_files = list(existing_files - desired_files)
        if to_remove_files:
            self._watcher.removePaths(to_remove_files)
        to_add_files = list(desired_files - existing_files)
        if to_add_files:
            self._watcher.addPaths(to_add_files)

    def _on_fs_activity(self, _path: str) -> None:
        if self.chk_auto_refresh.isChecked() and not self._shutting_down:
            self._debounce_timer.start()

    def _check_and_refresh_if_changed(self) -> None:
        if not self.chk_auto_refresh.isChecked() or self._shutting_down:
            return
        fp = _directory_fingerprint(self._history.root)
        if fp != self._last_fingerprint:
            self.refresh()
