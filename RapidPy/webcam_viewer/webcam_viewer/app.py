"""
app.py — WebcamWidget and WebcamWindow for RAPID v4 XY-stage monitoring.

USB capture and network playback use the bundled Qt Multimedia backend.

Usage:
  from webcam_viewer.app import main
  main()
"""
from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path
from typing import Optional

from PySide6 import QtCore, QtGui, QtMultimedia, QtWidgets


def _bootstrap_common_imports() -> None:
    root = Path(__file__).resolve().parents[2]
    if (root / "rapidpy_common").is_dir() and str(root) not in sys.path:
        sys.path.insert(0, str(root))


_bootstrap_common_imports()
from rapidpy_common.safety_ui import ask_close_unverified

from rapidpy_common.glass import (  # noqa: E402
    GLASS,
    apply_glass_shadow,
    apply_glassmorphism_theme,
    install_glass_shell,
)
from rapidpy_common.resources import asset_directory  # noqa: E402
from rapidpy_common.ui import (  # noqa: E402
    apply_window_bounds_guard,
    load_app_icon,
    set_app_icon,
    workspace_window_size,
)
from rapidpy_common.widgets import ContentComboBox  # noqa: E402

_ICON_NAME = "webcam_viewer_icon.png"

_STATUS_PREFIXES: dict[str, str] = {
    "neutral": "STATUS",
    "ready": "READY",
    "active": "ACTIVE",
    "warning": "WARNING",
    "error": "ERROR",
    "unavailable": "UNAVAILABLE",
    "simulated": "SIMULATED",
}


def _assets_dir() -> Path:
    return asset_directory(
        "webcam_viewer_assets",
        Path(__file__).resolve().parent.parent / "assets",
    )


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
    show_prefix: bool = True,
) -> None:
    """Apply a stylesheet-driven semantic status state with an explicit text prefix."""
    normalized = str(level).strip().lower()
    if normalized not in _STATUS_PREFIXES:
        normalized = "neutral"
    prefix = _STATUS_PREFIXES[normalized]
    message = (str(text).strip() or "No status available") if show_prefix else str(text)
    upper = message.upper()
    visible = (
        message
        if (not show_prefix or upper.startswith(f"{prefix} —") or upper.startswith(f"{prefix}:"))
        else f"{prefix} — {message}"
    )
    label.setProperty("status", normalized)
    label.setText(visible)
    if accessible_name:
        label.setAccessibleName(accessible_name)
    label.setAccessibleDescription(f"{prefix.title()} state. {message}")
    _repolish(label)


def _classify_status(ok: bool, msg: str, *, connecting: bool = False) -> str:
    """Map a webcam status string to a shared RAPID semantic status level."""
    if ok:
        return "ready"
    if connecting:
        return "active"
    lower = msg.strip().lower()
    if any(token in lower for token in ("could not", "failed", "error")):
        return "error"
    if lower in {"disconnected", "no signal"}:
        return "unavailable"
    if any(
        token in lower
        for token in (
            "no video",
            "usb camera disconnected",
            "stopped",
            "ended",
            "enter a valid",
            "select a usb",
        )
    ):
        return "warning"
    return "unavailable"


WEBCAM_WIDGET_QSS = f"""
QWidget#webcamWidget {{
    background: transparent;
    color: {GLASS.ink};
}}
QWidget#webcamWidget QScrollArea#panelScroll,
QWidget#webcamWidget QScrollArea#panelScroll > QWidget,
QWidget#webcamWidget QScrollArea#panelScroll > QWidget > QWidget {{
    background: transparent;
    border: none;
}}
QWidget#webcamWidget QSplitter::handle {{
    background: transparent;
}}
QWidget#webcamWidget QSplitter::handle:hover {{
    background: rgba(122, 2, 25, 0.16);
    border-radius: 3px;
}}
QWidget#webcamWidget QFrame#card {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 255, 255, 0.90), stop:1 rgba(255, 251, 249, 0.76));
    border: 1px solid rgba(255, 255, 255, 0.96);
    border-bottom-color: rgba(122, 2, 25, 0.16);
    border-radius: 15px;
}}
QWidget#webcamWidget QFrame#liveHeroCard {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 255, 255, 0.94), stop:1 rgba(255, 249, 246, 0.82));
    border: 1px solid rgba(122, 2, 25, 0.22);
    border-left: 4px solid {GLASS.maroon};
    border-top-left-radius: 6px;
    border-bottom-left-radius: 6px;
    border-top-right-radius: 15px;
    border-bottom-right-radius: 15px;
}}
QWidget#webcamWidget QFrame#viewportFrame {{
    background: #141013;
    border: 1px solid rgba(122, 2, 25, 0.34);
    border-radius: 12px;
}}
QWidget#webcamWidget QLabel {{
    background: transparent;
    color: {GLASS.ink};
}}
QWidget#webcamWidget QLabel#videoSurface {{
    background: transparent;
    border: none;
    border-radius: 10px;
}}
QWidget#webcamWidget QLabel#cardTitle {{
    color: {GLASS.maroon_dark};
    font-size: 13.5px;
    font-weight: 760;
}}
QWidget#webcamWidget QLabel#sectionEyebrow {{
    color: {GLASS.maroon};
    font-size: 9.5px;
    font-weight: 760;
    letter-spacing: 0.7px;
}}
QWidget#webcamWidget QLabel#fieldLabel {{
    color: #3d3033;
    font-size: 11px;
    font-weight: 640;
}}
QWidget#webcamWidget QLabel#hint {{
    color: {GLASS.muted};
    font-size: 10.5px;
}}
QWidget#webcamWidget QLabel#metaPill {{
    background: rgba(122, 2, 25, 0.08);
    border: 1px solid rgba(122, 2, 25, 0.18);
    border-radius: 8px;
    padding: 2px 8px;
    color: {GLASS.maroon_dark};
    font-size: 10px;
    font-weight: 700;
}}
QWidget#webcamWidget QLabel#heroPill {{
    background: rgba(255, 255, 255, 0.86);
    border: 1px solid rgba(122, 2, 25, 0.18);
    border-radius: 8px;
    padding: 3px 9px;
    color: #3f3235;
    font-size: 10.5px;
    font-weight: 650;
}}
QWidget#webcamWidget QLabel#heroPill[live="true"] {{
    background: rgba(220, 252, 231, 0.90);
    border-color: rgba(21, 128, 61, 0.42);
    color: #14532d;
}}
QWidget#webcamWidget QLabel#heroPill[live="false"] {{
    background: rgba(254, 226, 226, 0.78);
    border-color: rgba(185, 28, 28, 0.34);
    color: #7f1d1d;
}}
QWidget#webcamWidget QLabel#noteText {{
    color: #554649;
    font-size: 10.5px;
}}
QWidget#webcamWidget QLabel#unitBadge {{
    background: rgba(253, 181, 21, 0.22);
    border: 1px solid rgba(180, 120, 10, 0.32);
    border-radius: 8px;
    padding: 4px 9px;
    color: #5c3d0b;
    font-size: 11px;
    font-weight: 700;
}}
QWidget#webcamWidget QLabel#pathReadout {{
    background: rgba(255, 255, 255, 0.82);
    border: 1px solid rgba(122, 2, 25, 0.16);
    border-radius: 9px;
    padding: 6px 8px;
    color: #4b3d40;
    font-family: Consolas, "Cascadia Mono", monospace;
    font-size: 10.5px;
}}
QWidget#webcamWidget QLabel#statusChip {{
    background: rgba(255, 255, 255, 0.88);
    border: 1px solid rgba(73, 59, 62, 0.24);
    border-radius: 9px;
    padding: 5px 10px;
    color: #3f3235;
    font-size: 11px;
    font-weight: 700;
}}
QWidget#webcamWidget QLabel#statusChip[status="ready"] {{
    color: #14532d;
    background: rgba(220, 252, 231, 0.92);
    border-color: rgba(21, 128, 61, 0.44);
}}
QWidget#webcamWidget QLabel#statusChip[status="active"] {{
    color: #713f12;
    background: rgba(254, 249, 195, 0.94);
    border-color: rgba(202, 138, 4, 0.48);
}}
QWidget#webcamWidget QLabel#statusChip[status="warning"] {{
    color: #7c2d12;
    background: rgba(255, 237, 213, 0.94);
    border-color: rgba(180, 83, 9, 0.48);
}}
QWidget#webcamWidget QLabel#statusChip[status="error"],
QWidget#webcamWidget QLabel#statusChip[status="unavailable"] {{
    color: #7f1d1d;
    background: rgba(254, 226, 226, 0.92);
    border-color: rgba(185, 28, 28, 0.48);
}}
QWidget#webcamWidget QLabel#statusChip[status="simulated"] {{
    color: #4c1d95;
    background: rgba(237, 233, 254, 0.92);
    border-color: rgba(109, 40, 217, 0.48);
}}
QWidget#webcamWidget QLabel#statusDetail {{
    color: #4b3d40;
    font-size: 11px;
    font-weight: 560;
}}
QWidget#webcamWidget QFrame#metricTile {{
    background: rgba(255, 255, 255, 0.78);
    border: 1px solid rgba(122, 2, 25, 0.14);
    border-left: 3px solid {GLASS.maroon};
    border-top-left-radius: 4px;
    border-bottom-left-radius: 4px;
    border-top-right-radius: 9px;
    border-bottom-right-radius: 9px;
}}
QWidget#webcamWidget QLabel#metricKey {{
    color: {GLASS.muted};
    font-size: 9px;
    font-weight: 740;
    letter-spacing: 0.6px;
}}
QWidget#webcamWidget QLabel#metricValue {{
    color: {GLASS.ink};
    font-family: Consolas, "Cascadia Mono", monospace;
    font-size: 12.5px;
    font-weight: 740;
}}
QWidget#webcamWidget QComboBox,
QWidget#webcamWidget QLineEdit {{
    min-height: 22px;
    background: rgba(255, 255, 255, 0.96);
    border: 1px solid rgba(122, 2, 25, 0.28);
    border-radius: 9px;
    padding: 5px 9px;
    color: {GLASS.ink};
    selection-background-color: {GLASS.maroon};
    selection-color: #ffffff;
}}
QWidget#webcamWidget QComboBox {{
    padding-right: 32px;
}}
QWidget#webcamWidget QComboBox:focus,
QWidget#webcamWidget QLineEdit:focus {{
    border: 2px solid {GLASS.maroon};
    background: #ffffff;
}}
QWidget#webcamWidget QPushButton {{
    min-height: 22px;
    padding: 6px 12px;
    border-radius: 9px;
    font-size: 11.5px;
    font-weight: 620;
    color: {GLASS.ink};
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 255, 255, 0.96), stop:1 rgba(250, 245, 242, 0.86));
    border: 1px solid rgba(122, 2, 25, 0.28);
}}
QWidget#webcamWidget QPushButton:hover {{
    background: #ffffff;
    border-color: rgba(122, 2, 25, 0.56);
}}
QWidget#webcamWidget QPushButton:pressed {{
    background: rgba(242, 228, 224, 0.96);
}}
QWidget#webcamWidget QPushButton:focus {{
    border: 2px solid {GLASS.maroon};
}}
QWidget#webcamWidget QPushButton:disabled {{
    color: #827377;
    background: rgba(245, 240, 238, 0.72);
    border: 1px dashed rgba(122, 2, 25, 0.22);
    font-weight: 500;
}}
QWidget#webcamWidget QPushButton#accent {{
    color: #fff9eb;
    font-weight: 720;
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 {GLASS.maroon}, stop:1 {GLASS.maroon_dark});
    border: 1px solid rgba(76, 0, 16, 0.85);
}}
QWidget#webcamWidget QPushButton#accent:hover {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #940422, stop:1 #5d0013);
}}
QWidget#webcamWidget QPushButton#accent[disconnecting="true"] {{
    color: #7f1d1d;
    background: rgba(254, 226, 226, 0.94);
    border: 1px solid rgba(185, 28, 28, 0.55);
}}
QWidget#webcamWidget QPushButton#accent[disconnecting="true"]:hover {{
    background: rgba(254, 202, 202, 0.98);
    border-color: rgba(153, 27, 27, 0.75);
}}
QWidget#webcamWidget QPushButton#secondaryTint {{
    color: #5c3d0b;
    font-weight: 680;
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(254, 243, 199, 0.96), stop:1 rgba(253, 230, 138, 0.86));
    border: 1px solid rgba(180, 120, 10, 0.48);
}}
QWidget#webcamWidget QPushButton#secondaryTint:hover {{
    background: rgba(254, 243, 199, 1.0);
    border-color: rgba(146, 92, 6, 0.72);
}}
QWidget#webcamWidget QPushButton#secondaryTint:disabled {{
    color: #827377;
    background: rgba(245, 240, 238, 0.72);
    border: 1px dashed rgba(122, 2, 25, 0.22);
    font-weight: 500;
}}
"""


WEBCAM_WINDOW_QSS = f"""
QMainWindow#webcamViewerWindow {{
    background: #F4EBE6;
    color: {GLASS.ink};
}}
QMainWindow#webcamViewerWindow QStatusBar {{
    background: rgba(255, 252, 250, 0.94);
    border-top: 1px solid rgba(122, 2, 25, 0.14);
    color: {GLASS.muted};
    font-size: 11px;
}}
QMainWindow#webcamViewerWindow QStatusBar::item {{
    border: none;
}}
QMainWindow#webcamViewerWindow QWidget#glassBackdrop QFrame#glassHeader {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 255, 255, 0.92), stop:1 rgba(255, 250, 248, 0.78));
    border: 1px solid rgba(122, 2, 25, 0.20);
    border-radius: 16px;
}}
QMainWindow#webcamViewerWindow QWidget#glassBackdrop QLabel#glassHeaderTitle {{
    color: {GLASS.maroon_dark};
    font-size: 19px;
    font-weight: 780;
}}
QMainWindow#webcamViewerWindow QWidget#glassBackdrop QLabel#glassHeaderSubtitle {{
    color: {GLASS.muted};
    font-size: 11px;
}}
QMainWindow#webcamViewerWindow QWidget#glassBackdrop QLabel#brandMark {{
    background: transparent;
    border: none;
}}
QMainWindow#webcamViewerWindow QWidget#glassBackdrop QLabel#glassHeaderBadge {{
    color: #fff9eb;
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 {GLASS.maroon}, stop:1 {GLASS.maroon_dark});
    border: 1px solid rgba(255, 255, 255, 0.45);
    border-radius: 11px;
    padding: 4px 10px;
    font-size: 10.5px;
    font-weight: 720;
    letter-spacing: 0.6px;
}}
QMainWindow#webcamViewerWindow QWidget#glassBackdrop QLabel#statusChip {{
    background: rgba(242, 236, 237, 0.92);
    border: 1px solid rgba(73, 59, 62, 0.24);
    border-radius: 11px;
    padding: 4px 11px;
    color: #493b3e;
    font-size: 11px;
    font-weight: 700;
}}
QMainWindow#webcamViewerWindow QWidget#glassBackdrop QLabel#statusChip[status="ready"] {{
    color: #14532d;
    background: rgba(220, 252, 231, 0.92);
    border-color: rgba(21, 128, 61, 0.42);
}}
QMainWindow#webcamViewerWindow QWidget#glassBackdrop QLabel#statusChip[status="active"] {{
    color: #713f12;
    background: rgba(254, 249, 195, 0.94);
    border-color: rgba(202, 138, 4, 0.48);
}}
QMainWindow#webcamViewerWindow QWidget#glassBackdrop QLabel#statusChip[status="warning"] {{
    color: #7c2d12;
    background: rgba(255, 237, 213, 0.94);
    border-color: rgba(180, 83, 9, 0.48);
}}
QMainWindow#webcamViewerWindow QWidget#glassBackdrop QLabel#statusChip[status="error"],
QMainWindow#webcamViewerWindow QWidget#glassBackdrop QLabel#statusChip[status="unavailable"] {{
    color: #7f1d1d;
    background: rgba(254, 226, 226, 0.92);
    border-color: rgba(185, 28, 28, 0.50);
}}
QMainWindow#webcamViewerWindow QWidget#glassBackdrop QLabel#statusChip[status="simulated"] {{
    color: #4c1d95;
    background: rgba(237, 233, 254, 0.92);
    border-color: rgba(109, 40, 217, 0.48);
}}
"""


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────

def _make_placeholder(width: int = 640, height: int = 480, msg: str = "") -> QtGui.QPixmap:
    """Return a dark instrument viewfinder placeholder pixmap with an optional message."""
    w = max(320, int(width))
    h = max(240, int(height))
    pix = QtGui.QPixmap(w, h)
    pix.fill(QtGui.QColor("#141013"))

    painter = QtGui.QPainter(pix)
    painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)

    bg = QtGui.QLinearGradient(0, 0, w, h)
    bg.setColorAt(0.0, QtGui.QColor("#1d161a"))
    bg.setColorAt(0.55, QtGui.QColor("#151114"))
    bg.setColorAt(1.0, QtGui.QColor("#120e10"))
    painter.fillRect(pix.rect(), bg)

    # Subtle radial glow behind the center reticle
    center = QtCore.QPointF(w * 0.5, h * 0.5)
    glow = QtGui.QRadialGradient(center, min(w, h) * 0.42)
    glow.setColorAt(0.0, QtGui.QColor(122, 2, 25, 42))
    glow.setColorAt(0.65, QtGui.QColor(253, 181, 21, 14))
    glow.setColorAt(1.0, QtGui.QColor(0, 0, 0, 0))
    painter.fillRect(pix.rect(), glow)

    # Precision stage framing brackets in subtle UMN gold
    pad = max(18, int(min(w, h) * 0.055))
    arm = max(16, int(min(w, h) * 0.055))
    bracket_pen = QtGui.QPen(QtGui.QColor(253, 181, 21, 115), 1.5)
    painter.setPen(bracket_pen)
    left, top, right, bottom = pad, pad, w - pad, h - pad
    for x, y, dx, dy in (
        (left, top, arm, arm),
        (right, top, -arm, arm),
        (left, bottom, arm, -arm),
        (right, bottom, -arm, -arm),
    ):
        painter.drawLine(x, y, x + dx, y)
        painter.drawLine(x, y, x, y + dy)

    # Faint alignment reticle
    reticle_pen = QtGui.QPen(QtGui.QColor(255, 245, 240, 26), 1.0)
    painter.setPen(reticle_pen)
    cx, cy = w // 2, h // 2
    painter.drawLine(left + arm, cy, right - arm, cy)
    painter.drawLine(cx, top + arm, cx, bottom - arm)
    ring_r = max(46, int(min(w, h) * 0.16))
    painter.drawEllipse(center, ring_r, ring_r)

    # Corner viewfinder telemetry captions
    hud_font = QtGui.QFont("Consolas", 8.5)
    painter.setFont(hud_font)
    painter.setPen(QtGui.QPen(QtGui.QColor(248, 241, 238, 120)))
    headline = (msg or "No Signal").strip() or "No Signal"
    lower = headline.lower()
    if "waiting" in lower:
        hud_tag = "ACTIVE · CONNECTING"
        guidance = "Waiting for incoming camera frames (15 s timeout)…"
        accent_color = QtGui.QColor("#FDB515")
    elif any(token in lower for token in ("could not", "failed", "error")):
        hud_tag = "ERROR · FEED INTERRUPTED"
        guidance = "Check USB cable or RTSP stream URL, then click Connect."
        accent_color = QtGui.QColor("#EF4444")
    else:
        hud_tag = "STANDBY · NO SIGNAL"
        guidance = "Select a USB camera or enter an RTSP / HTTP stream URL, then click Connect."
        accent_color = QtGui.QColor("#FDB515")

    painter.drawText(
        QtCore.QRectF(left + 10, top + 6, 260, 20),
        QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter,
        hud_tag,
    )
    painter.drawText(
        QtCore.QRectF(right - 220, bottom - 26, 210, 20),
        QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter,
        "RAPID XY STAGE VIEW",
    )

    # Center translucent status badge
    box_w = min(w - 2 * pad - 24, 480)
    box_h = 98
    box_rect = QtCore.QRectF(cx - box_w / 2.0, cy - box_h / 2.0, box_w, box_h)
    painter.setBrush(QtGui.QColor(24, 18, 21, 228))
    painter.setPen(QtGui.QPen(QtGui.QColor(255, 255, 255, 42), 1.0))
    painter.drawRoundedRect(box_rect, 12.0, 12.0)

    # Small left semantic accent bar on the center card
    bar_rect = QtCore.QRectF(box_rect.left() + 1.5, box_rect.top() + 12.0, 4.0, box_rect.height() - 24.0)
    painter.setPen(QtCore.Qt.PenStyle.NoPen)
    painter.setBrush(accent_color)
    painter.drawRoundedRect(bar_rect, 2.0, 2.0)

    title_font = QtGui.QFont("Segoe UI", 14)
    title_font.setWeight(QtGui.QFont.Weight.DemiBold)
    painter.setFont(title_font)
    painter.setPen(QtGui.QPen(QtGui.QColor("#F8F1EE")))
    title_rect = QtCore.QRectF(box_rect.left() + 20, box_rect.top() + 16, box_rect.width() - 34, 28)
    painter.drawText(title_rect, QtCore.Qt.AlignmentFlag.AlignCenter, headline)

    sub_font = QtGui.QFont("Segoe UI", 9.5)
    painter.setFont(sub_font)
    painter.setPen(QtGui.QPen(QtGui.QColor("#C6B6BC")))
    sub_rect = QtCore.QRectF(box_rect.left() + 20, box_rect.top() + 48, box_rect.width() - 34, 38)
    painter.drawText(
        sub_rect,
        QtCore.Qt.AlignmentFlag.AlignHCenter | QtCore.Qt.AlignmentFlag.AlignVCenter | QtCore.Qt.TextFlag.TextWordWrap,
        guidance,
    )

    painter.end()
    return pix


# ─────────────────────────────────────────────────────────────────────────────
# WebcamWidget
# ─────────────────────────────────────────────────────────────────────────────

class WebcamWidget(QtWidgets.QWidget):
    """
    Self-contained webcam display widget.

    Embeds camera controls (selector, FPS, snapshot) and a live video feed.
    Works standalone or embedded in any QWidget/QDialog.
    """

    #: Emitted when connection status changes: True = connected, False = failed
    connection_changed = QtCore.Signal(bool)

    def __init__(self, parent: Optional[QtWidgets.QWidget] = None) -> None:
        super().__init__(parent)
        self.setObjectName("webcamWidget")
        self.setAccessibleName("XY stage webcam controls and live video monitor")
        self._devices = QtMultimedia.QMediaDevices(self)
        self._camera = None
        self._session = None
        self._player = None
        self._sink = None
        self._image = QtGui.QImage()
        self._frame_time = QtCore.QElapsedTimer()
        self._frame_deadline = QtCore.QTimer(self)
        self._frame_deadline.setSingleShot(True)
        self._frame_deadline.setInterval(15_000)
        self._frame_deadline.timeout.connect(self._frame_timed_out)
        self._snapshot_dir = Path.home() / "RAPID_snapshots"
        self._connected = False
        self._placeholder_msg = "No Signal"
        self._last_placeholder_key: tuple[int, int, str] | None = None

        self._build_ui()
        self._devices.videoInputsChanged.connect(self._populate_cameras)
        self._populate_cameras()

    # ── UI Construction ───────────────────────────────────────────────────────

    @staticmethod
    def _make_card(object_name: str = "card") -> QtWidgets.QFrame:
        card = QtWidgets.QFrame()
        card.setObjectName(object_name)
        apply_glass_shadow(card, blur=18, offset_y=4, alpha=22)
        return card

    @staticmethod
    def _make_field_label(text: str, buddy: QtWidgets.QWidget | None = None) -> QtWidgets.QLabel:
        label = QtWidgets.QLabel(text)
        label.setObjectName("fieldLabel")
        if buddy is not None:
            label.setBuddy(buddy)
        return label

    def _build_ui(self) -> None:
        self.setStyleSheet(WEBCAM_WIDGET_QSS)

        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ── Left rail: grouped operator controls ──────────────────────────────
        controls = QtWidgets.QWidget()
        controls.setMinimumWidth(306)
        controls.setMaximumWidth(368)
        controls_layout = QtWidgets.QVBoxLayout(controls)
        controls_layout.setContentsMargins(0, 0, 0, 0)
        controls_layout.setSpacing(6)

        left_scroll = QtWidgets.QScrollArea()
        left_scroll.setObjectName("panelScroll")
        left_scroll.setWidgetResizable(True)
        left_scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        left_scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        left_scroll.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        left_scroll.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Preferred,
            QtWidgets.QSizePolicy.Policy.Expanding,
        )

        left_rail = QtWidgets.QWidget()
        rail_layout = QtWidgets.QVBoxLayout(left_rail)
        rail_layout.setContentsMargins(2, 0, 6, 8)
        rail_layout.setSpacing(8)

        # Card 1: Camera Source & Stream Controls
        source_card = self._make_card("card")
        source_layout = QtWidgets.QVBoxLayout(source_card)
        source_layout.setContentsMargins(12, 9, 12, 10)
        source_layout.setSpacing(6)

        source_hdr = QtWidgets.QHBoxLayout()
        source_hdr.setSpacing(6)
        source_title = QtWidgets.QLabel("Camera Source")
        source_title.setObjectName("cardTitle")
        self._source_type_pill = QtWidgets.QLabel("USB")
        self._source_type_pill.setObjectName("metaPill")
        source_hdr.addWidget(source_title)
        source_hdr.addStretch(1)
        source_hdr.addWidget(self._source_type_pill)
        source_layout.addLayout(source_hdr)

        self._cam_combo = ContentComboBox()
        self._cam_combo.setMinimumWidth(160)
        self._cam_combo.setAccessibleName("Camera source selector")
        self._cam_combo.setAccessibleDescription("Choose a connected USB camera or an IP / RTSP stream")
        self._cam_combo.setToolTip("Select a USB camera or switch to IP / RTSP network stream")
        self._cam_combo.currentIndexChanged.connect(self._on_camera_selected)
        source_layout.addWidget(self._make_field_label("Camera", self._cam_combo))
        source_layout.addWidget(self._cam_combo)

        self._url_edit = QtWidgets.QLineEdit()
        self._url_edit.setPlaceholderText("rtsp://camera.local/stream")
        self._url_edit.setAccessibleName("Network camera stream URL")
        self._url_edit.setAccessibleDescription("Enter an rtsp, http, or https camera stream address")
        self._url_edit.setToolTip("Enter a valid rtsp://, http://, or https:// camera stream URL")
        self._url_edit.setVisible(False)
        self._url_label = self._make_field_label("Stream URL", self._url_edit)
        self._url_label.setVisible(False)
        self._url_hint = QtWidgets.QLabel("Accepted schemes: rtsp://, http://, https://")
        self._url_hint.setObjectName("hint")
        self._url_hint.setVisible(False)
        source_layout.addWidget(self._url_label)
        source_layout.addWidget(self._url_edit)
        source_layout.addWidget(self._url_hint)

        self._fps_combo = ContentComboBox()
        for fps in ("1", "5", "10", "15", "30"):
            self._fps_combo.addItem(fps)
        self._fps_combo.setCurrentText("10")
        self._fps_combo.setToolTip("Maximum preview refresh rate (frames per second)")
        self._fps_combo.setAccessibleName("Maximum preview refresh rate in frames per second")

        fps_label = self._make_field_label("Max Refresh Rate", self._fps_combo)
        fps_row = QtWidgets.QHBoxLayout()
        fps_row.setSpacing(6)
        fps_row.addWidget(fps_label)
        fps_row.addStretch(1)
        fps_row.addWidget(self._fps_combo)
        fps_unit = QtWidgets.QLabel("fps")
        fps_unit.setObjectName("unitBadge")
        fps_unit.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        fps_row.addWidget(fps_unit)
        source_layout.addLayout(fps_row)

        self._connect_btn = QtWidgets.QPushButton("Connect")
        self._connect_btn.setObjectName("accent")
        self._connect_btn.setMinimumHeight(34)
        self._connect_btn.setAccessibleName("Connect or disconnect camera feed")
        self._connect_btn.setToolTip("Start or stop live video from the selected camera source")
        self._connect_btn.clicked.connect(self._toggle_connection)

        rail_layout.addWidget(source_card)

        # Card 2: Snapshot Capture
        snap_card = self._make_card("card")
        snap_layout = QtWidgets.QVBoxLayout(snap_card)
        snap_layout.setContentsMargins(12, 9, 12, 10)
        snap_layout.setSpacing(6)

        snap_hdr = QtWidgets.QHBoxLayout()
        snap_hdr.setSpacing(6)
        snap_title = QtWidgets.QLabel("Snapshot Capture")
        snap_title.setObjectName("cardTitle")
        snap_fmt = QtWidgets.QLabel("PNG")
        snap_fmt.setObjectName("metaPill")
        snap_hdr.addWidget(snap_title)
        snap_hdr.addStretch(1)
        snap_hdr.addWidget(snap_fmt)
        snap_layout.addLayout(snap_hdr)

        self._snapshot_btn = QtWidgets.QPushButton("Snapshot")
        self._snapshot_btn.setObjectName("secondaryTint")
        self._snapshot_btn.setMinimumHeight(32)
        self._snapshot_btn.setEnabled(False)
        self._snapshot_btn.setAccessibleName("Capture PNG snapshot from live video")
        self._snapshot_btn.setToolTip("Save the current oriented live video frame as a PNG image")
        self._snapshot_btn.clicked.connect(self._take_snapshot)
        snap_layout.addWidget(self._snapshot_btn)

        dir_hdr = QtWidgets.QHBoxLayout()
        dir_hdr.setSpacing(6)
        dir_lbl = self._make_field_label("Output Directory")
        self._snap_dir_btn = QtWidgets.QPushButton("Choose Folder…")
        self._snap_dir_btn.setAccessibleName("Choose snapshot output directory")
        self._snap_dir_btn.setToolTip("Select the folder where PNG snapshots are saved")
        self._snap_dir_btn.clicked.connect(self._choose_snapshot_dir)
        dir_hdr.addWidget(dir_lbl)
        dir_hdr.addStretch(1)
        dir_hdr.addWidget(self._snap_dir_btn)
        snap_layout.addLayout(dir_hdr)

        self._snap_dir_lbl = QtWidgets.QLabel(str(self._snapshot_dir))
        self._snap_dir_lbl.setObjectName("pathReadout")
        self._snap_dir_lbl.setWordWrap(True)
        self._snap_dir_lbl.setMinimumWidth(0)
        self._snap_dir_lbl.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Ignored,
            QtWidgets.QSizePolicy.Policy.Preferred,
        )
        self._snap_dir_lbl.setToolTip(str(self._snapshot_dir))
        self._snap_dir_lbl.setAccessibleName("Current snapshot output directory path")
        snap_layout.addWidget(self._snap_dir_lbl)

        rail_layout.addWidget(snap_card)

        # Card 3: Feed Status & Diagnostics
        status_card = self._make_card("card")
        status_layout = QtWidgets.QVBoxLayout(status_card)
        status_layout.setContentsMargins(12, 9, 12, 10)
        status_layout.setSpacing(6)

        status_hdr = QtWidgets.QHBoxLayout()
        status_hdr.setSpacing(6)
        status_title = QtWidgets.QLabel("Feed Status")
        status_title.setObjectName("cardTitle")
        timeout_pill = QtWidgets.QLabel("15 s timeout")
        timeout_pill.setObjectName("metaPill")
        status_hdr.addWidget(status_title)
        status_hdr.addStretch(1)
        status_hdr.addWidget(timeout_pill)
        status_layout.addLayout(status_hdr)

        self._status_chip = QtWidgets.QLabel()
        self._status_chip.setObjectName("statusChip")
        self._status_chip.setWordWrap(True)
        self._status_chip.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        _set_semantic_chip(
            self._status_chip,
            "Disconnected",
            "unavailable",
            accessible_name="Webcam connection semantic status",
        )
        status_layout.addWidget(self._status_chip)

        detail_row = QtWidgets.QHBoxLayout()
        detail_row.setSpacing(6)
        self._status_led = QtWidgets.QLabel("●")
        self._status_led.setStyleSheet("color: #b91c1c; font-size: 12px; background: transparent;")
        self._status_led.setFixedWidth(12)
        self._status_led.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self._status_label = QtWidgets.QLabel("Disconnected")
        self._status_label.setObjectName("statusDetail")
        self._status_label.setWordWrap(True)
        self._status_label.setAccessibleName("Webcam status message")
        detail_row.addWidget(self._status_led, 0, QtCore.Qt.AlignmentFlag.AlignVCenter)
        detail_row.addWidget(self._status_label, 1, QtCore.Qt.AlignmentFlag.AlignVCenter)
        status_layout.addLayout(detail_row)

        res_tile = QtWidgets.QFrame()
        res_tile.setObjectName("metricTile")
        res_col = QtWidgets.QVBoxLayout(res_tile)
        res_col.setContentsMargins(8, 6, 8, 6)
        res_col.setSpacing(1)
        res_key = QtWidgets.QLabel("RESOLUTION")
        res_key.setObjectName("metricKey")
        self._res_value_lbl = QtWidgets.QLabel("—")
        self._res_value_lbl.setObjectName("metricValue")
        self._res_value_lbl.setAccessibleName("Live video frame resolution in pixels")
        res_col.addWidget(res_key)
        res_col.addWidget(self._res_value_lbl)

        status_layout.addWidget(res_tile)

        rail_layout.addWidget(status_card)

        # Card 4: Operator Notes (concise reference for stage monitoring)
        notes_card = self._make_card("card")
        notes_layout = QtWidgets.QVBoxLayout(notes_card)
        notes_layout.setContentsMargins(12, 9, 12, 10)
        notes_layout.setSpacing(5)
        notes_title = QtWidgets.QLabel("Operator Notes")
        notes_title.setObjectName("cardTitle")
        notes_body = QtWidgets.QLabel(
            "<div style='line-height: 132%;'>"
            "• USB cameras hot-plug automatically.<br>"
            "• Snapshots match live orientation &amp; mirror.<br>"
            "• Feed disconnects after 15 s without frames."
            "</div>"
        )
        notes_body.setObjectName("noteText")
        notes_body.setTextFormat(QtCore.Qt.TextFormat.RichText)
        notes_body.setWordWrap(True)
        notes_layout.addWidget(notes_title)
        notes_layout.addWidget(notes_body)
        rail_layout.addWidget(notes_card)

        rail_layout.addStretch(1)
        left_scroll.setWidget(left_rail)
        controls_layout.addWidget(left_scroll, 1)
        # Keep Disconnect visible while the source and snapshot settings scroll.
        controls_layout.addWidget(self._connect_btn)

        # ── Right hero panel: dominant live stage video feed ──────────────────
        hero_card = QtWidgets.QFrame()
        hero_card.setObjectName("liveHeroCard")
        hero_layout = QtWidgets.QVBoxLayout(hero_card)
        hero_layout.setContentsMargins(14, 10, 14, 12)
        hero_layout.setSpacing(8)

        hero_hdr = QtWidgets.QHBoxLayout()
        hero_hdr.setSpacing(8)
        hero_titles = QtWidgets.QVBoxLayout()
        hero_titles.setContentsMargins(0, 0, 0, 0)
        hero_titles.setSpacing(1)
        hero_eyebrow = QtWidgets.QLabel("LIVE STAGE MONITOR")
        hero_eyebrow.setObjectName("sectionEyebrow")
        hero_title = QtWidgets.QLabel("XY-Stage Camera Feed")
        hero_title.setObjectName("cardTitle")
        hero_titles.addWidget(hero_eyebrow)
        hero_titles.addWidget(hero_title)
        hero_hdr.addLayout(hero_titles, 1)

        self._hero_source_pill = QtWidgets.QLabel("No USB camera detected")
        self._hero_source_pill.setObjectName("heroPill")
        self._hero_source_pill.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self._hero_res_pill = QtWidgets.QLabel("No signal")
        self._hero_res_pill.setObjectName("heroPill")
        self._hero_res_pill.setProperty("live", False)
        hero_hdr.addWidget(self._hero_source_pill)
        hero_hdr.addWidget(self._hero_res_pill)
        hero_layout.addLayout(hero_hdr)

        viewport_frame = QtWidgets.QFrame()
        viewport_frame.setObjectName("viewportFrame")
        viewport_layout = QtWidgets.QVBoxLayout(viewport_frame)
        viewport_layout.setContentsMargins(6, 6, 6, 6)
        viewport_layout.setSpacing(0)

        self._video_lbl = QtWidgets.QLabel()
        self._video_lbl.setObjectName("videoSurface")
        self._video_lbl.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self._video_lbl.setMinimumSize(320, 240)
        self._video_lbl.setAccessibleName("Live XY-stage video display")
        self._video_lbl.setAccessibleDescription("Displays live frames from the selected USB or network camera")
        self._video_lbl.setPixmap(_make_placeholder(msg=self._placeholder_msg))
        self._video_lbl.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Ignored,
            QtWidgets.QSizePolicy.Policy.Ignored,
        )
        self._video_lbl.installEventFilter(self)
        viewport_layout.addWidget(self._video_lbl, 1)
        hero_layout.addWidget(viewport_frame, 1)

        splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)
        splitter.setHandleWidth(8)
        splitter.addWidget(controls)
        splitter.addWidget(hero_card)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([312, 820])
        root.addWidget(splitter, 1)

        # Explicit logical keyboard navigation order
        tab_chain = (
            self._cam_combo,
            self._url_edit,
            self._fps_combo,
            self._connect_btn,
            self._snapshot_btn,
            self._snap_dir_btn,
        )
        for first, second in zip(tab_chain, tab_chain[1:]):
            self.setTabOrder(first, second)

    def _sync_source_indicators(self) -> None:
        source = self._cam_combo.currentData()
        text = self._cam_combo.currentText() or "No camera"
        if source == "ip":
            self._source_type_pill.setText("RTSP / HTTP")
            self._hero_source_pill.setText("IP / RTSP Stream")
        elif isinstance(source, QtMultimedia.QCameraDevice):
            self._source_type_pill.setText("USB")
            self._hero_source_pill.setText(text)
        else:
            self._source_type_pill.setText("No USB")
            self._hero_source_pill.setText(text)

    def _sync_connect_button_style(self, disconnecting: bool) -> None:
        if self._connect_btn.property("disconnecting") != disconnecting:
            self._connect_btn.setProperty("disconnecting", disconnecting)
            _repolish(self._connect_btn)

    def _render_placeholder(self) -> None:
        rect = self._video_lbl.contentsRect()
        width = rect.width() if rect.width() >= 200 else 640
        height = rect.height() if rect.height() >= 150 else 480
        key = (width, height, self._placeholder_msg)
        if key == self._last_placeholder_key:
            return
        self._last_placeholder_key = key
        self._video_lbl.setPixmap(_make_placeholder(width, height, msg=self._placeholder_msg))

    def _populate_cameras(self) -> None:
        selected = self._cam_combo.currentData()
        devices = self._devices.videoInputs()
        self._cam_combo.blockSignals(True)
        self._cam_combo.clear()
        match = -1
        for index, device in enumerate(devices):
            self._cam_combo.addItem(device.description(), device)
            if isinstance(selected, QtMultimedia.QCameraDevice) and device.id() == selected.id():
                match = index
        if not devices:
            self._cam_combo.addItem("No USB camera detected")
        self._cam_combo.addItem("IP / RTSP Camera…", "ip")
        if selected == "ip":
            match = self._cam_combo.count() - 1
        self._cam_combo.setCurrentIndex(max(0, match))
        self._cam_combo.blockSignals(False)
        is_ip = selected == "ip"
        self._url_edit.setVisible(is_ip)
        self._url_label.setVisible(is_ip)
        self._url_hint.setVisible(is_ip)
        self._sync_source_indicators()
        if self._camera is not None and match < 0:
            self.disconnect_camera("USB camera disconnected")

    # ── Camera control ────────────────────────────────────────────────────────

    def _on_camera_selected(self, index: int) -> None:
        identifier = self._cam_combo.itemData(index)
        is_ip = identifier == "ip"
        self._url_edit.setVisible(is_ip)
        self._url_label.setVisible(is_ip)
        self._url_hint.setVisible(is_ip)
        self._sync_source_indicators()
        if self._sink is not None:
            self.disconnect_camera()

    def _toggle_connection(self) -> None:
        if any(obj is not None for obj in (self._sink, self._camera, self._player, self._session)):
            self.disconnect_camera()
        else:
            self._connect()

    def _connect(self) -> None:
        source = self._cam_combo.currentData()
        if source == "ip":
            url = QtCore.QUrl(self._url_edit.text().strip(), QtCore.QUrl.ParsingMode.StrictMode)
            if not url.isValid() or url.scheme() not in {"rtsp", "http", "https"} or not url.host():
                self._set_status(False, "Enter a valid RTSP or HTTP camera URL")
                return
            self._open_stream(url)
        elif isinstance(source, QtMultimedia.QCameraDevice):
            self._open_camera(source)
        else:
            self._set_status(False, "Select a USB or network camera")

    def _begin_connection(self):
        if not self.disconnect_camera():
            return None
        sink = self._sink = QtMultimedia.QVideoSink(self)
        sink.videoFrameChanged.connect(self._receive_frame, QtCore.Qt.ConnectionType.QueuedConnection)
        self._frame_deadline.start()
        self._placeholder_msg = "Waiting for video…"
        self._last_placeholder_key = None
        self._render_placeholder()
        self._set_status(False, "Waiting for video…")
        self._connect_btn.setText("Disconnect")
        self._sync_connect_button_style(True)
        return sink

    def _open_camera(self, device):
        sink = self._begin_connection()
        if sink is None:
            return
        camera = self._camera = QtMultimedia.QCamera(device, self)
        session = self._session = QtMultimedia.QMediaCaptureSession(self)
        session.setCamera(camera)
        session.setVideoSink(sink)
        camera.errorOccurred.connect(
            lambda error, _detail: self._source_ended(sink, "USB camera could not provide video")
            if error != QtMultimedia.QCamera.Error.NoError else None
        )
        camera.activeChanged.connect(
            lambda active: self._source_ended(sink, "USB camera stopped")
            if not active and self._connected else None
        )
        camera.start()

    def _open_stream(self, url):
        sink = self._begin_connection()
        if sink is None:
            return
        player = self._player = QtMultimedia.QMediaPlayer(self)
        player.setVideoSink(sink)
        player.errorOccurred.connect(
            lambda error, _detail: self._source_ended(sink, "Camera stream could not be played")
            if error != QtMultimedia.QMediaPlayer.Error.NoError else None
        )
        player.mediaStatusChanged.connect(
            lambda status: self._source_ended(sink, "Camera stream ended")
            if status == QtMultimedia.QMediaPlayer.MediaStatus.EndOfMedia else None
        )
        player.setSource(url)
        if self._player is player:
            player.play()

    def _source_ended(self, sink, message):
        if self._sink is sink:
            self.disconnect_camera(message)

    def _frame_timed_out(self):
        self.disconnect_camera("No video frames received")

    def disconnect_camera(self, message="Disconnected") -> bool:
        self._frame_deadline.stop()
        if all(obj is None for obj in (self._sink, self._camera, self._session, self._player)):
            return True
        sink, self._sink = self._sink, None
        try:
            if self._session is not None:
                self._session.setVideoSink(None)
                self._session.setCamera(None)
                self._session.deleteLater()
                self._session = None
            if self._camera is not None:
                self._camera.stop()
                if self._camera.isActive() is True:
                    raise RuntimeError("The USB camera is still active.")
                self._camera.deleteLater()
                self._camera = None
            if self._player is not None:
                self._player.setVideoSink(None)
                self._player.stop()
                if self._player.playbackState() != QtMultimedia.QMediaPlayer.PlaybackState.StoppedState:
                    raise RuntimeError("The network camera stream is still playing.")
                self._player.setSource(QtCore.QUrl())
                self._player.deleteLater()
                self._player = None
        except Exception as exc:
            self._sink = sink
            self._set_status(False, f"Could not release the camera connection. {exc}")
            return False
        else:
            if sink is not None:
                sink.deleteLater()
        self._image = QtGui.QImage()
        self._frame_time.invalidate()
        self._placeholder_msg = message
        self._last_placeholder_key = None
        self._render_placeholder()
        self._res_value_lbl.setText("—")
        self._hero_res_pill.setText("No signal")
        if self._hero_res_pill.property("live") is not False:
            self._hero_res_pill.setProperty("live", False)
            _repolish(self._hero_res_pill)
        self._set_status(False, message)
        self._snapshot_btn.setEnabled(False)
        self._connect_btn.setText("Connect")
        self._sync_connect_button_style(False)
        return True

    def _set_status(self, ok: bool, msg: str) -> None:
        self._connected = ok
        connecting = (not ok) and (self._sink is not None)
        level = _classify_status(ok, msg, connecting=connecting)
        color = "#15803d" if ok else ("#ca8a04" if connecting else "#b91c1c")
        self._status_led.setStyleSheet(f"color: {color}; font-size: 12px; background: transparent;")
        self._status_label.setText(msg)
        _set_semantic_chip(
            self._status_chip,
            msg,
            level,
            accessible_name="Webcam connection semantic status",
        )
        self.connection_changed.emit(ok)

    # ── Frame capture ─────────────────────────────────────────────────────────

    @QtCore.Slot(QtMultimedia.QVideoFrame)
    def _receive_frame(self, frame) -> None:
        if self._sink is None or self.sender() is not self._sink or not frame.isValid():
            return
        if self._frame_time.isValid() and self._frame_time.elapsed() < 1000 / int(self._fps_combo.currentText()):
            return
        image = frame.toImage()
        if image.isNull():
            return
        rotation = frame.rotation().value
        if rotation:
            image = image.transformed(QtGui.QTransform().rotate(rotation))
        if frame.mirrored():
            image = image.mirrored(True, False)
        self._image = image.copy()
        self._frame_time.start()
        self._frame_deadline.start()
        res_text = f"{self._image.width()} × {self._image.height()} px"
        if self._res_value_lbl.text() != res_text:
            self._res_value_lbl.setText(res_text)
            self._hero_res_pill.setText(res_text)
        if self._hero_res_pill.property("live") is not True:
            self._hero_res_pill.setProperty("live", True)
            _repolish(self._hero_res_pill)
        self._render_frame()
        if not self._connected:
            self._set_status(True, "Video connected")
            self._snapshot_btn.setEnabled(True)

    def _render_frame(self):
        if self._image.isNull():
            self._render_placeholder()
            return
        scaled = QtGui.QPixmap.fromImage(self._image).scaled(
            self._video_lbl.contentsRect().size(),
            QtCore.Qt.AspectRatioMode.KeepAspectRatio,
            QtCore.Qt.TransformationMode.SmoothTransformation,
        )
        self._video_lbl.setPixmap(scaled)

    def eventFilter(self, watched, event):
        if watched is self._video_lbl and event.type() == QtCore.QEvent.Type.Resize:
            self._render_frame()
        return super().eventFilter(watched, event)

    # ── Snapshot ──────────────────────────────────────────────────────────────

    def _take_snapshot(self) -> None:
        if self._image.isNull() or not self._connected:
            return
        ts = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        out_path = self._snapshot_dir / f"rapid_snapshot_{ts}.png"
        output = QtCore.QSaveFile(str(out_path))
        try:
            self._snapshot_dir.mkdir(parents=True, exist_ok=True)
            if not output.open(QtCore.QIODevice.OpenModeFlag.WriteOnly):
                raise OSError(output.errorString())
            if not self._image.save(output, "PNG") or not output.commit():
                raise OSError(output.errorString())
        except OSError:
            if output.isOpen():
                output.cancelWriting()
            self._status_label.setText("Could not save snapshot")
            _set_semantic_chip(
                self._status_chip,
                "Could not save snapshot",
                "error",
                accessible_name="Webcam connection semantic status",
            )
        else:
            msg = f"Snapshot saved: {out_path.name}"
            self._status_label.setText(msg)
            _set_semantic_chip(
                self._status_chip,
                msg,
                "ready",
                accessible_name="Webcam connection semantic status",
            )

    def _choose_snapshot_dir(self) -> None:
        d = QtWidgets.QFileDialog.getExistingDirectory(
            self, "Choose Snapshot Directory", str(self._snapshot_dir)
        )
        if d:
            self._snapshot_dir = Path(d)
            self._snap_dir_lbl.setText(str(self._snapshot_dir))
            self._snap_dir_lbl.setToolTip(str(self._snapshot_dir))

    # ── Cleanup ───────────────────────────────────────────────────────────────

    def closeEvent(self, event: QtGui.QCloseEvent) -> None:  # type: ignore[override]
        if self._release_for_close(self):
            super().closeEvent(event)
        else:
            event.ignore()

    def _release_for_close(self, window) -> bool:
        while not self.disconnect_camera():
            choice = ask_close_unverified(window, self._status_label.text())
            if choice != "retry":
                return choice == "close_anyway"
        return True


# ─────────────────────────────────────────────────────────────────────────────
# WebcamWindow (standalone app window)
# ─────────────────────────────────────────────────────────────────────────────

class WebcamWindow(QtWidgets.QMainWindow):
    """Top-level window wrapping WebcamWidget for standalone use."""

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("webcamViewerWindow")
        self.setWindowTitle("RAPID — XY Stage Webcam Monitor")
        self.setAccessibleName("RAPID XY Stage Webcam Monitor")
        self._assets_dir = _assets_dir()
        self.setStyleSheet(WEBCAM_WINDOW_QSS)

        self._widget = WebcamWidget()
        self._header = install_glass_shell(
            self,
            self._widget,
            title="XY Stage Webcam Monitor",
            subtitle="Live USB & RTSP stage feed with PNG snapshot capture",
            badge="XY STAGE",
            margins=10,
        )
        self._header.title_label.setWordWrap(False)

        icon = load_app_icon(_ICON_NAME, self._assets_dir)
        if not icon.isNull():
            brand_mark = QtWidgets.QLabel(self._header)
            brand_mark.setObjectName("brandMark")
            brand_mark.setPixmap(icon.pixmap(34, 34))
            brand_mark.setFixedSize(36, 36)
            brand_mark.setAccessibleName("XY Stage Webcam Monitor icon")
            header_layout = self._header.layout()
            if isinstance(header_layout, QtWidgets.QHBoxLayout):
                header_layout.insertWidget(0, brand_mark)

        self._widget.connection_changed.connect(self._on_connection_changed)
        self._on_status_changed("Disconnected", "unavailable")

        preferred = (1180, 740)
        screen = QtWidgets.QApplication.primaryScreen()
        if screen is not None:
            w, h = workspace_window_size(screen.availableGeometry(), preferred)
            self.resize(w, h)
        else:
            self.resize(*preferred)

    def _on_status_changed(self, message: str, level: str) -> None:
        _set_semantic_chip(
            self._header.status_chip,
            message,
            level,
            accessible_name="XY Stage Webcam Monitor status",
        )
        prefix = _STATUS_PREFIXES.get(level, "STATUS")
        if level == "unavailable" and message == "Disconnected":
            bar_text = "Standby — select a USB camera or enter an RTSP / HTTP stream URL, then click Connect."
        elif level == "active":
            bar_text = f"{prefix} — {message} (15 s frame timeout)."
        elif level == "ready" and message == "Video connected":
            bar_text = "READY — Live stage feed active. Use Snapshot to save PNG or Disconnect to stop."
        else:
            bar_text = f"{prefix} — {message}"
        self.statusBar().showMessage(bar_text)

    def _on_connection_changed(self, connected: bool) -> None:
        status = "Connected" if connected else "Disconnected"
        self.setWindowTitle(f"RAPID — XY Stage Webcam Monitor  [{status}]")
        self._on_status_changed(self._widget._status_label.text(), self._widget._status_chip.property("status"))

    def closeEvent(self, event: QtGui.QCloseEvent) -> None:
        if self._widget._release_for_close(self):
            super().closeEvent(event)
        else:
            event.ignore()


# ─────────────────────────────────────────────────────────────────────────────
# Entry point
# ─────────────────────────────────────────────────────────────────────────────

def main() -> None:
    """Launch the standalone webcam viewer application."""
    app = QtWidgets.QApplication(sys.argv)
    apply_window_bounds_guard(app)
    assets_dir = _assets_dir()
    apply_glassmorphism_theme(app)
    set_app_icon(app, _ICON_NAME, assets_dir)

    win = WebcamWindow()
    set_app_icon(win, _ICON_NAME, assets_dir)
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
