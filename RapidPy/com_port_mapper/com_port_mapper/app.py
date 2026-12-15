from __future__ import annotations

from dataclasses import asdict
import json
from pathlib import Path
import sys

from PySide6 import QtCore, QtGui, QtWidgets


def _bootstrap_common_imports() -> None:
    root = Path(__file__).resolve().parents[2]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))


_bootstrap_common_imports()
from rapidpy_common.gaussmeter import find_gm0_dll, find_usb5100_dll, find_usb5100_helper
from rapidpy_common.hardware_safety import HardwareSafetyError, HardwareSafetyStore, default_safety_path
from rapidpy_common.safety_ui import LifecycleRunner, SafetyBanner, ask_close_unverified
from rapidpy_common.startup_closeout import describe_pending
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

from .probe import PortProbeResult, ProbeReleaseError, sweep_ports, test_ms2_port  # noqa: E402


_ASSETS_DIR = Path(__file__).resolve().parent.parent / "assets"
_ICON_NAME = "com_port_mapper_icon.png"

_STATUS_PREFIXES: dict[str, str] = {
    "neutral": "STATUS",
    "ready": "READY",
    "active": "ACTIVE",
    "warning": "WARNING",
    "error": "ERROR",
    "unavailable": "UNAVAILABLE",
    "simulated": "SIMULATED",
}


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
    message = (str(text).strip() or "No status available") if show_prefix else text
    visible = (
        message
        if (not show_prefix or message.upper().startswith(f"{prefix} —") or message.upper().startswith(f"{prefix}:"))
        else f"{prefix} — {message}"
    )
    label.setProperty("status", normalized)
    label.setText(visible)
    if accessible_name:
        label.setAccessibleName(accessible_name)
    label.setAccessibleDescription(f"{prefix.title()} state. {message}")
    style = label.style()
    style.unpolish(label)
    style.polish(label)
    label.update()


COM_PORT_MAPPER_QSS = f"""
QMainWindow#comPortMapperWindow QWidget#glassBackdrop QFrame#glassHeader {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 255, 255, 0.92), stop:1 rgba(255, 250, 248, 0.78));
    border: 1px solid rgba(122, 2, 25, 0.20);
    border-radius: 16px;
}}
QMainWindow#comPortMapperWindow QWidget#glassBackdrop QLabel#glassHeaderTitle {{
    color: {GLASS.maroon_dark};
    font-size: 19px;
    font-weight: 780;
}}
QMainWindow#comPortMapperWindow QWidget#glassBackdrop QLabel#glassHeaderSubtitle {{
    color: {GLASS.muted};
    font-size: 11px;
}}
QMainWindow#comPortMapperWindow QWidget#glassBackdrop QLabel#brandMark {{
    background: transparent;
    border: none;
}}
QMainWindow#comPortMapperWindow QWidget#glassBackdrop QFrame#card {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 255, 255, 0.88), stop:1 rgba(255, 252, 250, 0.72));
    border: 1px solid rgba(255, 255, 255, 0.95);
    border-bottom-color: rgba(122, 2, 25, 0.16);
    border-radius: 15px;
}}
QMainWindow#comPortMapperWindow QWidget#glassBackdrop QFrame#liveHeroCard {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 255, 255, 0.94), stop:1 rgba(255, 249, 246, 0.80));
    border: 1px solid rgba(122, 2, 25, 0.22);
    border-left: 4px solid {GLASS.maroon};
    border-radius: 15px;
}}
QMainWindow#comPortMapperWindow QWidget#glassBackdrop QFrame#summaryStrip {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 255, 255, 0.84), stop:1 rgba(255, 250, 247, 0.68));
    border: 1px solid rgba(255, 255, 255, 0.94);
    border-bottom-color: rgba(122, 2, 25, 0.16);
    border-radius: 14px;
}}
QMainWindow#comPortMapperWindow QWidget#glassBackdrop QFrame#metricTile {{
    background: rgba(255, 255, 255, 0.76);
    border: 1px solid rgba(122, 2, 25, 0.14);
    border-left: 3.5px solid rgba(122, 2, 25, 0.35);
    border-radius: 10px;
}}
QMainWindow#comPortMapperWindow QWidget#glassBackdrop QFrame#metricTile[accent="maroon"] {{
    border-left: 3.5px solid {GLASS.maroon};
}}
QMainWindow#comPortMapperWindow QWidget#glassBackdrop QFrame#metricTile[accent="gold"] {{
    border-left: 3.5px solid #c98a00;
}}
QMainWindow#comPortMapperWindow QWidget#glassBackdrop QFrame#metricTile[accent="danger"] {{
    border-left: 3.5px solid #b91c1c;
}}
QMainWindow#comPortMapperWindow QWidget#glassBackdrop QFrame#metricTile[accent="teal"] {{
    border-left: 3.5px solid {GLASS.teal};
}}
QMainWindow#comPortMapperWindow QWidget#glassBackdrop QLabel#metricKey {{
    color: {GLASS.muted};
    font-size: 9.5px;
    font-weight: 740;
    letter-spacing: 0.7px;
}}
QMainWindow#comPortMapperWindow QWidget#glassBackdrop QLabel#metricValue {{
    color: #261E21;
    font-family: Consolas, "Cascadia Mono", monospace;
    font-size: 16px;
    font-weight: 780;
}}
QMainWindow#comPortMapperWindow QWidget#glassBackdrop QLabel#metricValue[emphasis="maroon"] {{
    color: {GLASS.maroon_dark};
}}
QMainWindow#comPortMapperWindow QWidget#glassBackdrop QLabel#metricValue[emphasis="danger"] {{
    color: #991b1b;
}}
QMainWindow#comPortMapperWindow QWidget#glassBackdrop QLabel#metricSub {{
    color: {GLASS.muted};
    font-size: 10px;
}}
QMainWindow#comPortMapperWindow QWidget#glassBackdrop QLabel#sectionEyebrow {{
    color: {GLASS.maroon};
    font-size: 9.5px;
    font-weight: 760;
    letter-spacing: 0.7px;
}}
QMainWindow#comPortMapperWindow QWidget#glassBackdrop QLabel#cardTitle {{
    color: {GLASS.maroon_dark};
    font-size: 13.5px;
    font-weight: 760;
}}
QMainWindow#comPortMapperWindow QWidget#glassBackdrop QLabel#subtitle,
QMainWindow#comPortMapperWindow QWidget#glassBackdrop QLabel#hint {{
    color: {GLASS.muted};
    font-size: 10.5px;
}}
QMainWindow#comPortMapperWindow QWidget#glassBackdrop QLabel#metaPill {{
    background: rgba(122, 2, 25, 0.08);
    border: 1px solid rgba(122, 2, 25, 0.18);
    border-radius: 8px;
    padding: 2px 9px;
    color: {GLASS.maroon_dark};
    font-size: 10.5px;
    font-weight: 700;
}}
QMainWindow#comPortMapperWindow QWidget#glassBackdrop QLabel#scopeNote {{
    color: #4f4144;
    background: rgba(255, 251, 244, 0.80);
    border: 1px solid rgba(180, 120, 10, 0.24);
    border-left: 3px solid {GLASS.gold};
    border-radius: 9px;
    padding: 5px 9px;
    font-size: 10px;
}}
QMainWindow#comPortMapperWindow QWidget#glassBackdrop QLabel#statusChip,
QMainWindow#comPortMapperWindow QWidget#glassBackdrop QLabel#valuePill {{
    background: rgba(255, 255, 255, 0.86);
    border: 1px solid rgba(73, 59, 62, 0.24);
    border-radius: 9px;
    padding: 4px 9px;
    color: #3f3235;
    font-size: 10.5px;
    font-weight: 680;
}}
QMainWindow#comPortMapperWindow QWidget#glassBackdrop QLabel#statusChip[status="ready"],
QMainWindow#comPortMapperWindow QWidget#glassBackdrop QLabel#valuePill[status="ready"] {{
    color: #14532d;
    background: rgba(220, 252, 231, 0.90);
    border-color: rgba(21, 128, 61, 0.45);
}}
QMainWindow#comPortMapperWindow QWidget#glassBackdrop QLabel#statusChip[status="active"],
QMainWindow#comPortMapperWindow QWidget#glassBackdrop QLabel#valuePill[status="active"] {{
    color: #713f12;
    background: rgba(254, 249, 195, 0.92);
    border-color: rgba(202, 138, 4, 0.50);
}}
QMainWindow#comPortMapperWindow QWidget#glassBackdrop QLabel#statusChip[status="warning"],
QMainWindow#comPortMapperWindow QWidget#glassBackdrop QLabel#valuePill[status="warning"] {{
    color: #7c2d12;
    background: rgba(255, 237, 213, 0.92);
    border-color: rgba(180, 83, 9, 0.48);
}}
QMainWindow#comPortMapperWindow QWidget#glassBackdrop QLabel#statusChip[status="error"],
QMainWindow#comPortMapperWindow QWidget#glassBackdrop QLabel#valuePill[status="error"],
QMainWindow#comPortMapperWindow QWidget#glassBackdrop QLabel#statusChip[status="unavailable"],
QMainWindow#comPortMapperWindow QWidget#glassBackdrop QLabel#valuePill[status="unavailable"] {{
    color: #7f1d1d;
    background: rgba(254, 226, 226, 0.92);
    border-color: rgba(185, 28, 28, 0.50);
}}
QMainWindow#comPortMapperWindow QWidget#glassBackdrop QLabel#statusChip[status="simulated"],
QMainWindow#comPortMapperWindow QWidget#glassBackdrop QLabel#valuePill[status="simulated"] {{
    color: #4c1d95;
    background: rgba(237, 233, 254, 0.92);
    border-color: rgba(109, 40, 217, 0.48);
}}
QMainWindow#comPortMapperWindow QWidget#glassBackdrop QScrollArea#panelScroll,
QMainWindow#comPortMapperWindow QWidget#glassBackdrop QScrollArea#panelScroll > QWidget > QWidget {{
    background: transparent;
    border: none;
}}
QMainWindow#comPortMapperWindow QWidget#glassBackdrop QPushButton {{
    min-height: 22px;
    padding: 5px 12px;
    border-radius: 9px;
    font-size: 11.5px;
    font-weight: 620;
    color: #261E21;
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 255, 255, 0.96), stop:1 rgba(250, 245, 242, 0.84));
    border: 1px solid rgba(122, 2, 25, 0.28);
}}
QMainWindow#comPortMapperWindow QWidget#glassBackdrop QPushButton:hover {{
    background: rgba(255, 255, 255, 1.0);
    border-color: rgba(122, 2, 25, 0.56);
}}
QMainWindow#comPortMapperWindow QWidget#glassBackdrop QPushButton:pressed {{
    background: rgba(242, 228, 224, 0.96);
}}
QMainWindow#comPortMapperWindow QWidget#glassBackdrop QPushButton:focus {{
    border: 2px solid {GLASS.maroon};
}}
QMainWindow#comPortMapperWindow QWidget#glassBackdrop QPushButton:disabled {{
    color: rgba(56, 46, 48, 0.45);
    background: rgba(255, 255, 255, 0.45);
    border: 1px dashed rgba(122, 2, 25, 0.22);
}}
QMainWindow#comPortMapperWindow QWidget#glassBackdrop QPushButton#accent {{
    color: #fff9eb;
    font-weight: 720;
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 {GLASS.maroon}, stop:1 {GLASS.maroon_dark});
    border: 1px solid rgba(76, 0, 16, 0.82);
}}
QMainWindow#comPortMapperWindow QWidget#glassBackdrop QPushButton#accent:hover {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #940422, stop:1 #5d0013);
}}
QMainWindow#comPortMapperWindow QWidget#glassBackdrop QPushButton#accent:focus {{
    border: 2px solid {GLASS.gold};
}}
QMainWindow#comPortMapperWindow QWidget#glassBackdrop QPushButton#accent:disabled {{
    color: rgba(255, 255, 255, 0.70);
    background: rgba(122, 2, 25, 0.36);
    border: 1px solid rgba(122, 2, 25, 0.26);
}}
QMainWindow#comPortMapperWindow QWidget#glassBackdrop QPushButton#stopAction:enabled {{
    color: #ffffff;
    font-weight: 740;
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #c62828, stop:1 #8e1518);
    border: 1px solid #7f1d1d;
}}
QMainWindow#comPortMapperWindow QWidget#glassBackdrop QPushButton#stopAction:hover:enabled {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #dc2626, stop:1 #991b1b);
}}
QMainWindow#comPortMapperWindow QWidget#glassBackdrop QPushButton#stopAction:focus:enabled {{
    border: 2px solid {GLASS.gold};
}}
QMainWindow#comPortMapperWindow QWidget#glassBackdrop QPushButton#stopAction:disabled {{
    color: rgba(127, 29, 29, 0.62);
    background: rgba(254, 226, 226, 0.50);
    border: 1px dashed rgba(185, 28, 28, 0.36);
    font-weight: 640;
}}
QMainWindow#comPortMapperWindow QWidget#glassBackdrop QCheckBox {{
    color: #261E21;
    font-weight: 600;
    spacing: 7px;
}}
QMainWindow#comPortMapperWindow QWidget#glassBackdrop QCheckBox::indicator {{
    width: 15px;
    height: 15px;
    background: #ffffff;
    border: 1.5px solid rgba(122, 2, 25, 0.55);
    border-radius: 4px;
}}
QMainWindow#comPortMapperWindow QWidget#glassBackdrop QCheckBox::indicator:checked {{
    background: {GLASS.maroon};
    border: 1.5px solid {GLASS.maroon_dark};
}}
QMainWindow#comPortMapperWindow QWidget#glassBackdrop QCheckBox:focus {{
    color: {GLASS.maroon_dark};
}}
QMainWindow#comPortMapperWindow QWidget#glassBackdrop QTableWidget#portTable {{
    background: rgba(255, 255, 255, 0.94);
    alternate-background-color: rgba(250, 245, 241, 0.88);
    border: 1px solid rgba(122, 2, 25, 0.18);
    border-radius: 11px;
    gridline-color: rgba(122, 2, 25, 0.10);
    selection-background-color: rgba(122, 2, 25, 0.11);
    selection-color: #261E21;
    font-size: 11px;
}}
QMainWindow#comPortMapperWindow QWidget#glassBackdrop QTableWidget#portTable::item {{
    padding: 4px 6px;
}}
QMainWindow#comPortMapperWindow QWidget#glassBackdrop QTableWidget#portTable QHeaderView::section {{
    background: #f6eeeb;
    border: none;
    border-right: 1px solid rgba(122, 2, 25, 0.12);
    border-bottom: 1.5px solid rgba(122, 2, 25, 0.24);
    padding: 6px 7px;
    color: {GLASS.maroon_dark};
    font-size: 10.5px;
    font-weight: 720;
}}
QMainWindow#comPortMapperWindow QWidget#glassBackdrop QPlainTextEdit#detailsConsole {{
    background: rgba(255, 255, 255, 0.94);
    color: #261E21;
    border-radius: 11px;
    border: 1px solid rgba(122, 2, 25, 0.18);
    padding: 7px 10px;
    font-family: Consolas, "Cascadia Mono", monospace;
    font-size: 10.5px;
    selection-background-color: rgba(122, 2, 25, 0.20);
    selection-color: #261E21;
}}
QMainWindow#comPortMapperWindow QWidget#glassBackdrop QPlainTextEdit#console {{
    background: #251a1e;
    color: #fff3d1;
    border-radius: 11px;
    border: 1px solid rgba(253, 181, 21, 0.34);
    padding: 6px 8px;
    font-family: Consolas, "Cascadia Mono", monospace;
    font-size: 10px;
    selection-background-color: {GLASS.maroon};
    selection-color: #ffffff;
}}
QMainWindow#comPortMapperWindow QStatusBar {{
    background: rgba(255, 252, 250, 0.92);
    border-top: 1px solid rgba(122, 2, 25, 0.16);
    color: #4f4144;
    font-size: 11px;
    padding: 2px 10px;
}}
"""


class SweepWorker(QtCore.QObject):
    result_ready = QtCore.Signal(object)
    progress = QtCore.Signal(str)
    finished = QtCore.Signal()
    failed = QtCore.Signal(object)

    def __init__(self, *, enhanced_only: bool, store, ms2_port: PortProbeResult | None = None) -> None:
        super().__init__()
        self._enhanced_only = enhanced_only
        self._ms2_port = ms2_port
        self._store = store
        self._stop_requested = False

    @QtCore.Slot()
    def run(self) -> None:
        try:
            with self._store.operation_lease():
                pending = describe_pending("com_port_mapper", self._store)
                if pending.kind != "none":
                    raise RuntimeError(f"Port probes skipped. {pending.message}")
                if self._stop_requested:
                    return
                if self._ms2_port is not None:
                    result = test_ms2_port(self._ms2_port, stop_requested=lambda: self._stop_requested)
                    if not self._stop_requested:
                        self.result_ready.emit(result)
                else:
                    results = sweep_ports(
                        enhanced_only=self._enhanced_only,
                        progress=self._on_progress,
                        stop_requested=lambda: self._stop_requested,
                    )
                    for result in results:
                        self.result_ready.emit(result)
        except Exception as exc:
            self.failed.emit(exc)
        finally:
            self.finished.emit()

    def stop(self) -> None:
        self._stop_requested = True

    def _on_progress(self, index: int, total: int, port: str) -> None:
        self.progress.emit(f"Scanning {port} ({index}/{total})")


class MainWindow(QtWidgets.QMainWindow):
    COLUMN_HEADERS = [
        "Port",
        "Description",
        "Adapter",
        "Detected Device",
        "Confidence",
        "Protocol",
        "Notes",
    ]
    _DEFAULT_WINDOW_SIZE = (1280, 800)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("comPortMapperWindow")
        self.setWindowTitle("RapidPy COM Port Mapper")
        self.setAccessibleName("RapidPy COM Port Mapper")
        self.setMinimumSize(960, 620)
        self.resize(*self._DEFAULT_WINDOW_SIZE)
        self._worker_thread: QtCore.QThread | None = None
        self._worker: SweepWorker | None = None
        self._safety_store = HardwareSafetyStore(default_safety_path())
        self._probe_release_error = None
        self._worker_failed = False
        self._probe_stop_requested = False
        self._closing = False
        self._release_pending = False
        self._release_runner = LifecycleRunner(self)
        self._release_runner.finished.connect(self._probe_release_finished)
        self._results_by_port: dict[str, PortProbeResult] = {}
        self._build_ui()
        self._apply_module_style_overrides()
        self._wire_events()
        self._update_probe_capabilities()
        self._refresh_summary_metrics()
        self._startup_sweep = QtCore.QTimer(self, singleShot=True, interval=150)
        self._startup_sweep.timeout.connect(self.start_sweep)
        self._startup_sweep.start()

    def _fit_to_screen(self, screen: QtGui.QScreen | None = None) -> None:
        target_screen = screen or self.screen() or QtWidgets.QApplication.primaryScreen()
        if target_screen is None:
            return
        area = target_screen.availableGeometry()
        width, height = workspace_window_size(
            area,
            (self.width(), self.height()),
            (min(960, area.width()), min(620, area.height())),
        )
        self.setMinimumSize(min(960, area.width()), min(620, area.height()))
        self.setMaximumSize(area.width(), area.height())
        if not (self.isMaximized() or self.isFullScreen()):
            self.resize(width, height)

    @staticmethod
    def _make_card_header(
        eyebrow: str,
        title: str,
        trailing: QtWidgets.QWidget | None = None,
    ) -> QtWidgets.QHBoxLayout:
        row = QtWidgets.QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)
        text_col = QtWidgets.QVBoxLayout()
        text_col.setContentsMargins(0, 0, 0, 0)
        text_col.setSpacing(1)
        eyebrow_lbl = QtWidgets.QLabel(eyebrow)
        eyebrow_lbl.setObjectName("sectionEyebrow")
        title_lbl = QtWidgets.QLabel(title)
        title_lbl.setObjectName("cardTitle")
        text_col.addWidget(eyebrow_lbl)
        text_col.addWidget(title_lbl)
        row.addLayout(text_col, stretch=1)
        if trailing is not None:
            row.addWidget(trailing, 0, QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter)
        return row

    @staticmethod
    def _make_metric_tile(
        key: str,
        initial_value: str,
        subtext: str,
        *,
        accent: str = "",
        emphasis: str = "",
    ) -> tuple[QtWidgets.QFrame, QtWidgets.QLabel, QtWidgets.QLabel]:
        tile = QtWidgets.QFrame()
        tile.setObjectName("metricTile")
        if accent:
            tile.setProperty("accent", accent)
        layout = QtWidgets.QVBoxLayout(tile)
        layout.setContentsMargins(10, 5, 10, 5)
        layout.setSpacing(0)
        key_lbl = QtWidgets.QLabel(key)
        key_lbl.setObjectName("metricKey")
        val_lbl = QtWidgets.QLabel(initial_value)
        val_lbl.setObjectName("metricValue")
        if emphasis:
            val_lbl.setProperty("emphasis", emphasis)
        sub_lbl = QtWidgets.QLabel(subtext)
        sub_lbl.setObjectName("metricSub")
        layout.addWidget(key_lbl)
        layout.addWidget(val_lbl)
        layout.addWidget(sub_lbl)
        return tile, val_lbl, sub_lbl

    def _build_ui(self) -> None:
        workspace = QtWidgets.QWidget(self)
        workspace_layout = QtWidgets.QVBoxLayout(workspace)
        workspace_layout.setContentsMargins(0, 0, 0, 0)
        workspace_layout.setSpacing(8)
        self._safety_banner = SafetyBanner(self)
        self._safety_banner.label.setWordWrap(True)
        workspace_layout.addWidget(self._safety_banner)

        self._header = install_glass_shell(
            self,
            workspace,
            title="COM Port Mapper",
            subtitle="Sweep RAPID serial devices, identify likely instrument roles, and verify ADwin board liveness",
            badge="SERIAL MAPPER",
            margins=10,
        )
        icon = load_app_icon(_ICON_NAME, _ASSETS_DIR)
        if not icon.isNull():
            brand_mark = QtWidgets.QLabel(self._header)
            brand_mark.setObjectName("brandMark")
            brand_mark.setPixmap(icon.pixmap(36, 36))
            brand_mark.setFixedSize(38, 38)
            brand_mark.setAccessibleName("COM Port Mapper icon")
            header_layout = self._header.layout()
            if isinstance(header_layout, QtWidgets.QHBoxLayout):
                header_layout.insertWidget(0, brand_mark)

        # Always-visible primary Sweep & STOP controls in the top header
        self.sweep_btn = QtWidgets.QPushButton("Sweep Ports")
        self.sweep_btn.setObjectName("accent")
        self.sweep_btn.setAccessibleName("Sweep COM ports")
        self.sweep_btn.setToolTip("Scan all visible Windows COM ports and probe known RAPID protocols.")

        self.stop_btn = QtWidgets.QPushButton("Stop")
        self.stop_btn.setObjectName("stopAction")
        self.stop_btn.setEnabled(False)
        self.stop_btn.setAccessibleName("Stop COM port sweep")
        self.stop_btn.setToolTip("Abort the active COM port sweep after the current probe finishes.")

        self._header.trailing.addWidget(self.sweep_btn)
        self._header.trailing.addWidget(self.stop_btn)

        # Top live summary telemetry strip (most important live overview at top)
        summary_strip = QtWidgets.QFrame()
        summary_strip.setObjectName("summaryStrip")
        summary_layout = QtWidgets.QHBoxLayout(summary_strip)
        summary_layout.setContentsMargins(8, 6, 8, 6)
        summary_layout.setSpacing(8)

        ports_tile, self._metric_ports_val, self._metric_ports_sub = self._make_metric_tile(
            "PORTS LISTED", "0", "Windows COM adapters", accent="teal"
        )
        matched_tile, self._metric_matched_val, self._metric_matched_sub = self._make_metric_tile(
            "HIGH-CONFIDENCE MATCHES", "0", "Verified RAPID protocols", accent="maroon", emphasis="maroon"
        )
        blocked_tile, self._metric_blocked_val, self._metric_blocked_sub = self._make_metric_tile(
            "BUSY / BLOCKED PORTS", "0", "Open in another process", accent="danger"
        )
        adwin_tile, self._metric_adwin_val, self._metric_adwin_sub = self._make_metric_tile(
            "ADWIN BOARD", "Not checked", "Click Check ADwin Board", accent="gold"
        )
        for tile in (ports_tile, matched_tile, blocked_tile, adwin_tile):
            summary_layout.addWidget(tile, stretch=1)
        apply_glass_shadow(summary_strip, blur=20, offset_y=4, alpha=24)
        workspace_layout.addWidget(summary_strip)

        # Main horizontal splitter: primary table/inspector on left-or-right?
        # Keep controls rail on left (compact, scrollable) and largest live port table on right
        main_splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal)
        main_splitter.setChildrenCollapsible(False)
        main_splitter.setHandleWidth(8)

        # ---- Left Rail: Grouped Titled Cards ----
        left_scroll = QtWidgets.QScrollArea()
        left_scroll.setObjectName("panelScroll")
        left_scroll.setWidgetResizable(True)
        left_scroll.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
        left_scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        left_scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        left_scroll.setMinimumWidth(332)
        left_scroll.setMaximumWidth(420)

        left_container = QtWidgets.QWidget()
        left_container.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Ignored,
            QtWidgets.QSizePolicy.Policy.Preferred,
        )
        left_rail = QtWidgets.QVBoxLayout(left_container)
        left_rail.setContentsMargins(2, 2, 4, 2)
        left_rail.setSpacing(6)

        # Card 1: Sweep Scope & Status
        sweep_card = QtWidgets.QFrame()
        sweep_card.setObjectName("card")
        sweep_layout = QtWidgets.QVBoxLayout(sweep_card)
        sweep_layout.setContentsMargins(12, 9, 12, 9)
        sweep_layout.setSpacing(6)
        sweep_layout.addLayout(self._make_card_header("SERIAL SWEEP", "Probe Status & Scope"))

        self.status_label = QtWidgets.QLabel()
        self.status_label.setObjectName("statusChip")
        self.status_label.setWordWrap(True)
        _set_semantic_chip(self.status_label, "Ready", "ready", accessible_name="Sweep status", show_prefix=False)
        sweep_layout.addWidget(self.status_label)

        self.enhanced_only = QtWidgets.QCheckBox("Probe only enhanced / PCI serial adapters")
        self.enhanced_only.setChecked(False)
        self.enhanced_only.setAccessibleName(
            "Probe only enhanced or PCI serial adapters (skips USB gaussmeter search)"
        )
        self.enhanced_only.setToolTip(
            "Limit active serial probing to PCI/enhanced adapters; USB gaussmeter ports are skipped."
        )
        sweep_layout.addWidget(self.enhanced_only)

        filter_hint = QtWidgets.QLabel("When enabled, skips USB gaussmeter search during active probing.")
        filter_hint.setObjectName("hint")
        filter_hint.setWordWrap(True)
        filter_hint.setContentsMargins(22, 0, 0, 0)
        sweep_layout.addWidget(filter_hint)

        self.capability_label = QtWidgets.QLabel()
        self.capability_label.setObjectName("valuePill")
        self.capability_label.setWordWrap(True)
        self.capability_label.setAccessibleName("Gaussmeter probe capability")
        sweep_layout.addWidget(self.capability_label)

        note = QtWidgets.QLabel(
            "High-confidence auto-identification covers motor controllers, SQUID, and gaussmeter ports when the "
            "legacy gm0.dll driver is available. To confirm a Bartington MS2, select its port and run the MS2 test "
            "with the meter’s Measure/Zero toggle centered."
        )
        note.setObjectName("scopeNote")
        note.setWordWrap(True)
        sweep_layout.addWidget(note)
        apply_glass_shadow(sweep_card, blur=24, offset_y=6, alpha=26)
        left_rail.addWidget(sweep_card)

        # Card 2: ADwin Board Diagnostics
        adwin_card = QtWidgets.QFrame()
        adwin_card.setObjectName("card")
        adwin_layout = QtWidgets.QVBoxLayout(adwin_card)
        adwin_layout.setContentsMargins(12, 9, 12, 9)
        adwin_layout.setSpacing(6)

        self._check_adwin_btn = QtWidgets.QPushButton("Check ADwin Board")
        self._check_adwin_btn.setAccessibleName("Check ADwin Board")
        self._check_adwin_btn.setToolTip("Check adwin64/32 DLL presence, BTL firmware folder, and board Test_Version.")
        self._check_adwin_btn.clicked.connect(self._check_adwin)
        adwin_layout.addLayout(
            self._make_card_header("AF / ADWIN HARDWARE", "ADwin Board", self._check_adwin_btn)
        )

        self.adwin_status_label = QtWidgets.QLabel()
        self.adwin_status_label.setObjectName("valuePill")
        self.adwin_status_label.setWordWrap(True)
        _set_semantic_chip(
            self.adwin_status_label,
            "Not checked",
            "neutral",
            accessible_name="ADwin board status",
            show_prefix=False,
        )
        adwin_layout.addWidget(self.adwin_status_label)
        apply_glass_shadow(adwin_card, blur=24, offset_y=6, alpha=26)
        left_rail.addWidget(adwin_card)

        # Card 3: Probe Console
        console_card = QtWidgets.QFrame()
        console_card.setObjectName("card")
        console_layout = QtWidgets.QVBoxLayout(console_card)
        console_layout.setContentsMargins(12, 9, 12, 9)
        console_layout.setSpacing(6)
        console_layout.addLayout(self._make_card_header("ACTIVITY LOG", "Probe Console"))

        self.console = QtWidgets.QPlainTextEdit()
        self.console.setObjectName("console")
        self.console.setReadOnly(True)
        self.console.setMinimumHeight(96)
        self.console.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Expanding,
            QtWidgets.QSizePolicy.Policy.Ignored,
        )
        self.console.setAccessibleName("COM port probe console log")
        self.console.setPlaceholderText("Sweep progress and matched device summaries appear here.")
        console_layout.addWidget(self.console, stretch=1)
        apply_glass_shadow(console_card, blur=24, offset_y=6, alpha=26)
        left_rail.addWidget(console_card, stretch=1)

        left_scroll.setWidget(left_container)
        main_splitter.addWidget(left_scroll)

        # ---- Right Main Area: Live Port Table (Largest) + Selected Port Inspector ----
        right_splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Vertical)
        right_splitter.setChildrenCollapsible(False)
        right_splitter.setHandleWidth(8)

        table_card = QtWidgets.QFrame()
        table_card.setObjectName("liveHeroCard")
        table_layout = QtWidgets.QVBoxLayout(table_card)
        table_layout.setContentsMargins(14, 12, 14, 12)
        table_layout.setSpacing(9)

        table_actions = QtWidgets.QWidget()
        table_actions_row = QtWidgets.QHBoxLayout(table_actions)
        table_actions_row.setContentsMargins(0, 0, 0, 0)
        table_actions_row.setSpacing(8)
        self._table_count_pill = QtWidgets.QLabel("0 ports")
        self._table_count_pill.setObjectName("metaPill")
        self.copy_btn = QtWidgets.QPushButton("Copy Selected")
        self.copy_btn.setAccessibleName("Copy selected port details as JSON")
        self.copy_btn.setToolTip("Copy the selected port's full probe metadata as JSON to the clipboard.")
        self.ms2_btn = QtWidgets.QPushButton("Test MS2 on selected port")
        self.ms2_btn.setEnabled(False)
        table_actions_row.addWidget(self._table_count_pill)
        table_actions_row.addWidget(self.copy_btn)
        table_actions_row.addWidget(self.ms2_btn)

        table_layout.addLayout(
            self._make_card_header("LIVE PROBE RESULTS", "Detected Serial Ports", table_actions)
        )

        self.table = QtWidgets.QTableWidget(0, len(self.COLUMN_HEADERS))
        self.table.setObjectName("portTable")
        self.table.setAccessibleName("Detected serial ports table")
        self.table.setHorizontalHeaderLabels(self.COLUMN_HEADERS)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(30)

        header = self.table.horizontalHeader()
        header.setStretchLastSection(True)
        header.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QtWidgets.QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(4, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(5, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(6, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        table_layout.addWidget(self.table, stretch=1)
        apply_glass_shadow(table_card, blur=26, offset_y=6, alpha=28)
        right_splitter.addWidget(table_card)

        details_card = QtWidgets.QFrame()
        details_card.setObjectName("card")
        details_layout = QtWidgets.QVBoxLayout(details_card)
        details_layout.setContentsMargins(14, 11, 14, 11)
        details_layout.setSpacing(7)
        details_hint = QtWidgets.QLabel("Select a port row above to inspect HWID, location, and raw response")
        details_hint.setObjectName("hint")
        details_hint.setWordWrap(True)
        details_layout.addLayout(
            self._make_card_header("PORT INSPECTOR", "Selected Port Details", details_hint)
        )

        self.details = QtWidgets.QPlainTextEdit()
        self.details.setObjectName("detailsConsole")
        self.details.setReadOnly(True)
        self.details.setMinimumHeight(145)
        self.details.setAccessibleName("Selected port details")
        self.details.setPlaceholderText("No port selected. Click any row in Detected Serial Ports to inspect full metadata.")
        details_layout.addWidget(self.details, stretch=1)
        apply_glass_shadow(details_card, blur=24, offset_y=6, alpha=26)
        right_splitter.addWidget(details_card)

        right_splitter.setStretchFactor(0, 5)
        right_splitter.setStretchFactor(1, 3)
        right_splitter.setSizes([355, 245])

        main_splitter.addWidget(right_splitter)
        main_splitter.setStretchFactor(0, 0)
        main_splitter.setStretchFactor(1, 1)
        main_splitter.setSizes([356, 896])

        workspace_layout.addWidget(main_splitter, stretch=1)

        # Status bar
        status_bar = self.statusBar()
        status_bar.setSizeGripEnabled(True)
        status_bar.showMessage("Ready — Sweep COM ports to map RAPID serial devices before launching subsystem apps.")

        # Preserve the control tab order across the new panels.
        self.setTabOrder(self.enhanced_only, self.sweep_btn)
        self.setTabOrder(self.sweep_btn, self.stop_btn)
        self.setTabOrder(self.stop_btn, self.copy_btn)
        self.setTabOrder(self.copy_btn, self._check_adwin_btn)
        self.setTabOrder(self._check_adwin_btn, self.console)
        self.setTabOrder(self.console, self.table)
        self.setTabOrder(self.table, self.ms2_btn)
        self.setTabOrder(self.ms2_btn, self.details)
        self.enhanced_only.setFocus()

        # Initial header semantic status chip
        _set_semantic_chip(self._header.status_chip, "Idle", "ready", accessible_name="COM Port Mapper status")

    def _apply_module_style_overrides(self) -> None:
        self.setStyleSheet(self.styleSheet() + COM_PORT_MAPPER_QSS)

    def _refresh_summary_metrics(self) -> None:
        total = len(self._results_by_port)
        high_confidence = sum(1 for result in self._results_by_port.values() if result.confidence == "High")
        blocked = sum(1 for result in self._results_by_port.values() if result.confidence == "Blocked")
        hints = sum(1 for result in self._results_by_port.values() if result.confidence == "Hint")

        self._metric_ports_val.setText(str(total))
        self._metric_ports_sub.setText(
            f"{hints} legacy hint(s)" if hints else "Windows COM adapters"
        )
        self._metric_matched_val.setText(str(high_confidence))
        self._metric_matched_sub.setText(
            "Verified RAPID protocols" if high_confidence else "No verified matches yet"
        )
        self._metric_blocked_val.setText(str(blocked))
        self._metric_blocked_val.setProperty("emphasis", "danger" if blocked > 0 else "")
        style = self._metric_blocked_val.style()
        style.unpolish(self._metric_blocked_val)
        style.polish(self._metric_blocked_val)
        self._metric_blocked_sub.setText(
            "Open in another process" if blocked else "No busy ports in results"
        )
        port_word = "port" if total == 1 else "ports"
        self._table_count_pill.setText(f"{total} {port_word}")

    @QtCore.Slot()
    def _check_adwin(self) -> None:
        """Probe ADwin DLL presence, BTL path, and board liveness."""
        if not self._can_probe():
            return
        try:
            with self._safety_store.operation_lease():
                if self._can_probe():
                    self._probe_adwin()
        except Exception as exc:
            self._report_probe_error(exc)

    def _probe_adwin(self) -> None:
        lines: list[str] = []
        try:
            from rapidpy_common.adwin_af import (
                AdwinAFController, AdwinBoardConfig, AdwinError,
                _find_adwin_btl_folder,
            )
        except ImportError as exc:
            _set_semantic_chip(
                self.adwin_status_label,
                f"Import error: {exc}",
                "error",
                accessible_name="ADwin board status",
                show_prefix=False,
            )
            self._metric_adwin_val.setText("Error")
            self._metric_adwin_sub.setText("ADwin module import failed")
            return

        # 1. DLL check
        import struct
        dll_name = "adwin32.dll" if struct.calcsize("P") == 4 else "adwin64.dll"
        try:
            import ctypes
            ctypes.WinDLL(f"C:\\Windows\\{dll_name}")
            lines.append(f"✓ DLL: {dll_name}")
        except OSError:
            try:
                ctypes.WinDLL(dll_name)
                lines.append(f"✓ DLL: {dll_name} (PATH)")
            except OSError:
                lines.append(f"✗ DLL: {dll_name} not found — install ADwin driver")
                _set_semantic_chip(
                    self.adwin_status_label,
                    "\n".join(lines),
                    "unavailable",
                    accessible_name="ADwin board status",
                    show_prefix=False,
                )
                self._metric_adwin_val.setText("No DLL")
                self._metric_adwin_sub.setText(f"{dll_name} not installed")
                return

        # 2. BTL path
        btl_folder = _find_adwin_btl_folder()
        if btl_folder:
            lines.append(f"✓ BTL: {btl_folder}")
        else:
            lines.append("✗ BTL: auto-detect failed — set path manually in ADwin app")

        # 3. Board liveness (Test_Version)
        level = "error"
        metric_val = "Error"
        metric_sub = "Board check failed"
        try:
            ctrl = AdwinAFController(AdwinBoardConfig())
            ver = ctrl.test_version()
            if ver == 0:
                lines.append("● Board: connected but not booted (Test_Version = 0)")
                level = "warning"
                metric_val = "Not booted"
                metric_sub = "USB connected · Test_Version = 0"
            else:
                lines.append(f"✓ Board: live (Test_Version = {ver})")
                level = "ready" if btl_folder else "warning"
                metric_val = f"Live (v{ver})"
                metric_sub = "ADwin responding to Test_Version"
        except AdwinError as exc:
            lines.append(f"✗ Board: {exc}")
            level = "error"
            metric_val = "Unavailable"
            metric_sub = "Board did not respond"
        except Exception as exc:
            lines.append(f"✗ Board: unexpected error — {exc}")
            level = "error"
            metric_val = "Error"
            metric_sub = "Unexpected board error"

        _set_semantic_chip(
            self.adwin_status_label,
            "\n".join(lines),
            level,
            accessible_name="ADwin board status",
            show_prefix=False,
        )
        self._metric_adwin_val.setText(metric_val)
        self._metric_adwin_sub.setText(metric_sub)

    def _wire_events(self) -> None:
        self.sweep_btn.clicked.connect(self.start_sweep)
        self.stop_btn.clicked.connect(self.stop_sweep)
        self.copy_btn.clicked.connect(self.copy_selected)
        self.ms2_btn.clicked.connect(self.start_ms2_test)
        self.table.itemSelectionChanged.connect(self._update_details)
        self.enhanced_only.toggled.connect(self._update_probe_capabilities)

    @QtCore.Slot()
    def start_sweep(self) -> None:
        if self._worker_thread is not None or not self._can_probe():
            return
        self._results_by_port.clear()
        self.table.setRowCount(0)
        self.details.clear()
        self.console.clear()
        self._refresh_summary_metrics()
        self._update_probe_capabilities()
        self._set_status("Scanning COM ports...", level="active")
        self._start_worker()

    @QtCore.Slot()
    def start_ms2_test(self) -> None:
        rows = self.table.selectionModel().selectedRows()
        if self._worker_thread is not None or not rows or not self._can_probe():
            return
        port = self.table.item(rows[0].row(), 0).text()
        self._set_status(f"Testing {port} for MS2 (up to 51 seconds)…")
        self._start_worker(self._results_by_port[port])

    def _start_worker(self, ms2_port: PortProbeResult | None = None) -> None:
        self._worker_failed = False
        self._probe_stop_requested = False
        self.sweep_btn.setEnabled(False)
        self.ms2_btn.setEnabled(False)
        self.stop_btn.setEnabled(True)

        self._worker_thread = QtCore.QThread(self)
        self._worker = SweepWorker(
            enhanced_only=self.enhanced_only.isChecked(), store=self._safety_store, ms2_port=ms2_port,
        )
        self._worker.moveToThread(self._worker_thread)
        self._worker_thread.started.connect(self._worker.run)
        self._worker.result_ready.connect(self._show_ms2_result if ms2_port is not None else self._append_result)
        self._worker.progress.connect(self._log_progress)
        self._worker.failed.connect(self._report_probe_error)
        if ms2_port is None:
            self._worker.finished.connect(self._finish_sweep)
        self._worker.finished.connect(self._worker_thread.quit, QtCore.Qt.ConnectionType.DirectConnection)
        self._worker_thread.finished.connect(self._worker.deleteLater)
        self._worker_thread.finished.connect(self._clear_worker_refs)
        self._worker_thread.finished.connect(self._worker_thread.deleteLater)
        self._worker_thread.start()

    @QtCore.Slot()
    def stop_sweep(self) -> None:
        if self._worker is None:
            return
        self._worker.stop()
        self._probe_stop_requested = True
        self.stop_btn.setEnabled(False)
        self._set_status("Stopping port probes…", level="warning")
        self.console.appendPlainText("Stop requested. Finishing the current probe step.")

    def copy_selected(self) -> None:
        selected = self.table.selectionModel().selectedRows()
        if not selected:
            QtWidgets.QMessageBox.information(self, "No Selection", "Select a row first.")
            return
        row = selected[0].row()
        port = self.table.item(row, 0).text()
        result = self._results_by_port.get(port)
        if result is None:
            return
        payload_dict = asdict(result)
        payload_dict.pop("legacy_hints", None)
        payload = json.dumps(payload_dict, indent=2)
        QtWidgets.QApplication.clipboard().setText(payload)
        self.console.appendPlainText(f"Copied details for {port} to the clipboard.")

    def _append_result(self, result: PortProbeResult) -> None:
        self._results_by_port[result.port] = result
        matching_items = self.table.findItems(result.port, QtCore.Qt.MatchFlag.MatchExactly)
        existing = next((item for item in matching_items if item.column() == 0), None)
        if existing is None:
            row = self.table.rowCount()
            self.table.insertRow(row)
        else:
            row = existing.row()
        values = [
            result.port,
            result.description or "-",
            result.adapter_family,
            result.detected_device,
            result.confidence,
            result.protocol or "-",
            result.notes or "-",
        ]
        mono_font = QtGui.QFontDatabase.systemFont(QtGui.QFontDatabase.SystemFont.FixedFont)
        bold_font = QtGui.QFont(self.font())
        bold_font.setBold(True)
        for column, value in enumerate(values):
            item = QtWidgets.QTableWidgetItem(value)
            if column in (0, 3, 4, 5):
                item.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
            if column == 0:
                item.setFont(mono_font)
            elif column in (3, 4) and result.confidence in ("High", "Blocked"):
                item.setFont(bold_font)
            self.table.setItem(row, column, item)
        if result.confidence == "High":
            for column in range(len(values)):
                self.table.item(row, column).setBackground(QtGui.QColor(254, 249, 224))
                if column in (0, 3, 4):
                    self.table.item(row, column).setForeground(QtGui.QColor("#4C0010"))
        elif result.confidence == "Blocked":
            for column in range(len(values)):
                self.table.item(row, column).setBackground(QtGui.QColor(254, 229, 229))
                if column in (0, 3, 4):
                    self.table.item(row, column).setForeground(QtGui.QColor("#7f1d1d"))

        summary = f"{result.port}: {result.detected_device}"
        if result.protocol:
            summary += f" [{result.protocol}]"
        self.console.appendPlainText(summary)
        self._refresh_summary_metrics()

    def _show_ms2_result(self, result: PortProbeResult) -> None:
        previous = self._results_by_port[result.port]
        if result.confidence == "High" or previous.confidence != "High":
            self._append_result(result)
            self._update_details()
        else:
            self.console.appendPlainText(f"{result.port}: {result.notes} {result.raw_response}".strip())
        self._set_status(f"{result.port}: {result.detected_device}")

    def _log_progress(self, message: str) -> None:
        self._set_status(message, level="active")

    def _finish_sweep(self) -> None:
        self.sweep_btn.setEnabled(True)
        self.stop_btn.setEnabled(False)
        if self._closing or self._worker_failed or self._probe_stop_requested:
            return
        high_confidence = sum(1 for result in self._results_by_port.values() if result.confidence == "High")
        blocked = sum(1 for result in self._results_by_port.values() if result.confidence == "Blocked")
        level = "warning" if blocked > 0 else "ready"
        self._set_status(f"Sweep complete. {high_confidence} high-confidence match(es).", level=level)
        self.console.appendPlainText(self.status_label.text())
        self._refresh_summary_metrics()

    def _clear_worker_refs(self) -> None:
        self._worker = None
        self._worker_thread = None
        self.sweep_btn.setEnabled(True)
        self.stop_btn.setEnabled(False)
        self._update_details()
        if self._closing:
            self.close()
        elif self._probe_stop_requested and not self._worker_failed:
            self._set_status("Port probes stopped.")

    def _can_probe(self) -> bool:
        pending = describe_pending("com_port_mapper", self._safety_store)
        self._safety_banner.show_status(pending)
        if pending.kind != "none":
            self._set_status(f"Probes skipped. {pending.message}", "warning")
            return False
        if self._probe_release_error is not None:
            self._set_status("Close the previous probe connection before scanning again.", "error")
            return False
        return not self._closing

    @QtCore.Slot(object)
    def _report_probe_error(self, exc) -> None:
        self._worker_failed = True
        if isinstance(exc, ProbeReleaseError):
            self._probe_release_error = exc
        pending = describe_pending("com_port_mapper", self._safety_store)
        self._safety_banner.show_status(pending)
        message = str(exc) if pending.kind == "none" else f"Probes skipped. {pending.message}"
        if pending.kind == "none" and isinstance(exc, HardwareSafetyError):
            message = "Probes skipped. The instrument is busy or its safety file could not be checked."
        self._set_status(message, "error")

    def closeEvent(self, event: QtGui.QCloseEvent) -> None:
        if self._startup_sweep.isActive():
            self._startup_sweep.stop()
        self._closing = True
        if self._release_pending:
            event.ignore()
            return
        if self._worker_thread is not None:
            if not self._worker_thread.isFinished():
                self._worker.stop()
                self._worker_thread.wait(500)
            self._set_status("Waiting for the current port probe to finish.", "warning")
            event.ignore()
            return
        problem = self._probe_release_error
        if problem is not None:
            self._set_status(str(problem), "error")
            self._release_pending = True
            choice = ask_close_unverified(self, str(problem))
            self._release_pending = False
            if choice == "retry":
                self._release_pending = self._release_runner.start(problem.retry)
                event.ignore()
                return
            if choice == "close_anyway":
                super().closeEvent(event)
                return
            self._closing = False
            event.ignore()
            return
        self._set_status("Port probes stopped.")
        super().closeEvent(event)

    @QtCore.Slot(object)
    def _probe_release_finished(self, result) -> None:
        self._release_pending = False
        if isinstance(result, Exception):
            self.console.appendPlainText(f"Port release failed. {result}")
        else:
            self._probe_release_error = None
        self.close()

    def _set_status(self, message: str, level: str | None = None) -> None:
        resolved = level
        if resolved is None:
            lower = message.lower()
            if "scanning" in lower:
                resolved = "active"
            elif "stopping" in lower or "blocked" in lower:
                resolved = "warning"
            elif "error" in lower or "failed" in lower:
                resolved = "error"
            else:
                resolved = "ready"
        _set_semantic_chip(
            self.status_label,
            message,
            resolved,
            accessible_name="Sweep status",
            show_prefix=False,
        )

        high_confidence = sum(1 for r in self._results_by_port.values() if r.confidence == "High")
        blocked = sum(1 for r in self._results_by_port.values() if r.confidence == "Blocked")
        if resolved == "active":
            header_text = "Scanning"
        elif "stopping" in message.lower():
            header_text = "Stopping sweep..."
        elif "sweep complete" in message.lower():
            if blocked > 0:
                header_text = f"{high_confidence} matched · {blocked} busy"
            else:
                header_text = f"{high_confidence} matched"
        else:
            header_text = message
        _set_semantic_chip(
            self._header.status_chip,
            header_text,
            resolved,
            accessible_name="COM Port Mapper status",
        )
        self.statusBar().showMessage(self.status_label.text())

    def _update_details(self) -> None:
        selected = self.table.selectionModel().selectedRows()
        self.ms2_btn.setEnabled(self._worker_thread is None and bool(selected))
        if not selected:
            self.details.clear()
            return
        row = selected[0].row()
        port = self.table.item(row, 0).text()
        result = self._results_by_port.get(port)
        if result is None:
            self.details.clear()
            return
        payload = [
            f"Port: {result.port}",
            f"Description: {result.description or '-'}",
            f"Manufacturer: {result.manufacturer or '-'}",
            f"Adapter: {result.adapter_family}",
            f"HWID: {result.hwid or '-'}",
            f"Location: {result.location or '-'}",
            f"Detected device: {result.detected_device}",
            f"Confidence: {result.confidence}",
            f"Protocol: {result.protocol or '-'}",
            f"Notes: {result.notes or '-'}",
            f"Raw response: {result.raw_response or '-'}",
        ]
        self.details.setPlainText("\n".join(payload))

    def _update_probe_capabilities(self) -> None:
        # The driver's live status check can open the USB gaussmeter. Only
        # check for the files here and leave device access to the guarded sweep.
        driver = find_gm0_dll()
        if driver is None and find_usb5100_helper() is not None:
            driver = find_usb5100_dll()
        if driver is not None:
            message = f"Gaussmeter driver found at {driver}."
            level = "warning" if self.enhanced_only.isChecked() else "ready"
        else:
            message = "Gaussmeter probing unavailable. The driver files were not found."
            level = "unavailable"
        if self.enhanced_only.isChecked():
            message += " PCI-only filter is on, so USB gaussmeter ports will be skipped."
        _set_semantic_chip(
            self.capability_label,
            message,
            level,
            accessible_name="Gaussmeter probe capability",
            show_prefix=False,
        )


def main() -> int:
    app = QtWidgets.QApplication(sys.argv)
    apply_window_bounds_guard(app)
    apply_glassmorphism_theme(app)
    assets_dir = Path(__file__).resolve().parent.parent / "assets"
    set_app_icon(app, "com_port_mapper_icon.png", assets_dir)
    if '--tray-ports' in sys.argv:
        from .tray_ports import TrayPortsDialog
        try:
            window = TrayPortsDialog()
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            QtWidgets.QMessageBox.warning(None, 'Tray ports unavailable',
                'Check the saved RAPID profile and import the approved XY map in Settings first.')
            return 1
    else:
        window = MainWindow()
    set_app_icon(window, "com_port_mapper_icon.png", assets_dir)
    window.show()
    return app.exec()
