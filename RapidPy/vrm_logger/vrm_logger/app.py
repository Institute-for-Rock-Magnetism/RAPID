from __future__ import annotations

import argparse
import csv
import math
import sys
import threading
import time
import uuid
from collections import deque
from collections.abc import Callable
from dataclasses import replace
from datetime import date, datetime, timezone
from pathlib import Path
from queue import Queue

from rapidpy_common.plots import pg
from PySide6 import QtCore, QtGui, QtWidgets
from serial.tools import list_ports

def _bootstrap_common_imports() -> None:
    root = Path(__file__).resolve().parents[2]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))


def _assets_dir() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS) / "assets"  # type: ignore[attr-defined]
    return asset_directory(
        "vrm_logger_assets",
        Path(__file__).resolve().parent.parent / "assets",
    )


_bootstrap_common_imports()

from . import dock_utils
from .archive import archive_and_commit
from .config import (
    AppConfig, _auto_find_ini, data_folder, default_csv_path, is_install_folder, load_config,
    read_calibration_from_ini,
    save_config, stable_calibration_path,
)
from .designs import DesignHooks, DesignSpec, get_design, resolve_design, resolve_theme
from .designs.umn_soft import (
    current_theme as current_umn_theme,
    restore_workspace_layout,
    save_workspace_layout,
    switch_workspace_view,
)
from .history import VrmSessionSummary
from .history_view import HistoryView
from .models import MeasurementSample, normalize_display_unit
from .session_manifest import load_handoff_context, write_vrm_output_manifest
from .squid_serial import SimulatedSquidClient, SquidCommunicationError, SquidReadCancelled, SquidSerialClient
from rapidpy_common.glass import (
    GLASS,
    apply_glass_shadow,
    apply_glassmorphism_theme,
    install_glass_shell,
)
from rapidpy_common.ui import (
    apply_window_bounds_guard,
    load_app_icon,
    set_app_icon,
    workspace_window_size,
)
from rapidpy_common.resources import asset_directory
from rapidpy_common.paths import absolute_io_path
from rapidpy_common.safety_ui import LifecycleRunner, ask_close_unverified


_PLOT_AXIS_PEN = "#5F5154"
_PLOT_INK = "#261E21"
_TRACE_COLORS: tuple[str, str, str] = ("#7A0219", "#B7791F", "#0F766E")


VRM_GLASS_QSS = f"""
QMainWindow#vrmLoggerWindow QWidget#glassBackdrop QFrame#glassHeader {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 255, 255, 0.90), stop:1 rgba(255, 250, 248, 0.74));
    border: 1px solid rgba(122, 2, 25, 0.20);
    border-radius: 16px;
}}
QMainWindow#vrmLoggerWindow QWidget#glassBackdrop QLabel#glassHeaderTitle {{
    color: {GLASS.maroon_dark};
    font-size: 19px;
    font-weight: 780;
}}
QMainWindow#vrmLoggerWindow QWidget#glassBackdrop QLabel#glassHeaderSubtitle {{
    color: {GLASS.muted};
    font-size: 11px;
}}
QMainWindow#vrmLoggerWindow QWidget#glassBackdrop QLabel#brandMark {{
    background: transparent;
    border: none;
}}
QMainWindow#vrmLoggerWindow QWidget#glassBackdrop QFrame#card {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 255, 255, 0.86), stop:1 rgba(255, 252, 250, 0.70));
    border: 1px solid rgba(255, 255, 255, 0.94);
    border-bottom-color: rgba(122, 2, 25, 0.16);
    border-radius: 15px;
}}
QMainWindow#vrmLoggerWindow QWidget#glassBackdrop QFrame#liveHeroCard {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 255, 255, 0.94), stop:1 rgba(255, 248, 244, 0.80));
    border: 1px solid rgba(122, 2, 25, 0.22);
    border-left: 4px solid {GLASS.maroon};
    border-radius: 15px;
}}
QMainWindow#vrmLoggerWindow QWidget#glassBackdrop QFrame#plotContainer {{
    background: #fffdf9;
    border: 1px solid rgba(122, 2, 25, 0.16);
    border-radius: 11px;
}}
QMainWindow#vrmLoggerWindow QWidget#glassBackdrop QScrollArea#panelScroll,
QMainWindow#vrmLoggerWindow QWidget#glassBackdrop QScrollArea#panelScroll > QWidget > QWidget {{
    background: transparent;
    border: none;
}}
QMainWindow#vrmLoggerWindow QWidget#glassBackdrop QLabel#cardTitle {{
    color: {GLASS.maroon_dark};
    font-size: 13px;
    font-weight: 760;
}}
QMainWindow#vrmLoggerWindow QWidget#glassBackdrop QLabel#sectionEyebrow {{
    color: {GLASS.maroon};
    font-size: 10px;
    font-weight: 760;
    letter-spacing: 0.7px;
}}
QMainWindow#vrmLoggerWindow QWidget#glassBackdrop QLabel#fieldLabel {{
    color: #3d3033;
    font-size: 11px;
    font-weight: 620;
}}
QMainWindow#vrmLoggerWindow QWidget#glassBackdrop QLabel#hint {{
    color: {GLASS.muted};
    font-size: 10.5px;
}}
QMainWindow#vrmLoggerWindow QWidget#glassBackdrop QLabel#metaPill {{
    background: rgba(122, 2, 25, 0.08);
    border: 1px solid rgba(122, 2, 25, 0.18);
    border-radius: 8px;
    padding: 2px 8px;
    color: {GLASS.maroon_dark};
    font-size: 10px;
    font-weight: 700;
}}
QMainWindow#vrmLoggerWindow QWidget#glassBackdrop QLabel#valuePill {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 255, 255, 0.98), stop:1 rgba(253, 248, 244, 0.92));
    border: 1px solid rgba(122, 2, 25, 0.18);
    border-left: 4px solid {GLASS.maroon};
    border-top-left-radius: 4px;
    border-bottom-left-radius: 4px;
    border-top-right-radius: 10px;
    border-bottom-right-radius: 10px;
    padding: 8px 12px;
    color: #261E21;
    font-family: Consolas, "Cascadia Mono", monospace;
    font-size: 15px;
    font-weight: 760;
}}
QMainWindow#vrmLoggerWindow QWidget#glassBackdrop QLabel#valuePill[channel="x"] {{
    border-left: 4px solid {_TRACE_COLORS[0]};
    color: {GLASS.maroon_dark};
}}
QMainWindow#vrmLoggerWindow QWidget#glassBackdrop QLabel#valuePill[channel="y"] {{
    border-left: 4px solid {_TRACE_COLORS[1]};
    color: #5c3d0b;
}}
QMainWindow#vrmLoggerWindow QWidget#glassBackdrop QLabel#valuePill[channel="z"] {{
    border-left: 4px solid {_TRACE_COLORS[2]};
    color: #0b4f4a;
}}
QMainWindow#vrmLoggerWindow QWidget#glassBackdrop QLabel#baselineCaption {{
    color: {GLASS.muted};
    font-size: 9.5px;
    font-weight: 700;
    letter-spacing: 0.6px;
    padding-top: 3px;
}}
QMainWindow#vrmLoggerWindow QWidget#glassBackdrop QLabel#baselinePill {{
    background: rgba(255, 255, 255, 0.72);
    border: 1px solid rgba(122, 2, 25, 0.14);
    border-left: 3px solid rgba(122, 2, 25, 0.28);
    border-top-left-radius: 3px;
    border-bottom-left-radius: 3px;
    border-top-right-radius: 8px;
    border-bottom-right-radius: 8px;
    padding: 3px 9px;
    color: #3d3033;
    font-family: Consolas, "Cascadia Mono", monospace;
    font-size: 10.5px;
    font-weight: 620;
}}
QMainWindow#vrmLoggerWindow QWidget#glassBackdrop QLabel#baselinePill[channel="x"] {{
    border-left: 3px solid rgba(122, 2, 25, 0.55);
}}
QMainWindow#vrmLoggerWindow QWidget#glassBackdrop QLabel#baselinePill[channel="y"] {{
    border-left: 3px solid rgba(183, 121, 31, 0.55);
}}
QMainWindow#vrmLoggerWindow QWidget#glassBackdrop QLabel#baselinePill[channel="z"] {{
    border-left: 3px solid rgba(15, 118, 110, 0.55);
}}
QMainWindow#vrmLoggerWindow QWidget#glassBackdrop QLabel#status {{
    background: rgba(242, 236, 237, 0.92);
    border: 1px solid rgba(73, 59, 62, 0.24);
    border-radius: 10px;
    padding: 6px 10px;
    color: #493b3e;
    font-size: 11px;
    font-weight: 640;
}}
QMainWindow#vrmLoggerWindow QWidget#glassBackdrop QPushButton {{
    min-height: 20px;
    padding: 3px 10px;
    border-radius: 9px;
    font-size: 11px;
    font-weight: 600;
    color: #261E21;
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 255, 255, 0.95), stop:1 rgba(250, 245, 242, 0.82));
    border: 1px solid rgba(122, 2, 25, 0.25);
}}
QMainWindow#vrmLoggerWindow QWidget#glassBackdrop QPushButton:hover {{
    background: #ffffff;
    border-color: rgba(122, 2, 25, 0.50);
}}
QMainWindow#vrmLoggerWindow QWidget#glassBackdrop QPushButton:pressed {{
    background: rgba(242, 228, 224, 0.96);
}}
QMainWindow#vrmLoggerWindow QWidget#glassBackdrop QPushButton:focus {{
    border: 2px solid {GLASS.maroon};
}}
QMainWindow#vrmLoggerWindow QWidget#glassBackdrop QPushButton:disabled {{
    color: #7d6e72;
    background: rgba(246, 241, 241, 0.54);
    border: 1px dashed rgba(122, 2, 25, 0.22);
    font-weight: 500;
}}
QMainWindow#vrmLoggerWindow QWidget#glassBackdrop QPushButton#accent {{
    color: #fff9eb;
    font-weight: 720;
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 {GLASS.maroon}, stop:1 {GLASS.maroon_dark});
    border: 1px solid rgba(76, 0, 16, 0.78);
}}
QMainWindow#vrmLoggerWindow QWidget#glassBackdrop QPushButton#accent:hover {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
        stop:0 #940422, stop:1 #5d0013);
}}
QMainWindow#vrmLoggerWindow QWidget#glassBackdrop QPushButton#accent:focus {{
    border: 2px solid {GLASS.gold};
}}
QMainWindow#vrmLoggerWindow QWidget#glassBackdrop QPushButton#accent:disabled {{
    color: rgba(255, 255, 255, 0.78);
    background: rgba(122, 2, 25, 0.34);
    border: 1px dashed rgba(122, 2, 25, 0.40);
}}
QMainWindow#vrmLoggerWindow QWidget#glassBackdrop QPushButton#secondaryTint:enabled {{
    color: {GLASS.maroon_dark};
    background: rgba(253, 181, 21, 0.28);
    border: 1px solid rgba(180, 120, 10, 0.54);
    font-weight: 700;
}}
QMainWindow#vrmLoggerWindow QWidget#glassBackdrop QPushButton#secondaryTint:hover:enabled {{
    background: rgba(253, 181, 21, 0.42);
    border-color: rgba(180, 120, 10, 0.76);
}}
QMainWindow#vrmLoggerWindow QWidget#glassBackdrop QPushButton#stopAction:enabled {{
    color: #ffffff;
    font-weight: 760;
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #C81E1E, stop:1 #8B1111);
    border: 1px solid #6E0D0D;
}}
QMainWindow#vrmLoggerWindow QWidget#glassBackdrop QPushButton#stopAction:hover:enabled {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 #DC2626, stop:1 #991B1B);
}}
QMainWindow#vrmLoggerWindow QWidget#glassBackdrop QPushButton#stopAction:focus:enabled {{
    border: 2px solid {GLASS.gold};
}}
QMainWindow#vrmLoggerWindow QWidget#glassBackdrop QPushButton#stopAction:disabled {{
    color: #8c4a4a;
    background: rgba(254, 226, 226, 0.42);
    border: 1px dashed rgba(185, 28, 28, 0.36);
    font-weight: 650;
}}
QMainWindow#vrmLoggerWindow QWidget#glassBackdrop QLineEdit,
QMainWindow#vrmLoggerWindow QWidget#glassBackdrop QComboBox,
QMainWindow#vrmLoggerWindow QWidget#glassBackdrop QSpinBox,
QMainWindow#vrmLoggerWindow QWidget#glassBackdrop QDoubleSpinBox {{
    min-height: 19px;
    padding: 2px 8px;
    border-radius: 9px;
    background: rgba(255, 255, 255, 0.92);
    border: 1px solid rgba(122, 2, 25, 0.24);
    color: #261E21;
    selection-background-color: {GLASS.maroon};
    selection-color: #ffffff;
}}
QMainWindow#vrmLoggerWindow QWidget#glassBackdrop QComboBox {{
    padding-right: 28px;
}}
QMainWindow#vrmLoggerWindow QWidget#glassBackdrop QSpinBox,
QMainWindow#vrmLoggerWindow QWidget#glassBackdrop QDoubleSpinBox {{
    padding-right: 26px;
    font-family: Consolas, "Cascadia Mono", monospace;
}}
QMainWindow#vrmLoggerWindow QWidget#glassBackdrop QLineEdit:focus,
QMainWindow#vrmLoggerWindow QWidget#glassBackdrop QComboBox:focus,
QMainWindow#vrmLoggerWindow QWidget#glassBackdrop QSpinBox:focus,
QMainWindow#vrmLoggerWindow QWidget#glassBackdrop QDoubleSpinBox:focus {{
    border: 2px solid {GLASS.maroon};
    background: #ffffff;
}}
QMainWindow#vrmLoggerWindow QWidget#glassBackdrop QLineEdit:disabled,
QMainWindow#vrmLoggerWindow QWidget#glassBackdrop QComboBox:disabled,
QMainWindow#vrmLoggerWindow QWidget#glassBackdrop QSpinBox:disabled,
QMainWindow#vrmLoggerWindow QWidget#glassBackdrop QDoubleSpinBox:disabled {{
    color: #7d6e72;
    background: rgba(246, 241, 241, 0.56);
    border: 1px dashed rgba(122, 2, 25, 0.20);
}}
QMainWindow#vrmLoggerWindow QWidget#glassBackdrop QFrame#card QPlainTextEdit#console {{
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
QMainWindow#vrmLoggerWindow QSplitter::handle {{
    background: transparent;
}}
QMainWindow#vrmLoggerWindow QSplitter::handle:hover {{
    background: rgba(122, 2, 25, 0.16);
    border-radius: 3px;
}}
QStatusBar#vrmStatusBar {{
    background: rgba(255, 250, 248, 0.96);
    border-top: 1px solid rgba(122, 2, 25, 0.18);
    color: #493b3e;
    padding: 2px 12px;
    font-size: 11px;
}}
QStatusBar#vrmStatusBar::item {{
    border: none;
    background: transparent;
}}
QMainWindow#vrmLoggerWindow QStatusBar#vrmStatusBar QLabel#statusBarMeta {{
    background: transparent;
    border: none;
    color: {GLASS.muted};
    font-weight: 600;
    padding: 0px 6px;
}}
"""


class AbsoluteTimeAxis(pg.AxisItem):
    """Top x-axis that displays wall-clock datetime from elapsed-second x values."""

    def __init__(self) -> None:
        super().__init__(orientation="top")
        self._session_start: float = 0.0
        tick_font = QtGui.QFont()
        tick_font.setPointSize(8)
        self.setStyle(tickFont=tick_font, autoExpandTextSpace=False)

    def set_session_start(self, epoch: float) -> None:
        self._session_start = epoch
        self.picture = None  # force redraw
        self.update()

    def tickStrings(self, values: list, scale: float, spacing: float) -> list[str]:
        if not self._session_start:
            return [""] * len(values)
        try:
            span = abs(self.range[1] - self.range[0])
        except Exception:
            span = spacing * max(len(values), 1)
        out = []
        for v in values:
            dt = datetime.fromtimestamp(self._session_start + v)
            if span < 120:          # < 2 min  → HH:MM:SS
                out.append(dt.strftime("%H:%M:%S"))
            elif span < 7_200:      # < 2 h    → HH:MM
                out.append(dt.strftime("%H:%M"))
            elif span < 172_800:    # < 2 days → HH:MM\nMon DD
                out.append(dt.strftime("%H:%M\n%b %d"))
            else:                   # ≥ 2 days → Mon DD\nYYYY
                out.append(dt.strftime("%b %d\n%Y"))
        return out


class AcquisitionWorker(QtCore.QObject):
    sample_ready = QtCore.Signal(object)
    status = QtCore.Signal(str)
    failed = QtCore.Signal(str)
    finished = QtCore.Signal()

    def __init__(
        self,
        client: SquidSerialClient | SimulatedSquidClient,
        interval_s: float,
        spacing_mode: str,
        parent: QtCore.QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._client = client
        self._interval_s = max(interval_s, 0.05)
        self._spacing_mode = spacing_mode
        self._running = True
        self._stop_event = threading.Event()

    @QtCore.Slot()
    def run(self) -> None:
        started = time.monotonic()
        wait_s = self._interval_s
        read_cancellable = getattr(type(self._client), "read_xyz_cancellable", None)
        self.status.emit("Acquisition started.")

        while self._running:
            # Interruptible sleep: wakes immediately when stop() is called
            if self._stop_event.wait(timeout=wait_s):
                break
            if not self._running:
                break

            elapsed = time.monotonic() - started
            try:
                if read_cancellable is not None:
                    x, y, z = read_cancellable(self._client, self._stop_event)
                else:
                    x, y, z = self._client.read_xyz_volts()
            except SquidReadCancelled:
                break
            except (SquidCommunicationError, OSError) as exc:
                self.failed.emit(str(exc))
                break

            if self._stop_event.is_set():
                break
            self.sample_ready.emit(
                MeasurementSample(
                    time_s=elapsed,
                    x_volts=x,
                    y_volts=y,
                    z_volts=z,
                )
            )

            if self._spacing_mode == "Log":
                wait_s = max(wait_s * self._interval_s, 0.05)
            else:
                wait_s = self._interval_s

        self.status.emit("Acquisition stopped.")
        self.finished.emit()

    def stop(self) -> None:
        self._running = False
        self._stop_event.set()  # wake the interruptible sleep immediately


def _run_archive_jobs(jobs: Queue[tuple[Path, str] | None], report: Callable[[str], None]) -> None:
    while (job := jobs.get()) is not None:
        message = archive_and_commit(*job)
        try:
            report(message)
        except RuntimeError:
            pass  # The window may have been destroyed after the shutdown timeout.


class MainWindow(QtWidgets.QMainWindow):
    MAX_POINTS = 2500
    _archive_result = QtCore.Signal(str)
    _search_message = QtCore.Signal(str)

    def __init__(
        self,
        *,
        design: DesignSpec | int | str | None = None,
        theme: str | None = None,
        force_simulated: bool = False,
        persist_layout: bool = True,
    ) -> None:
        super().__init__()
        self._design: DesignSpec | None = get_design(design)
        self._initial_theme: str | None = theme
        self._persist_layout: bool = bool(persist_layout)
        self._design_hooks: DesignHooks | None = None
        self.history_view: HistoryView | None = None
        self._active_view: str = "live"
        self._closing: bool = False
        self._baseline_stop: threading.Event | None = None
        self._search_stop: threading.Event | None = None
        self._search_runner = LifecycleRunner(self)
        self._search_runner.finished.connect(self._search_finished)
        self._search_message.connect(self._append_console, QtCore.Qt.ConnectionType.QueuedConnection)
        self._baseline_runner = LifecycleRunner(self)
        self._baseline_runner.finished.connect(self._baseline_finished)
        self.setWindowTitle("RapidPy VRM Logger")
        if self._design is None:
            self.setObjectName("vrmLoggerWindow")
        self._assets_dir = _assets_dir()

        self._handoff = load_handoff_context()
        self._simulated = force_simulated or (self._handoff.get("nocomm") is True)
        self._client: SquidSerialClient | SimulatedSquidClient | None = None
        if self._simulated:
            self.setWindowTitle("RapidPy VRM Logger — Simulated")
            self._client = SimulatedSquidClient()
        elif self._handoff["association_status"] != "invalid":
            self._client = SquidSerialClient()
        self._config = load_config() if self._client is not None and not self._simulated else AppConfig()
        self._thread: QtCore.QThread | None = None
        self._worker: AcquisitionWorker | None = None
        self._csv_handle = None
        self._csv_writer = None
        self._session_record: dict[str, object] | None = None
        self._archive_jobs: Queue[tuple[Path, str] | None] = Queue()
        self._archive_thread: threading.Thread | None = None
        self._archive_result.connect(self._append_console, QtCore.Qt.ConnectionType.QueuedConnection)

        self._baseline_raw: tuple[float, float, float] | None = None
        self._session_start_epoch: float = 0.0

        self._time = deque(maxlen=self.MAX_POINTS)
        # These buffers always hold baseline-subtracted volts.
        self._x_vals = deque(maxlen=self.MAX_POINTS)
        self._y_vals = deque(maxlen=self.MAX_POINTS)
        self._z_vals = deque(maxlen=self.MAX_POINTS)

        self._build_ui()
        self._apply_style()
        self._load_into_widgets()
        self.unit_combo.currentTextChanged.connect(self._refresh_plot_units)
        for spin in (self.cal_x, self.cal_y, self.cal_z, self.range_fact_spin):
            spin.valueChanged.connect(self._refresh_plot_units)
        self._refresh_plot_units()
        self._mount_history_view()
        if self._simulated or self._client is None:
            for widget in (self.port_combo, self.refresh_btn, self.find_btn, self.connect_btn, self.disconnect_btn):
                widget.setEnabled(False)
        if self._simulated:
            self._set_status("Simulated SQUID ready. Take a baseline to begin.")
        elif self._client is None:
            self.baseline_btn.setEnabled(False)
            self._set_status(f"VRM launch blocked. {self._handoff['error']}")

        # resize() must come after _build_ui() so it isn't overridden by
        # the window's computed minimum size hint during the first show.
        if self._design is not None:
            self.setMinimumSize(960, 640)
            self.resize(1320, 840)
            if self._design.slug == "umn_soft" and self._persist_layout:
                restore_workspace_layout(self)
                if self.isMaximized() or self.isFullScreen():
                    self.showNormal()
                screen = QtWidgets.QApplication.primaryScreen()
                if screen is not None:
                    avail = screen.availableGeometry()
                    max_w, max_h = workspace_window_size(avail, (self.width(), self.height()))
                    if self.width() > max_w or self.height() > max_h:
                        self.resize(max_w, max_h)
        else:
            self.setMinimumSize(960, 640)
            self.resize(1280, 800)

    @property
    def active_view(self) -> str:
        return self._active_view

    def _history_root_dir(self) -> Path:
        raw = self.file_edit.text().strip() if hasattr(self, "file_edit") else ""
        if not raw:
            return data_folder(self._config.output_dir)
        # The field is a CSV filename. Don't stat remote paths on each keystroke.
        return Path(raw).absolute().parent

    def _mount_history_view(self) -> None:
        if (
            self._design is None
            or self._design.slug != "umn_soft"
            or not hasattr(self, "_view_stack")
        ):
            return
        self.history_view = HistoryView(
            self._history_root_dir(),
            self._config.archive_dir,
            theme=current_umn_theme(self),
            include_simulated=self._simulated,
            show_theme_toggle=False,
            show_header_bar=False,
            auto_refresh=False,
            persist_layout=False,
            persist_mode=self._persist_layout,
            current_calibration=self._current_calibration,
            parent=self._view_stack,
        )
        self.history_view.set_display_unit(self.display_unit())
        self.history_view.unit_combo.currentTextChanged.connect(self.set_display_unit)
        live_total = self.plot_panel.total_btn
        history_total = self.history_view.plot_panel.total_btn
        live_total.toggled.connect(history_total.setChecked)
        history_total.toggled.connect(live_total.setChecked)
        self._view_stack.addWidget(self.history_view)
        if self._simulated and self._persist_layout:
            # Practice launches must never read or overwrite live instrument settings.
            self._config.history_dirs = dock_utils.make_layout_settings().value(
                "history/simulated_dirs", [], type=list,
            )
        self._history_timer = QtCore.QTimer(self, singleShot=True, interval=300)
        self._history_timer.timeout.connect(self.history_view.refresh)
        self.history_sidebar.refresh_btn.clicked.connect(self.history_view.refresh)
        self.history_sidebar.session_requested.connect(self._open_history_session)
        self.history_view.scan_started.connect(self._history_timer.stop)
        self.history_view.scan_started.connect(self.history_sidebar.scan_started)
        self.history_view.sessions_changed.connect(self.history_sidebar.set_sessions)
        self.history_view.recording_updated.connect(self.history_sidebar.update_recording)
        self.history_view.set_roots(self._history_root_dir(), self._config.history_dirs)
        self.history_view.refresh()

    def _open_history_session(self, summary: VrmSessionSummary) -> None:
        self.set_active_view("history", session=summary)

    def set_display_unit(self, unit: str) -> None:
        self.unit_combo.setCurrentText(normalize_display_unit(unit))

    def display_unit(self) -> str:
        return self.unit_combo.currentText()

    def set_active_view(self, view_name: str, *, session: VrmSessionSummary | None = None) -> None:
        if self.history_view is None or not hasattr(self, "_view_stack"):
            return
        selected = switch_workspace_view(self, view_name)
        self._active_view = selected
        if selected == "history":
            self.history_view.set_archive_dir(self._config.archive_dir)
            self.history_view.populate_table(session)
            if session is None:
                self.history_view.refresh()

    def _on_session_finalized(self, manifest_path: Path | None) -> None:
        if manifest_path and self._design_hooks and self._design_hooks.on_session_finalized:
            self._design_hooks.on_session_finalized(manifest_path)
        if self.history_view is not None and not self._closing:
            self.history_view.set_recording(None)
            self.history_view.set_roots(self._history_root_dir(), self._config.history_dirs)
            self.history_view.set_archive_dir(self._config.archive_dir)
            self.history_view.refresh()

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

    def _build_ui(self) -> None:
        self.find_btn = QtWidgets.QPushButton("Find SQUID", self)
        self.read_delay_spin = QtWidgets.QDoubleSpinBox()
        self.read_delay_spin.setRange(0.0, 60.0)
        self.read_delay_spin.setDecimals(3)
        self.read_delay_spin.setSuffix(" s")
        self.read_delay_spin.setEnabled(not self._simulated)
        self.read_delay_spin.setAccessibleName("SQUID settle delay per reading in seconds")
        self.read_delay_spin.setToolTip("Wait before each SQUID serial read to allow settling (0.0 to 60.0 s)")

        if self._design is not None:
            self._design_hooks = self._design.build_ui(self, AbsoluteTimeAxis())
            return

        self._build_legacy_ui()

    def _build_legacy_ui(self) -> None:
        workspace = QtWidgets.QWidget(self)
        outer_layout = QtWidgets.QHBoxLayout(workspace)
        outer_layout.setContentsMargins(0, 0, 0, 0)
        outer_layout.setSpacing(0)

        subtitle_text = (
            "Simulated SQUID · CSV output written under SIMULATED"
            if self._simulated
            else "Three-axis SQUID live decay telemetry & CSV session logging"
        )
        header = install_glass_shell(
            self,
            workspace,
            title="VRM Decay Logger",
            subtitle=subtitle_text,
            badge="SQUID VRM",
            margins=8,
        )
        icon = load_app_icon("vrm_icon.png", self._assets_dir)
        if not icon.isNull():
            brand_mark = QtWidgets.QLabel(header)
            brand_mark.setObjectName("brandMark")
            brand_mark.setPixmap(icon.pixmap(34, 34))
            brand_mark.setFixedSize(36, 36)
            brand_mark.setAccessibleName("VRM Decay Logger icon")
            header_layout = header.layout()
            if isinstance(header_layout, QtWidgets.QHBoxLayout):
                header_layout.insertWidget(0, brand_mark)

        header.title_label.setWordWrap(False)
        header.status_chip.hide()

        # Always-visible STOP control pinned in the top header bar.
        self.stop_btn = QtWidgets.QPushButton("Stop Logging")
        self.stop_btn.setObjectName("stopAction")
        self.stop_btn.setMinimumWidth(112)
        self.stop_btn.setEnabled(False)
        self.stop_btn.setAccessibleName("Stop VRM logging")
        self.stop_btn.setToolTip("Stop active SQUID acquisition and finalize the CSV and manifest")
        header.trailing.addWidget(self.stop_btn)

        # ---- Controls (Left scrollable card rail) ----
        self.port_combo = QtWidgets.QComboBox()
        self.port_combo.setAccessibleName("SQUID serial COM port")
        self.port_combo.setToolTip("Serial port connected to the 2G SQUID magnetometer (1200,N,8,1)")
        self.port_combo.setSizeAdjustPolicy(
            QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.port_combo.setMinimumContentsLength(7)

        self.refresh_btn = QtWidgets.QPushButton("Refresh")
        self.refresh_btn.setAccessibleName("Refresh serial ports")
        self.refresh_btn.setToolTip("Rescan available COM serial ports")

        self.connect_btn = QtWidgets.QPushButton("Connect")
        self.connect_btn.setObjectName("accent")
        self.connect_btn.setAccessibleName("Connect to SQUID serial port")

        self.disconnect_btn = QtWidgets.QPushButton("Disconnect")
        self.disconnect_btn.setAccessibleName("Disconnect from SQUID serial port")

        self.interval_spin = QtWidgets.QDoubleSpinBox()
        self.interval_spin.setRange(0.05, 3600.0)
        self.interval_spin.setDecimals(3)
        self.interval_spin.setSuffix(" s")
        self.interval_spin.setAccessibleName("Sampling interval in seconds")
        self.interval_spin.setToolTip("Time between SQUID readings (0.05 to 3600.0 s)")

        self.spacing_combo = QtWidgets.QComboBox()
        self.spacing_combo.addItems(["Linear", "Log"])
        self.spacing_combo.setAccessibleName("Sampling step scale")
        self.spacing_combo.setToolTip("Linear constant interval or logarithmic geometric time spacing")

        self.unit_combo = QtWidgets.QComboBox()
        self.unit_combo.addItems(["Volts", "Moment"])
        self.unit_combo.setAccessibleName("Display units")
        self.unit_combo.setToolTip("Plot and readout units: Volts (V) or calibrated Moment (emu)")

        self.cal_x = QtWidgets.QDoubleSpinBox()
        self.cal_y = QtWidgets.QDoubleSpinBox()
        self.cal_z = QtWidgets.QDoubleSpinBox()
        for axis_name, spin in (("X", self.cal_x), ("Y", self.cal_y), ("Z", self.cal_z)):
            spin.setRange(-1_000_000.0, 1_000_000.0)
            spin.setDecimals(6)
            spin.setMinimumWidth(84)
            spin.setAccessibleName(f"{axis_name} axis calibration factor in emu per volt")
            spin.setToolTip(f"{axis_name} SQUID calibration factor (Moment [emu] = V × Cal × Range Factor)")

        self.range_fact_spin = QtWidgets.QDoubleSpinBox()
        self.range_fact_spin.setRange(1e-12, 1.0)
        self.range_fact_spin.setDecimals(8)
        self.range_fact_spin.setSingleStep(1e-6)
        self.range_fact_spin.setAccessibleName("SQUID range factor multiplier")
        self.range_fact_spin.setToolTip("SQUID range multiplier from Paleomag INI (1e-12 to 1.0)")

        self.ini_path_edit = QtWidgets.QLineEdit()
        self.ini_path_edit.setPlaceholderText("Path to Paleomag_v3.INI")
        self.ini_path_edit.setAccessibleName("Calibration INI file path")
        self.load_ini_btn = QtWidgets.QPushButton("Load INI")
        self.load_ini_btn.setAccessibleName("Load calibration factors from INI file")
        self.load_ini_btn.setToolTip("Load [MagnetometerCalibration] X/Y/Z and RangeFact from INI")

        self.file_edit = QtWidgets.QLineEdit()
        self.file_edit.setAccessibleName("CSV output file path")
        self.browse_btn = QtWidgets.QPushButton("Choose CSV")
        self.browse_btn.setAccessibleName("Choose CSV output file path")

        self.baseline_btn = QtWidgets.QPushButton("Take Baseline")
        self.baseline_btn.setObjectName("secondaryTint")
        self.baseline_btn.setAccessibleName("Take baseline SQUID reading")
        self.baseline_btn.setToolTip("Capture a single zero-reference reading required before logging")

        self.start_btn = QtWidgets.QPushButton("Start Logging")
        self.start_btn.setObjectName("accent")
        self.start_btn.setAccessibleName("Start VRM decay logging")
        self.start_btn.setToolTip("Begin baseline-subtracted 3-axis logging to CSV (requires baseline)")

        self.baseline_x_label = QtWidgets.QLabel("X: --")
        self.baseline_y_label = QtWidgets.QLabel("Y: --")
        self.baseline_z_label = QtWidgets.QLabel("Z: --")
        for axis_key, axis_name, lbl in (
            ("x", "X", self.baseline_x_label),
            ("y", "Y", self.baseline_y_label),
            ("z", "Z", self.baseline_z_label),
        ):
            lbl.setObjectName("baselinePill")
            lbl.setProperty("channel", axis_key)
            lbl.setAccessibleName(f"{axis_name} axis baseline reading")
            lbl.setSizePolicy(
                QtWidgets.QSizePolicy.Policy.Expanding,
                QtWidgets.QSizePolicy.Policy.Preferred,
            )

        self.status_label = QtWidgets.QLabel("Idle")
        self.status_label.setObjectName("status")
        self.status_label.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.status_label.setWordWrap(True)
        self.status_label.setAccessibleName("Session status")

        self.console_output = QtWidgets.QPlainTextEdit()
        self.console_output.setReadOnly(True)
        self.console_output.setMinimumHeight(72)
        self.console_output.setObjectName("console")
        self.console_output.setAccessibleName("Session event log")
        self.console_output.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Expanding,
            QtWidgets.QSizePolicy.Policy.Ignored,
        )

        # ---- Build Left Rail ----
        left_scroll = QtWidgets.QScrollArea()
        left_scroll.setObjectName("panelScroll")
        left_scroll.setWidgetResizable(True)
        left_scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        left_scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        left_scroll.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        left_scroll.setMinimumWidth(368)
        left_scroll.setMinimumHeight(100)
        left_scroll.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Preferred,
            QtWidgets.QSizePolicy.Policy.Expanding,
        )

        left_rail = QtWidgets.QWidget()
        rail_layout = QtWidgets.QVBoxLayout(left_rail)
        rail_layout.setContentsMargins(0, 0, 4, 2)
        rail_layout.setSpacing(6)

        # Card 1: Connection
        conn_card = self._make_card()
        conn_layout = QtWidgets.QVBoxLayout(conn_card)
        conn_layout.setContentsMargins(11, 7, 11, 8)
        conn_layout.setSpacing(5)

        conn_hdr = QtWidgets.QHBoxLayout()
        conn_title = QtWidgets.QLabel("SQUID Connection")
        conn_title.setObjectName("cardTitle")
        conn_meta = QtWidgets.QLabel("SIMULATED" if self._simulated else "1200 · 8N1")
        conn_meta.setObjectName("metaPill")
        conn_hdr.addWidget(conn_title)
        conn_hdr.addStretch(1)
        conn_hdr.addWidget(conn_meta)
        conn_layout.addLayout(conn_hdr)

        port_row = QtWidgets.QHBoxLayout()
        port_row.setSpacing(6)
        port_row.addWidget(self._make_field_label("Port", self.port_combo))
        port_row.addWidget(self.port_combo, stretch=1)
        port_row.addWidget(self.refresh_btn)
        port_row.addWidget(self.find_btn)
        conn_layout.addLayout(port_row)

        conn_row = QtWidgets.QHBoxLayout()
        conn_row.setSpacing(6)
        conn_row.addWidget(self.connect_btn, stretch=1)
        conn_row.addWidget(self.disconnect_btn, stretch=1)
        conn_layout.addLayout(conn_row)

        if self._simulated or self._client is None:
            mode_note = QtWidgets.QLabel(
                "Simulated SQUID client active — serial controls are locked."
                if self._simulated
                else "Launch handoff invalid — serial controls are disabled."
            )
            mode_note.setObjectName("hint")
            mode_note.setWordWrap(True)
            conn_layout.addWidget(mode_note)
        rail_layout.addWidget(conn_card)

        # Card 2: Acquisition & CSV Output
        acq_card = self._make_card()
        acq_layout = QtWidgets.QVBoxLayout(acq_card)
        acq_layout.setContentsMargins(11, 7, 11, 8)
        acq_layout.setSpacing(5)

        acq_title = QtWidgets.QLabel("Acquisition & Output")
        acq_title.setObjectName("cardTitle")
        acq_layout.addWidget(acq_title)

        acq_grid = QtWidgets.QGridLayout()
        acq_grid.setHorizontalSpacing(8)
        acq_grid.setVerticalSpacing(3)
        acq_grid.addWidget(self._make_field_label("Interval (s)", self.interval_spin), 0, 0)
        acq_grid.addWidget(self._make_field_label("SQUID Settle (s)", self.read_delay_spin), 0, 1)
        acq_grid.addWidget(self.interval_spin, 1, 0)
        acq_grid.addWidget(self.read_delay_spin, 1, 1)
        acq_grid.addWidget(self._make_field_label("Step Scale", self.spacing_combo), 2, 0)
        acq_grid.addWidget(self._make_field_label("Display Units", self.unit_combo), 2, 1)
        acq_grid.addWidget(self.spacing_combo, 3, 0)
        acq_grid.addWidget(self.unit_combo, 3, 1)
        acq_grid.setColumnStretch(0, 1)
        acq_grid.setColumnStretch(1, 1)
        acq_layout.addLayout(acq_grid)

        file_row = QtWidgets.QHBoxLayout()
        file_row.setSpacing(6)
        file_row.addWidget(self._make_field_label("CSV", self.file_edit))
        file_row.addWidget(self.file_edit, stretch=1)
        file_row.addWidget(self.browse_btn)
        acq_layout.addLayout(file_row)
        rail_layout.addWidget(acq_card)

        # Card 3: Calibration (2x2 numeric grid so 6-8 decimal values never clip)
        cal_card = self._make_card()
        cal_layout = QtWidgets.QVBoxLayout(cal_card)
        cal_layout.setContentsMargins(11, 7, 11, 8)
        cal_layout.setSpacing(5)

        cal_hdr = QtWidgets.QHBoxLayout()
        cal_title = QtWidgets.QLabel("Calibration")
        cal_title.setObjectName("cardTitle")
        cal_formula = QtWidgets.QLabel("emu = V × Cal × Range")
        cal_formula.setObjectName("metaPill")
        cal_hdr.addWidget(cal_title)
        cal_hdr.addStretch(1)
        cal_hdr.addWidget(cal_formula)
        cal_layout.addLayout(cal_hdr)

        cal_grid = QtWidgets.QGridLayout()
        cal_grid.setHorizontalSpacing(8)
        cal_grid.setVerticalSpacing(3)
        cal_grid.addWidget(self._make_field_label("X Cal (emu/V)", self.cal_x), 0, 0)
        cal_grid.addWidget(self._make_field_label("Y Cal (emu/V)", self.cal_y), 0, 1)
        cal_grid.addWidget(self.cal_x, 1, 0)
        cal_grid.addWidget(self.cal_y, 1, 1)
        cal_grid.addWidget(self._make_field_label("Z Cal (emu/V)", self.cal_z), 2, 0)
        cal_grid.addWidget(self._make_field_label("Range Factor (×)", self.range_fact_spin), 2, 1)
        cal_grid.addWidget(self.cal_z, 3, 0)
        cal_grid.addWidget(self.range_fact_spin, 3, 1)
        cal_grid.setColumnStretch(0, 1)
        cal_grid.setColumnStretch(1, 1)
        cal_layout.addLayout(cal_grid)

        ini_row = QtWidgets.QHBoxLayout()
        ini_row.setSpacing(6)
        ini_row.addWidget(self._make_field_label("INI", self.ini_path_edit))
        ini_row.addWidget(self.ini_path_edit, stretch=1)
        ini_row.addWidget(self.load_ini_btn)
        cal_layout.addLayout(ini_row)
        rail_layout.addWidget(cal_card)

        # Card 4: Status & Event Log
        log_card = self._make_card()
        log_layout = QtWidgets.QVBoxLayout(log_card)
        log_layout.setContentsMargins(11, 7, 11, 8)
        log_layout.setSpacing(5)

        log_title = QtWidgets.QLabel("Session Status & Event Log")
        log_title.setObjectName("cardTitle")
        log_layout.addWidget(log_title)
        log_layout.addWidget(self.status_label)
        log_layout.addWidget(self.console_output, stretch=1)
        rail_layout.addWidget(log_card, stretch=1)

        left_scroll.setWidget(left_rail)

        # ---- Build Right Workspace (Live Readouts Hero + Plot) ----
        right_stage = QtWidgets.QWidget()
        right_layout = QtWidgets.QVBoxLayout(right_stage)
        right_layout.setContentsMargins(4, 0, 0, 2)
        right_layout.setSpacing(8)

        # Hero Card: Live 3-Axis Readouts, Baseline Reference & Run Controls
        hero_card = self._make_card("liveHeroCard")
        hero_layout = QtWidgets.QVBoxLayout(hero_card)
        hero_layout.setContentsMargins(14, 9, 14, 9)
        hero_layout.setSpacing(7)

        hero_hdr = QtWidgets.QHBoxLayout()
        hero_hdr.setSpacing(8)
        hero_eyebrow = QtWidgets.QLabel("LIVE SQUID READOUTS")
        hero_eyebrow.setObjectName("sectionEyebrow")
        hero_hdr.addWidget(hero_eyebrow)
        hero_hdr.addStretch(1)
        hero_hdr.addWidget(self.baseline_btn)
        hero_hdr.addWidget(self.start_btn)
        hero_layout.addLayout(hero_hdr)

        readout_grid = QtWidgets.QGridLayout()
        readout_grid.setHorizontalSpacing(10)
        readout_grid.setVerticalSpacing(5)
        self.value_x = QtWidgets.QLabel("X: --")
        self.value_y = QtWidgets.QLabel("Y: --")
        self.value_z = QtWidgets.QLabel("Z: --")
        for col, (axis_key, axis_name, widget, baseline_lbl) in enumerate(
            (
                ("x", "X", self.value_x, self.baseline_x_label),
                ("y", "Y", self.value_y, self.baseline_y_label),
                ("z", "Z", self.value_z, self.baseline_z_label),
            )
        ):
            widget.setObjectName("valuePill")
            widget.setProperty("channel", axis_key)
            widget.setAccessibleName(f"Live {axis_name} axis reading")
            widget.setSizePolicy(
                QtWidgets.QSizePolicy.Policy.Expanding,
                QtWidgets.QSizePolicy.Policy.Preferred,
            )
            readout_grid.addWidget(widget, 0, col)
            readout_grid.addWidget(baseline_lbl, 2, col)
            readout_grid.setColumnStretch(col, 1)

        baseline_caption = QtWidgets.QLabel("BASELINE REFERENCE (SUBTRACTED FROM LIVE READINGS)")
        baseline_caption.setObjectName("baselineCaption")
        readout_grid.addWidget(baseline_caption, 1, 0, 1, 3)
        hero_layout.addLayout(readout_grid)

        right_layout.addWidget(hero_card)

        # Plot Card (dominant central visual)
        view_card = self._make_card()
        view_card.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Expanding,
            QtWidgets.QSizePolicy.Policy.Expanding,
        )
        view_layout = QtWidgets.QVBoxLayout(view_card)
        view_layout.setContentsMargins(12, 9, 12, 10)
        view_layout.setSpacing(6)

        plot_hdr = QtWidgets.QHBoxLayout()
        plot_hdr.setSpacing(8)
        plot_title = QtWidgets.QLabel("Three-Axis VRM Decay Trace")
        plot_title.setObjectName("cardTitle")
        plot_hint = QtWidgets.QLabel("Baseline subtracted · Hover trace for exact values")
        plot_hint.setObjectName("hint")
        plot_hint.setAlignment(QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter)
        plot_hdr.addWidget(plot_title)
        plot_hdr.addStretch(1)
        plot_hdr.addWidget(plot_hint)
        view_layout.addLayout(plot_hdr)

        plot_frame = QtWidgets.QFrame()
        plot_frame.setObjectName("plotContainer")
        plot_frame_layout = QtWidgets.QVBoxLayout(plot_frame)
        plot_frame_layout.setContentsMargins(6, 6, 6, 6)
        plot_frame_layout.setSpacing(0)

        self._abs_axis = AbsoluteTimeAxis()
        self.plot = pg.PlotWidget(axisItems={"top": self._abs_axis})
        self.plot.setAccessibleName("Three-axis VRM decay plot")
        self.plot.setBackground("#fffdf9")
        self.plot.showGrid(x=True, y=True, alpha=0.18)
        plot_item = self.plot.getPlotItem()
        plot_item.showAxis("top")
        plot_item.setContentsMargins(4, 4, 10, 4)
        _lbl_style = {"font-size": "11pt", "color": _PLOT_INK}
        self.plot.setLabel("left", "Signal", **_lbl_style)
        self.plot.setLabel("bottom", "Elapsed Time (s)", **_lbl_style)
        self.plot.setLabel("top", "Wall-Clock Time", **{"font-size": "9pt", "color": _PLOT_AXIS_PEN})
        for axis_name in ("left", "bottom", "top"):
            axis = self.plot.getAxis(axis_name)
            axis.setPen(pg.mkPen(_PLOT_AXIS_PEN, width=1))
            axis.setTextPen(pg.mkPen(_PLOT_INK))
        self.plot.addLegend(
            offset=(-14, 12),
            horSpacing=22,
            verSpacing=0,
            brush=pg.mkBrush(255, 253, 249, 238),
            pen=pg.mkPen("#d8c8cc", width=1),
            labelTextColor=_PLOT_INK,
            labelTextSize="9.5pt",
        )
        view_box = self.plot.getViewBox()
        view_box.enableAutoRange(axis=pg.ViewBox.XAxis, enable=True)
        view_box.enableAutoRange(axis=pg.ViewBox.YAxis, enable=True)

        self.curve_x = self.plot.plot([], [], pen=pg.mkPen(_TRACE_COLORS[0], width=2.2), name="X")
        self.curve_y = self.plot.plot([], [], pen=pg.mkPen(_TRACE_COLORS[1], width=2.2), name="Y")
        self.curve_z = self.plot.plot([], [], pen=pg.mkPen(_TRACE_COLORS[2], width=2.2), name="Z")

        # Snap-to-point tooltip on hover
        self._mouse_proxy = pg.SignalProxy(
            self.plot.scene().sigMouseMoved, rateLimit=30, slot=self._on_mouse_moved
        )

        plot_frame_layout.addWidget(self.plot, stretch=1)
        view_layout.addWidget(plot_frame, stretch=1)
        right_layout.addWidget(view_card, stretch=1)

        splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)
        splitter.setHandleWidth(8)
        splitter.addWidget(left_scroll)
        splitter.addWidget(right_stage)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([410, 850])
        outer_layout.addWidget(splitter)

        # Status bar
        status_bar = self.statusBar()
        status_bar.setObjectName("vrmStatusBar")
        status_bar.setSizeGripEnabled(True)
        status_bar_meta = QtWidgets.QLabel(
            "Simulated SQUID · SIMULATED/*.csv" if self._simulated else "SQUID 1200,N,8,1 · CSV + Manifest"
        )
        status_bar_meta.setObjectName("statusBarMeta")
        status_bar.addPermanentWidget(status_bar_meta)

        # Preserve keyboard navigation across the relocated controls.
        tab_chain = (
            self.port_combo,
            self.refresh_btn,
            self.find_btn,
            self.connect_btn,
            self.disconnect_btn,
            self.interval_spin,
            self.read_delay_spin,
            self.spacing_combo,
            self.unit_combo,
            self.cal_x,
            self.cal_y,
            self.cal_z,
            self.range_fact_spin,
            self.ini_path_edit,
            self.load_ini_btn,
            self.file_edit,
            self.browse_btn,
            self.start_btn,
            self.stop_btn,
            self.baseline_btn,
            self.console_output,
        )
        for first, second in zip(tab_chain, tab_chain[1:]):
            self.setTabOrder(first, second)

        self._wire_controls()

    def _wire_controls(self) -> None:
        self.find_btn.clicked.connect(self._find_squid)
        self.refresh_btn.clicked.connect(self._refresh_ports)
        self.connect_btn.clicked.connect(self._connect)
        self.disconnect_btn.clicked.connect(self._disconnect)
        self.browse_btn.clicked.connect(self._pick_output_file)
        self.start_btn.clicked.connect(self._start_logging)
        self.stop_btn.clicked.connect(self._stop_logging)
        self.load_ini_btn.clicked.connect(self._load_ini_calibration)
        self.baseline_btn.clicked.connect(self._take_baseline)
        self.start_btn.setEnabled(False)  # Requires baseline first

    def _apply_style(self) -> None:
        if self._design is not None:
            self._design.apply_style(self)
            return

        app = QtWidgets.QApplication.instance()
        if app is None:
            return

        apply_glassmorphism_theme(app)
        if VRM_GLASS_QSS not in app.styleSheet():
            app.setStyleSheet(app.styleSheet() + VRM_GLASS_QSS)

    def _apply_card_shadow(self, card: QtWidgets.QFrame) -> None:
        shadow = QtWidgets.QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(34)
        shadow.setOffset(0, 10)
        shadow.setColor(QtGui.QColor(35, 25, 25, 48))
        card.setGraphicsEffect(shadow)

    def _load_into_widgets(self) -> None:
        self.interval_spin.setValue(self._config.interval_s)
        self.read_delay_spin.setValue(self._config.read_delay_s)
        # Every launch starts with constant intervals. Log spacing is chosen per run.
        self.spacing_combo.setCurrentText("Linear")
        self.unit_combo.setCurrentText(self._config.display_unit)
        self.cal_x.setValue(self._config.calibration_x)
        self.cal_y.setValue(self._config.calibration_y)
        self.cal_z.setValue(self._config.calibration_z)
        self.range_fact_spin.setValue(self._config.range_fact)
        self.ini_path_edit.setText(self._config.ini_path)
        legacy_folder = str(Path(self._config.output_file).parent) if self._config.output_file else ""
        # Never suggest the program folder: a reinstall moves it and strands the data.
        folder = data_folder(self._config.output_dir or legacy_folder)
        if self._simulated:
            intended = self._handoff.get("intended_output_dir")
            if isinstance(intended, str) and intended.strip():
                folder = Path(intended)
        self.file_edit.textChanged.connect(self._csv_edited)
        self._suggest_csv(folder, date.today())

        # Auto-detect and apply INI calibration on first launch
        if self._client is not None and not self._simulated and not self._config.ini_path:
            auto_ini = _auto_find_ini()
            if auto_ini is not None:
                self._apply_ini_calibration(auto_ini)

        if self._config.window_geometry:
            self.restoreGeometry(QtCore.QByteArray.fromHex(self._config.window_geometry.encode("ascii")))
        if self.isMaximized() or self.isFullScreen():
            self.showNormal()
        screen = QtWidgets.QApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            max_w, max_h = workspace_window_size(avail, (self.width(), self.height()))
            if self.width() > max_w or self.height() > max_h:
                self.resize(max_w, max_h)

        if self._client is not None and not self._simulated:
            self._find_squid()

    def _suggest_csv(self, folder: Path, day: date) -> None:
        self.file_edit.setText(str(default_csv_path(folder, day)))
        self._auto_csv_day = day

    def _csv_edited(self) -> None:
        self._auto_csv_day = None
        if self.history_view and self.history_view.set_roots(
            self._history_root_dir(), self._config.history_dirs,
        ):
            self._history_timer.start()

    def _refresh_ports(self) -> None:
        if (self._client is None or self._simulated or self._search_stop is not None
                or self._client.is_connected):
            return
        try:
            self._display_ports(sorted(p.device for p in list_ports.comports()))
        except OSError as exc:
            self._set_status(f"Could not refresh the port list. {exc}")

    def _display_ports(self, ports: list[str], found: str = "") -> None:
        preferred = found or self.port_combo.currentText() or self._config.port
        self.port_combo.clear()
        self.port_combo.addItems(ports)
        if found and found not in ports:
            self.port_combo.addItem(found)
        self.port_combo.setCurrentText(preferred)

    def _serial_controls(self, *, connected: bool = False, searching: bool = False) -> None:
        for widget in (self.port_combo, self.refresh_btn, self.find_btn, self.connect_btn):
            widget.setEnabled(not connected and not searching)
        self.disconnect_btn.setEnabled(connected)
        self.baseline_btn.setEnabled(connected)

    @QtCore.Slot()
    def _find_squid(self) -> None:
        client = self._client
        if (self._closing or self._simulated or client is None or self._search_stop is not None
                or self._thread is not None or self._baseline_stop is not None or client.is_connected):
            return
        stop = self._search_stop = threading.Event()
        self._serial_controls(searching=True)
        self._set_status("Searching for SQUID…")
        saved = self._config.port
        self._search_runner.start(lambda: client.find_squid(saved, stop, self._search_message.emit))

    @QtCore.Slot(object)
    def _search_finished(self, result) -> None:
        self._search_stop = None
        if self._closing:
            self._closing = False
            self.close()
            return
        if isinstance(result, Exception):
            self._append_console(f"SQUID search failed. {result}")
            if self._client.is_connected:
                self._set_status("Could not release the probe port. Click Disconnect to retry.")
                self.disconnect_btn.setEnabled(True)
                return
            found = ""
        else:
            ports, found = result
            self._display_ports(ports, found)
        if found:
            self._connected(found, f"Found SQUID on {found} - connected")
        else:
            self._serial_controls()
            self._set_status("SQUID not found - choose the port and Connect")

    def _set_status(self, message: str) -> None:
        self.status_label.setText(message)
        self._append_console(message)
        if self._design_hooks and self._design_hooks.on_status_changed:
            self._design_hooks.on_status_changed(message)

    @QtCore.Slot(str)
    def _append_console(self, message: str) -> None:
        timestamp = datetime.now().strftime("%H:%M:%S")
        self.console_output.appendPlainText(f"[{timestamp}] {message}")

    def _connect(self) -> None:
        if (self._closing or self._client is None or self._simulated
                or self._thread is not None or self._baseline_stop is not None
                or self._search_stop is not None or self._client.is_connected):
            return
        port = self.port_combo.currentText().strip()
        if not port:
            QtWidgets.QMessageBox.warning(self, "Missing Port", "Choose a serial port first.")
            return

        try:
            self._client.connect(port=port, timeout=1.0)
        except Exception as exc:
            QtWidgets.QMessageBox.critical(self, "Connection Error", str(exc))
            return

        self._connected(port, f"Connected to {port} at 1200,N,8,1")

    def _connected(self, port: str, message: str) -> None:
        self._config.port = port
        save_config(self._config)
        self._serial_controls(connected=True)
        self._set_status(message)
        if self._design_hooks and self._design_hooks.on_connection_changed:
            self._design_hooks.on_connection_changed(True)

    def _disconnect(self) -> None:
        if self._client is None or self._simulated or self._search_stop is not None:
            return
        if self._baseline_stop is not None:
            self._set_status("Wait for the baseline reading before disconnecting.")
            return
        if self._thread is not None:
            QtWidgets.QMessageBox.information(
                self,
                "Acquisition Running",
                "Stop acquisition before disconnecting.",
            )
            return
        try:
            self._client.disconnect()
        except Exception as exc:
            self._set_status(f"Could not close the SQUID serial port. {exc}")
            return
        self._baseline_raw = None
        self.baseline_x_label.setText("X: --")
        self.baseline_y_label.setText("Y: --")
        self.baseline_z_label.setText("Z: --")
        self.start_btn.setEnabled(False)
        self._serial_controls()
        self._set_status("Disconnected")
        if self._design_hooks and self._design_hooks.on_baseline_updated:
            self._design_hooks.on_baseline_updated(None, self.unit_combo.currentText())
        if self._design_hooks and self._design_hooks.on_connection_changed:
            self._design_hooks.on_connection_changed(False)

    def _pick_output_file(self) -> None:
        current = self.file_edit.text().strip()
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self,
            "Choose CSV Output",
            current,
            "CSV Files (*.csv)",
        )
        if path:
            self._csv_edited()
            self.file_edit.setText(path)

    @QtCore.Slot()
    def _take_baseline(self) -> None:
        """Take a single SQUID reading and store it as the baseline."""
        if self._closing or self._baseline_stop is not None or self._search_stop is not None:
            return
        if self._client is None or not self._client.is_connected:
            QtWidgets.QMessageBox.warning(self, "Not Connected", "Connect to SQUID serial port first.")
            return
        if self._worker is not None:
            QtWidgets.QMessageBox.warning(self, "Acquisition Running",
                "Stop acquisition before taking a new baseline.")
            return

        self.baseline_btn.setEnabled(False)
        self.start_btn.setEnabled(False)
        self._set_status("Taking baseline reading…")
        client = self._client
        if not self._simulated:
            client.read_delay_s = self.read_delay_spin.value()
            read_cancellable = getattr(type(client), "read_xyz_cancellable", None)
            if read_cancellable is not None:
                stop = self._baseline_stop = threading.Event()
                self._baseline_runner.start(lambda: read_cancellable(client, stop))
                return
        try:
            result = client.take_baseline() if self._simulated else client.read_xyz_volts()
        except Exception as exc:
            result = exc
        self._baseline_finished(result)

    @QtCore.Slot(object)
    def _baseline_finished(self, result) -> None:
        self._baseline_stop = None
        self.baseline_btn.setEnabled(True)
        if self._closing:
            self.start_btn.setEnabled(self._baseline_raw is not None)
            self._closing = False
            self.close()
            return
        if isinstance(result, Exception):
            self._set_status(f"Baseline error: {result}")
            self.start_btn.setEnabled(self._baseline_raw is not None)
            return
        x, y, z = result
        self._baseline_raw = (x, y, z)
        self._update_baseline_labels()
        unit = self.unit_combo.currentText()
        self._set_status(
            f"Baseline taken — X:{x:+.4g}  Y:{y:+.4g}  Z:{z:+.4g} V  (displayed in {unit})"
        )
        self.start_btn.setEnabled(True)

    def _load_ini_calibration(self) -> None:
        """Browse for (or use existing) INI path and load calibration."""
        current = self.ini_path_edit.text().strip()
        if not current or not Path(current).exists():
            path, _ = QtWidgets.QFileDialog.getOpenFileName(
                self, "Open Paleomag INI File", current or "", "INI Files (*.INI *.ini)"
            )
            if not path:
                return
            self.ini_path_edit.setText(path)
        self._apply_ini_calibration(Path(self.ini_path_edit.text().strip()))

    def _apply_ini_calibration(self, ini_path: Path) -> None:
        result = read_calibration_from_ini(ini_path)
        if result is None:
            QtWidgets.QMessageBox.warning(self, "INI Load Failed",
                f"Could not read [MagnetometerCalibration] from:\n{ini_path}")
            return
        try:
            ini_path = stable_calibration_path(ini_path)
        except OSError as exc:
            self._set_status(f"Could not save the bundled calibration file. {exc}")
            return
        self.ini_path_edit.setText(str(ini_path))
        xcal, ycal, zcal, rfact = result
        self.cal_x.setValue(xcal)
        self.cal_y.setValue(ycal)
        self.cal_z.setValue(zcal)
        self.range_fact_spin.setValue(rfact)
        self._append_console(
            f"Loaded calibration from INI: X={xcal}, Y={ycal}, Z={zcal}, RangeFact={rfact:.2e}"
        )

    def _start_logging(self) -> None:
        if (self._closing or self._thread is not None or self._baseline_stop is not None
                or self._search_stop is not None):
            return
        if self._client is None or not self._client.is_connected:
            QtWidgets.QMessageBox.warning(self, "Not Connected", "Connect to SQUID serial first.")
            return

        if self._baseline_raw is None:
            QtWidgets.QMessageBox.warning(self, "No Baseline",
                "Take a baseline reading before starting VRM logging.")
            return

        today = date.today()
        if self._auto_csv_day is not None and today != self._auto_csv_day:
            self._suggest_csv(Path(self.file_edit.text()).parent, today)
        output_path = Path(self.file_edit.text().strip())
        if not output_path.name or output_path.name == "..":
            QtWidgets.QMessageBox.warning(self, "Output Missing", "Choose a CSV output path.")
            return

        # --- CSV exists check ---
        append_to_existing = False
        overwrite = False
        target = absolute_io_path(output_path)
        if not self._simulated and target.exists() and target.stat().st_size > 0:
            dlg = QtWidgets.QMessageBox(self)
            dlg.setWindowTitle("CSV File Already Exists")
            dlg.setText(f"<b>{output_path.name}</b> already exists.")
            dlg.setInformativeText("Append, overwrite, or choose a different file name?")
            append_btn = dlg.addButton("Append", QtWidgets.QMessageBox.ButtonRole.AcceptRole)
            overwrite_btn = dlg.addButton("Overwrite", QtWidgets.QMessageBox.ButtonRole.DestructiveRole)
            new_btn = dlg.addButton("Choose New Name", QtWidgets.QMessageBox.ButtonRole.ActionRole)
            dlg.addButton("Cancel", QtWidgets.QMessageBox.ButtonRole.RejectRole)
            dlg.setDefaultButton(append_btn)
            dlg.exec()
            clicked = dlg.clickedButton()
            if clicked is None or clicked.text() == "Cancel":
                return
            if clicked is new_btn:
                path, _ = QtWidgets.QFileDialog.getSaveFileName(
                    self, "Choose New CSV Output", str(output_path), "CSV Files (*.csv)"
                )
                if not path:
                    return
                self._csv_edited()
                self.file_edit.setText(path)
                output_path = Path(path)
            elif clicked is overwrite_btn:
                overwrite = True
            else:
                append_to_existing = True

        try:
            session_id = str(uuid.uuid4())
            if self._simulated:
                simulated_dir = output_path.parent.resolve() / "SIMULATED"
                directory = absolute_io_path(simulated_dir)
                if directory.resolve() != directory:
                    raise ValueError("Choose an output folder with a local SIMULATED directory.")
                output_path = simulated_dir / session_id / f"{output_path.stem}.csv"
            target = absolute_io_path(output_path)
            target.parent.mkdir(parents=True, exist_ok=not self._simulated)
            is_new_file = not append_to_existing
            open_mode = "x" if self._simulated else ("w" if overwrite else "a")
            self._csv_handle = target.open(open_mode, newline="", encoding="utf-8")
            self._csv_writer = csv.writer(self._csv_handle)
            if is_new_file:
                self._csv_writer.writerow(
                    [
                        "time_s",
                        "datetime_local",
                        "x_volts",
                        "y_volts",
                        "z_volts",
                        "x_baseline_v",
                        "y_baseline_v",
                        "z_baseline_v",
                        "x_display",
                        "y_display",
                        "z_display",
                        "display_unit",
                    ]
                )
        except (OSError, ValueError) as exc:
            if self._csv_handle is not None:
                self._csv_handle.close()
                self._csv_handle = self._csv_writer = None
            QtWidgets.QMessageBox.critical(self, "File Error", str(exc))
            return

        self._session_start_epoch = time.time()
        self._abs_axis.set_session_start(self._session_start_epoch)
        handoff_context = self._handoff
        run_association = str(
            handoff_context.get("run_association_status", "unassociated")
        )
        if run_association != "associated":
            self._append_console(
                "VRM session is not associated with a validated main-app run: "
                + str(
                    handoff_context.get("error")
                    or handoff_context.get("reason")
                    or "the launch context contains no run_id"
                )
            )
        self._session_record = {
            "session_id": session_id,
            "output_path": output_path,
            "write_mode": (
                "overwrite" if overwrite else "append" if append_to_existing else "new"
            ),
            "row_count": 0,
            "outcome": "operator_stopped",
            "error": "",
            "interval_s": float(self.interval_spin.value()),
            "spacing_mode": self.spacing_combo.currentText(),
            "display_unit": self.display_unit(),
            "baseline_volts": tuple(self._baseline_raw),
            "calibration": {
                "x": float(self.cal_x.value()),
                "y": float(self.cal_y.value()),
                "z": float(self.cal_z.value()),
                "range_factor": float(self.range_fact_spin.value()),
            },
            "handoff_context": handoff_context,
            "device_port": "" if self._simulated else self.port_combo.currentText().strip(),
        }

        self._time.clear()
        self._x_vals.clear()
        self._y_vals.clear()
        self._z_vals.clear()
        self._render_series(self.display_unit(), reset_view=True)
        for label, axis in zip((self.value_x, self.value_y, self.value_z), "XYZ"):
            label.setText(f"{axis}: --")
        if self._design_hooks and self._design_hooks.on_reset_plot:
            self._design_hooks.on_reset_plot()

        self.start_btn.setEnabled(False)
        self.stop_btn.setEnabled(True)
        self.baseline_btn.setEnabled(False)
        self.read_delay_spin.setEnabled(False)
        if not self._simulated:
            self._client.read_delay_s = self.read_delay_spin.value()
        if self._design_hooks and self._design_hooks.on_logging_state_changed:
            self._design_hooks.on_logging_state_changed(True)

        self._thread = QtCore.QThread(self)
        self._worker = AcquisitionWorker(
            client=self._client,
            interval_s=self.interval_spin.value(),
            spacing_mode=self.spacing_combo.currentText(),
        )
        self._worker.moveToThread(self._thread)

        self._thread.started.connect(self._worker.run)
        self._worker.sample_ready.connect(self._handle_sample)
        self._worker.failed.connect(self._handle_worker_error)
        self._worker.status.connect(self._set_status)
        self._worker.finished.connect(self._thread.quit, QtCore.Qt.ConnectionType.DirectConnection)
        self._thread.finished.connect(self._worker.deleteLater)
        self._thread.finished.connect(self._worker_finished)
        self._thread.finished.connect(self._thread.deleteLater)

        self._thread.start()
        self._append_console(f"Logging to {output_path}")
        if self.history_view:
            start = datetime.fromtimestamp(self._session_start_epoch, timezone.utc)
            self.history_view.set_recording(VrmSessionSummary(
                output_path.resolve(), None, "recording", session_id=session_id,
                session_start_utc=start, session_end_utc=start, row_count=0,
            ))

    def _stop_logging(self) -> None:
        if self._worker is not None:
            self.stop_btn.setEnabled(False)  # immediate visual feedback
            self._append_console("Stopping acquisition…")
            self._worker.stop()

    def _finalize_session(self) -> None:
        """Publish immutable session evidence only after the CSV is closed."""

        record = self._session_record
        if record is None:
            return
        self._session_record = None
        try:
            row_count = int(record["row_count"])
            provenance = "simulated" if self._simulated else "live_hardware"
            manifest_path = write_vrm_output_manifest(
                record["output_path"],
                session_start_epoch=self._session_start_epoch,
                session_end_epoch=time.time(),
                session_id=str(record["session_id"]),
                outcome=str(record["outcome"]),
                row_count=row_count,
                write_mode=str(record["write_mode"]),
                interval_s=float(record["interval_s"]),
                spacing_mode=str(record["spacing_mode"]),
                display_unit=str(record["display_unit"]),
                baseline_volts=record["baseline_volts"],
                calibration=record["calibration"],
                handoff_context=record["handoff_context"],
                device_port=str(record["device_port"]),
                provenance=provenance,
                error=str(record["error"]),
            )
            self._append_console(f"Finalized VRM session manifest: {manifest_path}")
        except Exception as exc:
            self._append_console(f"VRM session manifest could not be finalized: {exc}")
            manifest_path = None

        if manifest_path and provenance == "live_hardware" and row_count > 0:
            try:
                if archive_dir := self._config.archive_dir.strip():
                    if self._archive_thread is None:
                        worker = threading.Thread(
                            target=_run_archive_jobs,
                            args=(self._archive_jobs, self._archive_result.emit),
                            name="VRM archive",
                            daemon=True,
                        )
                        worker.start()
                        self._archive_thread = worker
                    self._archive_jobs.put((manifest_path, archive_dir))
            except Exception as exc:
                self._append_console(f"VRM auto-archive could not start: {exc}")

        try:
            folder = Path(record["output_path"]).parent
            if self._simulated:
                # Remember the chosen folder above SIMULATED/<session id>.
                self._config.remember_history_dir(folder.parent.parent)
                if self.history_view and self._persist_layout:
                    dock_utils.make_layout_settings().setValue("history/simulated_dirs", self._config.history_dirs)
            else:
                self._config.remember_history_dir(folder)
                save_config(self._config)
        except (OSError, RuntimeError, ValueError) as exc:
            self._append_console(f"Could not remember the session folder: {exc}")

        # UI refresh runs last and in isolation: a History refresh failure must
        # never mask a finalized manifest or skip the auto-archive above.
        try:
            self._on_session_finalized(manifest_path)
        except Exception as exc:
            self._append_console(f"History refresh after session failed: {exc}")

    def _worker_finished(self) -> None:
        self.read_delay_spin.setEnabled(not self._simulated)
        # Baseline must be refreshed before the next logging run.
        self._baseline_raw = None
        self.baseline_x_label.setText("X: -- (take new baseline)")
        self.baseline_y_label.setText("Y: --")
        self.baseline_z_label.setText("Z: --")
        self.baseline_btn.setEnabled(True)
        self.start_btn.setEnabled(False)  # Disabled until fresh baseline taken
        self.stop_btn.setEnabled(False)
        if self._design_hooks and self._design_hooks.on_baseline_updated:
            self._design_hooks.on_baseline_updated(None, self.unit_combo.currentText())
        if self._design_hooks and self._design_hooks.on_logging_state_changed:
            self._design_hooks.on_logging_state_changed(False)

        if self._csv_handle is not None:
            self._csv_handle.close()
            self._csv_handle = None
            self._csv_writer = None
        self._finalize_session()

        self._worker = None
        self._thread = None
        if self._closing:
            self._closing = False
            self.close()

    def _current_calibration(self) -> tuple[float, float, float, float]:
        return (
            self.cal_x.value(), self.cal_y.value(), self.cal_z.value(), self.range_fact_spin.value()
        )

    def _display_values(
        self, x: float, y: float, z: float, unit: str
    ) -> tuple[float, float, float]:
        if unit == "Moment":
            cx, cy, cz, rf = self._current_calibration()
            return x * cx * rf, y * cy * rf, z * cz * rf
        return x, y, z

    def _update_value_labels(self, x: float, y: float, z: float, unit: str) -> None:
        suffix = "emu" if unit == "Moment" else "V"
        self.value_x.setText(f"X: {x:+.6g} {suffix}")
        self.value_y.setText(f"Y: {y:+.6g} {suffix}")
        self.value_z.setText(f"Z: {z:+.6g} {suffix}")

    def _render_series(self, unit: str, *, reset_view: bool = False) -> None:
        times = list(self._time)
        if unit == "Moment":
            cx, cy, cz, rf = self._current_calibration()
            xs = [v * cx * rf for v in self._x_vals]
            ys = [v * cy * rf for v in self._y_vals]
            zs = [v * cz * rf for v in self._z_vals]
        else:
            xs, ys, zs = list(self._x_vals), list(self._y_vals), list(self._z_vals)

        self.curve_x.setData(times, xs)
        self.curve_y.setData(times, ys)
        self.curve_z.setData(times, zs)
        if reset_view and times:
            view_box = self.plot.getViewBox()
            view_box.enableAutoRange(x=True, y=True)
            view_box.updateAutoRange()
        if self._design_hooks and self._design_hooks.on_series_changed:
            self._design_hooks.on_series_changed(times, xs, ys, zs, unit, reset_view)

    @QtCore.Slot(object)
    def _handle_sample(self, sample: MeasurementSample) -> None:
        unit = self.display_unit()
        if None in (sample.x_volts, sample.y_volts, sample.z_volts):
            sample = replace(sample, **{
                axis: math.nan for axis in ("x_volts", "y_volts", "z_volts")
                if getattr(sample, axis) is None
            })
        # Subtract baseline (always in volts before any unit conversion)
        bx, by, bz = self._baseline_raw if self._baseline_raw else (0.0, 0.0, 0.0)
        x, y, z = sample.x_volts - bx, sample.y_volts - by, sample.z_volts - bz
        x_disp, y_disp, z_disp = self._display_values(x, y, z, unit)
        self._update_value_labels(x_disp, y_disp, z_disp, unit)

        self._time.append(sample.time_s)
        self._x_vals.append(x)
        self._y_vals.append(y)
        self._z_vals.append(z)

        self._render_series(unit)
        if self._design_hooks and self._design_hooks.on_sample:
            self._design_hooks.on_sample(sample.time_s, x_disp, y_disp, z_disp, unit)
        # autorange was enabled at startup and stays enabled — no need to re-call per sample

        if self._csv_writer is not None:
            try:
                abs_dt = datetime.fromtimestamp(self._session_start_epoch + sample.time_s)
                self._csv_writer.writerow(
                    [
                        f"{sample.time_s:.6f}",
                        abs_dt.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3],  # ms precision
                        f"{sample.x_volts:.9g}",
                        f"{sample.y_volts:.9g}",
                        f"{sample.z_volts:.9g}",
                        f"{bx:.9g}",
                        f"{by:.9g}",
                        f"{bz:.9g}",
                        f"{x_disp:.9g}",
                        f"{y_disp:.9g}",
                        f"{z_disp:.9g}",
                        unit,
                    ]
                )
                self._csv_handle.flush()
                if self._session_record is not None:
                    self._session_record["row_count"] = int(
                        self._session_record["row_count"]
                    ) + 1
            except OSError as exc:
                self._handle_worker_error(f"CSV write failed: {exc}")
            else:
                if self.history_view and self._session_record:
                    self.history_view.update_recording(self._session_record["row_count"], sample.time_s)

    @QtCore.Slot(str)
    def _handle_worker_error(self, message: str) -> None:
        if self._session_record is not None:
            self._session_record["outcome"] = "error"
            self._session_record["error"] = str(message)
        self._set_status(f"Error: {message}")
        QtWidgets.QMessageBox.critical(self, "Acquisition Error", message)
        self._stop_logging()

    def _refresh_plot_units(self) -> None:
        lbl_style = (
            dict(self._design_hooks.plot_label_style)
            if self._design_hooks is not None
            else {"font-size": "11pt", "color": _PLOT_INK}
        )
        unit = self.display_unit()
        if unit == "Moment":
            self.plot.setLabel("left", "Moment (emu)", **lbl_style)
        else:
            self.plot.setLabel("left", "Voltage (V)", **lbl_style)
        self._update_baseline_labels()
        if self._design_hooks and self._design_hooks.on_units_changed:
            self._design_hooks.on_units_changed(unit)
        QtWidgets.QToolTip.hideText()
        self._render_series(unit, reset_view=True)
        if self._time:
            x, y, z = self._display_values(
                self._x_vals[-1], self._y_vals[-1], self._z_vals[-1], unit
            )
            self._update_value_labels(x, y, z, unit)
        if self.history_view is not None:
            if self.history_view.display_unit() != unit:
                self.history_view.set_display_unit(unit)
            else:
                self.history_view.refresh_current_calibration()

    def _update_baseline_labels(self) -> None:
        """Redisplay baseline in whichever unit is currently selected."""
        if self._baseline_raw is None:
            return
        unit = self.display_unit()
        xd, yd, zd = self._display_values(*self._baseline_raw, unit)
        suffix = "emu" if unit == "Moment" else "V"
        self.baseline_x_label.setText(f"X: {xd:+.6g} {suffix}")
        self.baseline_y_label.setText(f"Y: {yd:+.6g} {suffix}")
        self.baseline_z_label.setText(f"Z: {zd:+.6g} {suffix}")
        if self._design_hooks and self._design_hooks.on_baseline_updated:
            self._design_hooks.on_baseline_updated((xd, yd, zd), unit)

    def _on_mouse_moved(self, evt: tuple) -> None:
        if hasattr(self, "plot_panel"):
            self.plot_panel._on_mouse_moved(self.plot, evt)
            return
        pos = evt[0]
        if not self.plot.sceneBoundingRect().contains(pos):
            QtWidgets.QToolTip.hideText()
            return
        times = list(self._time)
        if not times:
            QtWidgets.QToolTip.hideText()
            return
        mouse_pt = self.plot.getViewBox().mapSceneToView(pos)
        t_cursor = mouse_pt.x()
        idx = min(range(len(times)), key=lambda i: abs(times[i] - t_cursor))
        # Only show tooltip when cursor is within 2% of plot width from a point
        vb_rect = self.plot.getViewBox().viewRect()
        snap_tol = vb_rect.width() * 0.02
        if abs(times[idx] - t_cursor) > snap_tol:
            QtWidgets.QToolTip.hideText()
            return
        unit = self.display_unit()
        x, y, z = self._display_values(
            self._x_vals[idx], self._y_vals[idx], self._z_vals[idx], unit
        )
        suffix = "emu" if unit == "Moment" else "V"
        tip = (
            f"t = {times[idx]:.3f} s\n"
            f"X: {x:+.5g} {suffix}\n"
            f"Y: {y:+.5g} {suffix}\n"
            f"Z: {z:+.5g} {suffix}"
        )
        global_pos = self.plot.mapToGlobal(
            self.plot.mapFromScene(pos)
        )
        QtWidgets.QToolTip.showText(global_pos, tip, self.plot)

    def closeEvent(self, event: QtGui.QCloseEvent) -> None:  # noqa: N802
        if self._closing:
            event.ignore()
            return
        self._closing = True
        if self._search_stop is not None:
            self._search_stop.set()
            self._set_status("Stopping SQUID search before closing the serial port.")
            event.ignore()
            return
        if self._baseline_stop is not None:
            self._baseline_stop.set()
            self._set_status("Stopping the baseline reading before closing the serial port.")
            event.ignore()
            return
        if self._worker is not None:
            if self._session_record is not None and self._session_record["outcome"] != "error":
                self._session_record["outcome"] = "window_closed"
            self._worker.stop()
            self._thread.wait(1500)
            self._set_status("Stopping acquisition before closing the serial port.")
            # Let queued sample and finished signals finalize the log in order.
            # The finished callback closes the window after the worker exits.
            event.ignore()
            return

        if self._client is not None and not self._simulated:
            while True:
                try:
                    self._client.disconnect()
                except Exception as exc:
                    message = f"Could not close the SQUID serial port. {exc}"
                    self._set_status(message)
                    choice = ask_close_unverified(self, message)
                    if choice == "retry":
                        continue
                    if choice != "close_anyway":
                        self._closing = False
                        event.ignore()
                        return
                else:
                    self._set_status("SQUID serial port closed.")
                break
            self._save_from_widgets()

        if self._csv_handle is not None:
            self._csv_handle.close()
            self._csv_handle = None
            self._csv_writer = None
        self._finalize_session()

        if self._archive_thread is not None:
            self._archive_jobs.put(None)
            self._archive_thread.join(timeout=30)
            QtCore.QCoreApplication.sendPostedEvents(self, QtCore.QEvent.Type.MetaCall)
            if self._archive_thread.is_alive():
                self._append_console("VRM auto-archive is still running after the 30-second shutdown wait.")
            else:
                self._archive_thread = None

        if self.history_view:
            self._history_timer.stop()
            self.history_view.cancel_jobs()
        if self._design is not None and self._design.slug == "umn_soft" and self._persist_layout:
            save_workspace_layout(self)
        event.accept()

    def _save_from_widgets(self) -> None:
        ini_text = self.ini_path_edit.text().strip()
        try:
            ini_path = str(stable_calibration_path(Path(ini_text))) if ini_text else ""
        except OSError as exc:
            self._append_console(f"Could not save the bundled calibration path: {exc}")
            ini_path = ""
        csv_path = self.file_edit.text().strip()
        self._config = replace(
            self._config,
            interval_s=self.interval_spin.value(),
            read_delay_s=self.read_delay_spin.value(),
            spacing_mode=self.spacing_combo.currentText(),
            output_file="",
            output_dir=(
                str(Path(csv_path).absolute().parent)
                if csv_path and not is_install_folder(Path(csv_path).absolute().parent)
                else str(data_folder(self._config.output_dir))
            ),
            display_unit=self.display_unit(),
            calibration_x=self.cal_x.value(),
            calibration_y=self.cal_y.value(),
            calibration_z=self.cal_z.value(),
            range_fact=self.range_fact_spin.value(),
            ini_path=ini_path,
            window_geometry=self.saveGeometry().toHex().data().decode("ascii"),
        )
        save_config(self._config)


def _parse_cli_args(argv: list[str]) -> tuple[argparse.Namespace, list[str]]:
    parser = argparse.ArgumentParser(prog="vrm_logger", add_help=True)
    parser.add_argument(
        "--design",
        default=None,
        help="UI design (1-6 or slug, default umn_soft). Overrides VRM_DESIGN.",
    )
    parser.add_argument(
        "--theme",
        type=str.lower,
        choices=("light", "dark"),
        default=None,
        help="Optional UI theme for theme-capable designs (light or dark). Overrides VRM_THEME.",
    )
    return parser.parse_known_args(argv)


def main() -> int:
    from rapidpy_common.updates import add_update_button, update_config
    from .updates import busy_reason

    cli_args, qt_args = _parse_cli_args(sys.argv[1:])
    try:
        selected_design = resolve_design(cli_args.design)
        selected_theme = (
            resolve_theme(cli_args.theme, argv=())
            if selected_design is not None and selected_design.themes
            else cli_args.theme
        )
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    app = QtWidgets.QApplication([sys.argv[0], *qt_args])
    from rapidpy_common import gui_gc
    gui_gc.install(app)  # acquisition and history-scan threads must never free cyclic Qt garbage
    apply_window_bounds_guard(app)
    if selected_design is None:
        apply_glassmorphism_theme(app)
    set_app_icon(app, "vrm_icon.png", _assets_dir())
    pg.setConfigOptions(antialias=True)
    window = MainWindow(design=selected_design, theme=selected_theme)
    set_app_icon(window, "vrm_icon.png", _assets_dir())
    window.show()
    updater = add_update_button(
        window, update_config(vrm=True), busy_reason=lambda: busy_reason(window), allow_install=False,
    )
    updater.start()
    return app.exec()
