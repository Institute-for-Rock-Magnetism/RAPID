from __future__ import annotations

import sys
import json
import logging
import hashlib
from copy import deepcopy
import os
import subprocess
import uuid
from contextlib import contextmanager, nullcontext
from time import monotonic
from dataclasses import asdict, replace
from datetime import datetime, timezone
from pathlib import Path

import shiboken6
from PySide6 import QtCore, QtGui, QtWidgets

from rapidpy_common.safety_ui import LifecycleRunner, SafetyBanner, ask_close_unverified, exec_with_closeout
from rapidpy_common.startup_closeout import SafeStateResult, SafetyLifecycle, describe_pending
from rapidpy_common.ui import (
    MIN_WINDOW_WIDTH,
    apply_liquid_glass_theme,
    apply_window_bounds_guard,
    clamp_window_geometry,
    _screen_area_for_widget,
    set_app_icon,
)

from . import software_version
from .autocal import CalibrationService, Mode as CalibrationMode, Operation, StationSnapshot
from .autocal.evidence import file_digest
from .autocal.simulation import seed_practice_station
from .autocal.station import NativeStation, ThermalGuard
from .companion import CompanionBridge, load_station_address, save_station_address
from .config import AppConfig
from .data_model import SampleIndexRegistration, SampleIndexRegistrations
from .specimen_metadata import restore_specimen_metadata, validate_specimen_provenance
from .specimen_paths import contained_path, specimen_run_directory
from .io.measurement_bundle import SIMULATED_SUBDIR
from .queue_pair import LegacyUpSource, QueuePair
from .hardware_contracts import (
    MeasurementAutomationBackend,
    QueueHardwareBackend,
    build_measurement_backend,
    config_fingerprint,
)
from .diagnostic_services import (
    AfDemagBackendAdapter,
    DCMotorBackendAdapter,
    build_af_demag_backend,
    build_backend_or_unavailable,
    build_dcmotor_backend,
    build_irm_arm_backend,
    build_squid_backend,
    build_susceptibility_backend,
    build_vacuum_backend,
    collect_diagnostic_status,
    require_squid_ready,
    require_vacuum_ready,
)
from .device_ownership import RESOURCE_LABELS, DeviceOwnershipError, DeviceOwnershipManager, busy_message
from .update_gate import busy_reason, install_in_progress, track_external_process
from .instrument_monitor import InstrumentMonitor
from .twin import TwinFeed, TwinStore, geometry_from_config, render_state
from .twin.companion_payload import encode_twin
from .twin.model import (
    Mode as TwinMode, Provenance, Source, SquidEvent, SquidEventKind, SquidReading,
    VacuumReading, ValueKind, WorkflowReading,
)
from rapidpy_common.hardware import HardwareError
from rapidpy_common.layout_store import allow_maximize, keep_frame_inside
from .panels.instrument_monitor import InstrumentMonitorPanel
from .panels.sample_loading import LoadedFile, LoadingHost
from rapidpy_common.notify import (
    CODE_GREEN,
    CODE_ORANGE,
    CODE_RED,
    NotificationSettings,
    Notifier,
)
from .data_sync import DataSync
from .dialogs.data_sync import DataSyncDialog
from .dialogs.device_busy import ask_device_busy
from .dialogs.help_search import (
    GuideSection, HelpSearchDialog, MenuSearchField, SearchEntry, guide_entries, menu_entries, panel_entries,
    vb6_entries,
)
from .dialogs.notifications import NotificationsDialog
from .dialogs.startup_homing import StartupHomingDialog, ask_to_home
from .dialogs.station_problem import problem_box, recorded_error
from .dialogs import (
    AboutDialog,
    DebugConsoleDialog,
    IrmArmDialog,
    LoginDialog,
    PlotsDialog,
    SampleSelectDialog,
    SquidCommDialog,
    SusceptibilityDialog,
    StartupGuideDialog,
    TransitionHelpDialog,
    TraySurveyDialog,
    DCMotorDialog,
    StepMonitorDialog,
    VacuumDialog,
    WebcamDialog,
)
from .dialogs.xy_alignment import XYAlignmentDialog
from .panels import (
    DashboardPanel,
    CalibrationCenterPanel,
    MeasurementPanel,
    SampleQueuePanel,
    SequencePanel,
    SettingsPanel,
)
from .queue_compiler import QueueCommand, QueueOptions, QueueSample, validate_average_count
from .run_record import rows_for
from .queue_command_worker import QueueCommandWorker
from .queue_preparation import PreparedQueue, QueuePreparationWorker, heated_before_loading, prepare_queue
from .package_launch import ToolUnavailableError, resolve_tool_launch
from .runtime_estimator import RuntimeEstimator
from .vrm import (
    VRM_CONTEXT_ENV,
    build_vrm_launch_context,
    vrm_launch_block_reason,
    write_vrm_launch_context,
)
from .glass_theme import (
    GlassBackdrop,
    apply_macos_glass_theme,
    apply_main_glass_theme,
    install_glass_elevation,
)
from rapidpy_common.tiling import (
    DEFAULT_MODIFIER as _TILING_MODIFIER,
    TilingCanvas,
    WorkspaceBar,
    apply_tiling_theme,
    install_tiling_shortcuts,
)
from .startup import main_assets_dir, select_main_icon
from .safety_recovery import pending_recovery_message, recover_startup_outputs
from .branding import APP_USER_MODEL_ID, app_icon, brand_label, splash_screen
from .error_log import install_error_logging, log_directory, previous_crash_summary


# ── Extra stylesheet (appended to shared theme) ───────────────────────────────
_EXTRA_CSS = """
    QFrame#sidebar {
        background: rgba(122, 2, 25, 0.04);
        border-right: 1px solid rgba(122, 2, 25, 0.14);
        border-radius: 0px;
    }
    QPushButton#navBtn {
        background: transparent;
        border: none;
        border-radius: 10px;
        padding: 2px 2px;
        text-align: left;
        color: #4d3a39;
        font-size: 11px;
        font-weight: 500;
        min-width: 0;
    }
    QPushButton#navBtn:hover  { background: rgba(122, 2, 25, 0.08); }
    QPushButton#navBtn:checked {
        background: rgba(122, 2, 25, 0.14);
        color: #7A0219;
        font-weight: 680;
    }
    QToolBar {
        background: transparent;
        border: none;
        padding: 0;
        margin: 0;
        spacing: 0;
    }
    QFrame#header {
        background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
            stop:0 #fffdf9, stop:1 #f5ede2);
        border-top: 3px solid #7A0219;
        border-bottom: 2px solid rgba(122, 2, 25, 0.20);
        border-radius: 0px;
    }
    QPushButton#headerBtn {
        background: rgba(122, 2, 25, 0.07);
        border: 1px solid rgba(122, 2, 25, 0.18);
        border-radius: 8px;
        padding: 4px 11px;
        font-size: 12px;
        color: #4d3a39;
        min-height: 26px;
    }
    QPushButton#headerBtn:hover {
        background: rgba(122, 2, 25, 0.13);
        border-color: rgba(122, 2, 25, 0.30);
    }
    QPushButton#headerBtn:checked {
        background: rgba(107, 114, 128, 0.18);
        border-color: rgba(107, 114, 128, 0.35);
        color: #374151;
        font-weight: 600;
    }
    QPushButton#headerBtnHalt {
        background: rgba(220, 38, 38, 0.07);
        border: 1px solid rgba(220, 38, 38, 0.22);
        border-radius: 8px;
        padding: 4px 11px;
        font-size: 12px;
        color: #b91c1c;
        min-height: 26px;
    }
    QPushButton#headerBtnHalt:hover { background: rgba(220, 38, 38, 0.14); }
    QPushButton#headerBtnExit {
        background: #7A0219;
        border: none;
        border-radius: 8px;
        padding: 4px 13px;
        font-size: 12px;
        color: #ffffff;
        font-weight: 600;
        min-height: 26px;
    }
    QPushButton#headerBtnExit:hover { background: #9c0220; }
    QLabel#headerTitle {
        font-size: 15px;
        font-weight: 700;
        color: #7A0219;
        letter-spacing: 0.5px;
    }
    QLabel#flowRunning {
        background: rgba(34, 197, 94, 0.15); border: 1px solid rgba(34, 197, 94, 0.45);
        border-radius: 8px; padding: 3px 10px; color: #15803d; font-weight: 600;
    }
    QLabel#flowIdle {
        background: rgba(107, 114, 128, 0.08);
        border: 1px solid rgba(107, 114, 128, 0.35);
        border-radius: 8px; padding: 3px 10px; color: #4b5563; font-weight: 600;
    }
    QLabel#flowPreflight {
        background: rgba(37, 99, 235, 0.11);
        border: 1px solid rgba(37, 99, 235, 0.35);
        border-radius: 8px; padding: 3px 10px; color: #1d4ed8; font-weight: 600;
    }
    QLabel#flowLoading {
        background: rgba(14, 116, 144, 0.11);
        border: 1px solid rgba(14, 116, 144, 0.32);
        border-radius: 8px; padding: 3px 10px; color: #0f766e; font-weight: 600;
    }
    QLabel#flowTreating {
        background: rgba(120, 53, 15, 0.10);
        border: 1px solid rgba(120, 53, 15, 0.30);
        border-radius: 8px; padding: 3px 10px; color: #7c2d12; font-weight: 600;
    }
    QLabel#flowPositioning {
        background: rgba(109, 40, 217, 0.08);
        border: 1px solid rgba(109, 40, 217, 0.30);
        border-radius: 8px; padding: 3px 10px; color: #6b21a8; font-weight: 600;
    }
    QLabel#flowMeasuring {
        background: rgba(190, 24, 93, 0.08);
        border: 1px solid rgba(190, 24, 93, 0.28);
        border-radius: 8px; padding: 3px 10px; color: #9f1239; font-weight: 600;
    }
    QLabel#flowValidating {
        background: rgba(8, 145, 178, 0.10);
        border: 1px solid rgba(8, 145, 178, 0.35);
        border-radius: 8px; padding: 3px 10px; color: #0e7490; font-weight: 600;
    }
    QLabel#flowSaving {
        background: rgba(20, 83, 45, 0.09);
        border: 1px solid rgba(22, 101, 52, 0.30);
        border-radius: 8px; padding: 3px 10px; color: #166534; font-weight: 600;
    }
    QLabel#flowComplete {
        background: rgba(34, 197, 94, 0.14);
        border: 1px solid rgba(22, 101, 52, 0.40);
        border-radius: 8px; padding: 3px 10px; color: #15803d; font-weight: 600;
    }
    QLabel#flowReturning {
        background: rgba(71, 85, 105, 0.10);
        border: 1px solid rgba(71, 85, 105, 0.28);
        border-radius: 8px; padding: 3px 10px; color: #334155; font-weight: 600;
    }
    QLabel#flowError {
        background: rgba(220, 38, 38, 0.10);
        border: 1px solid rgba(220, 38, 38, 0.30);
        border-radius: 8px; padding: 3px 10px; color: #b91c1c; font-weight: 600;
    }
    QLabel#flowPaused {
        background: rgba(251, 191, 36, 0.18); border: 1px solid rgba(251, 191, 36, 0.55);
        border-radius: 8px; padding: 3px 10px; color: #92400e; font-weight: 600;
    }
    QLabel#flowHalted {
        background: rgba(220, 38, 38, 0.12); border: 1px solid rgba(220, 38, 38, 0.4);
        border-radius: 8px; padding: 3px 10px; color: #b91c1c; font-weight: 600;
    }
    QLabel#flowNocomm {
        background: rgba(107, 114, 128, 0.12); border: 1px solid rgba(107, 114, 128, 0.4);
        border-radius: 8px; padding: 3px 10px; color: #374151; font-weight: 600;
    }
    QLabel#flowOverride {
        background: rgba(71, 85, 105, 0.15); border: 1px dashed rgba(71, 85, 105, 0.55);
        border-radius: 8px; padding: 3px 10px; color: #334155; font-weight: 700;
    }
    QLabel#instOk {
        background: rgba(34,197,94,0.12); border: 1px solid rgba(34,197,94,0.35);
        border-radius: 7px; padding: 2px 9px; color: #15803d; font-size: 12px;
    }
    QLabel#instErr {
        background: rgba(220,38,38,0.10); border: 1px solid rgba(220,38,38,0.35);
        border-radius: 7px; padding: 2px 9px; color: #b91c1c; font-size: 12px;
    }
    QLabel#instSim {
        background: rgba(245,158,11,0.13); border: 1px solid rgba(217,119,6,0.38);
        border-radius: 7px; padding: 2px 9px; color: #92400e; font-size: 12px;
        font-weight: 650;
    }
    QLabel#instUnk {
        background: rgba(107,114,128,0.10); border: 1px solid rgba(107,114,128,0.3);
        border-radius: 7px; padding: 2px 9px; color: #6b7280; font-size: 12px;
    }
    QLabel#readBig  { font-size: 22px; font-weight: 700; color: #2f2827; }
    QLabel#readMed  { font-size: 16px; font-weight: 600; color: #2f2827; }
    QLabel#readLbl  { font-size: 11px; color: #9a8885; }
    QLabel#sectionHdr {
        font-size: 10px; font-weight: 700; color: #9a8885; letter-spacing: 1.2px;
    }
    QLabel#warnOrange {
        background: rgba(251,146,60,0.15); border: 1px solid rgba(251,146,60,0.5);
        border-radius: 8px; padding: 5px 12px; color: #c2410c;
    }
    QLabel#warnRed {
        background: rgba(220,38,38,0.12); border: 1px solid rgba(220,38,38,0.45);
        border-radius: 8px; padding: 5px 12px; color: #b91c1c;
    }
    QLabel#valuePill {
        background: rgba(243,238,226,0.85); border: 1px solid rgba(122,2,25,0.18);
        border-radius: 7px; padding: 3px 10px; color: #2f2827;
    }
    QLabel#valueMonospace {
        background: rgba(28, 20, 19, 0.06); border: 1px solid rgba(122,2,25,0.18);
        border-radius: 7px; padding: 4px 10px; color: #2f2827;
        font-family: "Courier New", monospace;
    }
"""

_NAV_ITEMS: list[tuple[str, str, int]] = [
    ("🏠", "Dashboard",    0),
    ("📋", "Sample Queue", 1),
    ("🔬", "Sequence",     2),
    ("📊", "Live Measure", 3),
    ("⚙️", "Settings",    4),
    ("🧪", "Calibration", 5),
]


_DEFAULT_WINDOW_SIZE = (1320, 820)
_DEFAULT_SIDEBAR_WIDTH = 252
_MIN_SIDEBAR_WIDTH = 240
_MAX_SIDEBAR_WIDTH = 288
_SIDEBAR_RESTORE_RATIO = 0.25
_MAIN_MAX_WIDTH_RATIO = 0.94
_MAIN_MAX_WIDTH = 1680
_MAIN_MAX_HEIGHT_RATIO = 0.92
_MAIN_MAX_HEIGHT = 1100
_MAIN_MIN_WIDTH = 900
_MAIN_MIN_HEIGHT = 640
_MAIN_FIXED_MIN_WIDTH_THRESHOLD = 1024
_QSETTINGS_ORG = "RAPID"
_QSETTINGS_APP = "RapidPy-rapid_main"
_QSETTINGS_QUEUE_ROWS = "ui/queue_rows"
_QSETTINGS_QUEUE_PROGRESS = "ui/queue_progress"
_QSETTINGS_QUEUE_RESUME_POS = "ui/queue_resume_pos"
_QSETTINGS_QUEUE_CURRENT_SAMPLE = "ui/queue_current_sample"
_QSETTINGS_QUEUE_ACTIVE = "ui/queue_active"
_QSETTINGS_SHOW_STARTUP_GUIDE = "ui/show_startup_guide"
_QSETTINGS_TILING_STATE = "ui/tiling_state"
_QSETTINGS_TILING_VERSION = "ui/tiling_layout_version"
_QSETTINGS_TWIN_PANES = "ui/twin_panes"
#: Bump when the default arrangement changes so saved layouts from an older
#: default are replaced once (v2: legible, width-adaptive workspaces).
_TILING_LAYOUT_VERSION = 2
_QSETTINGS_TILE_TOOLS = "ui/tile_tool_windows"

#: Tile keys for the six main panels, in ``_NAV_ITEMS`` order.  They match the
#: public ``navigate_to`` names so links, menus and tiles share one vocabulary.
_PANEL_KEYS = ("dashboard", "queue", "sequence", "measure", "settings", "calibration")

#: Width a panel needs to stay legible side by side with another panel.
_PANEL_LEGIBLE_WIDTH = {"dashboard": 600, "measure": 880, "settings": 690, "calibration": 620}


def _default_tiling(canvas_width: int) -> tuple[dict, dict]:
    """First-start / Reset Layout arrangement, chosen for the available width.

    Panels share a workspace only when both stay legible; otherwise each heavy
    panel gets its own workspace (operators can tile them as they like).
    """
    gap = 24

    def pair(a: str, b: str) -> bool:
        return canvas_width >= _PANEL_LEGIBLE_WIDTH[a] + _PANEL_LEGIBLE_WIDTH[b] + gap

    workspaces: list[dict] = []
    if pair("dashboard", "measure"):
        workspaces.append({"split": "h", "ratios": [0.4, 0.6], "children": [{"leaf": "dashboard"}, {"leaf": "measure"}]})
    else:
        workspaces += [{"leaf": "dashboard"}, {"leaf": "measure"}]
    workspaces += [{"leaf": "queue"}, {"leaf": "sequence"}]
    if pair("settings", "calibration"):
        workspaces.append({"split": "h", "ratios": [0.5, 0.5], "children": [{"leaf": "settings"}, {"leaf": "calibration"}]})
    else:
        workspaces += [{"leaf": "settings"}, {"leaf": "calibration"}]
    layout = {number: tree for number, tree in enumerate(workspaces, start=1)}
    focus = {}
    for number, tree in layout.items():
        first = tree
        while "leaf" not in first:
            first = first["children"][0]
        focus[number] = first["leaf"]
    return layout, focus


def clamp_window_size_for_screen(available: QtCore.QRect, requested: tuple[int, int]) -> tuple[int, int]:
    """Backward-compatible alias retained for legacy tests/callers.

    Rapidly moved into :func:`rapidpy_common.ui.clamp_window_geometry`.
    """
    return clamp_window_geometry(available, requested)


def _clamp_main_window_size(available: QtCore.QRect, requested: tuple[int, int]) -> tuple[int, int]:
    requested_width, requested_height = requested
    available_width = max(1, int(available.width()))
    available_height = max(1, int(available.height()))
    width_cap = min(
        available_width,
        _MAIN_MAX_WIDTH,
        max(1, int(available_width * _MAIN_MAX_WIDTH_RATIO)),
    )
    height_cap = min(
        available_height,
        _MAIN_MAX_HEIGHT,
        max(1, int(available_height * _MAIN_MAX_HEIGHT_RATIO)),
    )
    tiny_profile = available_width < _MAIN_FIXED_MIN_WIDTH_THRESHOLD
    if tiny_profile:
        minimum_width = min(width_cap, max(MIN_WINDOW_WIDTH, int(available_width * 0.82)))
    else:
        minimum_width = min(width_cap, _MAIN_MIN_WIDTH)
    minimum_height = min(height_cap, _MAIN_MIN_HEIGHT)
    requested_width = max(1, int(requested_width))
    requested_height = max(1, int(requested_height))
    width = max(minimum_width, min(requested_width, width_cap))
    height = max(minimum_height, min(requested_height, height_cap))
    return min(width, available_width), min(height, available_height)


def clamp_sidebar_target(
    requested: int,
    *,
    window_width: int,
    minimum: int,
    maximum: int,
    ratio: float,
) -> int:
    """Return a sidebar width bounded by explicit limits and fractional window width."""
    cap = max(minimum, int(max(1, window_width) * ratio))
    return max(minimum, min(requested, maximum, cap))


def _sidebar_button_label(icon: str, label: str) -> str:
    return f"  {icon}  {label}"


def _allow_horizontal_compression(widget: QtWidgets.QWidget) -> None:
    widget.setMinimumWidth(0)
    widget.setSizePolicy(
        QtWidgets.QSizePolicy.Policy.Ignored,
        widget.sizePolicy().verticalPolicy(),
    )


def _header_label_fit(label: QtWidgets.QLabel, minimum: int) -> None:
    """Header text keeps its natural width but may shrink to ``minimum``.

    ``Ignored`` let the stretch squeeze run state and sample text to nothing.
    """
    label.setSizePolicy(QtWidgets.QSizePolicy.Policy.Preferred, label.sizePolicy().verticalPolicy())
    label.setMinimumWidth(minimum)


class _AdaptivePanelStack(QtWidgets.QStackedWidget):
    def sizeHint(self) -> QtCore.QSize:
        return super().sizeHint()

    def minimumSizeHint(self) -> QtCore.QSize:
        hint = super().minimumSizeHint()
        # Hidden pages must not force an oversized startup width, while their
        # vertical minimum remains available to the window layout.
        screen = self.screen()
        app = QtWidgets.QApplication.instance()
        if screen is None and app is not None:
            screen = app.primaryScreen()
        max_height = hint.height()
        if screen is not None:
            max_height = min(max_height, screen.availableGeometry().height())
        return QtCore.QSize(0, max_height)


class _StateLabel(QtWidgets.QLabel):
    """The run state badge. It works as a button while it shows an error."""
    clicked = QtCore.Signal()

    def set_clickable(self, on):
        self.setCursor(QtCore.Qt.CursorShape.PointingHandCursor if on else QtCore.Qt.CursorShape.ArrowCursor)
        self.setFocusPolicy(QtCore.Qt.FocusPolicy.TabFocus if on else QtCore.Qt.FocusPolicy.NoFocus)

    def mouseReleaseEvent(self, event):
        if event.button() == QtCore.Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()

    def keyPressEvent(self, event):
        if event.key() in (QtCore.Qt.Key.Key_Return, QtCore.Qt.Key.Key_Enter, QtCore.Qt.Key.Key_Space):
            self.clicked.emit()
        else:
            super().keyPressEvent(event)


class MainWindow(QtWidgets.QMainWindow):
    af_history_warning = QtCore.Signal(str)
    af_commissioning_notice = QtCore.Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("rapidMainWindow")
        self.setWindowTitle("RAPID v4 — Paleomagnetics Control System")
        icon = app_icon()
        if not icon.isNull():
            self.setWindowIcon(icon)
        self.resize(*_DEFAULT_WINDOW_SIZE)
        self._sidebar_min_width = _MIN_SIDEBAR_WIDTH
        self._sidebar_default_width = _DEFAULT_SIDEBAR_WIDTH
        self._settings = QtCore.QSettings(_QSETTINGS_ORG, _QSETTINGS_APP)
        self._startup_guide_dialog: StartupGuideDialog | None = None
        self._startup_guide_scheduled = False
        self._startup_safety_started = False
        self._startup_safety_running = False
        self._shown_safety_status = None
        self._closeout_prompt_open = False
        self._clean_coils_worker = None
        self._startup_safety_runner = LifecycleRunner(self)
        self._startup_safety_runner.finished.connect(self._startup_safety_finished)
        self._nav_btns: list[QtWidgets.QPushButton] = []

        # Persistent configuration (load or create defaults)
        self.config: AppConfig = AppConfig.load()
        self._notifier = Notifier(
            NotificationSettings.load(self._notifications_path()),
            log_path=self._notifications_path().with_name("notifications.log"),
        )
        self._current_sample = "UNKNOWN"
        self.sample_registrations = None
        self._ownership = DeviceOwnershipManager()
        self._owned_dialog_leases: dict[str, object] = {}
        self._owned_dialogs: dict[str, QtWidgets.QWidget] = {}
        self._shutdown_cleanup_requested = False
        self._settings_to_restore: AppConfig | None = None
        self._instrument_monitor = InstrumentMonitor()
        self._idle_squid_thread = None
        self._idle_squid_connection = None
        self._shutdown_retry_pending = False
        self._shutdown_requested_dialogs = set()
        self._data_sync = DataSync(
            lambda: self.config.general.data_dir, self._instrument_busy, self)
        self._data_sync.finished.connect(self._data_sync_finished)
        self._shutdown_timer = QtCore.QTimer(self)
        self._shutdown_timer.setSingleShot(True)
        self._shutdown_timer.timeout.connect(self._retry_shutdown)
        self._external_process_leases: dict[int, tuple[object, list[object], QtCore.QTimer]] = {}
        from rapidpy_common.af_readback_guard import AfCommissioningSession
        self._af_commissioning = AfCommissioningSession(self.af_commissioning_notice.emit)
        self._publish_autocal_snapshot()
        self._autocal = CalibrationService(
            lambda: self._autocal_snapshot,
            station_factory=self._make_autocal_station,
            lease=self._acquire_autocal_station,
            blocker=self._autocal_owner_blocker,
            admit_ramps=self._admit_autocal_ramps,
        )
        self._autocal.reconcile_apply(self.config)
        self._twin_now = monotonic
        self._twin_store = TwinStore(geometry_from_config(self.config, revision=1), self._twin_mode())
        self._twin_reader = self._twin_store.reader
        self._twin_feeds = {}
        self._twin_run = None
        self._instrument_monitor.reset(self.config.calibration)
        self._rebuild_diagnostic_backends(nocomm=bool(self.config.general.nocomm))
        self._measurement_backend: MeasurementAutomationBackend = build_measurement_backend(
            self.config,
            susceptibility_backend=self._susceptibility_backend,
        )
        self._bind_measurement_af_admission()
        self._bind_twin_feeds()
        self._wire_af_history_warnings()

        # Runtime estimator — initialised from config step times
        self._estimator = RuntimeEstimator(self.config.sequence.as_estimator_dict())
        self._sequence_labels: list[str] = []  # current loaded sequence step labels
        self._rockmag_routine_plan: object | None = None
        self._thermal_routine_plan: object | None = None
        self._queue_plan: list[QueueCommand] = []
        self._queue_pos: int = 0
        self._queue_resume_pos: int = 0
        self._queue_current_sample: str | None = None
        self._queue_current_command: QueueCommand | None = None
        self._queue_active: bool = False
        self._queue_last_warnings: list[str] = []
        self._queue_paused: bool = False
        self._queue_lease: object | None = None
        self._queue_native_startup = None
        self._queue_native_session = None
        self._queue_loaded_command = None
        self._queue_meas_pending_start = False
        self._queue_preparation: QueuePreparationWorker | None = None
        self._queue_preparation_request = None
        self._queue_preparation_cancel_reason = None
        self._queue_starting = False
        self._queue_command_thread = self._queue_command_worker = None
        self._queue_command_leases = []
        self._queue_worker_command = None
        self._queue_pending_finalize = None
        self._queue_recovery_running = self._close_after_queue_shutdown = False
        self._queue_stand_down = None      # what to open once a failed run has let go of the instrument
        self._queue_stood_down = None      # the session whose connections are already closed
        self._tool_after_close = None
        self._queue_settle_timer = QtCore.QTimer(self)
        self._queue_settle_timer.setSingleShot(True)
        self._queue_settle_timer.timeout.connect(self._queue_command_settled)
        self._queue_advance_timer = QtCore.QTimer(self)
        self._queue_advance_timer.setSingleShot(True)
        self._queue_advance_timer.timeout.connect(self._run_next_queue_command)
        self._workflow_state = "idle"
        self._error_reason = ""
        self._current_step = "—"
        self._current_treatment = "—"
        self._status_override_active = False
        self._companion: CompanionBridge | None = None
        self._companion_dialog = None
        self._companion_run_epoch = 0
        self._companion_diagnostics: list[dict[str, str]] = []

        # Live countdown timer (1 Hz, used when a run is active)
        self._run_start_time: "datetime | None" = None
        self._run_current_idx: int = 0
        self._run_timer = QtCore.QTimer(self)
        self._run_timer.setInterval(1000)
        self._run_timer.timeout.connect(self._tick_run_countdown)

        self._build_header()
        self._build_central()
        self._idle_squid_timer = QtCore.QTimer(self)
        self._idle_squid_timer.setInterval(1800)
        self._idle_squid_timer.timeout.connect(self._observe_idle_squid)
        self._idle_squid_timer.start()
        self._glass_elevation_timer = QtCore.QTimer(self)
        self._glass_elevation_timer.setSingleShot(True)
        self._glass_elevation_timer.timeout.connect(lambda: install_glass_elevation(self))
        self._glass_elevation_timer.start(0)
        self._build_statusbar()
        self.af_history_warning.connect(self.set_status)
        self.af_commissioning_notice.connect(self._show_af_commissioning)
        self._build_menu()
        self._restore_layout_state()

        # Populate settings panel from config
        self._settings_panel.load_from_config(self.config)
        self._nocomm_btn.blockSignals(True)
        self._nocomm_btn.setChecked(self.config.general.nocomm)
        self._nocomm_btn.blockSignals(False)
        self.set_flow_state(self._workflow_state)
        self._update_operating_mode_display()
        reason = self._autocal.station_state().reason
        if reason:
            self.set_status(reason)

        self._diagnostic_timer = QtCore.QTimer(self)
        self._diagnostic_timer.setInterval(10_000)
        self._diagnostic_timer.timeout.connect(self._refresh_dashboard_diagnostics)
        self._diagnostic_timer.start()
        self._defer_window_callback(0, self._refresh_dashboard_diagnostics)

        self._clock = QtCore.QTimer(self)
        self._clock.timeout.connect(self._tick_clock)
        self._clock.start(1000)
        self._fit_window_to_current_screen()
        self._defer_window_callback(0, self._fit_window_to_current_screen)
        self._defer_window_callback(0, self._wire_screen_guard)


    # ── Header toolbar ────────────────────────────────────────────────────────
    def _build_header(self) -> None:
        header = QtWidgets.QFrame()
        header.setObjectName("header")
        header.setFixedHeight(54)
        _allow_horizontal_compression(header)

        hl = QtWidgets.QHBoxLayout(header)
        hl.setContentsMargins(18, 0, 14, 0)
        hl.setSpacing(10)

        self._header_icon = brand_label(30, header)
        self._header_icon.setToolTip("RAPID v4")
        hl.addWidget(self._header_icon, 0, QtCore.Qt.AlignmentFlag.AlignVCenter)
        title = QtWidgets.QLabel("RAPID v4")
        title.setObjectName("headerTitle")
        title.setToolTip("RAPID v4")
        _header_label_fit(title, 0)
        hl.addWidget(title)
        hl.addWidget(_vline())

        self._flow_lbl = _StateLabel("◎  Idle")
        self._flow_lbl.clicked.connect(self._show_station_problem)
        self._flow_lbl.setObjectName("flowIdle")
        self._flow_lbl.setToolTip("Run state")
        # The run state must stay readable at every window width.
        _header_label_fit(self._flow_lbl, 96)
        self._flow_lbl.setMaximumHeight(28)  # capsule, not a full-height block
        hl.addWidget(self._flow_lbl, 0, QtCore.Qt.AlignmentFlag.AlignVCenter)
        hl.addWidget(_vline())

        self._sample_hdr = QtWidgets.QLabel("Sample: —")
        self._sample_hdr.setStyleSheet("color: #4d3a39; font-size: 13px;")
        self._sample_hdr.setToolTip("Current sample")
        _header_label_fit(self._sample_hdr, 40)
        hl.addWidget(self._sample_hdr)

        self._step_hdr = QtWidgets.QLabel("Step: —")
        self._step_hdr.setStyleSheet("color: #7a6f6e; font-size: 12px;")
        self._step_hdr.setToolTip("Current step")
        _header_label_fit(self._step_hdr, 40)
        hl.addWidget(self._step_hdr)

        hl.addStretch()

        self._pause_btn = QtWidgets.QPushButton("⏸  Pause")
        self._pause_btn.setObjectName("headerBtn")
        self._halt_btn  = QtWidgets.QPushButton("■  Halt")
        self._halt_btn.setObjectName("headerBtnHalt")
        self._nocomm_btn = QtWidgets.QPushButton("⊘  No-Comm")
        self._nocomm_btn.setObjectName("headerBtn")
        self._nocomm_btn.setCheckable(True)
        self._nocomm_btn.toggled.connect(self._on_nocomm_toggled)

        quit_btn = QtWidgets.QPushButton("✕  Exit")
        quit_btn.setObjectName("headerBtnExit")
        quit_btn.clicked.connect(self._request_shutdown)

        self._pause_btn.clicked.connect(self._on_header_pause)
        self._halt_btn.clicked.connect(self._on_header_halt)
        for btn, tip in (
            (self._pause_btn, "Pause the active queue or measurement"),
            (self._halt_btn, "Halt the active queue or measurement"),
            (self._nocomm_btn, "Toggle no-communication simulation mode"),
            (quit_btn, "Exit RAPID"),
        ):
            # Safety controls are never truncated: they keep their full label.
            btn.setToolTip(tip)
            btn.setSizePolicy(QtWidgets.QSizePolicy.Policy.Fixed, QtWidgets.QSizePolicy.Policy.Fixed)
            hl.addWidget(btn)

        self._header_frame = header
        self._header_layout = hl
        self._header_title = title
        self._nocomm_text = self._nocomm_btn.text()
        self._exit_btn = quit_btn
        header.installEventFilter(self)

        tb = QtWidgets.QToolBar()
        tb.setMovable(False)
        tb.setFloatable(False)
        tb.setStyleSheet("QToolBar { border: none; padding: 0; margin: 0; }")
        tb.setMinimumWidth(0)
        tb.addWidget(header)
        self.addToolBar(QtCore.Qt.TopToolBarArea, tb)

    def _fit_header(self) -> None:
        """Degrade the header in stages so Pause/Halt/run state never truncate."""
        header = getattr(self, "_header_frame", None)
        if header is None:
            return
        layout = self._header_layout
        stages = (
            lambda: self._step_hdr.setVisible(False),
            lambda: (self._sample_hdr.setVisible(False), self._header_title.setVisible(False)),
            lambda: (self._nocomm_btn.setText("⊘"), self._exit_btn.setText("✕")),
        )
        self._step_hdr.setVisible(True)
        self._sample_hdr.setVisible(True)
        self._header_title.setVisible(True)
        self._nocomm_btn.setText(self._nocomm_text)
        self._exit_btn.setText("✕  Exit")
        for stage in stages:
            layout.invalidate()
            if layout.minimumSize().width() <= header.width():
                return
            stage()
        layout.invalidate()

    def eventFilter(self, obj: QtCore.QObject, event: QtCore.QEvent) -> bool:  # type: ignore[override]
        if obj is getattr(self, "_header_frame", None) and event.type() == QtCore.QEvent.Type.Resize:
            self._fit_header()
        return super().eventFilter(obj, event)

    # ── Central widget: sidebar + stacked panels ──────────────────────────────
    def _build_central(self) -> None:
        root = GlassBackdrop()
        layout = QtWidgets.QVBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.setCentralWidget(root)
        self._safety_banner = SafetyBanner(root)
        self._safety_banner.label.setWordWrap(True)
        self._safety_banner.recover_requested.connect(self._open_pending_recovery)
        layout.addWidget(self._safety_banner)
        sidebar_fit_width = _DEFAULT_SIDEBAR_WIDTH

        # ── Sidebar ──
        sidebar = QtWidgets.QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setMinimumWidth(_MIN_SIDEBAR_WIDTH)
        sidebar.setMaximumWidth(_MAX_SIDEBAR_WIDTH)
        sidebar.setContentsMargins(0, 0, 0, 0)
        sidebar.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Fixed,
            QtWidgets.QSizePolicy.Policy.Expanding,
        )
        self._sidebar = sidebar
        # Sidebar content scrolls on short screens instead of being squeezed.
        sidebar_outer = QtWidgets.QVBoxLayout(sidebar)
        sidebar_outer.setContentsMargins(0, 0, 0, 0)
        sidebar_scroll = QtWidgets.QScrollArea()
        sidebar_scroll.setObjectName("sidebarScroll")
        sidebar_scroll.setWidgetResizable(True)
        sidebar_scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        sidebar_scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        # Thin overlay-style scrollbar: it must not steal width from the nav labels.
        sidebar_scroll.setStyleSheet(
            "QScrollArea#sidebarScroll, QScrollArea#sidebarScroll > QWidget > QWidget { background: transparent; }"
            "QScrollArea#sidebarScroll QScrollBar:vertical { width: 6px; margin: 2px 0; background: transparent; }"
            "QScrollArea#sidebarScroll QScrollBar::handle:vertical { background: rgba(0,0,0,70); border-radius: 3px; min-height: 30px; }"
            "QScrollArea#sidebarScroll QScrollBar::add-line:vertical, QScrollArea#sidebarScroll QScrollBar::sub-line:vertical { height: 0; }"
        )
        sidebar_content = QtWidgets.QWidget()
        sidebar_scroll.setWidget(sidebar_content)
        sidebar_outer.addWidget(sidebar_scroll)
        sl = QtWidgets.QVBoxLayout(sidebar_content)
        # No side margins: when the thin scrollbar shows at the 240 px minimum
        # sidebar width the nav labels still get their full width.
        sl.setContentsMargins(0, 6, 0, 6)
        sl.setSpacing(3)

        def _sec_hdr(text: str) -> QtWidgets.QLabel:
            lbl = QtWidgets.QLabel(text)
            lbl.setObjectName("sectionHdr")
            lbl.setContentsMargins(8, 0, 0, 4)
            return lbl

        # ── Tiling canvas (Omarchy-style workspaces) ──
        self._stack = TilingCanvas(workspaces=6, chrome="mac")
        sl.addWidget(_sec_hdr("WORKSPACES"))
        self._workspace_bar = WorkspaceBar(self._stack)
        self._workspace_bar.setToolTip(
            f"Workspaces · {_TILING_MODIFIER}+1…6 to switch, {_TILING_MODIFIER}+Space to open a panel, "
            f"{_TILING_MODIFIER}+K for all key bindings"
        )
        sl.addWidget(self._workspace_bar)
        sl.addSpacing(8)

        sl.addWidget(_sec_hdr("MAIN"))
        self._btn_group = QtWidgets.QButtonGroup(self)
        self._btn_group.setExclusive(True)
        sidebar_buttons: list[QtWidgets.QPushButton] = []
        for icon, label, idx in _NAV_ITEMS:
            btn = QtWidgets.QPushButton(_sidebar_button_label(icon, label))
            btn.setObjectName("navBtn")
            btn.setCheckable(True)
            btn.setSizePolicy(
                QtWidgets.QSizePolicy.Policy.Expanding,
                QtWidgets.QSizePolicy.Policy.Fixed,
            )
            btn.setMinimumHeight(40)
            btn.setToolTip(label)
            sidebar_fit_width = max(sidebar_fit_width, btn.sizeHint().width() + 20)
            btn.clicked.connect(lambda _checked, i=idx: self._nav_select(i))
            self._btn_group.addButton(btn)
            self._nav_btns.append(btn)
            sl.addWidget(btn)
            sidebar_buttons.append(btn)

        sl.addSpacing(16)
        sl.addWidget(_sec_hdr("DIAGNOSTICS"))

        for icon, label, slot in [
            ("🔌", "DC Motors",  self._launch_dc_motors),
            ("🌊", "AF Demag",   self._launch_af),
            ("🧲", "IRM / ARM",  self._launch_irm),
            ("💧", "Vacuum",     self._launch_vacuum),
            ("🔭", "SQUID Comm", self._launch_squid),
        ]:
            btn = QtWidgets.QPushButton(_sidebar_button_label(icon, label))
            btn.setObjectName("navBtn")
            btn.setSizePolicy(
                QtWidgets.QSizePolicy.Policy.Expanding,
                QtWidgets.QSizePolicy.Policy.Fixed,
            )
            btn.setMinimumHeight(40)
            btn.setToolTip(label)
            sidebar_fit_width = max(sidebar_fit_width, btn.sizeHint().width() + 16)
            btn.clicked.connect(slot)
            sl.addWidget(btn)
            sidebar_buttons.append(btn)
        sidebar_fit_width = max(_MIN_SIDEBAR_WIDTH, sidebar_fit_width)
        sidebar_fit_width = min(_MAX_SIDEBAR_WIDTH, sidebar_fit_width)
        sidebar.setMinimumWidth(_MIN_SIDEBAR_WIDTH)
        self._sidebar_min_width = _MIN_SIDEBAR_WIDTH
        self._sidebar_default_width = max(
            self._sidebar_min_width,
            min(
                _MAX_SIDEBAR_WIDTH,
                clamp_sidebar_target(
                    sidebar_fit_width,
                    window_width=max(1, self.width()),
                    minimum=self._sidebar_min_width,
                    maximum=_MAX_SIDEBAR_WIDTH,
                    ratio=_SIDEBAR_RESTORE_RATIO,
                ),
            ),
        )
        for btn in sidebar_buttons:
            btn.setSizePolicy(
                QtWidgets.QSizePolicy.Policy.Expanding,
                QtWidgets.QSizePolicy.Policy.Fixed,
            )
            btn.setContentsMargins(0, 0, 0, 0)

        sl.addStretch()
        brand_row = QtWidgets.QHBoxLayout()
        brand_row.setContentsMargins(10, 4, 8, 2)
        brand_row.setSpacing(8)
        brand_row.addWidget(brand_label(22, sidebar))
        ver = QtWidgets.QLabel("RAPID v4.0 · Phase 2")
        ver.setStyleSheet("color: #9a8d90; font-size: 10px; background: transparent;")
        brand_row.addWidget(ver, 1)
        sl.addLayout(brand_row)

        # ── Panels live in tiles on the canvas created above ──
        self._stack.currentChanged.connect(self._stack.updateGeometry)
        self._stack.currentChanged.connect(self._sync_nav_from_canvas)
        self._stack.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Expanding,
            QtWidgets.QSizePolicy.Policy.Expanding,
        )
        self._stack.setMinimumSize(0, 0)
        self._dashboard   = DashboardPanel()
        self._dashboard.refresh_diagnostics_requested.connect(
            self._refresh_dashboard_diagnostics
        )
        self._dashboard.load_sample_requested.connect(self._open_sample_loading)
        self._sample_queue = SampleQueuePanel(host=LoadingHost(
            settings=self._settings,
            data_dir=lambda: self.config.general.data_dir,
            backup_dir=lambda: self.config.general.backup_dir,
            sequence=lambda: tuple(self._sequence_labels),
            edit_sequence=lambda: self._nav_select(2),
            geometry=self._loading_geometry,
            simulated=lambda: self.config.general.nocomm,
            busy=self._has_active_automation,
            place=self._place_files,
            message=self.set_status,
            log_folder=lambda: log_directory() / "runs",
        ))
        queue = self._sample_queue
        queue.samples_changed.connect(lambda: self._instrument_panel.set_queue_cups(queue.changer_cups()))
        self._refresh_queue_vacuum_note()
        self._sample_queue.sample_index_requested.connect(self._load_sample_from_index)
        self._sequence    = SequencePanel()
        self._measurement = MeasurementPanel()
        self._run_record = queue.record
        self._run_record.changed.connect(self._feed_step_monitor)
        self._run_record.logged.connect(self._log_to_step_monitor)
        self._measurement.attach_run(self._run_record)
        self._measurement.sample_run_finished.connect(self._on_queue_sample_finished)
        self._settings_panel    = SettingsPanel()
        self._calibration_panel = CalibrationCenterPanel(
            self, backend_provider=lambda: self.measurement_backend(), rod_scan_provider=self._prepare_rod_scan,
            autocal_service=self._autocal, close_with_config=self._restore_settings_and_close,
        )
        self._calibration_panel.set_height_data_root(self._height_survey_root)
        self._calibration_panel.set_height_center(lambda: self.config.motion.meas_pos, self._apply_squid_center)
        self._calibration_panel.rod_scan_recovery_required.connect(self._on_rod_scan_recovery_required)
        self._calibration_panel.thermal_plan_recorded.connect(self._install_thermal_plan)
        self._calibration_panel.autocal_sweep_started.connect(self._advance_companion_run_epoch)
        for (icon, label, _idx), key, panel in zip(_NAV_ITEMS, _PANEL_KEYS, (
            self._dashboard,
            self._sample_queue,
            self._sequence,
            self._measurement,
            self._settings_panel,
            self._calibration_panel,
        )):
            panel.setMinimumWidth(0)
            panel.setMinimumHeight(0)
            panel.setSizePolicy(
                QtWidgets.QSizePolicy.Policy.Expanding,
                QtWidgets.QSizePolicy.Policy.Expanding,
            )
            panel.setMinimumSize(0, 0)
            self._stack.register(key, panel, label, icon=icon)
        self._apply_default_tiling()
        for title, slot in (
            ("🔌  DC Motors", self._launch_dc_motors),
            ("💧  Vacuum", self._launch_vacuum),
            ("🔭  SQUID Comm", self._launch_squid),
            ("📟  Step Monitor", self._launch_step_monitor),
            ("🐞  Debug Console", self._launch_debug_console),
            ("📷  Webcam Monitor", self._launch_webcam),
            ("📈  Data Review (separate app)", self._launch_data_viewer),
        ):
            self._stack.add_launcher_action(title, slot)
        self._tiling_shortcuts = install_tiling_shortcuts(self, self._stack)
        self._sync_dashboard_run_state()

        splitter = QtWidgets.QSplitter(QtCore.Qt.Horizontal)
        splitter.setObjectName("mainSplit")
        splitter.setChildrenCollapsible(False)
        splitter.setHandleWidth(2)
        splitter.addWidget(sidebar)
        splitter.addWidget(self._stack)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        self._main_splitter = splitter
        self._main_splitter.splitterMoved.connect(self._on_splitter_moved)
        self._instrument_panel = InstrumentMonitorPanel(
            self._instrument_monitor, lambda: self.config, lambda: (self._workflow_state, self._current_treatment),
            self._active_measurement_cup, sidebar,
            twin_reader=self._twin_reader, now=self._twin_now, pane_host=root,
        )
        self._instrument_panel.follow_stage(self._sample_queue.stage)
        self._measurement.attach_live(self._instrument_monitor, self._live_measurement_context,
                                      self._instrument_panel)
        self._measurement.use_settings(self._settings)
        # The small twins stay at the foot of the sidebar; XY and Z open as floating panes.
        sidebar_outer.addWidget(self._instrument_panel)
        layout.addWidget(splitter, 1)

    def _current_screen(self) -> QtCore.QRect | None:
        return _screen_area_for_widget(self)

    def _resolved_work_area(self) -> QtCore.QRect:
        available = self._current_screen()
        if available is not None and available.width() > 0 and available.height() > 0:
            return available

        screen = QtWidgets.QApplication.primaryScreen()
        if screen is not None:
            primary = screen.availableGeometry()
            if primary.width() > 0 and primary.height() > 0:
                return primary

        return QtCore.QRect(0, 0, 1366, 768)

    def _clamp_window_to_work_area(self, available: QtCore.QRect | None = None) -> tuple[int, int]:
        work_area = available or self._resolved_work_area()
        fitted_w, fitted_h = _clamp_main_window_size(work_area, (self.width(), self.height()))
        # Only the restored size is compact. A maximum size would remove the
        # Maximize button on Windows.
        allow_maximize(self)
        self.setMinimumSize(min(_MAIN_MIN_WIDTH, fitted_w), min(_MAIN_MIN_HEIGHT, fitted_h))
        self.resize(min(self.width(), fitted_w), min(self.height(), fitted_h))
        return fitted_w, fitted_h

    def _fit_window_to_current_screen(self, *_args: object) -> None:
        if self.isMinimized() or self.isMaximized() or self.isFullScreen():
            return
        available = self._current_screen()
        if available is None:
            available = self._resolved_work_area()
        if available.width() <= 0 or available.height() <= 0:
            return

        clamp_to_work_area = getattr(self, "_clamp_window_to_work_area", None)
        if callable(clamp_to_work_area):
            fitted_w, fitted_h = clamp_to_work_area(available)
        else:
            fitted_w, fitted_h = _clamp_main_window_size(
                available,
                (self.width(), self.height()),
            )
            minimum_size = self.minimumSize()
            if minimum_size.isValid() and not minimum_size.isNull():
                self.setMinimumSize(
                    min(minimum_size.width(), fitted_w),
                    min(minimum_size.height(), fitted_h),
                )
            allow_maximize(self)
            self.resize(min(self.width(), fitted_w), min(self.height(), fitted_h))
        keep_frame_inside(self, available)
        if hasattr(self, "_main_splitter") and hasattr(self, "_sidebar") and self.width() > 0:
            sidebar_target = clamp_sidebar_target(
                self._sidebar_default_width,
                window_width=self.width(),
                minimum=self._sidebar_min_width,
                maximum=_MAX_SIDEBAR_WIDTH,
                ratio=_SIDEBAR_RESTORE_RATIO,
            )
            self._main_splitter.setSizes(
                [sidebar_target, max(1, self.width() - sidebar_target)]
            )

    def _wire_screen_guard(self) -> None:
        if (getattr(self, "_screen_guarded", False)
                or getattr(QtWidgets.QApplication.instance(), "_rapidpy_window_guard", None) is not None):
            return
        handle = self.windowHandle()
        if handle is None or handle.screen() is None:
            self._defer_window_callback(75, self._wire_screen_guard)
            return
        handle.screen().availableGeometryChanged.connect(
            lambda *_sig_args: self._fit_window_to_current_screen(*_sig_args)
        )
        handle.screenChanged.connect(lambda _screen: self._fit_window_to_current_screen())
        self._screen_guarded = True

    def showEvent(self, event: QtGui.QShowEvent) -> None:  # type: ignore[override]
        super().showEvent(event)
        self._fit_window_to_current_screen()
        self._defer_window_callback(0, self._fit_window_to_current_screen)
        self._wire_screen_guard()
        if not self._startup_safety_started:
            self._defer_window_callback(0, self._start_startup_safety)
        self._schedule_startup_guide()

    def _start_startup_safety(self):
        if self._startup_safety_started or self._shutdown_cleanup_requested or not self.isVisible():
            return
        self._startup_safety_started = True
        # Reading the safety file needs no hardware; only RAPID's own record
        # needs the background recovery that holds off other controls.
        status = self._pending_hardware_status()
        if status.kind != "own":
            if status.kind != "none":
                self._show_pending_recovery(status)
            return
        self._startup_safety_running = True
        af, motors = self._af_demag_backend, self._dc_motor_backend
        store = getattr(self._measurement_backend, "_safety_store", None)
        with self._ownership._lock:
            devices_busy = bool(self._ownership._owners)
        hardware_mode = (self.config.general.nocomm is False and not self._has_active_automation()
                         and not devices_busy and not self._external_process_leases
                         and not install_in_progress(self))
        lifecycle = SafetyLifecycle(
            "rapid_main", store=store,
            recover_own=lambda state: recover_startup_outputs(
                state, hardware_mode=hardware_mode, af=af, motors=motors, store=store),
        )

        def check():
            result = lifecycle.startup()
            return describe_pending("rapid_main", store), result

        self._startup_safety_runner.start(check)

    @QtCore.Slot(object)
    def _startup_safety_finished(self, outcome):
        self._startup_safety_running = False
        if isinstance(outcome, Exception):
            message = "Could not check the safety file. Check the instrument before continuing."
            self._safety_banner.show_status(SafeStateResult(False, "error", message))
            self.set_status(message)
            return
        status, result = outcome
        self._show_pending_recovery(status, result)
        if status.kind == "none" and result.ok and result.message == "Outputs verified off.":
            self.set_status(result.message)
        if getattr(self, "_homing_after_safety_check", False):
            self._defer_window_callback(0, self._offer_startup_homing)

    def _show_pending_recovery(self, status, result=None):
        self._shown_safety_status = status
        if status.kind == "live":
            self._diagnostics_menu.setEnabled(False)
            self._measurement.setEnabled(False)
            self._calibration_panel.setEnabled(False)
        if status.kind == "own":
            instruction = pending_recovery_message(state=status.state)
            message = f"Outputs NOT verified off. {instruction}"
            if result is not None and not result.ok and result.message != message:
                message = f"{result.message} {instruction}"
            status = replace(status, message=message)
            panel = status.owner.panel
            button = {"Treatment Recovery": "Open IRM / ARM Control",
                      "Recover Interrupted Queue": "Recover now"}.get(panel, f"Open {panel}")
            self._safety_banner.recover_button.setText(button)
        self._safety_banner.show_status(status)
        if status.kind != "none":
            self.set_status(status.message)

    def _pending_hardware_status(self):
        backend = getattr(self, "_measurement_backend", None)
        return describe_pending("rapid_main", getattr(backend, "_safety_store", None))

    @QtCore.Slot()
    def _show_station_problem(self):
        """The Error badge was clicked: say what happened and offer the action that clears it."""
        if self._workflow_state != 'error' or self._shutdown_cleanup_requested or self._startup_safety_running:
            return
        status = self._pending_hardware_status()
        fix = None
        if self._queue_command_thread is not None or self._measurement.is_active():
            label, note = '', 'RAPID is still stopping. Try again in a moment.'
        elif self._queue_native_session is not None or (
                status.kind == 'own' and status.owner.panel == 'Recover Interrupted Queue'):
            label, fix = 'Fix Now…', self._fix_interrupted_queue
            note = (f'You can still use Diagnostics > {self._tools_beside_stopped_run()} before that.\n\n'
                    'Fix Now closes the interrupted run. RAPID switches the field outputs off, raises the tube if it '
                    'is down and switches the vacuum off. It asks you to confirm first.')
        elif status.kind == 'own':
            label, fix = 'Fix Now…', self._open_pending_recovery
            note = f'Fix Now opens {status.owner.panel}, where this is put right.'
        elif status.kind == 'none':
            label, fix = 'Clear Error', lambda: self.set_flow_state('idle')
            note = 'The station has nothing left to recover.'
        else:
            label, note = '', status.message
        reason = recorded_error(status.state) or self._error_reason
        box, button = problem_box(self, reason, label, note)
        box.exec()
        if fix is not None and box.clickedButton() is button:
            fix()

    @QtCore.Slot()
    def _keep_error_reason(self):
        if self._workflow_state == 'error':
            self._error_reason = self._sb_status.text()

    def _fix_interrupted_queue(self) -> bool:
        """Settle an interrupted run completely, whichever step it stopped at."""
        from .queue_restart import restart_stage

        if self._queue_native_session is not None:
            terminal = getattr(self._measurement_backend, '_queue_terminal_cleanup', None)
            if terminal is not None and terminal._close_token is not None:
                return self.retry_queue_shutdown()
            return self.shutdown_interrupted_queue()
        try:
            closing = restart_stage(self._pending_hardware_status().state) == 'terminal_close'
        except Exception:
            closing = False
        return self.recover_interrupted_queue() if closing else self.shutdown_interrupted_queue()

    def _open_pending_recovery(self):
        if self._shutdown_cleanup_requested or self._startup_safety_running:
            return
        status = self._pending_hardware_status()
        self._show_pending_recovery(status)
        if status.kind != "own":
            return
        if self.config.general.nocomm is not False:
            self.set_status("Switch to Hardware mode to recover the original operation.")
            return
        actions = {
            "Treatment Recovery": lambda: self._launch_irm(recovery_only=True),
            "Recover Interrupted Queue": self._fix_interrupted_queue,
            "Clean Coils": lambda: self._launch_clean_coils(expected=status.state),
            "DC Motors": self._launch_dc_motors,
            "Vacuum": self._launch_vacuum,
            "Transverse Probe Scan": self._launch_transverse_scan,
            "Automated Calibration": self._launch_af_field_calibration,
        }
        action = actions.get(status.owner.panel)
        if action is not None:
            action()
            self._show_pending_recovery(self._pending_hardware_status())
            self._offer_homing_after_recovery()

    # ── Status bar ────────────────────────────────────────────────────────────
    def _build_statusbar(self) -> None:
        sb = self.statusBar()
        sb.setSizeGripEnabled(False)
        sb.setStyleSheet("QStatusBar { border-top: 1px solid rgba(122,2,25,0.12); }")

        self._sb_status  = QtWidgets.QLabel("Initializing…")
        self._sb_pos     = QtWidgets.QLabel("Pos: —")
        self._sb_sample  = QtWidgets.QLabel("Sample: —")
        self._sb_runtime = QtWidgets.QLabel("No sequence loaded")
        self._sb_time    = QtWidgets.QLabel("00:00:00")

        for lbl in (self._sb_status, self._sb_pos, self._sb_sample,
                    self._sb_runtime, self._sb_time):
            lbl.setStyleSheet("padding: 1px 10px; color: #4d3a39; font-size: 12px;")
            _allow_horizontal_compression(lbl)

        sb.addWidget(self._sb_status, 3)
        sb.addWidget(_vline(), 0)
        sb.addWidget(self._sb_pos, 1)
        sb.addWidget(_vline(), 0)
        sb.addWidget(self._sb_sample, 1)
        sb.addWidget(_vline(), 0)
        sb.addWidget(self._sb_runtime, 2)
        self._sb_af_commissioning = QtWidgets.QLabel()
        self._sb_af_commissioning.setWordWrap(True)
        self._sb_af_commissioning.hide()
        sb.addPermanentWidget(self._sb_af_commissioning, 3)
        sb.addPermanentWidget(self._sb_time)

    def _update_runtime_display(
        self,
        current_idx: int = 0,
        *,
        running: bool = False,
        start_time: "datetime | None" = None,
    ) -> None:
        """Update the runtime status bar label.

        Parameters
        ----------
        current_idx:
            0-based index of the step currently executing (or next to run).
        running:
            When True shows remaining time; when False shows total estimate.
        start_time:
            Wall-clock time the run started (for ETA calculation).
        """
        labels = getattr(self, '_run_sequence_labels', None) if running else self._sequence_labels
        labels = labels if labels is not None else self._sequence_labels
        if not labels:
            self._sb_runtime.setText("No sequence loaded")
            return
        if running:
            text = self._estimator.status_bar_text(labels, current_idx, start_time=start_time)
        else:
            text = self._estimator.total_bar_text(labels)
        self._sb_runtime.setText(text)


    def load_sequence_labels(self, labels: list[str]) -> None:
        """Set the sequence step labels and update the status bar estimate."""
        self._sequence_labels = list(labels)
        self._sample_queue.sequence_changed()
        if self._rockmag_routine_plan is not None:
            planned = getattr(self._rockmag_routine_plan, "to_queue_labels", lambda: [])()
            if list(planned) != self._sequence_labels:
                self._rockmag_routine_plan = None
        if self._thermal_routine_plan is not None:
            planned = getattr(self._thermal_routine_plan, "to_queue_labels", lambda: [])()
            if list(planned) != self._sequence_labels:
                self._thermal_routine_plan = None
        self._update_runtime_display(running=False)

    def set_rockmag_routine_plan(self, plan: object | None) -> None:
        """Associate the current labels with their compiled rockmag identity."""

        if plan is None:
            self._rockmag_routine_plan = None
            return
        labels = getattr(plan, "to_queue_labels", lambda: [])()
        if list(labels) != self._sequence_labels:
            raise ValueError("rockmag routine plan does not match the active sequence labels")
        self._rockmag_routine_plan = plan
        if plan is not None:
            self._thermal_routine_plan = None

    def set_thermal_routine_plan(self, plan: object | None) -> None:
        """Associate current labels with a reviewed manual-external thermal plan."""

        if plan is None:
            self._thermal_routine_plan = None
            return
        labels = getattr(plan, "to_queue_labels", lambda: [])()
        if list(labels) != self._sequence_labels:
            raise ValueError("thermal routine plan does not match the active sequence labels")
        self._thermal_routine_plan = plan
        self._rockmag_routine_plan = None

    @QtCore.Slot(object)
    def _install_thermal_plan(self, plan: object) -> None:
        """Load a recorded thermal plan without implying automated furnace control."""

        self._sequence.install_thermal_plan(plan)
        self._nav_select(2)
        self.set_status(
            "Loaded manual-external thermal labels. Live furnace automation remains blocked."
        )

    def _queue_start_allowed(self) -> bool:
        if self._shutdown_cleanup_requested:
            self.set_status('Shutdown is already in progress.')
            return False
        reason = self._calibration_admission_reason()
        if reason:
            self.set_status(reason)
            return False
        if self._queue_preparation is not None or self._queue_starting:
            self.set_status('Wait for the current queue preparation to finish.')
            return False
        if self._queue_active or self._queue_command_thread is not None:
            self.set_status("Queue run is already active.")
            return False
        if getattr(getattr(self, '_calibration_panel', None), 'rod_scan_active', False):
            self.set_status('Wait for the scan to finish before starting the queue.')
            return False

        if hasattr(self._measurement, "is_active") and self._measurement.is_active():
            self.set_status("Cannot start queue while a live measurement is running.")
            return False

        if self._queue_lease is not None and not self._release_queue_lease():
            self.set_status('Recover the original unfinished native queue before starting another run.')
            return False
        return True

    def _queue_has_input(self, samples) -> bool:
        if not samples:
            self.set_status("Queue is empty.")
            return False

        if not self._sequence_labels and any(not sample.measurement_labels for sample in samples):
            self.set_status("Load a measurement sequence first.")
            return False
        return True

    def _queue_preparation_inputs(self):
        return dict(labels=tuple(self._sequence_labels),
                    routine_labels=tuple(tuple(plan.to_queue_labels()) for plan in
                        (self._rockmag_routine_plan, self._thermal_routine_plan) if plan is not None),
                    output=self.config.general.data_dir or (Path.home() / 'RAPID_data'),
                    simulated=bool(getattr(self._measurement_backend, 'simulated', False)))

    def _queue_preparation_identity(self):
        return (config_fingerprint(self.config), self._measurement_backend, self._vacuum_backend,
                self._rockmag_routine_plan, self._thermal_routine_plan, self._queue_preparation_inputs())

    def _queue_preparation_error(self, error):
        self.set_flow_state('error')
        self.set_status(f"Queue failed validation: {error}")
        QtWidgets.QMessageBox.critical(self, "Queue Error", f"Queue failed validation:\n\n{error}")

    def request_queue_run(self, samples: list[QueueSample], options: QueueOptions, *, still_current=None) -> bool:
        """Validate a desktop queue request without blocking the GUI."""
        if not self._queue_start_allowed() or not self._queue_has_input(samples):
            return False
        try:
            origin = self._queue_preparation_identity()
        except Exception as exc:
            self._queue_preparation_error(exc)
            return False
        inputs = dict(origin[-1], from_queue_panel=still_current is not None)
        worker = QueuePreparationWorker(deepcopy(samples), deepcopy(options), inputs=inputs, parent=self)
        self._queue_preparation = worker
        self._queue_preparation_request = (origin, still_current)
        self._queue_preparation_cancel_reason = None
        worker.finished.connect(self._queue_preparation_finished)
        self.set_flow_state('preflight')
        self.set_status('Checking specimen files and output paths…')
        worker.start()
        return True

    @QtCore.Slot()
    def _queue_preparation_finished(self):
        worker = self._queue_preparation
        if worker is None:
            return
        if not worker.wait(0):
            self._defer_window_callback(10, self._queue_preparation_finished)
            return
        origin, still_current = self._queue_preparation_request
        reason = self._queue_preparation_cancel_reason
        self._queue_preparation = self._queue_preparation_request = self._queue_preparation_cancel_reason = None
        worker.deleteLater()
        if reason is not None or self._shutdown_cleanup_requested:
            if not (hasattr(self._measurement, 'is_active') and self._measurement.is_active()):
                self.set_flow_state('idle')
                self.set_status(reason or 'Queue preparation canceled for shutdown.')
            return
        if not self._queue_start_allowed():
            return
        try:
            unchanged = origin == self._queue_preparation_identity() and (still_current is None or still_current())
        except Exception as exc:
            self._queue_preparation_error(exc)
            return
        if not unchanged:
            self.set_flow_state('idle')
            self.set_status('Queue or settings changed during preparation. Run the queue again.')
            return
        if worker.result is None:
            self._queue_preparation_error(worker.error)
            return
        self._start_prepared_queue(worker.result)

    def start_queue_run(self, samples: list[QueueSample], options: QueueOptions) -> bool:
        """Prepare and start synchronously for callers that need the startup outcome."""
        if not self._queue_start_allowed() or not self._queue_has_input(samples):
            return False
        try:
            prepared = prepare_queue(samples, options, **self._queue_preparation_inputs())
        except Exception as exc:
            self._queue_preparation_error(exc)
            return False
        return self._start_prepared_queue(prepared)

    def _start_prepared_queue(self, prepared: PreparedQueue) -> bool:
        self._queue_starting = True
        try:
            started = self._admit_prepared_queue(prepared)
            if not started and self._workflow_state == 'running':
                self.set_flow_state('idle')
            return started
        finally:
            self._queue_starting = False
            self._queue_preparation_cancel_reason = None

    def _queue_start_canceled(self) -> bool:
        if self._queue_preparation_cancel_reason is None and not self._shutdown_cleanup_requested:
            return False
        self._release_queue_lease()
        self.set_flow_state('idle')
        self.set_status(self._queue_preparation_cancel_reason or 'Queue preparation canceled for shutdown.')
        return True

    def _refresh_queue_vacuum_note(self):
        note = getattr(getattr(self, '_sample_queue', None), 'vacuum_note', None)
        if note is not None:
            note.setVisible(bool(self.config.vacuum.output_only_approval()))

    def _admit_prepared_queue(self, prepared: PreparedQueue) -> bool:
        reason = self._calibration_admission_reason()
        if reason:
            self.set_status(reason)
            return False
        samples, options = prepared.samples, prepared.options
        self._queue_paused = False
        self._queue_active = False
        self._queue_plan = prepared.commands
        self._refresh_queue_vacuum_note()
        self._queue_source_indexes = prepared.source_indexes
        self._queue_legacy_up_sources = {}
        self._queue_pos = 0
        self._queue_resume_pos = 0
        self._queue_current_sample = None
        self._queue_current_command = None
        self.set_flow_state("running")
        self._queue_execution_id = 'queue-' + uuid.uuid4().hex
        if not self._queue_plan:
            self.set_status("Queue has no executable commands.")
            QtWidgets.QMessageBox.information(self, "Queue", "Queue has no measurement steps.")
            return False

        if self._uses_native_queue():
            return self._start_native_queue(samples, options)

        try:
            if not self._prepare_legacy_up_sources():
                return False
        except (OSError, ValueError) as exc:
            self.set_status(f'Legacy Up queue setup failed: {exc}')
            QtWidgets.QMessageBox.critical(self, 'Legacy Up Queue Setup', str(exc))
            return False
        if self._queue_start_canceled():
            return False

        vacuum_fault = self._queue_vacuum_fault_reason()
        if vacuum_fault:
            self.set_flow_state("error")
            self.set_status(f"Queue cannot start: {vacuum_fault}")
            QtWidgets.QMessageBox.critical(
                self,
                "Vacuum Fault",
                f"Queue cannot start because vacuum is not ready:\n\n{vacuum_fault}",
            )
            return False
        squid_fault = self._queue_squid_fault_reason()
        if squid_fault:
            self.set_flow_state("error")
            self.set_status(f"Queue cannot start: {squid_fault}")
            QtWidgets.QMessageBox.critical(
                self,
                "SQUID Communication Fault",
                f"Queue cannot start because SQUID communication is not ready:\n\n{squid_fault}",
            )
            return False

        try:
            self._queue_lease = self.acquire_device("changer", "queue_workflow")
        except DeviceOwnershipError as exc:
            self.set_status(f"Queue cannot start: {exc}")
            QtWidgets.QMessageBox.critical(self, "Queue Error", str(exc))
            return False

        missing = self._missing_required_queue_methods(self._queue_plan)
        if missing:
            message = "Queue requires unsupported backend commands:\n\n" + "\n".join(
                f"• {item}" for item in missing
            )
            self.set_status("Queue cannot start: missing required hardware commands.")
            QtWidgets.QMessageBox.critical(
                self,
                "Queue Error",
                message,
            )
            self._release_queue_lease()
            return False

        self._queue_active = True
        self._note_run('begin', rows_for(self._queue_plan, samples), operator=self.config.general.operator,
                       simulated=bool(self.config.general.nocomm))
        self._companion_run_epoch += 1
        self._sync_twin_geometry(start="queue")
        self._queue_pos = 0
        self._queue_last_warnings = []
        self._queue_current_sample = None
        self._queue_current_command = None
        self.set_status(f"Queue run started with {len(self._queue_plan)} commands.")
        self._save_queue_state()
        self._show_measuring_page()
        self._run_next_queue_command()
        return True

    def _show_measuring_page(self) -> None:
        """Open the Measurement page when the changer starts, as VB6 opened its measurement window."""
        try:
            self._measurement.begin_queue_run()
            self.navigate_to("measure")
        except Exception:  # The motors may already be moving, so a display fault must not stop the run.
            logging.getLogger(__name__).exception("Could not open the Measurement page")

    def _uses_native_queue(self):
        return self.config.general.nocomm is False and isinstance(self._measurement_backend, QueueHardwareBackend)

    def _prepare_legacy_up_sources(self):
        groups = {}
        for command in self._queue_plan:
            if command.legacy_up_required:
                groups.setdefault(command.file_id, []).append(command)
        if not groups:
            return True

        operator = self.config.general.operator
        if not isinstance(operator, str) or not operator.strip():
            raise ValueError('Sign in before confirming legacy Up data.')
        active_range = self.config.calibration.range_factor
        sources = {}
        for file_id, commands in groups.items():
            label, = commands[0].measurement_labels
            specimens = tuple(dict.fromkeys(command.sample_name for command in commands))
            index = self._queue_source_indexes.get(file_id)
            directory = str(Path(index['source_file']).parent) if index else self.config.general.sample_dir
            path, _ = QtWidgets.QFileDialog.getOpenFileName(self,
                f'Select the original {label} Up file for {Path(file_id).name}', str(directory or ''),
                'VB6 Up Measurements (*.up *.UP)')
            if not path:
                self.set_status('Queue setup canceled before acquisition.')
                return False
            factor, accepted = QtWidgets.QInputDialog.getText(self, 'Confirm Legacy Up Calibration',
                f'Enter the historical range factor for {Path(path).name}.\n'
                f'Confirm that it contains the Up measurements for step {label} and the selected specimens, '
                'with the same SQUID axis convention and gains as the planned Down pass.',
                text=format(active_range, '.17g'))
            if not accepted:
                self.set_status('Queue setup canceled before acquisition.')
                return False
            factor = float(factor.strip())
            if self._uses_native_queue() and factor != active_range:
                raise ValueError('The historical range factor must match the accepted native SQUID range factor.')

            susceptibility = {}
            if label.strip().upper() == 'SUSC':
                for specimen in specimens:
                    value, accepted = QtWidgets.QInputDialog.getText(self, 'Original Up Susceptibility',
                        f'Enter the original standardized susceptibility for {specimen} from the Up pass record.')
                    if not accepted:
                        self.set_status('Queue setup canceled before acquisition.')
                        return False
                    susceptibility[specimen] = float(value.strip())
            sources[file_id] = LegacyUpSource.capture(path, file_id=file_id, label=label, specimens=specimens,
                range_factor=factor, operator=operator, susceptibility=susceptibility)
        self._queue_legacy_up_sources = sources
        return True

    def _legacy_up_plan(self):
        return json.loads(json.dumps({key: asdict(source)
            for key, source in getattr(self, '_queue_legacy_up_sources', {}).items()}, allow_nan=False))

    def _start_native_queue(self, samples, options):
        from .queue_pulse_prompt import operator_present
        if getattr(self._measurement_backend, '_pulse_irm', None) is None and not operator_present(self):
            self.set_status('Queue refused. Pulse IRM isolation requires a present operator.')
            return False
        missing = self._missing_required_queue_methods(self._queue_plan)
        if missing:
            self.set_flow_state('error')
            QtWidgets.QMessageBox.critical(self, 'Native Queue Unavailable',
                'Native queue commands are unavailable: ' + ', '.join(missing))
            return False
        try:
            pending = MainWindow._pending_hardware_status(self)
            if pending.kind != "none":
                raise ValueError(pending_recovery_message(state=pending.state) if pending.state else pending.message)
            if options.use_xy_table is not self.config.motor_station.use_xy_table:
                raise ValueError('Queue options must match the accepted physical table mode.')
            from .queue_station import QueueStationGeometry
            station = QueueStationGeometry.from_config(self.config, use_xy_table=options.use_xy_table)
            for sample in samples:
                station.specimen_slot(sample.hole)
                if station.use_xy_table:
                    station.xy_target(sample.hole)
            if not self._prepare_legacy_up_sources():
                return False
            heating = self._confirm_heated_samples(samples)
            if heating is None:
                self.set_flow_state('idle')
                self.set_status('Queue canceled. Heat the samples and let them cool, then start again.')
                return False
            if self._queue_start_canceled():
                return False
            self._queue_lease = self.acquire_devices(
                ('measurement', 'changer', 'af_demag', 'vacuum', 'squid', 'susceptibility'), 'queue_workflow',
                allow_reentrant=False)
            if QtWidgets.QMessageBox.question(self, *self._native_start_question(station, samples),
                    QtWidgets.QMessageBox.StandardButton.Yes | QtWidgets.QMessageBox.StandardButton.No,
                    QtWidgets.QMessageBox.StandardButton.No) != QtWidgets.QMessageBox.StandardButton.Yes:
                self._release_queue_lease()
                self.set_flow_state('idle')
                return False
            startup_options = {}
            if not station.use_xy_table:
                slot, confirmed = QtWidgets.QInputDialog.getInt(self, 'Confirm Physical Chain Slot',
                    'Enter the numbered chain slot currently under the rod. Check the physical slot marking before continuing.',
                    station.slot_min - 1, station.slot_min - 1, station.slot_max)
                if not confirmed or not station.slot_min <= slot <= station.slot_max:
                    self._release_queue_lease()
                    self.set_flow_state('idle')
                    self.set_status('Queue canceled before physical chain slot confirmation.')
                    return False
                startup_options['chain_slot'] = slot
            if self._queue_start_canceled():
                return False
            directions = {}
            for sample in samples:
                if sample.file_id in directions and directions[sample.file_id] is not sample.do_up:
                    raise ValueError('All rows from one specimen file must agree on initial tray orientation.')
                if type(sample.do_up) is not bool:
                    raise ValueError('Queue specimen orientation must be an explicit boolean.')
                directions[sample.file_id] = sample.do_up
            startup = self._measurement_backend.prepare_queue_lifetime(self._vacuum_backend,
                dict(commands=[asdict(command) for command in self._queue_plan],
                     samples=[asdict(sample) for sample in samples], options=asdict(options), file_directions=directions,
                     source_indexes=self._queue_source_indexes, legacy_up_sources=self._legacy_up_plan(),
                     **({'external_heating': heating} if heating else {})),
                run_id='queue-' + uuid.uuid4().hex, operator=self.config.general.operator,
                empty_rod_confirmed=True, operator_window=self, **startup_options)
            self._queue_native_startup, self._queue_native_session = startup, startup.session
            self._queue_active = True
            self._note_run('begin', rows_for(self._queue_plan, samples), operator=self.config.general.operator)
            self._note_run('log', 'Homing the motors and centering the table' if station.use_xy_table
                           else 'Homing the motors')
            self._companion_run_epoch += 1
            self._sync_twin_geometry(start="queue")
            self._queue_loaded_command = None
            self._queue_meas_pending_start = False
            self._save_queue_state()
            self._start_queue_command_worker(QueueCommand('NativeStartup'),
                self._measurement_backend.start_queue_lifetime, [], recover_on_error=False)
            self._show_measuring_page()
            return True
        except Exception as exc:
            self._queue_active = False
            self._note_run('finish', 'error', 'Startup failed: ' + str(exc))
            self._release_queue_lease()
            self.set_flow_state('error')
            self.set_status('Native queue startup failed: ' + str(exc))
            QtWidgets.QMessageBox.critical(self, 'Native Queue Error', str(exc))
            return False

    def _native_start_question(self, station, samples):
        """The one question before the changer moves. VB6 homes, centers and measures from here."""
        if not station.use_xy_table:
            return ('Confirm empty control rod',
                    'Remove every specimen from the control rod and verify that the changer is mechanically clear.\n\n'
                    'Confirm the rod is empty before native motor and vacuum startup?')
        arrows = ('arrows up' if all(sample.do_up for sample in samples)
                  else 'arrows down' if not any(sample.do_up for sample in samples)
                  else 'arrows up or down as each file is set')
        text = ('RAPID will home the motors, center the table and start measuring. It will not stop to ask again.\n\n'
                'Check that:\n'
                f'• the samples are in their cups in the order listed, {arrows}\n'
                f'• cup {station.nearest_empty(samples[0].hole) if samples else ""} is empty\n'
                '• the glass tube is empty\n'
                '• the tray is secured and your hands are clear')
        if self.config.vacuum.output_only_approval():
            text += '\n\n' + self._sample_queue.vacuum_note.text()
        return 'Start changer', text + '\n\nStart?'

    def _confirm_heated_samples(self, samples):
        """Return the operator's confirmation for TT files, ``{}`` without any, or ``None`` if declined."""
        from .queue_pulse_prompt import confirm_heated
        from .thermal import preheated_label, temperature_c

        files = {}
        for sample in samples:
            label = preheated_label(sample.measurement_labels)
            if label is None:
                continue
            item = files.setdefault(sample.file_id, dict(
                file=Path(sample.source_file or sample.file_id).name, label=label,
                temperature_c=temperature_c(label), samples=0))
            item['samples'] += 1
        if not files:
            return {}
        operator = self.config.general.operator
        if not isinstance(operator, str) or not operator.strip():
            raise ValueError('Sign in before confirming heated samples.')
        if not confirm_heated(self, list(files.values())):
            return None
        return dict(schema='rapidpy.queue_external_heating.v1', operator=operator.strip(),
                    timestamp_iso=datetime.now(timezone.utc).isoformat(), files=files,
                    statement='Heated outside RAPID and cooled to room temperature')

    def _release_queue_lease(self) -> bool:
        """Release queue workflow lease if present."""
        session = self._queue_native_session
        if session is not None:
            if self._queue_command_thread is not None or self._measurement.is_active() or session._owner is not None:
                return False
            try:
                state = session.store.read()
                session.store.verify_history(state)
            except Exception as exc:
                self.set_status('Original queue ownership cannot be released: ' + str(exc))
                return False
            stood_down = getattr(self, '_queue_stood_down', None) is session
            if not stood_down and (not state or state['family'] != 'queue' or state['token'] != session.token
                    or state['status'] != 'verified' or self._measurement_backend._client._connections
                    or self._vacuum_backend._queue_binding is not None
                    or self._queue_native_startup is None
                    or not self._queue_native_startup.instruments.is_settled()):
                return False
            try:
                session.release()
            except Exception as exc:
                self.set_status('Original queue ownership cannot be released: ' + str(exc))
                return False
            self._queue_native_session = self._queue_native_startup = self._queue_stood_down = None
            self._queue_loaded_command = None
            self._queue_meas_pending_start = False
        if self._queue_lease is None:
            return True
        try:
            self._queue_lease.release()
        except Exception:
            pass
        finally:
            self._queue_lease = None
        return True

    def _finalize_queue_run(
        self,
        state: str,
        *,
        reason: str | None = None,
        return_to_safe: bool = True,
        clear_plan: bool = True,
        clear_current: bool = True,
        clear_command: bool = True,
    ) -> None:
        """Set a stable terminal queue state and persist state/ownership."""
        if (getattr(self._measurement_backend, 'queue_commands_require_worker', False) is True
                and self._measurement.is_active()):
            self._queue_pending_finalize = dict(state=state, reason=reason, return_to_safe=return_to_safe,
                clear_plan=clear_plan, clear_current=clear_current, clear_command=clear_command)
            self._measurement.halt_run()
            self.set_status('Queue is waiting for acquisition cleanup before terminal recovery.')
            return
        if self._queue_command_thread is not None:
            self._queue_pending_finalize = dict(state=state, reason=reason, return_to_safe=False,
                clear_plan=clear_plan, clear_current=clear_current, clear_command=clear_command)
            self._queue_command_worker.stop()
            self.set_status('Queue is waiting for its active hardware command and terminal recovery.')
            return
        if return_to_safe:
            backend = self._measurement_backend
            cleanup = (getattr(backend, 'finish_queue_lifetime', None) if self._queue_native_session is not None
                       else getattr(backend, 'return_to_safe_state', None))
            if getattr(backend, 'queue_commands_require_worker', False) is True and callable(cleanup):
                self._queue_pending_finalize = dict(state=state, reason=reason, return_to_safe=False,
                    clear_plan=clear_plan, clear_current=clear_current, clear_command=clear_command)
                self._start_queue_command_worker(None, cleanup, [], recover_on_error=False)
                return
            self._return_queue_to_safe_state()

        self._queue_active = False
        if clear_plan:
            self._queue_plan = []
            self._queue_pos = 0
            self._queue_resume_pos = 0
        else:
            self._queue_resume_pos = self._queue_pos

        if clear_current:
            self._queue_current_sample = None
        if clear_command:
            self._queue_current_command = None

        released = self._release_queue_lease()
        if not released:
            state = 'error'
            reason = (reason or 'Queue stopped') + '; original native queue ownership remains held for recovery.'
        self._save_queue_state()
        self._note_run('finish', state, reason or '')
        if state == 'complete':
            announce = getattr(self._measurement, 'announce_done', None)
            if callable(announce):
                announce()
        if state:
            self.set_flow_state(state)
        if released and getattr(self, "_twin_run", None) == "queue":
            self._sync_twin_geometry(finish=True)
        if reason is not None:
            self.set_status(reason)
        self._notify_queue_terminal(state, reason)

    def cancel_queue_run(self, reason: str = "Queue cancelled.") -> None:
        """Cancel active queue automation while leaving controls in a safe state."""
        self._queue_paused = False
        if self._queue_preparation is not None:
            self._queue_preparation_cancel_reason = reason
            self._queue_preparation.requestInterruption()
            self.set_status('Stopping queue preparation…')
            return
        if self._queue_starting and not self._queue_active:
            self._queue_preparation_cancel_reason = reason
            self.set_status('Stopping queue preparation…')
            return
        if self._queue_command_thread is not None:
            self._finalize_queue_run('idle', reason=reason, return_to_safe=False)
            return
        if not self._queue_active:
            self._release_queue_lease()
            return

        if hasattr(self._measurement, "halt_run"):
            self._measurement.halt_run()
        if self._queue_current_sample:
            self._set_queue_sample_status(self._queue_current_sample, 'Error')
        self._finalize_queue_run("idle", reason=reason, return_to_safe=True)

    @QtCore.Slot()
    def retry_queue_shutdown(self) -> bool:
        """Retry original journaled terminal closes after the actual worker exits."""
        session, backend = self._queue_native_session, self._measurement_backend
        terminal = getattr(backend, '_queue_terminal_cleanup', None)
        coordinator = getattr(backend, '_queue_coordinator', None)
        if (session is None or not self._uses_native_queue() or self._queue_active
                or self._queue_command_thread is not None or self._measurement.is_active()
                or session._owner is not None or session._lease is None
                or coordinator is None or coordinator.session is not session
                or terminal is None or terminal.coordinator is not coordinator or terminal._close_token is None):
            self.set_status('Queue shutdown retry is unavailable; wait for workers or recover the original unfinished stage.')
            return False
        resources = ('measurement', 'changer', 'af_demag', 'vacuum', 'squid', 'susceptibility')
        if any(self._ownership.owner_of(resource) != 'queue_workflow' for resource in resources):
            self.set_status('Original queue device ownership changed; shutdown retry remains blocked.')
            return False
        try:
            state = session.store.read()
            session.store.verify_history(state)
            stage = state['stage']
            if (state['family'] != 'queue' or state['token'] != session.token or stage is None
                    or stage['token'] != terminal._close_token or stage['plan'] != terminal._close_plan
                    or stage['status'] not in {'pending', 'verified'}
                    or (state['status'] == 'verified' and (terminal.last_root_record is None
                        or state['record'] != terminal.last_root_record.to_dict()))):
                raise RuntimeError('The original journaled shutdown does not match this queue.')
        except Exception as exc:
            self.set_status('Original queue shutdown cannot be retried: ' + str(exc))
            return False
        self._queue_pending_finalize = dict(state='idle', reason='Original queue shutdown completed.',
            return_to_safe=False, clear_plan=True, clear_current=True, clear_command=True)
        self._start_queue_command_worker(None, backend.retry_queue_terminal_settlement, [], recover_on_error=False)
        self.set_flow_state('returning')
        self.set_status('Retrying original connection closure; queue ownership remains held until verification.')
        return True

    @QtCore.Slot()
    def recover_interrupted_queue(self) -> bool:
        """Select an original restart stage without replaying the queue."""
        if self._queue_native_session is not None:
            return self.shutdown_interrupted_queue()    # the failed run is still open, so settle it live
        return self._start_interrupted_queue_recovery()

    @QtCore.Slot()
    def shutdown_interrupted_queue(self) -> bool:
        return self._start_interrupted_queue_recovery(shutdown=True)

    def _start_interrupted_queue_recovery(self, *, shutdown=False, confirmed=None):
        """``confirmed`` is the run whose shutdown checklist the operator has just completed."""
        from rapidpy_common.queue_safety import QueueSafetyStore
        from .dialogs.shutdown_procedure import ShutdownProcedure
        from .queue_restart import QueueRestartRecovery, RestartShutdownAttestation, require_interrupted_native_queue

        session = self._queue_native_session
        if (not self._uses_native_queue() or (session is not None and not shutdown)
                or self._shutdown_cleanup_requested or getattr(self, "_startup_safety_running", False)
                or getattr(getattr(self, '_calibration_panel', None), 'rod_scan_active', False)
                or self._queue_active or self._queue_command_thread is not None or self._measurement.is_active()
                or self._queue_pending_finalize is not None):
            self._queue_recovery_finished(False, 'The station is still busy. Wait for the current work to stop, then try again.')
            return False

        backend, vacuum = self._measurement_backend, self._vacuum_backend
        recovery = None
        resources = ('measurement', 'changer', 'af_demag', 'vacuum', 'squid', 'susceptibility')
        leases = []
        try:
            startup = self._queue_native_startup if session is not None else None
            if session is not None:
                if (startup is None or startup.session is not session or session._owner is not None
                        or session._lease is None
                        or any(self._ownership.owner_of(resource) != 'queue_workflow' for resource in resources)):
                    raise RuntimeError('Live shutdown requires the original queue lease and all device reservations.')
                terminal = backend._queue_terminal_cleanup
                if terminal is not None and terminal._close_token is not None:
                    raise RuntimeError('Use Retry Queue Shutdown to settle the original journaled closes.')
            state = QueueSafetyStore(backend._safety_store.path).read()
            operator = self.config.general.operator
            attestation = None
            if shutdown:
                require_interrupted_native_queue(state)
                if not isinstance(operator, str) or not operator.strip():
                    raise ValueError('Sign in before confirming restart shutdown.')
                if confirmed != state['token'] and ShutdownProcedure.ask(self, state) != 'shutdown':
                    return False
                attestation = RestartShutdownAttestation.confirm(state, operator, specimen_secured=True,
                    empty_rod=True, work_area_clear=True)
            if (self._queue_native_session is not session or self._queue_active or self._shutdown_cleanup_requested
                    or self._queue_command_thread is not None or self._measurement.is_active()
                    or self._queue_pending_finalize is not None):
                raise RuntimeError('The original queue changed during shutdown confirmation.')
            recovery = QueueRestartRecovery(backend, vacuum, state, operator=operator, shutdown=attestation,
                                            live_startup=startup)
            if session is None:
                # Ordinary diagnostics still use their global fault guard.
                lease = self._ownership.acquire_many(resources, 'queue_restart_recovery', allow_reentrant=False)
                leases = [lease, recovery]
        except Exception as exc:
            if recovery is not None:
                recovery.release()
            self._queue_recovery_finished(False, str(exc))
            return False

        if recovery.kind == 'field_outputs':
            reason = 'Field cutoff verified. The interrupted queue still requires station recovery for motion and vacuum.'
            starting = 'Recovering the original field cutoff.'
            state = 'error'
        elif recovery.kind == 'containment':
            reason = 'Field cutoff and stopped axes verified. The original queue remains pending for specimen and vacuum recovery. To raise the lift, switch the vacuum off and finish, use Diagnostics > Shut Down Interrupted Queue.'
            starting = 'Cutting off field outputs and verifying the original axes stopped in place.'
            state = 'error'
        elif recovery.kind == 'shutdown':
            reason = 'Interrupted queue aborted and station shutdown verified. Review its interrupted rows before rerunning.'
            starting = 'Verifying clearance and shutting down the interrupted queue.'
            state = 'idle'
        else:
            reason = 'Recorded queue shutdown published. Review interrupted measurement rows before starting another run.'
            starting = 'Publishing the verified shutdown from the original queue journal.'
            state = 'idle'
        self._queue_pending_finalize = dict(state=state, reason=reason, return_to_safe=False,
            clear_plan=True, clear_current=True, clear_command=True, failure_reason='Interrupted queue recovery failed')
        finalize = self._queue_pending_finalize

        def run():
            recovery.run()
            if recovery.lift_note:
                finalize['reason'] += ' ' + recovery.lift_note

        self._queue_recovery_running = True
        self._start_queue_command_worker(None, run, leases, recover_on_error=False)
        self.set_flow_state('returning')
        self.set_status(starting)
        return True

    def _can_stand_down_queue(self, resource, owner):
        """A failed run still holds the instrument, but nothing is running and this window can help."""
        terminal = getattr(self._measurement_backend, '_queue_terminal_cleanup', None)
        return bool(self._queue_native_session is not None and self._uses_native_queue()
                    and not self._queue_active and not self._shutdown_cleanup_requested
                    and self._queue_command_thread is None and self._queue_pending_finalize is None
                    and not self._measurement.is_active()
                    and (terminal is None or terminal._close_token is None)
                    and ((resource, owner) == ('changer', 'dc_motors_panel')
                         or (resource, owner) == ('vacuum', 'vacuum_panel')
                         and getattr(self._vacuum_backend, 'manual_mcc_release_available', False) is True))

    def _tools_beside_stopped_run(self):
        vacuum = getattr(self._vacuum_backend, 'manual_mcc_release_available', False) is True
        return 'Vacuum and DC Motors' if vacuum else 'DC Motors'

    def _stand_down_failed_queue(self, then):
        """Close the failed run's connections, as quitting and reopening RAPID did, then call ``then``.

        The pump and valve stay as they are, and the run stays recorded for its shutdown.
        """
        reason = self._error_reason or 'The run stopped with an error.'
        finalize = dict(state='error', reason=reason, return_to_safe=False)
        session = self._queue_native_session

        def run():
            unverified = self._measurement_backend.stand_down_queue_lifetime()
            self._queue_stood_down = session
            if unverified:
                finalize['reason'] += ' ' + '; '.join(unverified)

        self._queue_pending_finalize, self._queue_stand_down = finalize, then
        self._start_queue_command_worker(None, run, [], recover_on_error=False)
        self.set_status('Freeing the instrument from the stopped run. The vacuum stays as it is.')

    def _stand_down_finished(self, ok, reason, then):
        self._show_pending_recovery(self._pending_hardware_status())
        self.set_status(reason)
        if ok and self._queue_native_session is None:
            self._defer_window_callback(0, then)
            return
        if ask_device_busy(self, 'The stopped run still holds the instrument', reason,
                           [('fix', 'Shut Down Interrupted Run…')]) == 'fix':
            self._fix_interrupted_queue()

    def _resolve_busy_device(self, resource, owner, exc, retry):
        """A tool could not open. Free the device where that is safe, else say what holds it."""
        if self._can_stand_down_queue(resource, owner):
            self._stand_down_failed_queue(retry)
            return
        holder = self._ownership.owner_of(resource)
        existing = self._owned_dialogs.get(resource)
        text, actions = str(exc).partition(' (Resource ')[0], []
        if holder is not None and existing is not None and shiboken6.isValid(existing):
            name = existing.windowTitle() or 'the other window'
            text = (f'{name} is using {RESOURCE_LABELS.get(resource, resource)}. Only one window can control it at a '
                    f'time.\n\nSwitch closes {name} safely first, then opens the one you asked for.')
            actions = [('switch', 'Switch'), ('show', f'Show {name}')]
        elif holder == 'queue_workflow' and self._queue_native_session is not None and not self._queue_active:
            if self._queue_command_thread is not None or self._measurement.is_active():
                text = 'The run is still stopping. Try again in a moment.'
            else:
                text = 'The stopped run still holds this device. Shut the run down to free it.'
                actions = [('fix', 'Shut Down Interrupted Run…')]
        elif holder == 'queue_workflow':
            text = 'A run is using the instrument. Pause or halt it first.'
            actions = [('run', 'Show Run')]
        elif holder is None:
            status = self._pending_hardware_status()
            if status.kind == 'own' and status.owner.panel == 'Recover Interrupted Queue':
                text = ('A stopped run has not been shut down yet. Until it is, only '
                        f'{self._tools_beside_stopped_run()} can control the instrument.')
                actions = [('fix', 'Shut Down Interrupted Run…')]
        choice = ask_device_busy(self, 'Instrument in use', text, actions)
        if choice == 'fix':
            self._fix_interrupted_queue()
        elif choice == 'run':
            self.navigate_to('measure')
        elif choice == 'show' and shiboken6.isValid(existing):
            self._present_tool(existing, f'tool:{resource}', existing.windowTitle())
        elif choice == 'switch':
            self._switch_tool(existing, retry)

    def _switch_tool(self, existing, retry):
        """Open the new tool when the old one has closed and released its device."""
        if not shiboken6.isValid(existing):
            retry()
            return
        request = self._tool_after_close = object()

        def opened():
            if self._tool_after_close is request:
                self._tool_after_close = None
                self._defer_window_callback(0, retry)

        def expire():
            if self._tool_after_close is request:
                self._tool_after_close = None
                self.set_status('The other window is still open. Close it, then try again.')

        existing.destroyed.connect(opened)
        self._defer_window_callback(20_000, expire)
        existing.close()

    def _queue_recovery_finished(self, ok, reason):
        self._queue_recovery_running = False
        self._show_pending_recovery(self._pending_hardware_status())
        self.set_status(reason)
        closing, self._close_after_queue_shutdown = self._close_after_queue_shutdown, False
        if ok and closing and self._queue_native_session is None:
            QtCore.QTimer.singleShot(0, self.close)
            return
        icon = QtWidgets.QMessageBox.Icon
        box = QtWidgets.QMessageBox(icon.Information if ok else icon.Warning,
                                    'Station recovery' if ok else 'Station recovery failed', reason,
                                    QtWidgets.QMessageBox.StandardButton.Ok, self)
        box.setAttribute(QtCore.Qt.WidgetAttribute.WA_DeleteOnClose)
        if ok:
            box.finished.connect(lambda _result: self._offer_homing_after_recovery())
        box.open()

    def _offer_homing_after_recovery(self):
        """Ask the homing question that sign-in put off while something had to be recovered."""
        if (getattr(self, '_homing_after_recovery', False) and self._queue_command_thread is None
                and self._queue_native_session is None and self._pending_hardware_status().kind == 'none'):
            self._homing_after_recovery = False
            self._defer_window_callback(0, self._offer_startup_homing)

    def _run_to_shut_down(self):
        """The recorded state of a stopped run that still needs the shutdown checklist, or None."""
        from rapidpy_common.hardware_safety import HardwareSafetyError
        from .queue_restart import require_interrupted_native_queue, restart_stage

        if not self._uses_native_queue():
            return None
        try:
            status = self._pending_hardware_status()
            if status.kind != 'own' or status.owner.panel != 'Recover Interrupted Queue':
                return None
            require_interrupted_native_queue(status.state)
        except (HardwareSafetyError, OSError, ValueError):
            return None  # an unreadable record keeps its own message
        try:
            closing = restart_stage(status.state) == 'terminal_close'
        except HardwareSafetyError:
            closing = False  # it stopped between stages, so only the full shutdown settles it
        return None if closing else status.state

    def _ask_queue_exit(self) -> tuple[str, str | None]:
        """An unfinished run holds the station. Return 'shutdown', 'leave' or 'cancel', and the run asked about."""
        from rapidpy_common.queue_safety import QueueSafetyStore
        from .dialogs.shutdown_procedure import ShutdownProcedure

        state = QueueSafetyStore(self._measurement_backend._safety_store.path).read()
        blocked = '' if self.config.general.operator.strip() else 'Sign in first to shut the station down.'
        self._closeout_prompt_open = True
        try:
            return ShutdownProcedure.ask(self, state, quitting=True, blocked=blocked), state['token']
        finally:
            self._closeout_prompt_open = False

    def _run_next_queue_command(self) -> None:
        if self._queue_command_thread is not None:
            return
        if not self._queue_active:
            return
        if self._queue_paused:
            self.set_flow_state("paused")
            return
        vacuum_fault = self._queue_vacuum_fault_reason()
        if vacuum_fault:
            if self._queue_current_sample:
                self._set_queue_sample_status(self._queue_current_sample, 'Error')
            self._finalize_queue_run(
                "error",
                reason=f"Queue halted by vacuum fault: {vacuum_fault}",
                return_to_safe=True,
            )
            return
        squid_fault = self._queue_squid_fault_reason()
        if squid_fault:
            if self._queue_current_sample:
                self._set_queue_sample_status(self._queue_current_sample, 'Error')
            self._finalize_queue_run(
                "error",
                reason=f"Queue halted by SQUID communication fault: {squid_fault}",
                return_to_safe=True,
            )
            return
        if self._queue_pos >= len(self._queue_plan):
            if self._queue_meas_pending_start:
                self._run_measure_command()
                return
            self._finalize_queue_run("complete", reason="Queue run complete.")
            return

        if self._queue_meas_pending_start:
            self._run_measure_command()
            return

        self._queue_current_command = self._queue_plan[self._queue_pos]
        self._queue_pos += 1
        self._queue_resume_pos = self._queue_pos

        if self._queue_current_command is None:
            return
        self._note_run('start', self._queue_pos - 1)

        if self._queue_current_command.command_type == "Meas":
            self._run_measure_command()
        else:
            self._run_automation_command(self._queue_current_command)

    def _live_measurement_context(self) -> dict:
        """What the SQUID is reading now, for the Measurement page."""
        backend = self._measurement_backend
        command = self._queue_current_command if self._queue_active else None
        holder = command is not None and command.command_type == 'Holder'
        cup = self._active_measurement_cup()
        scale = self.config.motor_station.lift_counts_per_cm
        counts = getattr(backend, '_bracketed_sample_height', None)
        measured = not holder and type(counts) in (int, float) and scale
        return dict(name='Holder' if holder else self._measurement._current_sample, holder=holder,
                    up=True if holder else bool(getattr(backend, '_direction_up', True)),
                    cup='Empty hole' if holder else cup[0] if cup else None,
                    cycles=command.avg_steps if command is not None else None,
                    height_cm=abs(counts / scale) if measured else None)

    def _active_measurement_cup(self) -> tuple[int, str] | None:
        command = self._queue_current_command
        if self._queue_active and command is not None and command.command_type == 'Meas' and command.hole > 0:
            return command.hole, command.sample_name
        return None

    def queue_measurement_labels(self, sample_name: str) -> list[str]:
        """Resolve the original compiled per-file sequence for this handoff."""
        command = self._queue_current_command
        if (not self._queue_active or command is None or command.command_type != 'Meas'
                or command.sample_name != sample_name or not command.measurement_labels
                or not any(item is command for item in self._queue_plan)):
            raise ValueError('The original active queue measurement command is required.')
        session = self._queue_native_session
        if session is not None:
            state = session.store.read()
            session.store.verify_history(state)
            expected = json.loads(json.dumps([asdict(item) for item in self._queue_plan]))
            if (state['family'] != 'queue' or state['token'] != session.token or state['status'] != 'pending'
                    or state['plan']['commands']['commands'] != expected
                    or self._queue_loaded_command is not command):
                raise ValueError('Restore the original journaled queue sequence and loaded specimen before measurement.')
        labels = list(command.measurement_labels)
        for plan in (self._rockmag_routine_plan, self._thermal_routine_plan):
            if plan is not None and list(plan.to_queue_labels()) != labels:
                raise ValueError('The reviewed routine identity does not match this file measurement sequence.')
        return labels

    def queue_measurement_source(self, sample_name: str):
        """Resolve only the original captured source index and registrations."""
        self.queue_measurement_labels(sample_name)
        indexes = getattr(self, '_queue_source_indexes', {})
        session = self._queue_native_session
        if session is not None:
            state = session.store.read()
            session.store.verify_history(state)
            if state['plan']['commands']['source_indexes'] != indexes:
                raise ValueError('Restore the original journaled index metadata before measurement.')
        source = indexes.get(self._queue_current_command.file_id)
        if source is None:
            return None
        path = Path(source['source_file'])
        if hashlib.sha256(path.read_bytes()).hexdigest() != source['sha256']:
            raise ValueError('The original sample index changed after queue preparation.')
        registrations = SampleIndexRegistrations([SampleIndexRegistration(**entry) for entry in source['entries']])
        return path, registrations

    def _queue_command_avg_steps(self, command: QueueCommand) -> int:
        if (not self._queue_active or self._queue_current_command is not command
                or command.command_type not in {'Meas', 'Holder'}
                or not any(item is command for item in self._queue_plan)):
            raise ValueError('The original active queue command is required for AvgSteps.')
        session = self._queue_native_session
        if session is not None:
            state = session.store.read()
            session.store.verify_history(state)
            expected = json.loads(json.dumps([asdict(item) for item in self._queue_plan]))
            if (state['family'] != 'queue' or state['token'] != session.token or state['status'] != 'pending'
                    or state['plan']['commands']['commands'] != expected):
                raise ValueError('Restore the original journaled queue AvgSteps before acquisition.')
        return validate_average_count(command.avg_steps)

    def queue_measurement_avg_steps(self, sample_name: str) -> int:
        self.queue_measurement_labels(sample_name)
        return self._queue_command_avg_steps(self._queue_current_command)

    def queue_measurement_metadata(self, sample_name: str):
        source = self.queue_measurement_source(sample_name)
        if source is None:
            return None
        snapshot = self._queue_source_indexes[self._queue_current_command.file_id]['specimens'][sample_name]
        return restore_specimen_metadata(snapshot)

    def queue_pulse_confirmation(self):
        session = self._queue_native_session
        if session is not None:
            state = session.store._queue(session.token)
            return deepcopy(state['plan']['startup'].get('pulse_irm_confirmation'))

    def queue_external_heating(self, sample_name: str):
        """Describe the heating of a TT sample, or ``None`` for any other step."""
        session = self._queue_native_session
        label = heated_before_loading(self.queue_measurement_labels(sample_name), session is None)
        if label is None:
            return None
        if session is None:
            return dict(label=label, simulated=True)
        record = session.store._queue(session.token)['plan']['commands'].get('external_heating')
        item = record['files'].get(self._queue_current_command.file_id) if record else None
        if item is None or item['label'] != label:
            raise ValueError('The operator has not confirmed that these samples were heated and have cooled.')
        return dict(label=label, simulated=False, file=item['file'],
                    **{key: record[key] for key in ('operator', 'timestamp_iso', 'statement')})

    def queue_measurement_provenance(self, sample_name: str):
        metadata = self.queue_measurement_metadata(sample_name)
        if metadata is None:
            return None
        command = self._queue_current_command
        source = self._queue_source_indexes[command.file_id]
        provenance = deepcopy(dict(schema='rapidpy.queue_specimen_source.v1', file_id=command.file_id,
            row_id=command.row_id, source_file=source['source_file'], index_sha256=source['sha256'],
            specimen=source['specimens'][sample_name]))
        validate_specimen_provenance(provenance, metadata.meta)
        return provenance

    def _queue_measurement_side(self, command):
        if not any(item is command for item in self._queue_plan):
            raise ValueError('The original measurement command is required.')
        run_id = getattr(self, '_queue_execution_id', '')
        legacy = getattr(self, '_queue_legacy_up_sources', {}).get(command.file_id)
        session = self._queue_native_session
        if session is not None:
            state = session.store.read()
            session.store.verify_history(state)
            plan = state['plan']['commands']
            if (state['family'] != 'queue' or state['token'] != session.token or state['status'] != 'pending'
                    or plan['commands'] != json.loads(json.dumps([asdict(item) for item in self._queue_plan]))
                    or plan['source_indexes'] != self._queue_source_indexes
                    or plan.get('legacy_up_sources', {}) != self._legacy_up_plan()):
                raise ValueError('Measurement requires the original queue plan and source indexes.')
            if (legacy is not None and (legacy.range_factor != self.config.calibration.range_factor
                    or legacy.range_factor != state['profile']['stage_profiles']['acquisition']['calibration']['range_factor'])):
                raise ValueError('The original confirmed legacy and native SQUID range factors are required.')
            run_id = state['run_id']
        return QueuePair.from_command(run_id, self._queue_plan, command, legacy_up=legacy)

    def queue_measurement_side(self, sample_name):
        self.queue_measurement_labels(sample_name)
        return self._queue_measurement_side(self._queue_current_command)

    def _set_queue_sample_status(self, sample_name: str, status: str) -> None:
        command = self._queue_current_command
        setter = getattr(self._sample_queue, 'set_queue_command_status', None)
        if callable(setter) and command is not None and command.command_type == 'Meas':
            setter(command, status)
            return
        method = {'Running': 'start_queue_sample', 'Done': 'mark_queue_sample_done',
                  'Error': 'set_queue_sample_failed'}.get(status)
        if method is None:
            return
        getattr(self._sample_queue, method)(sample_name)

    def _run_measure_command(self) -> None:
        if self._queue_current_command is None:
            return
        sample_name = self._queue_current_command.sample_name or ""
        if not sample_name:
            self.set_status("Queue measurement command missing sample name; continuing.")
            self._run_next_queue_command()
            return

        try:
            side = self._queue_measurement_side(self._queue_current_command)
            if side is not None:
                source = self._queue_source_indexes.get(side.pair.file_id)
                index = Path(source['source_file']) if source is not None else None
                if index is not None:
                    if hashlib.sha256(index.read_bytes()).hexdigest() != source['sha256']:
                        raise ValueError('The original sample index changed before paired acquisition.')
                    restore_specimen_metadata(source['specimens'][sample_name])
                directory = specimen_run_directory(self.config.general.data_dir or Path.home() / 'RAPID_data',
                                                   sample_name, index)
                simulated = bool(getattr(self._measurement_backend, 'simulated', False))
                if simulated:
                    directory = contained_path(directory, SIMULATED_SUBDIR, output=True)
                side.check_admission(directory, simulated=simulated)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            self._set_queue_sample_status(sample_name, 'Error')
            self._finalize_queue_run('error', reason=f'Queue acquisition cannot start: {exc}', return_to_safe=True)
            return

        if self._queue_native_session is not None and self._queue_loaded_command is not self._queue_current_command:
            self._queue_meas_pending_start = True
            command = self._queue_current_command
            def load():
                backend = self._measurement_backend
                direction = backend.queue_file_direction(command.file_id)
                if side is not None and direction is not side.is_up:
                    raise ValueError('The confirmed tray direction differs from the original queue pass.')
                backend.set_measurement_context(is_up=direction)
                backend.load_queue_specimen(command.hole, command.sample_name, file_id=command.file_id)
            self._start_queue_command_worker(command, load, [], recover_on_error=False)
            return

        if self._queue_native_session is not None and self._queue_paused:
            self.set_flow_state('paused')
            return
        self._queue_meas_pending_start = False

        self._queue_current_sample = sample_name
        self._set_queue_sample_status(sample_name, 'Running')
        try:
            started = self._measurement.start_measurement_for_sample(
                sample_name,
                queue_run=True,
                owner="queue_workflow",
            )
        except TypeError:
            started = self._measurement.start_measurement_for_sample(
                sample_name,
                queue_run=True,
            )

        if not started:
            self._set_queue_sample_status(sample_name, 'Error')
            self._finalize_queue_run(
                "error",
                reason="Queue run failed to start.",
                return_to_safe=True,
                clear_plan=True,
            )
            return
        self._save_queue_state()

    def _run_automation_command(self, command: QueueCommand) -> None:
        """Execute queue commands that do not require a full measurement sequence."""
        if not self._queue_active:
            return
        if self._queue_paused:
            self.set_flow_state("paused")
            return
        self._queue_current_sample = None
        leases: list[object] = []
        command_type = command.command_type
        try:
            command_kwargs = ({'averaging_cycles': self._queue_command_avg_steps(command)}
                              if command_type == 'Holder' else {})
            if self._queue_native_session is not None:
                backend = self._measurement_backend
                if command_type == 'InitUp':
                    # VB6 uses this as a preprocessing marker, never a lift home.
                    self._set_queue_position_status(command_type, command)
                    self._queue_advance_timer.start(0)
                    return
                if command_type == 'Holder':
                    action = lambda: backend.measure_queue_holder(command.hole, **command_kwargs)
                elif command_type == 'Goto':
                    action = (backend.park_queue_station if self.config.motor_station.use_xy_table
                              else lambda: backend.park_queue_station(command.hole))
                elif command_type == 'Flip':
                    action = backend.park_queue_station
                else:
                    raise ValueError('Unsupported native queue command: ' + command_type)
                self._start_queue_command_worker(command, action, [], recover_on_error=False)
                return
            leases.append(self.acquire_device("changer", "queue_workflow"))
            if command_type == "Holder" and bool(self.config.susceptibility.enabled):
                leases.append(
                    self.acquire_device("susceptibility", "queue_workflow")
                )

            method_name: str
            arg: str | int | None
            if command_type == "InitUp":
                method_name = "init_up"
                arg = command.file_id
            elif command_type == "Holder":
                method_name = "holder"
                arg = command.hole
            elif command_type == "Goto":
                method_name = "goto_hole"
                arg = command.hole
            elif command_type == "Flip":
                method_name = "flip"
                arg = None
            else:
                raise ValueError(f"Unsupported queue command '{command_type}'.")
            if getattr(self._measurement_backend, 'queue_commands_require_worker', False) is True:
                method = getattr(self._measurement_backend, method_name, None)
                if not callable(method):
                    raise AttributeError(f"Backend does not support required command '{method_name}'.")
                self._start_queue_command_worker(command, lambda: method(**command_kwargs) if arg is None else method(arg, **command_kwargs), leases)
                leases = []  # Ownership transfers to the live worker's terminal callback.
                return
            self._run_device_command(
                self._measurement_backend,
                method_name,
                arg,
                required=self._is_queue_command_required(command_type),
                kwargs=command_kwargs,
            )
            self._set_queue_position_status(command_type, command)
            self._save_queue_state()
            if self._queue_paused:
                self.set_flow_state("paused")
                return
            self._run_next_queue_command()
            return
        except Exception as exc:
            if self._queue_current_sample:
                self._set_queue_sample_status(self._queue_current_sample, 'Error')
            self._finalize_queue_run(
                "error",
                reason=f"Queue {command.command_type} failed: {exc}",
                return_to_safe=True,
            )
        finally:
            for lease in reversed(leases):
                try:
                    lease.release()
                except Exception:
                    pass

    def _start_queue_command_worker(self, command, action, leases, *, recover_on_error=True):
        if self._queue_command_thread is not None:
            raise RuntimeError('Another queue hardware command has not settled.')
        worker = QueueCommandWorker(self._measurement_backend, action, recover_on_error=recover_on_error)
        thread = QtCore.QThread(self)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.settled.connect(worker.deleteLater)
        worker.settled.connect(thread.quit)
        thread.finished.connect(self._queue_command_settled)
        self._queue_command_worker, self._queue_command_thread = worker, thread
        self._queue_worker_command = command
        self._queue_command_leases = list(leases)
        self.set_flow_state('positioning')
        if command is None:
            self._note_run('finishing')
        label = command.command_type if command is not None else 'terminal recovery'
        self.set_status(f'Queue {label} running; waiting for hardware completion.')
        thread.start()

    @QtCore.Slot()
    def _queue_command_settled(self):
        if self._queue_command_thread is not None and self._queue_command_thread.isRunning():
            self._queue_settle_timer.start(10)
            return
        self._queue_settle_timer.stop()
        worker, command = self._queue_command_worker, self._queue_worker_command
        if worker is None:
            return
        if self._queue_command_thread is not None:
            self._queue_command_thread.deleteLater()
        self._queue_command_thread = self._queue_command_worker = None
        self._queue_worker_command = None
        for lease in reversed(self._queue_command_leases):
            lease.release()
        self._queue_command_leases = []
        pending, self._queue_pending_finalize = self._queue_pending_finalize, None
        if pending is not None:
            failure_reason = pending.pop('failure_reason', None)
            if worker.error:
                pending['reason'] = (failure_reason or pending.get('reason') or 'Queue stopped') + ': ' + worker.error
            if 'recovery remains unverified' in worker.error or command is None and not worker.ok:
                pending['state'] = 'error'
            stand_down, self._queue_stand_down = self._queue_stand_down, None
            if self._queue_native_session is not None and command is not None:
                pending['return_to_safe'] = True
            self._finalize_queue_run(**pending)
            if self._queue_recovery_running:
                self._queue_recovery_finished(worker.ok, pending['reason'])
            if stand_down is not None:
                self._stand_down_finished(worker.ok, pending['reason'], stand_down)
        elif not worker.ok:
            self._finalize_queue_run('error', reason=f'Queue {command.command_type} failed: {worker.error}', return_to_safe=False)
        else:
            if self._queue_native_session is not None:
                if command.command_type == 'NativeStartup' and self.config.motor_station.use_xy_table:
                    # The operator confirmed the loaded tray before anything moved.
                    self._start_queue_command_worker(QueueCommand('NativeTrayReady'),
                        lambda: self._measurement_backend.record_queue_tray_confirmation(
                            'load', '', operator=self.config.general.operator), [], recover_on_error=False)
                    return
                if command.command_type == 'NativeStartup':
                    self._start_queue_command_worker(QueueCommand('NativeLoadPark'),
                        self._measurement_backend.park_queue_station, [], recover_on_error=False)
                    return
                if command.command_type in {'NativeLoadPark', 'Flip'}:
                    self._confirm_native_tray(command)
                    return
                if command.command_type == 'Meas':
                    self._queue_loaded_command = command
                    self._run_measure_command()
                    return
            self._set_queue_position_status(command.command_type, command)
            self._save_queue_state()
            if self._queue_paused:
                self.set_flow_state('paused')
            else:
                self._queue_advance_timer.start(0)

    def _confirm_native_tray(self, command):
        flip = command.command_type == 'Flip'
        message = (f'Place specimens from {command.file_id} in the tray with their arrows reversed.' if flip
                   else 'Load the specimen tray using the registered slots and the selected file orientations.')
        if self.config.vacuum.output_only_approval():
            message += '\n\n' + self._sample_queue.vacuum_note.text()
        answer = QtWidgets.QMessageBox.question(self, 'Flip specimen tray' if flip else 'Load specimen tray',
            message + '\n\nConfirm the tray is secured and your hands are clear before continuing.',
            QtWidgets.QMessageBox.StandardButton.Yes | QtWidgets.QMessageBox.StandardButton.No,
            QtWidgets.QMessageBox.StandardButton.No)
        if answer != QtWidgets.QMessageBox.StandardButton.Yes:
            self._finalize_queue_run('halted', reason='Operator did not confirm the specimen tray.')
            return
        action = lambda: self._measurement_backend.record_queue_tray_confirmation(
            'flip' if flip else 'load', command.file_id, operator=self.config.general.operator)
        self._start_queue_command_worker(QueueCommand('NativeTrayConfirmed'), action, [], recover_on_error=False)

    def _run_device_command(
        self,
        backend: object,
        method_name: str,
        arg: str | int | None = None,
        *,
        required: bool,
        kwargs: dict | None = None,
    ) -> None:
        method = getattr(backend, method_name, None)
        if method is None or not callable(method):
            if required:
                raise AttributeError(
                    f"Backend does not support required command '{method_name}'."
                )
            self._queue_last_warnings.append(
                f"Backend missing optional command '{method_name}'"
            )
            self.set_status(f"Queue warning: {method_name} command not supported by backend.")
            return

        if arg is None:
            method(**(kwargs or {}))
        else:
            method(arg, **(kwargs or {}))

        self.set_flow_state("positioning")

    def _is_queue_command_required(self, command_type: str) -> bool:
        """Return whether queue movement must be implemented before run proceeds."""
        # In no-comm mode we allow graceful fallback so queue compilation can still
        # exercise the flow without a queue-capable hardware backend.
        return not bool(self.config.general.nocomm)

    def _missing_required_queue_methods(
        self,
        plan: list[QueueCommand],
    ) -> list[str]:
        if self.config.general.nocomm:
            return []

        if self._uses_native_queue():
            required = ['prepare_queue_lifetime', 'start_queue_lifetime', 'finish_queue_lifetime',
                        'park_queue_station', 'record_queue_tray_confirmation', 'queue_file_direction',
                        'load_queue_specimen', 'measure_queue_holder']
            return [name for name in required if not callable(getattr(self._measurement_backend, name, None))]

        missing: list[str] = []
        for cmd in plan:
            command_type = cmd.command_type
            if command_type not in {"InitUp", "Holder", "Goto", "Flip", "Meas"}:
                continue
            if command_type == "Meas":
                continue
            if command_type == "InitUp":
                method_name = "init_up"
            elif command_type == "Holder":
                method_name = "holder"
            elif command_type == "Goto":
                method_name = "goto_hole"
            elif command_type == "Flip":
                method_name = "flip"
            else:
                continue

            method = getattr(self._measurement_backend, method_name, None)
            if not callable(method):
                if method_name not in missing:
                    missing.append(method_name)
        return missing

    def _set_queue_position_status(self, command_type: str, command: QueueCommand) -> None:
        self._publish_twin_workflow(detail=f"{command_type} command completed")
        if command_type == 'NativeTrayReady':
            self.set_position('Center')
            self.set_status('Homed and centered. Starting to measure.')
            return
        if self._queue_native_session is not None and command_type in {'Goto', 'NativeTrayConfirmed'}:
            self.set_position('Loading corner')
            self.set_status('Tray confirmation recorded.' if command_type == 'NativeTrayConfirmed'
                            else 'Table parked at the loading corner.')
            return
        details = f"{command_type} command"
        if command.hole not in (0, -1):
            details = f"{details} @ hole {command.hole}"
        if command_type == "InitUp" and command.file_id:
            details = f"{details} for {command.file_id}"
        if command.hole in (0, -1):
            self.set_position("Queue position: return / home")
        elif command.hole > 0:
            self.set_position(f"Hole {command.hole}")
        if command_type == "Holder":
            outcome = getattr(self._measurement_backend, "last_holder_outcome", None)
            if outcome and outcome.installed:
                self.log_event(outcome.summary)
                self._note_run('log', outcome.summary)
                self._measurement.show_holder_status(self._measurement_backend.holder_status())
                try:
                    self._measurement.announce_holder(outcome)
                except Exception:  # Only a message; the run goes on.
                    logging.getLogger(__name__).exception("Could not show the holder message")
                self.set_status(outcome.summary.replace("\n", " · "))
                return
        self.set_status(f"{details} completed.")

    def _return_queue_to_safe_state(self) -> None:
        try:
            return_to_safe_state = getattr(self._measurement_backend, "return_to_safe_state")
        except AttributeError:
            return

        if not callable(return_to_safe_state):
            return

        try:
            return_to_safe_state()
        except Exception as exc:
            self.set_status(f"Queue safe-state returned with warning: {exc}")
            self.log_event(f"Queue safe-state warning: {exc}")

    def _queue_vacuum_fault_reason(self) -> str | None:
        if self._queue_native_session is not None:
            try:
                session, vacuum = self._queue_native_session, self._vacuum_backend
                root = session.store._queue(session.token)
                session.store.verify_history(root)
                geometry = getattr(self._measurement_backend, '_queue_specimen_geometry', None)
                expected_grip = geometry is not None and not getattr(geometry, 'is_holder', False)
                if (session._lease is None or vacuum._queue_binding is None
                        or vacuum._queue_binding.session is not session or vacuum.output_state_known is not True
                        or vacuum.is_pump_on() is not True or vacuum.is_valve_connected() is not expected_grip
                        or root['profile']['stage_profiles']['vacuum'] != vacuum.queue_station_binding()
                        or (root['stage'] is not None and root['stage']['status'] == 'pending')):
                    self._publish_twin_vacuum_fault("Original native queue vacuum state or stage is unverified.")
                    return 'Original native queue vacuum state or stage is unverified.'
                return None
            except Exception as exc:
                self._publish_twin_vacuum_fault(str(exc))
                return str(exc)
        try:
            require_vacuum_ready(
                self._vacuum_backend,
                warn_threshold=float(self.config.vacuum.warn_threshold),
            )
        except Exception as exc:
            return str(exc)
        return None

    def _queue_squid_fault_reason(self) -> str | None:
        if self._queue_native_session is not None:
            # Native connection/reset and instrument commands belong to the
            # original acquisition stage, never the GUI diagnostic adapter.
            return None
        if self.config.general.nocomm or getattr(self._squid_backend, "simulated", False):
            return None
        if not any(cmd.command_type == "Meas" for cmd in self._queue_plan):
            return None
        try:
            require_squid_ready(self._squid_backend)
        except Exception as exc:
            return str(exc)
        return None

    def _on_queue_sample_finished(self, aborted: bool, sample: str) -> None:
        if not self._queue_active:
            self._notify_manual_sample_finished(aborted, sample)
            return
        command = self._queue_current_command
        if command is not None and command.command_type == 'Meas' and command.sample_name != sample:
            self._set_queue_sample_status(command.sample_name, 'Error')
            self._finalize_queue_run('error', reason='Measurement completion does not match the original queued specimen.')
            return
        if self._queue_pending_finalize is not None and self._queue_command_thread is None:
            pending, self._queue_pending_finalize = self._queue_pending_finalize, None
            self._set_queue_sample_status(sample, 'Error')
            self._finalize_queue_run(**pending)
            return
        had_error = (
            self._measurement.take_last_run_error()
            if hasattr(self._measurement, "take_last_run_error")
            else False
        )
        if aborted:
            self._set_queue_sample_status(sample, 'Error')
            self._finalize_queue_run("halted", reason=f"Queue stopped after sample {sample}.")
            return
        if had_error:
            self._set_queue_sample_status(sample, 'Error')
            self._finalize_queue_run("error", reason=f"Queue sample {sample} failed with an error.")
            return
        try:
            side = self._queue_measurement_side(command) if command is not None else None
        except (OSError, ValueError, KeyError, TypeError) as exc:
            self._set_queue_sample_status(sample, 'Error')
            self._finalize_queue_run('error', reason=f'Queue acquisition could not be confirmed: {exc}')
            return
        self._set_queue_sample_status(sample, 'Up Captured' if side is not None and side.is_up else 'Done')
        if self._queue_current_command is not None:
            self._set_queue_position_status("Meas", self._queue_current_command)
        self._save_queue_state()
        self._run_next_queue_command()

    def measurement_backend(self) -> MeasurementAutomationBackend:
        """Return the active workflow backend."""
        return self._measurement_backend

    def _publish_autocal_snapshot(self):
        config = deepcopy(self.config)
        mode = CalibrationMode.SIMULATED if config.general.nocomm else CalibrationMode.LIVE
        if mode == CalibrationMode.SIMULATED and (
            config.motor_station.lift_counts_per_cm is None or not config.af_demag.calibration_source
        ):
            seed_practice_station(config)
        thermal = mode == CalibrationMode.LIVE and bool(config.af_demag.temperature_inputs)
        self._autocal_snapshot = StationSnapshot(
            config, mode, config.general.operator, identity=config.general.lab_name,
            thermal_required=thermal, thermal_limit_c=config.af_demag.temperature_hot if thermal else None,
            thermal_max_age_s=1.0 if thermal else None,
        )

    def _autocal_owner_blocker(self, operation, token):
        """Worker-safe admission using app state and the shared lease manager."""
        if getattr(self, "_startup_safety_running", False):
            return "Wait for RAPID to finish checking the instrument."
        if self._shutdown_cleanup_requested:
            return "Shutdown cleanup is in progress."
        if install_in_progress(self):
            return "RAPID is installing an update."
        if (getattr(self, "_queue_preparation", None) is not None
                or getattr(self, "_queue_starting", False)
                or getattr(self, "_queue_active", False)):
            return "Wait for the queue to finish."
        if operation != Operation.NONE and self._autocal_snapshot.mode == CalibrationMode.LIVE:
            backend = getattr(self, "_measurement_backend", None)
            from rapidpy_common.hardware_safety import HardwareSafetyError
            try:
                if any(getattr(backend, name, False) is True
                       for name in ("has_unresolved_pulse_fault", "has_unresolved_rotation_fault")):
                    return "Verify the original pulse or rotation safe state before AF calibration."
            except HardwareSafetyError as exc:
                return str(exc)
        autocal_owner = f"automated_calibration_{token}" if token is not None else None
        with self._ownership._lock:
            for resource, (owner, _) in self._ownership._owners.items():
                if owner != autocal_owner:
                    return busy_message(resource, owner, "automated_calibration")
        return ""

    @contextmanager
    def _acquire_autocal_station(self, resources, operation, token):
        try:
            with self._autocal.ownership_gate():
                reason = self._autocal_owner_blocker(operation, token)
                if reason:
                    raise DeviceOwnershipError(reason)
                lease = self._ownership.acquire_many(
                    resources, f"automated_calibration_{token}", allow_reentrant=False)
        except DeviceOwnershipError as exc:
            raise HardwareError(str(exc)) from exc
        try:
            yield
        finally:
            lease.release()

    def _make_autocal_station(self, snapshot):
        from .transverse_scan import NativeTransverseScan

        scan = NativeTransverseScan(snapshot.config, self._dc_motor_backend, self._af_demag_backend)
        thermal = None
        if snapshot.thermal_required:
            def read_temperature():
                observed = monotonic()
                value = scan.af._thermal.read_temperature_c()
                return (value, observed) if value is not None else None

            thermal = ThermalGuard(read_temperature, snapshot.thermal_limit_c, snapshot.thermal_max_age_s)
        expected = snapshot.config.af_demag.calibration_capture_sha256

        def capture_qualified():
            if not isinstance(expected, str) or not expected:
                return False
            controller = scan.af._controller
            try:
                path = Path(controller._resolve_file(controller.board.process_file))
                return file_digest(path) == expected.lower()
            except (OSError, RuntimeError, ValueError, TypeError):
                return False

        return NativeStation(scan, thermal=thermal, calibrated_capture_qualified=capture_qualified)

    def _calibration_admission_reason(self, *, recovery_owner=False):
        service = getattr(self, "_autocal", None)
        if service is None:
            return ""
        panel = getattr(self, "_calibration_panel", None)
        if getattr(panel, "autocal_active", lambda: False)():
            return "An automated calibration operation is in progress."
        with service.ownership_gate():
            return service.station_admission_reason(recovery_owner=recovery_owner)

    def _bind_measurement_af_admission(self):
        from .queue_field_outputs import SessionFieldOutputs
        fields = getattr(self._measurement_backend, "field_outputs", None)
        self._session_fields = fields if isinstance(fields, SessionFieldOutputs) else None
        if self._session_fields is not None:
            fields.remember(self._af_demag_backend)
            fields.remember(self._irm_arm_backend)
        setter = getattr(type(self._measurement_backend), "set_af_admission", None)
        if setter is not None:
            setter(self._measurement_backend, self._autocal.af_admission_reason)

    def _twin_mode(self):
        return TwinMode.SIMULATED if self.config.general.nocomm else TwinMode.LIVE

    def _sync_twin_geometry(self, *, start=None, finish=False, reset=False, bind=True):
        store = self._twin_store
        try:
            previous = store.snapshot().geometry
            geometry = geometry_from_config(self.config, revision=previous.revision)
            if geometry != previous:
                geometry = replace(geometry, revision=previous.revision + 1)
        except Exception:
            store.record_feed_error()
            geometry = store.snapshot().geometry
        if start is not None or reset:
            self._twin_run = start
            store.reset(geometry=geometry, mode=self._twin_mode())
            if bind:
                self._bind_twin_feeds()
                self._publish_twin_workflow()
        elif finish:
            self._twin_run = None
            store.update_geometry(geometry)
            self._bind_twin_feeds(measurement=False)

    def _bind_twin_feeds(self, *, measurement=True, detached=False):
        """Attach passive producers to one epoch and retire the preceding bindings."""
        store = self._twin_store
        for feed in self._twin_feeds.values():
            feed.retire()
        self._twin_feeds = {}
        snapshot = store.snapshot()
        provenance = Provenance[snapshot.mode.name]

        def feed(key, source):
            if detached:
                return None
            try:
                binding = TwinFeed(store, epoch=snapshot.epoch, source=source, source_session=uuid.uuid4().hex,
                                   provenance=provenance, now=self._twin_now)
            except Exception:
                store.record_feed_error()
                return None
            self._twin_feeds[key] = binding
            return binding

        def attach(owner, method, payload):
            setter = getattr(type(owner), method, None)
            if setter is not None:
                try:
                    setter(owner, payload)
                except Exception:
                    store.record_feed_error()

        backend = self._measurement_backend
        attach(backend, "set_instrument_monitor", None if detached else self._instrument_monitor)
        if isinstance(backend, QueueHardwareBackend):
            sources = (Source.MOTOR, Source.CHANGER, Source.VACUUM, Source.AF, Source.IRM,
                       Source.ARM, Source.SQUID, Source.SUSCEPTIBILITY, Source.WORKFLOW, Source.CAPTURE)
            attach(backend, "set_twin_feeds",
                   {source: feed(source, source) for source in sources} if measurement and not detached else None)
        else:
            attach(backend, "set_twin_feed", feed(Source.SIMULATOR, Source.SIMULATOR) if measurement else None)

        diagnostic_source = Source.SIMULATOR if snapshot.mode == TwinMode.SIMULATED else Source.DIAGNOSTIC
        for name in ("_dc_motor_backend", "_af_demag_backend", "_irm_arm_backend",
                     "_vacuum_backend", "_squid_backend", "_susceptibility_backend"):
            attach(getattr(self, name), "set_twin_feed", feed(name, diagnostic_source))
        for source in (Source.WORKFLOW, Source.IDLE, Source.VACUUM):
            feed(("app", source), source)
        if measurement:
            feed("measurement_worker", Source.SIMULATOR if snapshot.mode == TwinMode.SIMULATED else Source.WORKFLOW)

    def measurement_twin_feed(self):
        return self._twin_feeds.get("measurement_worker")

    def _publish_twin_workflow(self, *, detail=""):
        feed = getattr(self, "_twin_feeds", {}).get(("app", Source.WORKFLOW))
        if feed is None:
            return

        def build(stamp):
            cup = self._active_measurement_cup()
            labels = getattr(self, "_run_sequence_labels", None)
            return WorkflowReading(
                stamp, run_id=getattr(self, "_queue_execution_id", None) if self._queue_active else None,
                sample_id=cup[1] if cup else None if self._current_sample == "UNKNOWN" else self._current_sample,
                step_index=self._run_current_idx + 1 if labels else None, step_count=len(labels) if labels else None,
                phase=self._workflow_state, label=None if self._current_treatment == "—" else self._current_treatment,
                queue_index=(self._queue_pos or None) if self._queue_active else None,
                queue_count=len(self._queue_plan) if self._queue_active else None,
                cup=cup[0] if cup else None, detail=detail,
            )

        feed.emit("workflow_context", build, kind=ValueKind.REQUESTED)

    def _publish_twin_vacuum_fault(self, reason):
        feed = getattr(self, "_twin_feeds", {}).get(("app", Source.VACUUM))
        if feed is not None:
            feed.emit("fault", lambda stamp: VacuumReading(stamp, fault=True, detail=reason),
                      kind=ValueKind.OBSERVED)

    def acquire_measurement_device(self, owner: str, *, allow_reentrant: bool = True) -> object:
        """Acquire the shared measurement device lease for the provided owner.

        Callers hold the returned lease and must call ``release()`` after completion.
        """
        new_run = (owner == "measurement_panel" and hasattr(self, "_twin_store")
                   and self._ownership.owner_of("measurement") != owner)
        lease = self.acquire_device("measurement", owner, allow_reentrant=allow_reentrant)
        if new_run:
            self._sync_twin_geometry(start="measurement")
        return lease

    def acquire_device(
        self,
        resource: str,
        owner: str,
        *,
        allow_reentrant: bool = True,
    ) -> object:
        """Acquire a shared device lease used to prevent concurrent hardware ownership."""
        service = getattr(self, "_autocal", None)
        with service.ownership_gate() if service is not None else nullcontext():
            MainWindow._check_device_admission(self, resource, owner)
            return self._ownership.acquire(resource, owner, allow_reentrant=allow_reentrant)

    def _check_device_admission(self, resource, owner):
        if getattr(self, "_startup_safety_running", False):
            raise DeviceOwnershipError("Wait for RAPID to finish checking the instrument.")
        status = MainWindow._pending_hardware_status(self)
        if status.kind == "live":
            raise DeviceOwnershipError(status.message)
        if getattr(self, '_shutdown_cleanup_requested', False):
            raise DeviceOwnershipError('Shutdown cleanup is in progress; wait for active hardware owners to finish.')
        if install_in_progress(self):
            raise DeviceOwnershipError("RAPID is installing an update.")
        backend = getattr(self,"_measurement_backend",None)
        from rapidpy_common.hardware_safety import HardwareSafetyError
        try:
            dc_recovery = resource == 'changer' and owner == 'dc_motors_panel' and getattr(getattr(self, '_dc_motor_backend', None), 'can_recover_pending', False) is True
            vacuum = getattr(self, '_vacuum_backend', None)
            vacuum_recovery = resource == 'vacuum' and owner == 'vacuum_panel' and getattr(vacuum, 'can_recover_pending', False) is True
            mcc_safe_off = (resource == 'vacuum' and owner == 'vacuum_panel'
                            and getattr(vacuum, 'manual_mcc_release_available', False) is True)
            queue_motors = (resource == 'changer' and owner == 'dc_motors_panel'
                            and getattr(getattr(self, '_dc_motor_backend', None), 'can_control_stopped_queue', False) is True)
            irm_recovery = resource == 'af_demag' and owner == 'irm_panel'
            treatment_recovery = owner == 'irm_panel' and resource in {'measurement', 'changer', 'af_demag', 'irm'} and MainWindow._can_recover_manual_treatment(backend)
            transverse_recovery = False
            if resource == 'transverse_probe':
                from .transverse_scan import HELPER, has_pending_transverse_recovery
                store = getattr(getattr(self, '_dc_motor_backend', None), '_safety_store', None)
                transverse_recovery = owner == HELPER and store is not None and has_pending_transverse_recovery(store)
            unresolved = any(getattr(backend, name, False) is True for name in ('has_unresolved_hardware_fault', 'has_unresolved_pulse_fault', 'has_unresolved_rotation_fault'))
        except HardwareSafetyError as exc:
            raise DeviceOwnershipError(str(exc)) from exc
        recovery_owner = dc_recovery or queue_motors or vacuum_recovery or treatment_recovery or transverse_recovery
        reason = MainWindow._calibration_admission_reason(self, recovery_owner=recovery_owner or mcc_safe_off)
        if reason:
            raise DeviceOwnershipError(reason)
        native_reentrant = owner == 'queue_workflow' and self._allows_native_queue_reentrant(resource, owner)
        if resource in {'measurement', 'changer', 'af_demag', 'vacuum', 'squid', 'susceptibility'} and not (irm_recovery or recovery_owner or native_reentrant) and unresolved:
            raise DeviceOwnershipError(pending_recovery_message(store=getattr(backend, "_safety_store", None)))

    def acquire_devices(self, resources, owner, *, allow_reentrant=True):
        """Validate each fault guard, then atomically reserve the whole circuit."""
        resources = tuple(resources)
        new_run = (owner == "measurement_panel" and "measurement" in resources and hasattr(self, "_twin_store")
                   and self._ownership.owner_of("measurement") != owner)
        service = getattr(self, "_autocal", None)
        with service.ownership_gate() if service is not None else nullcontext():
            for resource in resources:
                MainWindow._check_device_admission(self, resource, owner)
            lease = self._ownership.acquire_many(resources, owner, allow_reentrant=allow_reentrant)
        if new_run:
            self._sync_twin_geometry(start="measurement")
        return lease

    def _allows_native_queue_reentrant(self, resource, owner):
        session = self._queue_native_session
        if session is None or owner != 'queue_workflow' or self._ownership.owner_of(resource) != owner:
            return False
        try:
            startup = self._queue_native_startup
            backend = self._measurement_backend
            root = session.store._queue(session.token)
            session.store.verify_history(root)
            resources = ('measurement', 'changer', 'af_demag', 'vacuum', 'squid', 'susceptibility')
            return (self._uses_native_queue() and startup is not None and startup.session is session
                and startup.backend is backend and startup.completed is True
                and backend._queue_instruments is startup.instruments
                and startup.instruments.session is session and startup.instruments.is_original()
                and self._queue_command_thread is None and session._lease is not None and session._owner is None
                and backend._safety_store is session.child_store and root['status'] == 'pending'
                and root['stage'] is not None and root['stage']['status'] in {'verified', 'held'}
                and root['profile']['stage_profiles']['acquisition'] == backend._acquisition_safety_profile()
                and all(root['profile']['stage_profiles'][family] == backend._safety_profile()
                        for family in ('af', 'arm', 'pulse', 'rrm'))
                and all(self._ownership.owner_of(item) == owner for item in resources))
        except Exception:
            return False

    def release_measurement_device(self, owner: str) -> None:
        """Release measurement ownership for this owner when no longer running."""
        self._ownership.release("measurement", owner)

    def release_device(self, resource: str, owner: str) -> None:
        """Release a shared device lease."""
        self._ownership.release(resource, owner)

    def set_current_sample(self, name: str) -> None:
        """Update the app-level current sample context."""
        self._current_sample = name or "UNKNOWN"
        self.set_sample(self._current_sample)

    def start_run(self, labels: list[str] | None = None) -> None:
        """Begin a measurement run — start the live countdown timer."""
        self._companion_run_epoch += 1
        self._run_sequence_labels = list(labels if labels is not None else self._sequence_labels)
        self._run_current_idx = 0
        self._run_start_time = datetime.now()
        self._run_timer.start()
        self._update_runtime_display(current_idx=0, running=True)
        self.set_flow_state("running")

    def _advance_companion_run_epoch(self):
        self._companion_run_epoch += 1

    def stop_run(self) -> None:
        """End the measurement run — stop the countdown timer."""
        self._run_timer.stop()
        self._run_sequence_labels = None
        self._run_start_time = None
        self._run_current_idx = 0
        self._update_runtime_display(running=False)
        self.set_flow_state("idle")
        if getattr(self, "_twin_run", None) == "measurement":
            self._sync_twin_geometry(finish=True)

    def advance_step(self) -> None:
        """Call after each step completes to increment the countdown index."""
        self._run_current_idx += 1
        self._update_runtime_display(
            current_idx=self._run_current_idx,
            running=self._run_timer.isActive(),
            start_time=self._run_start_time,
        )

    @QtCore.Slot()
    def _tick_run_countdown(self) -> None:
        """Called every second during an active run to refresh the countdown."""
        self._update_runtime_display(
            current_idx=self._run_current_idx,
            running=True,
            start_time=self._run_start_time,
        )
        self._sync_dashboard_run_state()

    # ── Menu bar ──────────────────────────────────────────────────────────────
    def _build_menu(self) -> None:
        mb = self.menuBar()

        fm = mb.addMenu("&File")
        fm.addAction("&New Session", self._new_session)
        fm.addAction("&Load SAM File…", self._open_sample_loading)
        fm.addAction("Add &One Sample From a File…", self._load_sample_from_index)
        fm.addAction("Round-trip Legacy Rockmag CSV…", self._roundtrip_rockmag_csv)
        fm.addAction("Export Legacy Measurement Reports…", self._export_legacy_reports)
        fm.addAction("Export Legacy AF Ramp XML…", self._export_legacy_af_xml)
        tray = fm.addMenu("Queue Tray")
        tray.addAction("Place Registry…", self._place_queue_registry)
        tray.addAction("Shift Slot Assignments…", self._shift_queue_slots)
        tray.addAction("Select Reruns by Saved Error Angle…", self._select_queue_reruns)
        fm.addAction("&Log Out", self._change_operator)
        fm.addAction("Email &Notifications…", self._launch_notifications)
        fm.addAction("&Data Sync…", self._launch_data_sync)
        companion_menu = fm.addMenu("Mobile &Companion")
        companion_menu.addAction("Start sharing / Pair device…", self._start_companion_sharing)
        self._companion_control_action = companion_menu.addAction("Allow remote workflow control and baseline logging")
        self._companion_control_action.setCheckable(True)
        self._companion_control_action.setEnabled(False)
        self._companion_control_action.toggled.connect(self._set_companion_control)
        self._companion_stop_action = companion_menu.addAction("Stop sharing", self._stop_companion_sharing)
        self._companion_stop_action.setEnabled(False)
        fm.addSeparator()
        fm.addAction("E&xit", self._request_shutdown)

        vm = mb.addMenu("&View")
        for label, idx in [("&Dashboard", 0), ("Sample &Queue", 1),
                            ("Se&quence", 2), ("Live &Measurement", 3),
                            ("&Settings", 4), ("&Calibration", 5)]:
            vm.addAction(label, lambda _c=False, i=idx: self._nav_select(i))
        vm.addSeparator()
        vm.addAction("&XY Stage", lambda: self._instrument_panel.show_pane("xy"))
        vm.addAction("&Z Lift", lambda: self._instrument_panel.show_pane("z"))
        vm.addAction("Full &Instrument Twin", lambda: self._instrument_panel.open_twin_page())
        vm.addSeparator()
        vm.addAction("Step &Monitor", self._launch_step_monitor)
        vm.addAction("&Data Review", self._launch_data_viewer)
        vm.addAction("&Debug Console", self._launch_debug_console)
        vm.addAction("Sample &Changer Master List", lambda: self._show_queue_page(1))
        vm.addAction("Command &Queue", lambda: self._show_queue_page(2))
        vm.addAction("&Reset Layout", self._reset_layout)
        vm.addSeparator()
        vm.addAction("&Webcam Monitor", self._launch_webcam)
        vm.addSeparator()
        tm = vm.addMenu("&Tiling")
        tm.addAction(f"&Launcher…\t{_TILING_MODIFIER}+Space", self._stack.show_launcher)
        tm.addAction(f"&Monocle (fill canvas)\t{_TILING_MODIFIER}+F", self._stack.toggle_monocle)
        tm.addAction(f"Toggle &split direction\t{_TILING_MODIFIER}+J", self._stack.toggle_split)
        tm.addAction(f"&Balance tiles\t{_TILING_MODIFIER}+B", self._stack.balance)
        tm.addAction(f"&Float / tile tool window\t{_TILING_MODIFIER}+T", self._stack.float_tile)
        tm.addSeparator()
        self._classic_action = tm.addAction(f"&Classic pages (one panel at a time)\t{_TILING_MODIFIER}+C")
        self._classic_action.setCheckable(True)
        self._classic_action.toggled.connect(self._stack.set_classic)
        self._stack.layoutChanged.connect(
            lambda: self._classic_action.setChecked(self._stack.classic)
            if self._classic_action.isChecked() != self._stack.classic else None
        )
        self._tile_tools_action = tm.addAction("Tile &tool windows into the canvas")
        self._tile_tools_action.setCheckable(True)
        self._tile_tools_action.setChecked(self._tile_tools_enabled())
        self._tile_tools_action.toggled.connect(
            lambda on: self._settings.setValue(_QSETTINGS_TILE_TOOLS, bool(on))
        )
        tm.addSeparator()
        tm.addAction(f"&Key bindings…\t{_TILING_MODIFIER}+K", self._stack.show_keybindings)

        flm = mb.addMenu("F&low")
        self._flow_running_action = flm.addAction("&Running / Resume", self._flow_resume_requested)
        self._flow_paused_action = flm.addAction("&Paused", self._flow_pause_requested)
        self._flow_halted_action = flm.addAction("&Halted", self._flow_halt_requested)
        for action in (
            self._flow_running_action,
            self._flow_paused_action,
            self._flow_halted_action,
        ):
            action.setCheckable(True)
        self._flow_action_group = QtGui.QActionGroup(self)
        self._flow_action_group.setExclusive(True)
        self._flow_action_group.addAction(self._flow_running_action)
        self._flow_action_group.addAction(self._flow_paused_action)
        self._flow_action_group.addAction(self._flow_halted_action)
        flm.addSeparator()
        # addAction(text, slot) connects the argument-less triggered(); the
        # override needs the checked state, so it listens to toggled(bool).
        self._status_override_action = flm.addAction("Status Color &Override")
        self._status_override_action.setCheckable(True)
        self._status_override_action.toggled.connect(self._toggle_status_override)
        self._status_override_action.setToolTip(
            "Visual maintenance indicator only; never bypasses hardware interlocks or preflight."
        )

        dm = mb.addMenu("&Diagnostics")
        self._diagnostics_menu = dm
        dm.addAction("DC &Motors",    self._launch_dc_motors)
        dm.addAction("&Tray Survey…", self._launch_tray_survey)
        dm.addAction("XY Tray Alignment…", self._launch_xy_alignment)
        self._squid_comm_action = dm.addAction("&SQUID Comm", self._launch_squid)
        dm.addAction("&Vacuum",       self._launch_vacuum)
        self._usb234_test_action = dm.addAction("USB-234 Output Test…", self._launch_usb234_test)
        self._usb234_test_action.setEnabled(not self.config.general.nocomm)
        self._usb234_test_action.setToolTip("Bench output test. Hardware mode and an idle station are required.")
        self._retry_queue_close_action = dm.addAction('Retry Queue &Shutdown', self.retry_queue_shutdown)
        self._retry_queue_close_action.setEnabled(False)
        self._retry_queue_close_action.setToolTip('Finish closing the original connections after a queue shutdown failure.')
        restart_queue_action = dm.addAction('Recover &Interrupted Queue', self.recover_interrupted_queue)
        restart_queue_action.setToolTip('Verify field cutoff and motor stop, or publish an already verified shutdown after restart.')
        shutdown_queue_action = dm.addAction('Shut Down Interrupted Queue…', self.shutdown_interrupted_queue)
        shutdown_queue_action.setToolTip('Confirm the specimen is secured and the rod is empty before verifying vacuum OFF.')
        dm.addSeparator()
        af_sub = dm.addMenu("AF &Demagnetizer")
        af_sub.addAction("Set Up AF Sequence", self._launch_af)
        self._af_demo_action = af_sub.addAction(
            "Run SIMULATED AF Example", self._launch_af_demo
        )
        self._af_queue_demo_action = af_sub.addAction(
            "Run SIMULATED AF Queue Example", self._launch_af_queue_demo
        )
        for action in (self._af_demo_action, self._af_queue_demo_action):
            action.setEnabled(bool(self.config.general.nocomm))
            action.setToolTip(
                "Available only in No-Communication mode; never runs live hardware."
            )
        af_sub.addAction("AF Tuner / ClipTest", self._launch_af_tuner)
        af_sub.addAction("AF Field Calibration", self._launch_af_tuner)
        af_sub.addAction("Clean Coils…", self._launch_clean_coils)
        irm_sub = dm.addMenu("&IRM / ARM")
        irm_sub.addAction("IRM / ARM Window",       self._launch_irm)
        irm_sub.addAction("IRM Field Calibration", self._launch_irm)
        irm_sub.addAction("IRM Voltage Calibration", self._launch_irm_voltage_calibration)
        dm.addAction("Thermal Routine Planning", self._launch_thermal_routine_planning)
        dm.addAction("908A &Gaussmeter", self._launch_gaussmeter)
        dm.addAction("Transverse Probe Scan", self._launch_transverse_scan)
        dm.addAction("AF Field Calibration…", self._launch_af_field_calibration)
        dm.addAction("Transverse Probe Scan with Typed Readings…",
                     lambda: self._launch_transverse_scan(manual=True, zero=True))
        dm.addAction("Transverse Probe Scan and Encoder Zero…",
                     lambda: self._launch_transverse_scan(zero=True))
        dm.addAction("Read Configured DAQ Channel…", self._read_configured_daq)
        dm.addAction("Susceptibility &Bridge", self._launch_susceptibility_bridge)
        dm.addSeparator()
        dm.addAction("&VRM Data Collection", self._launch_vrm)
        dm.addAction("Calibrate &Rod", self._launch_calibrate_rod)
        dm.addAction("U-channel Scan", self._launch_uchannel_scan)
        dm.insertAction(self._squid_comm_action, dm.addAction("SQUID &Height Survey…", self._launch_squid_height_survey))

        hm = mb.addMenu("&Help")
        self._help_field = MenuSearchField(hm, self._open_help_search)
        hm.addAction(self._help_field)
        self._help_search_action = hm.addAction("&Search RAPID…", self._open_help_search)
        self._help_search_action.setShortcuts([QtGui.QKeySequence("F1"), QtGui.QKeySequence("Ctrl+K")])
        hm.addSeparator()
        hm.addAction("Open &Error Log Folder", self._open_error_log_folder)
        hm.addAction("&Quick Start", self._launch_startup_guide)
        hm.addAction("Where did this &VB6 control go?", self._launch_transition_help)
        hm.addAction("&About RAPID", self._launch_about)

    # ── Navigation ────────────────────────────────────────────────────────────
    def _nav_select(self, index: int) -> None:
        """Open or focus the panel's tile (jumping to its workspace)."""
        self._stack.setCurrentIndex(index)
        if 0 <= index < len(self._nav_btns):
            self._nav_btns[index].setChecked(True)

    def _apply_default_tiling(self) -> None:
        screen = self.screen() or QtWidgets.QApplication.primaryScreen()
        if screen is not None:
            window = _clamp_main_window_size(screen.availableGeometry(), _DEFAULT_WINDOW_SIZE)[0]
        else:
            window = _DEFAULT_WINDOW_SIZE[0]
        window = max(window, self.width() if self.isVisible() else 0)
        sidebar = getattr(self, "_sidebar_default_width", _DEFAULT_SIDEBAR_WIDTH)
        layout, focus = _default_tiling(window - sidebar - 40)
        self._stack.set_layout(layout, focus=focus)

    def _sync_nav_from_canvas(self, index: int) -> None:
        """Keep the sidebar highlight on the focused tile's panel."""
        if not hasattr(self, "_btn_group"):
            return
        if 0 <= index < len(self._nav_btns):
            self._nav_btns[index].setChecked(True)
            return
        self._btn_group.setExclusive(False)
        for button in self._nav_btns:
            button.setChecked(False)
        self._btn_group.setExclusive(True)

    def _tile_tools_enabled(self) -> bool:
        settings = getattr(self, "_settings", None)
        if settings is None:
            return True
        value = settings.value(_QSETTINGS_TILE_TOOLS, True)
        return value not in (False, "false", "0", 0)

    def _present_tool(self, dialog: QtWidgets.QWidget, key: str, title: str, *, icon: str = "") -> None:
        """Show a non-modal tool window as a tile (Omarchy-style) or float it."""
        canvas = self._stack
        if self._tile_tools_enabled() and not canvas.classic:
            if canvas.spec(key) is not None and canvas.spec(key).widget is dialog:
                canvas.open(key)
                return
            canvas.dock_window(dialog, key, title, icon=icon)
            return
        if not dialog.isWindow():
            dialog.setParent(self, QtCore.Qt.WindowType.Dialog)
        dialog.show()
        dialog.raise_()

    # ── Clock ─────────────────────────────────────────────────────────────────
    def _tick_clock(self) -> None:
        self._sb_time.setText(
            QtCore.QDateTime.currentDateTime().toString("hh:mm:ss AP")
        )

    def _wire_af_history_warnings(self) -> None:
        for backend in (self._af_demag_backend, getattr(self._measurement_backend, "_af_demag", None)):
            if isinstance(backend, AfDemagBackendAdapter):
                backend.history_warning = self.af_history_warning.emit
                backend.commissioning = self._af_commissioning

    @QtCore.Slot(str)
    def _show_af_commissioning(self, message):
        previous = self._sb_af_commissioning.text()
        self._sb_af_commissioning.setText(f"{previous}\n{message}" if previous else message)
        self._sb_af_commissioning.show()

    def _confirm_af_commissioning(self, message):
        buttons = QtWidgets.QMessageBox.StandardButton
        return QtWidgets.QMessageBox.question(
            self, "AF admission", message + "\n\nAcknowledge commissioning for this app session?",
            buttons.Yes | buttons.No, buttons.No,
        ) == buttons.Yes

    def admit_treatment_plan(self, labels):
        backend = self._measurement_backend
        if not isinstance(backend, QueueHardwareBackend):
            return True
        declined = False

        def confirm(message):
            nonlocal declined
            if not declined:
                declined = not self._confirm_af_commissioning(message)
            return not declined

        # The worker revalidates its eligible steps under the existing preflight.
        backend.validate_treatment_plan(tuple(labels), confirm_commissioning=confirm)
        return not declined

    def _admit_diagnostic_af(self, coil):
        cfg = self.config.af_demag
        self._af_demag_backend.admit_ramp_guard(coil, getattr(cfg, f"{coil}_frequency_hz"),
                                               self._confirm_af_commissioning)

    def _admit_autocal_ramps(self, plan, *, interactive):
        backend = self._af_demag_backend
        if not isinstance(backend, AfDemagBackendAdapter):
            raise ValueError("A connected ADwin AF adapter is required for live automated calibration.")
        confirm = self._confirm_af_commissioning if interactive else None
        for point in plan.points:
            request = (backend.calibrated_ramp_request(point.ramp) if plan.request.procedure_id.verifies
                       else point.ramp.request())
            backend.validate_ramp_guard(request, confirm=confirm)

    def _rebuild_diagnostic_backends(self, *, nocomm: bool) -> None:
        """Build the diagnostic backends, failing closed in hardware mode.

        A device that cannot be constructed becomes an explicit
        ``UnavailableBackend`` that reports the real error. It is never a
        simulator, so the diagnostics windows stay usable while queue and
        measurement preflight still block.
        """
        instrument_ports = self.config.instrument_serial_ports()
        self._refresh_queue_vacuum_note()
        del instrument_ports["vacuum"]
        self._vacuum_backend = build_backend_or_unavailable(
            "Vacuum", build_vacuum_backend, self.config.vacuum, nocomm=nocomm,
            instrument_ports=instrument_ports,
        )
        self._irm_arm_backend = build_backend_or_unavailable(
            "IRM/ARM", build_irm_arm_backend, self.config.irm_arm, nocomm=nocomm
        )
        self._af_demag_backend = build_backend_or_unavailable(
            "AF demagnetizer", build_af_demag_backend, self.config.af_demag, nocomm=nocomm
        )
        service = getattr(self, "_autocal", None)
        if service is not None:
            service.revoke_challenges()
            setter = getattr(type(self._af_demag_backend), "set_af_admission", None)
            if setter is not None:
                setter(self._af_demag_backend, service.af_admission_reason)
        self._squid_backend = build_backend_or_unavailable(
            "SQUID", build_squid_backend, self.config.squid, nocomm=nocomm
        )
        previous_susceptibility = getattr(self, "_susceptibility_backend", None)
        if previous_susceptibility is not None:
            disconnect = getattr(previous_susceptibility, "disconnect", None)
            if callable(disconnect):
                try:
                    disconnect()
                except Exception:
                    pass
        self._susceptibility_backend = build_backend_or_unavailable(
            "Susceptibility bridge",
            build_susceptibility_backend,
            self.config.susceptibility,
            nocomm=nocomm,
        )
        self._dc_motor_backend = build_backend_or_unavailable(
            "DC motors",
            build_dcmotor_backend,
            config=self.config,
            port=(self.config.changer.port or "COM3").strip(),
            baud=int(self.config.changer.baud or 9600),
            nocomm=nocomm,
        )

    # ── No-Comm toggle ────────────────────────────────────────────────────────
    def _operating_mode_change_blocker(self, on, *, restored=None):
        service = getattr(self, "_autocal", None)
        if service is not None:
            reason = service.apply_intent_reason(restored) or service.recovery_admission_reason()
            if reason:
                return reason
            reason = self._autocal_owner_blocker(Operation.NONE, None)
            if reason:
                return reason
        idle_read = getattr(self, '_idle_squid_thread', None)
        if idle_read is not None and idle_read.is_alive():
            return 'Wait for the current idle SQUID reading before changing settings.'
        if getattr(self, "_idle_squid_connection", None) is not None:
            return 'Wait for RAPID to release the idle SQUID connection before changing settings.'
        if self._shutdown_cleanup_requested or self._has_active_automation() or self._owned_dialog_leases or self._external_process_leases:
            return 'Close hardware diagnostics and finish active work before changing operator or operating mode.'
        pending = describe_pending("rapid_main")
        if pending.kind in {"unreadable", "busy", "live"}:
            return pending.message
        if pending.state and (on or restored is not None):
            reason = pending_recovery_message(state=pending.state)
            return reason + (" Recover it before switching to No-Comm." if on else " Recover it before replacing settings.")
        return ''

    def _on_nocomm_toggled(self, on: bool) -> None:
        with self._autocal.ownership_gate():
            reason = self._operating_mode_change_blocker(on)
            if not reason and getattr(self, "_session_fields", None):
                # Never discard live handles and then try to reopen them in No-Comm.
                try:
                    self._session_fields.verify_off()
                except Exception as exc:
                    reason = f"Outputs NOT verified off. {exc}"
            if reason:
                self._nocomm_btn.blockSignals(True)
                self._nocomm_btn.setChecked(bool(self.config.general.nocomm))
                self._nocomm_btn.blockSignals(False)
                self.set_status(reason)
                return
            self.config.general.nocomm = bool(on)
            self._stop_companion_sharing()
            self.config.save()
            self._publish_autocal_snapshot()
            self._sync_twin_geometry(reset=True, bind=False)
            self._rebuild_diagnostic_backends(nocomm=bool(on))
            self._measurement_backend = build_measurement_backend(
                self.config,
                susceptibility_backend=self._susceptibility_backend,
            )
            self._bind_measurement_af_admission()
            self._wire_af_history_warnings()
            self._autocal.refresh_station_state()
            monitor = getattr(self, "_instrument_monitor", None)
            if monitor is not None:
                if monitor.recording is not None:
                    monitor.recording.stop()
                monitor.reset(self.config.calibration)
            self._bind_twin_feeds()
        self.set_flow_state(self._workflow_state)
        self._update_operating_mode_display()
        if hasattr(self, "_dashboard"):
            self._refresh_dashboard_diagnostics()

    def _update_operating_mode_display(self):
        on = bool(self.config.general.nocomm)
        mode = "No-Comm simulation" if on else "hardware"
        self.set_status(f"Operating mode changed to {mode}.")
        self._usb234_test_action.setEnabled(not on)
        self._sample_queue.refresh_mode()
        for name in ("_af_demo_action", "_af_queue_demo_action"):
            action = getattr(self, name, None)
            if action is not None:
                action.setEnabled(bool(on))

    def _observe_idle_squid(self):
        if (install_in_progress(self) or getattr(self, "_startup_safety_running", False)
                or self._shutdown_cleanup_requested or self._has_active_automation() or self._owned_dialog_leases):
            return
        if self._idle_squid_thread is not None and self._idle_squid_thread.is_alive():
            return
        monitor = self._instrument_monitor
        feed = getattr(self, "_twin_feeds", {}).get(("app", Source.IDLE))
        pending = self._idle_squid_connection
        if pending is not None:
            self._release_idle_squid(*pending)
            return
        if self.config.general.nocomm:
            if getattr(self._squid_backend, "simulated", False) is True:
                moment = self._squid_backend.read_squid()
                monitor.simulated_reading("Idle SQUID", moment)
                if feed is not None:
                    feed.emit("idle_xyz", lambda stamp: SquidReading(stamp, role="Idle SQUID",
                              moment_emu=tuple(moment)), kind=ValueKind.OBSERVED)
            return
        if not self._instrument_panel.idle_watch.isChecked():
            return
        try:
            lease = self.acquire_device("squid", "idle_squid_readout", allow_reentrant=False)
        except DeviceOwnershipError:
            return
        from threading import Thread
        squid, calibration = self.config.squid, self.config.calibration

        def sample():
            backend = None
            try:
                backend = build_squid_backend(squid)
                backend.connect_for_acquisition()
                client = backend.raw_client
                client.latch("A")
                if feed is not None:
                    feed.emit("latch", lambda stamp: SquidEvent(stamp, SquidEventKind.LATCH, latch_id="A"),
                              kind=ValueKind.OBSERVED)
                axes = tuple(client.read_axis(axis) for axis in "XYZ")
                gains = (calibration.cal_x, calibration.cal_y, calibration.cal_z)
                moment = tuple(axis.raw_value * gain * calibration.range_factor for axis, gain in zip(axes, gains))
                monitor.publish("Idle SQUID", simulated=False, volts=tuple(axis.dvm for axis in axes),
                                moment=moment if all(gains) and calibration.range_factor > 0 else None)
                if feed is not None:
                    feed.emit("idle_xyz", lambda stamp: SquidReading(
                        stamp, role="Idle SQUID", latch_id="A", dvm_v=tuple(axis.dvm for axis in axes),
                        raw_xyz=tuple(axis.raw_value for axis in axes),
                        moment_emu=moment if all(gains) and calibration.range_factor > 0 else None,
                    ), kind=ValueKind.OBSERVED)
                monitor.idle_error = ""
            except Exception as exc:
                monitor.idle_error = f"Idle SQUID unavailable · {exc}"
            finally:
                self._release_idle_squid(backend, lease)

        self._idle_squid_thread = Thread(target=sample, name="rapid-idle-squid", daemon=True)
        self._idle_squid_thread.start()

    def _release_idle_squid(self, backend, lease):
        try:
            if backend is not None:
                backend.disconnect()
        except Exception as exc:
            self._instrument_monitor.idle_error = f"SQUID connection could not close · {exc}"
            self._idle_squid_connection = (backend, lease)
            return False
        self._idle_squid_connection = None
        lease.release()
        return True

    # ── Diagnostic launchers ───────────────────────────────────────────────────
    def _launch_dc_motors(self) -> None:
        self._run_owned_dialog(
            "changer",
            "dc_motors_panel",
            lambda owner: DCMotorDialog(
                owner,
                backend=self._dc_motor_backend,
                port=(self.config.changer.port or "COM3").strip(),
                baud=int(self.config.changer.baud or 9600),
                recovery_only=bool(self._calibration_admission_reason()),
            ),
            modal=False,
        )

        if "changer" not in self._owned_dialogs:
            return      # refused, or still waiting for a stopped run to let go
        # Ensure all configured port settings are visible if user asks to open again.
        if self.config.changer.port:
            self.set_status(f"DC Motor dialog opened for {self.config.changer.port}.")
        else:
            self.set_status("DC Motor dialog opened.")

    def _launch_tray_survey(self) -> None:
        if self._has_active_automation():
            self.set_status("Wait for the active run to finish before surveying the tray.")
            return
        self._run_owned_dialog(
            "changer",
            "tray_survey_panel",
            lambda owner: TraySurveyDialog(owner, backend=self._dc_motor_backend, config=self.config,
                                           blocked=self._calibration_admission_reason()),
            modal=False,
        )

    def _launch_xy_alignment(self) -> None:
        if self._has_active_automation():
            self.set_status("Wait for the active run to finish before aligning the tray.")
            return
        if not self.config.general.nocomm and getattr(self, "_signed_in_operator", None) != self.config.general.operator:
            self.set_status("Sign in before aligning the tray.")
            return
        self._run_owned_dialog(
            "changer",
            "xy_alignment_panel",
            lambda owner: XYAlignmentDialog(owner, backend=self._dc_motor_backend, config=self.config,
                                            blocked=self._calibration_admission_reason(),
                                            busy=self._has_active_automation, webcam=self._launch_webcam,
                                            presenter=self._instrument_panel.presenter),
            modal=False,
        )

    @staticmethod
    def _af_demo_labels() -> list[str]:
        """Canonical AF demo sequence labels."""
        return ["NRM", "AF25", "AF50", "AF100", "AF200", "AF400", "AF800", "SUSC"]

    def _launch_af(self) -> None:
        self._prepare_af_workflow(auto_start=False)

    def _launch_af_demo(self) -> None:
        """Run the AF demo sequence directly from the diagnostics launcher."""
        self._prepare_af_workflow(auto_start=True)

    def _launch_af_queue_demo(self) -> None:
        """Run the AF demo sequence as a queue sample for automated handling."""
        self._prepare_af_workflow(auto_start=True, queue_mode=True)

    def _build_af_demo_queue_samples(
        self, *, sample_name: str = "SIMULATED_AF_EXAMPLE"
    ) -> list[QueueSample]:
        """Build a single synthetic queue sample for AF demo automation."""
        return [
            QueueSample(
                sample_name=sample_name,
                file_id="SIMULATED_AF_EXAMPLE",
                hole=1,
                do_up=True,
                do_both=False,
                measurement_step_count=max(1, len(self._af_demo_labels())),
            )
        ]

    def _prepare_af_workflow(self, *, auto_start: bool, queue_mode: bool = False) -> bool:
        """Load AF sequence defaults and optionally auto-start the run."""
        if auto_start and not bool(getattr(self.config.general, "nocomm", False)):
            message = (
                "The simulated AF example is disabled in hardware mode. "
                "Use Set Up AF Sequence with an operator-selected specimen, or "
                "explicitly enable No-Communication mode for a simulation."
            )
            self.set_status(message)
            QtWidgets.QMessageBox.warning(self, "Simulated AF Example", message)
            return False

        self.load_sequence_labels(self._af_demo_labels())
        sample_name = "SIMULATED_AF_EXAMPLE" if auto_start else self._current_sample
        if auto_start:
            self.set_current_sample(sample_name)
        if sample_name and sample_name != "UNKNOWN" and hasattr(
            self._measurement, "set_specimen_context"
        ):
            self._measurement.set_specimen_context(
                sample=sample_name,
                depth="—",
                treatment=(
                    "SIMULATED AF example — not hardware evidence"
                    if auto_start
                    else "AF workflow"
                ),
            )
        if queue_mode:
            self.set_status("SIMULATED AF example loaded into queue workflow.")
            self._nav_select(1)
            if hasattr(self._measurement, "start_measurement_for_sample"):
                # Measurement panel context is prepared so the queued run uses AF labels
                # without requiring user intervention.
                self.set_status("SIMULATED AF example queue started.")
            samples = self._build_af_demo_queue_samples()
            options = QueueOptions(
                ascending=True,
                load_return=True,
                do_return=True,
                repeat_holder=True,
                samples_between_holder=8,
                use_xy_table=not bool(getattr(self.config.general, "nocomm", False)),
            )
            if self.request_queue_run(samples, options):
                return True
            self.set_status("Unable to start simulated AF example queue. Check readiness.")
            return False

        if auto_start:
            self.set_status("SIMULATED AF example loaded in Live Measurement.")
        elif sample_name and sample_name != "UNKNOWN":
            self.set_status(f"AF sequence loaded for {sample_name}; review before starting.")
        else:
            self.set_status("AF sequence loaded. Select a real sample before starting.")
        self._nav_select(3)
        if not auto_start:
            return True

        started = bool(
            hasattr(self._measurement, "start_measurement_for_sample")
            and self._measurement.start_measurement_for_sample(sample_name)
        )
        if not started:
            self.set_status(
                "Unable to auto-start simulated AF example. Manual controls remain available."
            )
            return False

        self.set_status(
            "SIMULATED AF example started — not hardware evidence. "
            "Use Pause/Resume and Halt in Live Measurement to control."
        )
        return True

    @staticmethod
    def _can_recover_manual_treatment(backend):
        durable_family = getattr(backend, '_durable_fault_family', lambda: '')()
        if durable_family:
            return durable_family in {'af', 'arm', 'pulse', 'rrm'}
        return any(getattr(backend, name, False) is True for name in (
            'has_unresolved_pulse_fault', 'has_unresolved_rotation_fault'))

    def _launch_irm(self, *, recovery_only=False) -> None:
        leases = []
        dialog = None
        try:
            leases.append(self.acquire_devices(("measurement", "changer", "af_demag", "irm"),
                                               "irm_panel", allow_reentrant=False))
            from .manual_treatment import ManualArmTreatment
            manual_arm = None
            if not self.config.general.nocomm:
                manual_arm = ManualArmTreatment(self._measurement_backend, Path(self.config.general.data_dir) / "manual_treatments")
            dialog = IrmArmDialog(self, backend=manual_arm or self._irm_arm_backend, manual_arm=manual_arm,
                                  verify_close=self._session_fields.verify_off if self._session_fields else None,
                                  admit_treatments=self.admit_treatment_plan,
                                  recovery_only=recovery_only or MainWindow._can_recover_manual_treatment(self._measurement_backend))
            dialog.setWindowIcon(self.windowIcon())
            dialog.shutdown_blocked.connect(
                lambda reason: self._diagnostic_shutdown_blocked(reason) if self._shutdown_cleanup_requested else None
            )
            self._owned_dialogs["irm"] = dialog
            self._owned_dialog_leases["irm"] = leases[0]
            exec_with_closeout(dialog, modal=True)
        except (DeviceOwnershipError, RuntimeError) as exc:
            QtWidgets.QMessageBox.warning(self, "IRM / ARM Control", str(exc))
        finally:
            if dialog is not None:
                self._owned_dialogs.pop("irm", None)
                self._owned_dialog_leases.pop("irm", None)
                self._shutdown_requested_dialogs.discard("irm")
                dialog.deleteLater()
            for lease in reversed(leases):
                lease.release()

    def _launch_af_tuner(self) -> None:
        self._launch_external_tool(
            target_path="af_tuner/main.py",
            module="af_tuner",
            app_name="AF Tuner / ClipTest",
        )

    def _launch_vacuum(self) -> None:
        self._run_owned_dialog(
            "vacuum",
            "vacuum_panel",
            lambda owner: VacuumDialog(owner, backend=self._vacuum_backend,
                                       recovery_only=bool(self._calibration_admission_reason())),
            modal=False,
        )

    def _launch_usb234_test(self) -> None:
        from rapidpy_common.mcc_daq import MccError
        from usb234_output_test.app import TITLE, show_output_test

        if self.config.general.nocomm:
            self.set_status("USB-234 Output Test requires Hardware mode.")
            return
        if self._has_active_automation():
            self.set_status("Finish active RAPID operations before opening USB-234 Output Test.")
            return

        lease = None
        try:
            lease = self.acquire_devices(
                ("measurement", "vacuum", "af_demag", "irm"),
                "usb234_output_test",
                allow_reentrant=False,
            )
            show_output_test(self)
        except (DeviceOwnershipError, MccError) as exc:
            QtWidgets.QMessageBox.warning(self, TITLE, str(exc))
        finally:
            if lease is not None:
                lease.release()

    def _launch_squid(self) -> None:
        self._run_owned_dialog(
            "squid",
            "squid_panel",
            lambda owner: SquidCommDialog(
                owner, backend=self._squid_backend,
                owns_device=lambda: self._ownership.owner_of("squid") == "squid_panel"),
        )

    def _launch_gaussmeter(self) -> None:
        try:
            lease = self.acquire_device("gaussmeter", "gaussmeter_process", allow_reentrant=False)
        except DeviceOwnershipError as exc:
            self.set_status(str(exc))
            return
        process = None
        try:
            process = self._launch_external_tool(
                target_path="gaussmeter_control/main.py",
                module="gaussmeter_control",
                app_name="908A Gaussmeter",
            )
        finally:
            if process is None:
                lease.release()
        if process is not None:
            self._hold_external_process_leases(process, [lease], "908A Gaussmeter closed.")

    def _launch_transverse_scan(self, *, manual=False, zero=False) -> None:
        from .panels.transverse_scan import TransverseScanDialog
        from .transverse_scan import HELPER, NativeTransverseScan, SimulatedTransverseScan

        def create(parent):
            simulated = self.config.general.nocomm is True
            if simulated:
                station = SimulatedTransverseScan()
            else:
                if self.config.general.nocomm is not False:
                    raise ValueError("Select an explicit operating mode.")
                station = NativeTransverseScan(self.config, self._dc_motor_backend, self._af_demag_backend)

            def acquire(*, recovery):
                if self._shutdown_cleanup_requested or self._has_active_automation():
                    raise DeviceOwnershipError("Wait for the active workflow or shutdown to finish.")
                if simulated:
                    return None
                if not str(self.config.general.operator or "").strip():
                    raise ValueError("Sign in before using the live transverse probe station.")
                resources = ("measurement", "changer", "af_demag", "gaussmeter")
                if recovery and station.pending_recovery():
                    return self._ownership.acquire_many(resources, HELPER, allow_reentrant=False)
                return self.acquire_devices(resources, HELPER, allow_reentrant=False)

            if (manual or zero) and not simulated:
                from .dialogs.transverse_legacy import LegacyTransverseScanDialog
                return LegacyTransverseScanDialog(parent, station, acquire, manual=manual, zero=zero,
                                                  admit_firing=self._admit_diagnostic_af)
            return TransverseScanDialog(parent, station, acquire, simulated=simulated,
                                        admit_firing=None if simulated else self._admit_diagnostic_af)

        self._run_owned_dialog("transverse_probe", HELPER, create, modal=False)

    def _read_configured_daq(self) -> None:
        from pathlib import Path
        from rapidpy_common.mcc_daq import MccDaq
        from .daq_diagnostics import DaqDiagnostics, read_daq_channels

        source = self.config.motor_station.calibration_source
        if self.config.general.nocomm or not source:
            self.set_status("Import the station INI and connect in hardware mode to read configured DAQ channels.")
            return
        lease = None
        try:
            channels = read_daq_channels(Path(source))
            key, selected = QtWidgets.QInputDialog.getItem(
                self, "DAQ Diagnostics", "Configured channel", sorted(channels), 0, False)
            if not selected:
                return
            resources = ("measurement", "changer", "vacuum", "af_demag", "irm")
            owner = "daq_diagnostics"
            lease = self.acquire_devices(resources, owner, allow_reentrant=False)
            service = DaqDiagnostics(channels, mcc_factory=MccDaq,
                                     adwin=getattr(self._af_demag_backend, "_controller", None),
                                     owns_station=lambda: all(self._ownership.owner_of(item) == owner
                                                              for item in resources))
            value = service.read(key)
            status = f"{key} = {value:g}"
            if service.relay_readback is not None:
                engaged = service.relay_readback["logical_mask"] & (1 << channels[key].channel)
                status += f" (physical level, logical {'ON' if engaged else 'OFF'})"
            self.set_status(status)
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, "DAQ Diagnostics", str(exc))
        finally:
            if lease is not None:
                lease.release()

    def _launch_clean_coils(self, *, expected=None) -> None:
        from .af_clean_coils import CleanCoilsService
        from .diagnostic_services import AfDemagBackendAdapter
        from .panels.transverse_scan import _ScanThread

        if self._startup_safety_running or self._shutdown_cleanup_requested:
            self.set_status("Wait for RAPID to finish checking the instrument.")
            return
        backend = self._af_demag_backend
        operator = self.config.general.operator
        if not isinstance(backend, AfDemagBackendAdapter) or not operator.strip():
            self.set_status("Clean Coils requires a signed-in operator and the live ADwin station.")
            return
        service = CleanCoilsService(backend)
        lease = None
        try:
            pending = self._pending_hardware_status()
            recovery = service.pending_recovery()
            if expected is not None and (not recovery or pending.state is None
                                         or pending.state["token"] != expected["token"]):
                self.set_status("The Clean Coils operation changed. Check the safety message again.")
                return
            if pending.kind != "none" and not recovery:
                raise RuntimeError(pending_recovery_message(state=pending.state) if pending.state else pending.message)
            label = "Verify Clean Coils Outputs Off" if recovery else "Clean Coils"
            message = ("Recover the original ADwin and cooler outputs?"
                       if recovery else "Confirm the coils are clear and ready for axial and transverse maximum-field ramps.")
            if QtWidgets.QMessageBox.question(self, label, message) != QtWidgets.QMessageBox.StandardButton.Yes:
                return
            if not recovery:
                for coil in ("axial", "transverse"):
                    self._admit_diagnostic_af(coil)
            resources = ("measurement", "changer", "af_demag", "vacuum", "irm")
            acquire = self._ownership.acquire_many if recovery else self.acquire_devices
            lease = acquire(resources, "clean_coils", allow_reentrant=False)
            operation = (lambda **options: service.recover(expected=pending.state, **options)) if recovery else (
                lambda **options: service.run(operator=operator, **options))
            dialog = QtWidgets.QProgressDialog(label, "Stop", 0, 0, self)
            dialog.setWindowModality(QtCore.Qt.WindowModality.ApplicationModal)
            dialog.setMinimumDuration(0)
            if recovery:
                dialog.setCancelButton(None)
            worker = _ScanThread(operation, dialog)
            self._clean_coils_worker = worker
            loop = QtCore.QEventLoop(dialog)
            dialog.canceled.connect(worker.cancel.set)
            worker.progress.connect(dialog.setLabelText)
            worker.finished.connect(loop.quit)
            dialog.show()
            worker.start()
            loop.exec()
            worker.wait()
            dialog.close()
            if worker.error:
                raise RuntimeError(worker.error)
            self.set_status(f"{label} complete. Outputs verified off.")
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, "Clean Coils", str(exc))
        finally:
            self._clean_coils_worker = None
            if lease is not None:
                lease.release()

    def _launch_af_field_calibration(self) -> None:
        self._autocal.refresh_station_state()
        self._nav_select(5)
        self._calibration_panel.open_automated_calibration()

    def _launch_vrm(self) -> None:
        reason = vrm_launch_block_reason(
            active_automation=self._has_active_automation(),
            measurement_owner=self._ownership.owner_of("measurement"),
            squid_owner=self._ownership.owner_of("squid"),
        )
        if reason:
            self.set_status(reason)
            QtWidgets.QMessageBox.warning(self, "VRM launcher", reason)
            return

        owner = "vrm_logger_process"
        leases: list[object] = []
        try:
            leases.append(self.acquire_device("measurement", owner, allow_reentrant=False))
            leases.append(self.acquire_device("squid", owner, allow_reentrant=False))
        except DeviceOwnershipError as exc:
            for lease in reversed(leases):
                lease.release()
            QtWidgets.QMessageBox.warning(self, "VRM launcher", str(exc))
            return

        try:
            self._release_squid_connections_for_vrm()
        except Exception as exc:
            for lease in reversed(leases):
                lease.release()
            message = f"VRM cannot claim the SQUID serial port: {exc}"
            self.set_status(message)
            QtWidgets.QMessageBox.warning(self, "VRM launcher", message)
            return

        sample_id = self._current_sample if self._current_sample != "UNKNOWN" else ""
        data_dir = Path(self.config.general.data_dir) if self.config.general.data_dir else None
        intended_output_dir = data_dir / sample_id if data_dir and sample_id else data_dir
        context = build_vrm_launch_context(
            active_automation=False,
            nocomm=bool(getattr(self.config.general, "nocomm", False)),
            sample_id=sample_id,
            operator=self.config.general.operator,
            intended_output_dir=intended_output_dir,
            software_version=software_version(),
            config_hash=config_fingerprint(self.config),
        )
        try:
            context_path = write_vrm_launch_context(context=context)
        except OSError as exc:
            for lease in reversed(leases):
                lease.release()
            QtWidgets.QMessageBox.warning(
                self,
                "VRM launcher",
                f"Unable to prepare VRM run context: {exc}",
            )
            return
        process = self._launch_external_tool(
            target_path="vrm_logger/main.py",
            module="vrm_logger",
            app_name="VRM Logger",
            env={VRM_CONTEXT_ENV: str(context_path)},
        )
        if process is None:
            for lease in reversed(leases):
                lease.release()
            return
        self._hold_external_process_leases(process, leases)

    def _release_squid_connections_for_vrm(self) -> None:
        """Close retained main-app SQUID clients before handing off the port."""

        backends = (
            ("measurement backend", self._measurement_backend),
            ("diagnostic backend", self._squid_backend),
        )
        seen: set[int] = set()
        for label, backend in backends:
            if backend is None or id(backend) in seen:
                continue
            seen.add(id(backend))
            release = getattr(backend, "release_squid_for_external_tool", None)
            if callable(release):
                release()
                continue
            connected_provider = getattr(backend, "is_connected", None)
            connected = bool(connected_provider()) if callable(connected_provider) else False
            if not connected:
                continue
            disconnect = getattr(backend, "disconnect", None)
            if not callable(disconnect):
                raise RuntimeError(f"{label} is connected and has no disconnect operation")
            disconnect()
            if callable(connected_provider) and bool(connected_provider()):
                raise RuntimeError(f"{label} remained connected after disconnect")

    def _hold_external_process_leases(
        self, process: object, leases: list[object],
        finished_message: str = "VRM Logger closed; measurement and SQUID ownership released.",
    ) -> None:
        """Keep shared resources reserved until a launched helper exits."""

        key = id(process)
        timer = QtCore.QTimer(self)
        timer.setInterval(500)

        def release_if_finished() -> None:
            poll = getattr(process, "poll", None)
            if not callable(poll) or poll() is None:
                return
            timer.stop()
            for lease in reversed(leases):
                lease.release()
            self._external_process_leases.pop(key, None)
            self.set_status(finished_message)

        timer.timeout.connect(release_if_finished)
        self._external_process_leases[key] = (process, leases, timer)
        timer.start()

    def _launch_susceptibility_bridge(self) -> None:
        self._run_owned_dialog(
            "susceptibility",
            "susceptibility_panel",
            lambda owner: SusceptibilityDialog(
                owner, backend=self._susceptibility_backend
            ),
        )

    def _launch_calibrate_rod(self) -> None:
        self._nav_select(5)
        self._calibration_panel.set_procedure("susceptibility_rod")
        self.set_status("Opened Susceptibility Rod Scan in Calibration Center.")

    def _height_survey_root(self) -> Path:
        root = Path(self.config.general.data_dir or Path.home() / 'RAPID_data').expanduser()
        return root / 'SIMULATED' if self.config.general.nocomm is True else root

    def _apply_squid_center(self, source: dict, folder: Path | None) -> bool:
        """Save a height survey's center as MeasPos, after the operator confirms the change."""
        title = 'Apply the SQUID center'
        new, old = source['counts'], self.config.motion.meas_pos

        def refused() -> str:
            motion = self.config.motion
            if self.config.general.nocomm is True:
                return 'Practice results are not saved to Settings. Turn No-Comm off first.'
            if folder is None or 'SIMULATED' in (part.upper() for part in folder.parts):
                return 'Choose a survey from the instrument.'
            if source['counts_per_cm'] != self.config.motor_station.lift_counts_per_cm:
                return 'The lift scale in Settings has changed since this survey. Run the survey again.'
            limit = self.config.motor_station.lift_min_counts
            if not motion.zero_pos < 0 or not new < motion.zero_pos or (limit and new <= limit):
                return 'This height is outside the range RAPID can measure at.'
            return self._operating_mode_change_blocker(False)

        reason = refused()
        if reason:
            QtWidgets.QMessageBox.warning(self, title, reason)
            return False
        mm = (new - old) / (source['counts_per_cm'] / 10)
        how = 'the fitted center' if source['method'] == 'fit' else 'a center chosen by hand'
        buttons = QtWidgets.QMessageBox.StandardButton
        answer = QtWidgets.QMessageBox.question(
            self, title,
            f'MeasPos {old:,d} → {new:,d} counts, {abs(mm):.1f} mm {"higher" if mm > 0 else "lower"}.\n'
            f'This is {how} from {source["survey"]}.\n\n'
            'Every sample will be measured at the new height. The SQUID calibration was made at the old one, '
            'so check it with your standard before measuring samples.\n\nSave it to Settings?',
            buttons.Yes | buttons.No, buttons.No)
        if answer != buttons.Yes:
            return False
        reason = refused()
        if reason or self.config.motion.meas_pos != old:
            QtWidgets.QMessageBox.warning(self, title, reason or 'Settings changed meanwhile. Nothing was saved.')
            return False
        candidate = deepcopy(self.config)
        candidate.motion.meas_pos = new
        candidate.motion.meas_pos_source = {**source, 'previous_counts': old,
                                            'set_at': datetime.now(timezone.utc).isoformat(),
                                            'operator': self.config.general.operator.strip()}
        try:
            candidate.save()
        except OSError as exc:
            QtWidgets.QMessageBox.critical(self, title, f'Settings could not be saved. Nothing was changed.\n\n{exc}')
            return False
        self.config = candidate
        self._on_nocomm_toggled(False)      # rebuilds the motor and measurement parts with the new height
        self._settings_panel.show_lift_positions(candidate)
        self.log_event(f'MeasPos changed from {old} to {new} counts, {source["method"]}, {source["survey"]}.')
        self.set_status(f'MeasPos is now {new:,d} counts.')
        controller = getattr(getattr(self._dc_motor_backend, '_client', None), 'config', None)
        message = f'MeasPos is now {new:,d} counts. Check the SQUID calibration before measuring samples.'
        if getattr(controller, 'meas_pos', None) != new:
            message += '\n\nRestart RAPID Main before moving anything, so every motor routine uses it.'
        QtWidgets.QMessageBox.information(self, title, message)
        return True

    def _launch_squid_height_survey(self) -> None:
        self._nav_select(5)
        self._calibration_panel.set_procedure("squid_height")
        self.set_status("Opened SQUID Height Survey in Calibration Center.")

    def _launch_uchannel_scan(self) -> None:
        self._nav_select(5)
        self._calibration_panel.set_procedure("uchannel")
        self.set_status("Opened U-channel Scan in Calibration Center.")

    @QtCore.Slot(str)
    def _on_rod_scan_recovery_required(self, message):
        if self._shutdown_cleanup_requested:
            self._diagnostic_shutdown_blocked(message)
        else:
            self.set_status(message)

    def _prepare_rod_scan(self, request, folder):
        from functools import partial
        from .diagnostic_services import DCMotorBackendAdapter, SquidBackendAdapter, SusceptibilityBackendAdapter
        from .hardware_contracts import _build_motor_controller_config
        from .rod_calibration import RodScanJob, plan_rod_scan
        from .squid_rod_calibration import SquidRodRequest, SquidRodScanJob, coil_factors, plan_squid_rod
        from .calibration_archive import new_run_folder
        from .squid_height_survey import HeightSurveyJob, HeightSurveyRequest, plan_from_config, surveyed_cup_floor
        from .uchannel import UChannelJob, UChannelRequest, plan_uchannel, plan_uchannel_from_config

        if self._shutdown_cleanup_requested or self._has_active_automation():
            raise DeviceOwnershipError('Wait for the active workflow to finish before starting the scan.')
        config = self.config
        simulator = config.general.nocomm is True
        operator = str(config.general.operator or '').strip()
        if not simulator and not operator:
            raise ValueError('Sign in before running the live scan.')
        counts_per_cm = config.motor_station.lift_counts_per_cm or (961 if simulator else 0)
        meas_pos = config.motion.meas_pos or (-97500 if simulator else 0)
        is_squid = isinstance(request, SquidRodRequest)
        is_channel = isinstance(request, UChannelRequest)
        is_height = isinstance(request, HeightSurveyRequest)
        if is_height:
            data_root = Path(config.general.data_dir or Path.home() / 'RAPID_data').expanduser()
            floor = None if simulator else surveyed_cup_floor(data_root, request.tray_slot)
            plan = plan_from_config(request, config, cup_floor=floor, simulated=simulator)
            resource, sensor_class, sensor_settings = 'squid', SquidBackendAdapter, config.squid
            job_class, artifact_prefix = HeightSurveyJob, 'squid-height'
        elif is_channel:
            if simulator:
                plan = plan_uchannel(request, meas_pos=meas_pos, counts_per_cm=counts_per_cm,
                    carriage_limit=config.motor_station.lift_min_counts or -120000,
                    floor_limit=config.motor_station.lift_floor_counts or -148955,
                    axis_factors_emu=coil_factors(config.calibration), range_factor=config.calibration.range_factor,
                    settle_s=config.squid.settle_time)
            else:
                plan = plan_uchannel_from_config(request, config)
            resource, sensor_class, sensor_settings = 'squid', SquidBackendAdapter, config.squid
            job_class, artifact_prefix = UChannelJob, 'uchannel'
        elif is_squid:
            plan = plan_squid_rod(request, zero_pos=config.motion.zero_pos or (-50000 if simulator else 0),
                                  meas_pos=meas_pos, counts_per_cm=counts_per_cm,
                                  axis_factors_emu=coil_factors(config.calibration), settle_s=config.squid.settle_time)
            resource, sensor_class, sensor_settings = 'squid', SquidBackendAdapter, config.squid
            job_class, artifact_prefix = SquidRodScanJob, 'squid-rod'
        else:
            susceptibility = config.susceptibility
            plan = plan_rod_scan(request, coil=susceptibility.coil_position or (-22700 if simulator else 0),
                                 travel_limit=meas_pos, counts_per_cm=counts_per_cm,
                                 moment_factor_cgs=susceptibility.moment_factor_cgs)
            resource, sensor_class, sensor_settings = 'susceptibility', SusceptibilityBackendAdapter, susceptibility
            job_class, artifact_prefix = RodScanJob, 'susceptibility-rod'
        suffix = '' if is_channel else '.json'
        # The survey's folder comes first: nothing may fail between claiming the station and starting.
        path = (new_run_folder(data_root / 'SIMULATED' if simulator else data_root, 'squid_height',
                               datetime.now(timezone.utc)) / 'survey.json') if is_height else Path(folder).expanduser() / f'{artifact_prefix}-{uuid.uuid4().hex}{suffix}'
        fingerprint = config_fingerprint(config)
        scan = None
        lease = None
        if not simulator and not is_channel and request.tray_slot is not None:
            prepared = None
            try:
                prepared = self._prepare_tray_rod_scan(plan, config, fingerprint, operator)
            finally:
                if prepared is None and is_height:
                    path.parent.rmdir()
            if prepared is None:
                return None
            scan, lease = prepared
        elif not simulator:
            motors = self._dc_motor_backend
            sensor_attribute = f'_{resource}_backend'
            sensor = getattr(self, sensor_attribute)
            if (config.general.nocomm is not False or not isinstance(motors, DCMotorBackendAdapter)
                    or not isinstance(sensor, sensor_class)
                    or motors._client.config != _build_motor_controller_config(config)
                    or asdict(sensor._cfg) != asdict(sensor_settings)):
                raise ValueError(f'Restore the accepted live motor and {resource} settings.')
            if resource == 'squid' and config.squid.range_label != '1×':
                raise ValueError('Select the calibrated 1× SQUID range before running the scan.')
            if is_channel:
                turns = (' The assembly clears the full turn from 0° to 270° at lift top.'
                         if request.four_passes else '')
                title = 'Confirm mounted long-scan assembly'
                message = (f'{len(plan.positions)} positions per pass, from {plan.positions[0]:,d} to '
                           f'{plan.positions[-1]:,d} counts. Zero at {plan.zero_target:,d} counts.\n\n'
                           f'Confirm that {request.specimen} is securely mounted at lift top and at the 0° reference. '
                           f'The total extension is {request.assembly_extension_cm:g} cm and travel to '
                           f'{plan.positions[-1] - plan.readback_tolerance:,d} counts is clear. Field outputs are off.' + turns)
            else:
                deepest_travel = plan.meas_pos if is_squid else min(plan.positions)
                title = 'Confirm mounted calibration standard'
                message = (f'Confirm that {request.standard} is securely mounted, the lift is at top, '
                           f'the changer opening and travel to {deepest_travel:,d} counts are clear, and field outputs are off.')
            if QtWidgets.QMessageBox.question(self, title, message,
                    QtWidgets.QMessageBox.StandardButton.Yes | QtWidgets.QMessageBox.StandardButton.No,
                    QtWidgets.QMessageBox.StandardButton.No) != QtWidgets.QMessageBox.StandardButton.Yes:
                return None
            if (self._shutdown_cleanup_requested or self._has_active_automation()
                    or config_fingerprint(self.config) != fingerprint
                    or motors is not self._dc_motor_backend or sensor is not getattr(self, sensor_attribute)):
                raise DeviceOwnershipError('The station changed while confirming the mounted assembly.')
            if is_channel:
                scan = partial(motors.run_uchannel_scan, squid=sensor, config=deepcopy(config), operator=operator)
            elif is_squid:
                scan = partial(motors.run_squid_rod_scan, squid=sensor, config=deepcopy(config), operator=operator)
            else:
                scan = partial(motors.run_rod_scan, bridge=sensor, port=config.changer.port, operator=operator)

        job = job_class(plan, path, operator=operator or 'No-Comm', config_hash=fingerprint, scan=scan)
        if lease is None:
            lease = self.acquire_devices(('measurement', 'changer', resource, 'vacuum', 'af_demag'),
                                         'rod_calibration', allow_reentrant=False)
        return job, lease

    def _prepare_tray_rod_scan(self, plan, config, fingerprint, operator):
        from .queue_startup import QueueNativeStartup
        from .squid_height_survey import HeightSurveyPlan
        from .tray_rod import TrayRodReservation, TrayRodScan, validate_tray_standard

        if not self._uses_native_queue():
            raise ValueError('Automatic standard loading requires the accepted native queue station.')
        station = validate_tray_standard(config, plan)
        backend, vacuum = self._measurement_backend, self._vacuum_backend
        if config_fingerprint(backend._config) != fingerprint:
            raise ValueError('Restore the accepted measurement and station settings before loading the standard.')
        missing = []
        if (vacuum._cfg.mcc_outputs and not vacuum.pressure_telemetry_available and vacuum._cfg.warn_threshold > 0
                and not vacuum._cfg.output_only_approval()):
            missing.append('This station has no pressure gauge. In Settings → Vacuum, tick '
                           '“Allow queue runs with no pressure reading”, enter your name and save.')
        af = getattr(backend._af_demag, '_controller', None)
        if af is not None and getattr(backend, '_pulse_irm', None) is None:
            try:
                confirmed = af.board.current_relay_wiring().confirmed
            except ValueError as exc:
                missing.append(str(exc))
            else:
                if not confirmed:
                    missing.append('The AF relay wiring has not been confirmed on this PC. RAPID needs it to check that '
                                   'the AF coils are off before a sample moves. Turn the AF amplifier and any '
                                   'pulse supply off, open RapidPy ADwin Communications Tester from the Start menu, '
                                   'then use Relays → Relay Wiring Setup.')
        if missing:
            raise ValueError('\n\n'.join(missing))
        QueueNativeStartup.check_station(backend, vacuum)
        request = plan.request
        if isinstance(plan, HeightSurveyPlan):
            title, message = 'Survey the SQUID height', (
                f'RAPID will home the motors, pick up {request.standard} from cup {request.tray_slot} and lower it through '
                f'hole {station.nearest_empty(request.tray_slot)}.\n\n'
                f'Lowest point: {plan.deepest_target:,d} counts, with the middle of the sample {request.past_mm:g} mm past '
                f'the set measurement position ({plan.meas_pos:,d}). Its lower end reaches {plan.lowest_end_mm:.1f} mm past it.'
                '\n\nConfirm that:\n'
                f'• the lift can travel to {plan.deepest_target:,d} counts, with room for the sample below the tube\n'
                f'• the sample stands flat in cup {request.tray_slot} and is the only sample on the tray path\n'
                '• the glass tube is empty\n• you can reach the emergency stop\n\nStart?')
        else:
            title, message = 'Confirm empty rod and tray standard', (
                f'Confirm that the control rod is empty, the work area is clear, and {request.standard} '
                f'is seated in tray slot {request.tray_slot}. Confirm that slot '
                f'{station.nearest_empty(request.tray_slot)} is empty for the scan.')
        if QtWidgets.QMessageBox.question(self, title, message,
                QtWidgets.QMessageBox.StandardButton.Yes | QtWidgets.QMessageBox.StandardButton.No,
                QtWidgets.QMessageBox.StandardButton.No) != QtWidgets.QMessageBox.StandardButton.Yes:
            return None
        chain_slot = None
        if not station.use_xy_table:
            chain_slot, confirmed = QtWidgets.QInputDialog.getInt(self, 'Confirm Physical Chain Slot',
                'Enter the numbered chain slot currently under the empty rod.',
                station.slot_min - 1, station.slot_min - 1, station.slot_max)
            if not confirmed or not station.slot_min <= chain_slot <= station.slot_max:
                return None
        if (self._shutdown_cleanup_requested or self._has_active_automation()
                or config_fingerprint(self.config) != fingerprint or config_fingerprint(backend._config) != fingerprint
                or backend is not self._measurement_backend or vacuum is not self._vacuum_backend):
            raise DeviceOwnershipError('The station changed while confirming the tray standard.')
        scan = TrayRodScan(backend, vacuum, plan, operator=operator, chain_slot=chain_slot)
        lease = self.acquire_devices(('measurement', 'changer', 'af_demag', 'vacuum', 'squid', 'susceptibility'),
                                     'queue_workflow', allow_reentrant=False)
        if getattr(backend, '_pulse_irm', None) is None:
            # Only the operator can confirm the pulse supply is off, so ask here on the GUI thread.
            try:
                scan.prepare(self)
            except Exception:
                lease.release()
                raise
        return scan, TrayRodReservation(scan, lease, self._settle_tray_rod_scan)

    def _settle_tray_rod_scan(self, scan, lease):
        startup = scan.startup
        if startup is None:
            lease.release()
            return
        self._queue_native_startup, self._queue_native_session = startup, startup.session
        self._queue_lease = lease
        if self._release_queue_lease():
            return
        self.set_flow_state('error')
        terminal = getattr(scan.backend, '_queue_terminal_cleanup', None)
        action = 'Retry Queue Shutdown' if terminal is not None and terminal._close_token else 'Shutdown Interrupted Queue'
        message = f'Tray calibration still owns the native station. Use {action} in Diagnostics.'
        if self._shutdown_cleanup_requested:
            self._diagnostic_shutdown_blocked(message)
        else:
            self.set_status(message)

    def _launch_irm_voltage_calibration(self) -> None:
        self._nav_select(5)
        self._calibration_panel.set_procedure("irm_voltage")
        self.set_status("Opened Calibration Center for IRM voltage calibration.")

    def _launch_thermal_routine_planning(self) -> None:
        self._nav_select(5)
        self._calibration_panel.set_procedure("thermal_routine")
        self.set_status("Opened Calibration Center for thermal routine planning.")

    def _launch_external_tool(
        self,
        *,
        target_path: str,
        module: str,
        app_name: str,
        env: dict[str, str] | None = None,
    ) -> subprocess.Popen | None:
        """Launch a sibling package's main entry point as a helper process."""
        if self._has_active_automation():
            if (
                QtWidgets.QMessageBox.question(
                    self,
                    "Active Automation",
                    (
                        "A live measurement or queue run is active.\n\n"
                        "Launching this tool now may interfere with hardware ownership.\n"
                        "Continue?"
                    ),
                    QtWidgets.QMessageBox.StandardButton.Yes
                    | QtWidgets.QMessageBox.StandardButton.No,
                    QtWidgets.QMessageBox.StandardButton.No,
                )
                != QtWidgets.QMessageBox.StandardButton.Yes
            ):
                return None

        base_root = Path(__file__).resolve().parents[2]
        try:
            launch = resolve_tool_launch(
                module=module,
                source_root=base_root,
                source_relative=target_path,
            )
        except ToolUnavailableError as exc:
            QtWidgets.QMessageBox.warning(
                self,
                "Tool unavailable",
                f"{app_name} is not installed correctly.\n\n{exc}",
            )
            return None

        try:
            process_env = os.environ.copy()
            if env:
                process_env.update(env)
            process = subprocess.Popen(
                list(launch.command),
                cwd=str(launch.cwd) if launch.cwd is not None else None,
                env=process_env,
            )
            track_external_process(self, process)
            self.set_status(f"Launched {app_name} from {launch.source}.")
            return process
        except Exception as exc:  # pragma: no cover - platform/environment dependent
            QtWidgets.QMessageBox.warning(
                self,
                f"{app_name} launcher",
                f"Unable to launch {app_name}: {exc}",
            )
            return None

    def _run_owned_dialog(
        self,
        resource: str,
        owner: str,
        dialog_factory,
        *,
        modal: bool = True,
    ) -> None:
        """Open a dialog while owning one hardware resource.

        This prevents multiple widgets from attempting to control the same
        subsystem at the same time.
        """
        existing = self._owned_dialogs.get(resource)
        if existing is not None and shiboken6.isValid(existing) and self._ownership.owner_of(resource) == owner:
            # Already open (usually as a tile): bring it forward instead of
            # failing to take the device a second time.
            self._present_tool(existing, f"tool:{resource}", existing.windowTitle() or owner)
            return
        lease = None
        try:
            lease = self.acquire_device(resource, owner, allow_reentrant=False)
        except DeviceOwnershipError as exc:
            self._resolve_busy_device(resource, owner, exc, lambda: self._run_owned_dialog(
                resource, owner, dialog_factory, modal=modal))
            return

        if not callable(dialog_factory):
            if lease is not None:
                lease.release()
            QtWidgets.QMessageBox.warning(self, "Dialog", "Invalid dialog factory.")
            return

        try:
            dlg = dialog_factory(self)
            if not isinstance(dlg, QtWidgets.QWidget):
                raise TypeError("Dialog factory must return a QWidget/QDialog instance.")
            dlg.setWindowIcon(self.windowIcon())

            if modal:
                dlg.exec()
            else:
                dlg.setAttribute(
                    QtCore.Qt.WidgetAttribute.WA_DeleteOnClose,
                    True,
                )
                self._owned_dialog_leases[resource] = lease
                self._owned_dialogs[resource] = dlg
                blocked = getattr(dlg, 'shutdown_blocked', None)
                if blocked is not None:
                    blocked.connect(self._diagnostic_shutdown_blocked)

                @QtCore.Slot(object)
                def _release_owner(_obj: object) -> None:
                    self._owned_dialogs.pop(resource, None)
                    held_lease = self._owned_dialog_leases.pop(resource, None)
                    if held_lease is not None:
                        held_lease.release()

                dlg.destroyed.connect(_release_owner)
                self._present_tool(dlg, f"tool:{resource}", dlg.windowTitle() or owner)
        except Exception as exc:
            if lease is not None:
                lease.release()
                lease = None
            QtWidgets.QMessageBox.warning(
                self,
                "Dialog Error",
                f"Unable to open diagnostic dialog: {exc}",
            )
        else:
            if lease is not None and modal:
                lease.release()

    def _defer_window_callback(self, delay_ms, callback):
        """Cancel deferred callbacks when their owning window is deleted."""
        timer = QtCore.QTimer(self)
        timer.setSingleShot(True)
        timer.timeout.connect(callback)
        timer.timeout.connect(timer.deleteLater)
        timer.start(delay_ms)

    def closeEvent(self, event) -> None:
        """Confirm safe shutdown and persist layout settings before closing."""
        event.ignore()  # A failing cleanup callback must not accept a Qt close.
        leaving = False
        if self._closeout_prompt_open:
            event.ignore()
            return
        if not self._shutdown_cleanup_requested:
            if self._settings_to_restore is None and not self._confirm_shutdown(prompt=True, on_close=True):
                event.ignore()
                return
            self._shutdown_cleanup_requested = True

        self._stop_companion_sharing()
        idle = getattr(self, "_idle_squid_thread", None)
        panel = getattr(self, "_instrument_panel", None)
        if self._clean_coils_worker is not None:
            self._clean_coils_worker.cancel.set()
        if (self._startup_safety_running or (idle is not None and idle.is_alive())
                or self._clean_coils_worker is not None
                or (panel is not None and panel.stop_recording())):
            event.ignore()
            if not self._shutdown_retry_pending:
                self._shutdown_retry_pending = True
                self._shutdown_timer.start(100)
            return
        retained = getattr(self, "_idle_squid_connection", None)
        if retained is not None and not self._release_idle_squid(*retained):
            self._diagnostic_shutdown_blocked("The idle SQUID connection could not be released.")
            event.ignore()
            return
        for resource, dialog in list(self._owned_dialogs.items()):
            if resource not in self._shutdown_requested_dialogs:
                self._shutdown_requested_dialogs.add(resource)
                dialog.close()
        if not self._shutdown_cleanup_requested:
            event.ignore()
            return
        stopped_run = (self._queue_native_session is None and self._settings_to_restore is None
                       and not self._owned_dialog_leases and not self._has_active_automation()
                       and self._run_to_shut_down() is not None)
        if stopped_run or (self._queue_native_session is not None and not self._queue_active
                           and self._queue_command_thread is None and not self._measurement.is_active()):
            choice, run = self._ask_queue_exit()
            if choice != 'leave':
                self._diagnostic_shutdown_blocked('Recover the original unfinished native queue before closing.')
                event.ignore()
                if choice == 'shutdown':
                    self._close_after_queue_shutdown = self._start_interrupted_queue_recovery(
                        shutdown=True, confirmed=run)
                return
            # The journal keeps the run pending, and the next launch can recover it.
            leaving = True
        if not leaving and (self._owned_dialog_leases or self._has_active_automation()):
            event.ignore()
            self.set_status('Shutdown is waiting for hardware workers and diagnostic cleanup.')
            if not self._shutdown_retry_pending:
                self._shutdown_retry_pending = True
                self._shutdown_timer.start(100)
            return

        self._shutdown_timer.stop()
        # Leaving a stopped run was just decided; its record asks again at the next sign-in.
        if not (stopped_run and leaving) and not self._confirm_pending_closeout():
            event.ignore()
            return
        self._save_layout_state()
        if self._settings_to_restore is not None:
            try:
                self._settings_to_restore.save()
            except OSError as exc:
                self._shutdown_cleanup_requested = False
                event.ignore()
                QtWidgets.QMessageBox.critical(self, "Restore Settings Backup", f"Restore could not be saved:\n{exc}")
                return
        super().closeEvent(event)
        if event.isAccepted() and hasattr(self, "_twin_store"):
            self._bind_twin_feeds(detached=True)
            if panel is not None:
                panel.close_twin_page()

    def _verify_session_fields(self, treatment=None):
        # Settings restore also needs a synchronous close decision. Keep Qt
        # responsive during discharge without admitting another user command.
        from concurrent.futures import ThreadPoolExecutor

        def cutoff():
            if treatment is None:
                return self._session_fields.verify_off()
            profile = self._measurement_backend._safety_profile(saved_profile=treatment["profile"])
            return self._session_fields.verify_off(treatment=treatment, profile=profile)

        loop = QtCore.QEventLoop()
        self._closeout_prompt_open = True
        try:
            self.set_status("Verifying ARM, AF and pulse outputs off…")
            with ThreadPoolExecutor(max_workers=1) as worker:
                future = worker.submit(cutoff)
                future.add_done_callback(lambda _: QtCore.QMetaObject.invokeMethod(
                    loop, "quit", QtCore.Qt.ConnectionType.QueuedConnection))
                loop.exec(QtCore.QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents)
                # Even a direct QApplication.exit() cannot abandon this worker.
                future.result()
        finally:
            self._closeout_prompt_open = False

    def _confirm_pending_closeout(self):
        while True:
            status = self._pending_hardware_status()
            if status.kind == "none" and getattr(self, "_session_fields", None):
                try:
                    self._verify_session_fields()
                    return True
                except Exception as exc:
                    message = f"Outputs NOT verified off. {exc}"
            elif status.kind not in {"own", "unreadable", "busy"}:
                return True
            else:
                self._show_pending_recovery(status)
                message = self._safety_banner.label.text()
                if (status.kind == "own" and getattr(self, "_session_fields", None)
                        and status.state["family"] in {"pulse", "af", "arm", "rrm"}):
                    try:
                        self._verify_session_fields(status.state)
                    except Exception as exc:
                        message += f" Field cutoff failed. {exc}"
            self._closeout_prompt_open = True
            try:
                choice = ask_close_unverified(self, message)
            finally:
                self._closeout_prompt_open = False
            if choice == "retry":
                continue
            if choice == "close_anyway":
                self.log_event("Closing RAPID with outputs unverified. " + message)
                return True
            self._shutdown_cleanup_requested = self._shutdown_retry_pending = False
            self._shutdown_requested_dialogs.clear()
            self._settings_to_restore = None
            return False

    @QtCore.Slot()
    def _retry_shutdown(self):
        self._shutdown_retry_pending = False
        if self._shutdown_cleanup_requested:
            self.close()

    @QtCore.Slot(str)
    def _diagnostic_shutdown_blocked(self, reason):
        self._shutdown_cleanup_requested = False
        self._shutdown_retry_pending = False
        self._shutdown_requested_dialogs.clear()
        self._shutdown_timer.stop()
        self.set_status('Shutdown remains open for diagnostic recovery: ' + reason)

    def _has_active_automation(self) -> bool:
        """Return true when a measurement, queue, or calibration scan owns automation."""
        measurement_active = bool(
            hasattr(self._measurement, "is_active") and self._measurement.is_active()
        )
        return (measurement_active or self._autocal_active()
                or bool(self._queue_active) or self._queue_preparation is not None
                or self._queue_starting
                or getattr(getattr(self, '_calibration_panel', None), 'rod_scan_active', False)
                or getattr(getattr(self, '_owned_dialogs', {}).get('transverse_probe'), 'active', False)
                or self._queue_command_thread is not None
                or self._queue_native_session is not None)

    def _autocal_active(self):
        panel = getattr(self, "_calibration_panel", None)
        service = getattr(self, "_autocal", None)
        return (getattr(panel, "autocal_active", lambda: False)()
                or (service is not None and service.station_state().active_operation != Operation.NONE))

    def _confirm_shutdown(self, *, prompt: bool = True, on_close: bool = False) -> bool:
        """Prompt the operator to confirm shutdown and safely halt active workflow."""
        del on_close  # retained for compatibility with existing callers/tests
        prompt = prompt and not install_in_progress(self)
        if prompt and hasattr(self, "_sequence"):
            if not self._sequence.confirm_discard_changes():
                return False

        active = self._has_active_automation()
        autocal_active = self._autocal_active()
        if prompt and active:
            if autocal_active:
                active_message = "Shutdown will stop the AF sweep and wait for station cleanup."
            elif getattr(getattr(self, '_calibration_panel', None), 'rod_scan_active', False):
                active_message = 'Shutdown will stop the scan and wait for verified motor settlement.'
            else:
                active_message = 'Shutdown will halt the active measurement or queue run.'
            if (
                QtWidgets.QMessageBox.question(
                    self,
                    "Active run in progress",
                    f"{active_message}\n\nContinue?",
                    QtWidgets.QMessageBox.StandardButton.Yes
                    | QtWidgets.QMessageBox.StandardButton.No,
                    QtWidgets.QMessageBox.StandardButton.No,
                )
                != QtWidgets.QMessageBox.StandardButton.Yes
            ):
                return False
        elif prompt:
            if (
                QtWidgets.QMessageBox.question(
                    self,
                    "Exit RAPID",
                    "Exit RAPID now?",
                    QtWidgets.QMessageBox.StandardButton.Yes
                    | QtWidgets.QMessageBox.StandardButton.No,
                    QtWidgets.QMessageBox.StandardButton.No,
                )
                != QtWidgets.QMessageBox.StandardButton.Yes
            ):
                return False

        if autocal_active:
            self._calibration_panel.stop_autocal()
        elif active:
            self.halt_measurement()
        return True

    def _request_shutdown(self) -> None:
        """Run shutdown flow from menu and toolbar actions."""
        self.close()

    def _restore_settings_and_close(self, restored: AppConfig) -> bool:
        """Save restored settings at shutdown so active backends keep one configuration."""
        service = self._autocal
        applying = bool(service.apply_intent_reason()) and not service.apply_intent_reason(restored)
        closed = False
        try:
            if not self._sequence.confirm_discard_changes():
                return False
            with service.ownership_gate():
                reason = self._operating_mode_change_blocker(restored.general.nocomm, restored=restored)
                if not reason:
                    self._settings_to_restore = restored
                    self._shutdown_cleanup_requested = True
            if reason:
                QtWidgets.QMessageBox.warning(self, "Restore Settings Backup", reason)
                return False
            self._instrument_panel.set_settings_pending(True)
            closed = self.close()
            if not closed and self._shutdown_cleanup_requested:
                self._diagnostic_shutdown_blocked("Settings restore cancelled because the session could not close.")
            return closed
        finally:
            self._settings_to_restore = None
            self._instrument_panel.set_settings_pending(False)
            if applying and not closed:
                service.reconcile_apply(AppConfig.load(service.config_path))

    def _restore_layout_state(self) -> None:
        geometry = self._settings.value("ui/window_geometry")
        if geometry:
            if self.restoreGeometry(geometry):
                self.showNormal()
                self.setWindowState(QtCore.Qt.WindowState.WindowNoState)
            # Avoid resurrecting legacy full-width restores after package
            # upgrades: enforce compact startup bounds while preserving
            # splitter/queue state persistence.
            available = self._resolved_work_area()
            self._clamp_window_to_work_area(available)
            self._fit_window_to_current_screen()
        else:
            screen = QtWidgets.QApplication.primaryScreen()
            if screen is not None:
                self.resize(*_clamp_main_window_size(screen.availableGeometry(), _DEFAULT_WINDOW_SIZE))
            else:
                self.resize(*_DEFAULT_WINDOW_SIZE)

        tiling_state = self._settings.value(_QSETTINGS_TILING_STATE)
        saved_version = self._settings.value(_QSETTINGS_TILING_VERSION, 0, type=int)
        if saved_version != _TILING_LAYOUT_VERSION:
            tiling_state = None  # older default arrangement: start from the current defaults
        if not (tiling_state and self._stack.restore_state(str(tiling_state))):
            panel_index = self._settings.value("ui/active_panel", 0, type=int)
            self._nav_select(panel_index or 0)

        try:
            self._instrument_panel.restore_panes(
                json.loads(self._settings.value(_QSETTINGS_TWIN_PANES, "{}", type=str)))
        except ValueError:
            pass  # unreadable pane positions: start with the panes closed

        sidebar_width = self._settings.value("ui/sidebar_width", self._sidebar_default_width, type=int)
        splitter_state = self._settings.value("ui/main_splitter_state")
        sidebar_target = self._sidebar_default_width
        sidebar_cap = clamp_sidebar_target(
            self._sidebar_default_width,
            window_width=self.width(),
            minimum=self._sidebar_min_width,
            maximum=_MAX_SIDEBAR_WIDTH,
            ratio=_SIDEBAR_RESTORE_RATIO,
        )
        if isinstance(sidebar_width, int):
            sidebar_target = clamp_sidebar_target(
                int(sidebar_width),
                window_width=self.width(),
                minimum=self._sidebar_min_width,
                maximum=_MAX_SIDEBAR_WIDTH,
                ratio=_SIDEBAR_RESTORE_RATIO,
            )

        if splitter_state:
            self._main_splitter.restoreState(splitter_state)
            sidebar_target = clamp_sidebar_target(
                self._sidebar.width(),
                window_width=self.width(),
                minimum=self._sidebar_min_width,
                maximum=_MAX_SIDEBAR_WIDTH,
                ratio=_SIDEBAR_RESTORE_RATIO,
            )
        self._main_splitter.setSizes([sidebar_target, max(1, self.width() - sidebar_target)])
        self._start_with_empty_queue()

    def _on_splitter_moved(self, *_args: int) -> None:
        """Persist manual sidebar width changes for the next launch."""
        if not hasattr(self, "_main_splitter"):
            return
        width = int(self._sidebar.width())
        width_cap = clamp_sidebar_target(
            self._sidebar.width(),
            window_width=self.width(),
            minimum=self._sidebar_min_width,
            maximum=_MAX_SIDEBAR_WIDTH,
            ratio=_SIDEBAR_RESTORE_RATIO,
        )
        if width < self._sidebar_min_width:
            width = self._sidebar_min_width
            self._main_splitter.setSizes(
                [width, max(1, self.width() - width)]
            )
            return
        if width > width_cap:
            width = width_cap
            self._main_splitter.setSizes(
                [width, max(1, self.width() - width)]
            )
        self._settings.setValue("ui/sidebar_width", width)

    def _save_layout_state(self) -> None:
        self._clamp_window_to_work_area()
        self._settings.setValue("ui/window_geometry", self.saveGeometry())
        self._settings.setValue("ui/active_panel", self._stack.currentIndex())
        self._settings.setValue(_QSETTINGS_TILING_STATE, json.dumps(self._stack.save_state()))
        self._settings.setValue(_QSETTINGS_TILING_VERSION, _TILING_LAYOUT_VERSION)
        self._settings.setValue("ui/main_splitter_state", self._main_splitter.saveState())
        self._settings.setValue(_QSETTINGS_TWIN_PANES, json.dumps(self._instrument_panel.save_panes()))
        self._settings.setValue(
            "ui/sidebar_width",
            clamp_sidebar_target(
                self._sidebar.width(),
                window_width=self.width(),
                minimum=self._sidebar_min_width,
                maximum=_MAX_SIDEBAR_WIDTH,
                ratio=_SIDEBAR_RESTORE_RATIO,
            ),
        )
        self._save_queue_state()

    def _sync_settings(self) -> None:
        """Flush real QSettings while supporting lightweight test bridges."""
        sync = getattr(self._settings, "sync", None)
        if callable(sync):
            sync()

    def _save_queue_state(self) -> None:
        try:
            queue_rows = self._sample_queue.row_snapshot()
            self._settings.setValue(_QSETTINGS_QUEUE_ROWS, json.dumps(queue_rows))
            self._settings.setValue(_QSETTINGS_QUEUE_PROGRESS, int(self._queue_pos))
            self._settings.setValue(_QSETTINGS_QUEUE_RESUME_POS, int(self._queue_resume_pos))
            self._settings.setValue(
                _QSETTINGS_QUEUE_CURRENT_SAMPLE, self._queue_current_sample or ""
            )
            self._settings.setValue(_QSETTINGS_QUEUE_ACTIVE, bool(self._queue_active))
            self._sync_settings()
        except Exception:
            self._settings.remove(_QSETTINGS_QUEUE_ROWS)
            self._settings.remove(_QSETTINGS_QUEUE_PROGRESS)
            self._settings.remove(_QSETTINGS_QUEUE_RESUME_POS)
            self._settings.remove(_QSETTINGS_QUEUE_CURRENT_SAMPLE)
            self._settings.remove(_QSETTINGS_QUEUE_ACTIVE)

    def _start_with_empty_queue(self) -> None:
        """Begin each session with no registered files and no changer list.

        The tray may have changed since the last one. Saved results and any unfinished hardware
        record stay as they are.
        """
        self._sync_settings()  # another window or process may have written these
        interrupted = bool(self._settings.value(_QSETTINGS_QUEUE_ACTIVE, False, type=bool))
        for key in (_QSETTINGS_QUEUE_ROWS, _QSETTINGS_QUEUE_PROGRESS, _QSETTINGS_QUEUE_RESUME_POS,
                    _QSETTINGS_QUEUE_CURRENT_SAMPLE, _QSETTINGS_QUEUE_ACTIVE):
            self._settings.remove(key)
        self._sample_queue.start_empty()
        self._queue_pos = self._queue_resume_pos = 0
        self._queue_current_sample = None
        if interrupted:
            self.set_status("The last queue was interrupted. Check its saved results, then load the files again.")

    def _reset_layout(self) -> None:
        self._settings.remove("ui/window_geometry")
        self._settings.remove("ui/active_panel")
        self._settings.remove(_QSETTINGS_TILING_STATE)
        self._settings.remove("ui/sidebar_width")
        self._settings.remove("ui/main_splitter_state")
        self._settings.remove(_QSETTINGS_TWIN_PANES)
        self._instrument_panel.reset_panes()
        self._measurement.reset_panels()
        self._settings.remove(_QSETTINGS_QUEUE_ROWS)
        self._settings.remove(_QSETTINGS_QUEUE_PROGRESS)
        self._settings.remove(_QSETTINGS_QUEUE_CURRENT_SAMPLE)
        self._settings.remove(_QSETTINGS_QUEUE_ACTIVE)
        screen = QtWidgets.QApplication.primaryScreen()
        if screen is None:
            self.resize(*_DEFAULT_WINDOW_SIZE)
        else:
            self.resize(*_clamp_main_window_size(screen.availableGeometry(), _DEFAULT_WINDOW_SIZE))
        self._main_splitter.setSizes(
            [self._sidebar_default_width, max(1, self.width() - self._sidebar_default_width)]
        )
        self._apply_default_tiling()
        self._nav_select(0)
        QtWidgets.QMessageBox.information(self, "Reset Layout", "Layout reset to defaults.")

    def _new_session(self) -> None:
        """Reset transient operator work without touching configuration or holder state."""
        if self._has_active_automation():
            QtWidgets.QMessageBox.warning(
                self,
                "New Session",
                "Halt or finish the active workflow before starting a new session.",
            )
            return
        if not self._sequence.confirm_discard_changes():
            return
        if (
            QtWidgets.QMessageBox.question(
                self,
                "New Session",
                "Start a new session? This clears the current queue, sequence, and "
                "measurement view. Saved files, settings, calibration, and holder state remain unchanged.",
                QtWidgets.QMessageBox.StandardButton.Yes
                | QtWidgets.QMessageBox.StandardButton.No,
                QtWidgets.QMessageBox.StandardButton.No,
            )
            != QtWidgets.QMessageBox.StandardButton.Yes
        ):
            return
        self._stop_companion_sharing()
        self.cancel_queue_run("New session started.")
        self._sample_queue._clear_table()
        self._sample_queue.forget_edits()
        self._sequence.clear_for_new_session()
        if hasattr(self._measurement, "_clear_measurement_plot"):
            self._measurement._clear_measurement_plot()
        if hasattr(self._measurement, "set_specimen_context"):
            self._measurement.set_specimen_context("UNKNOWN")
        self._queue_plan = []
        self._queue_pos = 0
        self._queue_resume_pos = 0
        self._queue_current_sample = None
        self._queue_current_command = None
        self._current_step = "—"
        self._current_treatment = "—"
        self.set_step("—")
        self.set_flow_state("idle")
        self._save_queue_state()
        self.set_status("New session ready. Saved data and holder correction were preserved.")
        self.log_event("New operator session started; transient queue and sequence state cleared.")
        self._nav_select(0)

    def _open_error_log_folder(self) -> None:
        folder = log_directory()
        folder.mkdir(parents=True, exist_ok=True)
        QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(folder)))
        self.set_status(f"Error logs: {folder}")

    def _launch_login(self) -> bool:
        """Sign in. Returns whether an operator signed in."""
        reason = self._operating_mode_change_blocker(False)
        if reason:
            QtWidgets.QMessageBox.warning(
                self,
                "Change Operator",
                reason,
            )
            return False
        dialog = LoginDialog(self)
        dialog.set_operator_name(self.config.general.operator)
        dialog.set_operator_email(getattr(self.config.general, "operator_email", ""))
        dialog.set_nocomm(bool(self.config.general.nocomm))
        if dialog.exec() != QtWidgets.QDialog.DialogCode.Accepted:
            return False
        with self._autocal.ownership_gate():
            reason = self._operating_mode_change_blocker(bool(dialog.nocomm))
            if reason:
                self.set_status(reason)
                return False
            self.config.general.operator = dialog.operator_name
            self.config.general.operator_email = getattr(dialog, "operator_email", "")
            self.config.general.nocomm = bool(dialog.nocomm)
            self.config.save()
            self._settings_panel.load_from_config(self.config)
            self._nocomm_btn.blockSignals(True)
            self._nocomm_btn.setChecked(bool(dialog.nocomm))
            self._nocomm_btn.blockSignals(False)
            self._on_nocomm_toggled(bool(dialog.nocomm))
        self._signed_in_operator = dialog.operator_name
        self.set_status(f"Operator changed to {dialog.operator_name}.")
        self.log_event(f"Operator session changed to {dialog.operator_name}.")
        return True

    def _change_operator(self) -> None:
        if self._launch_login():
            self._offer_startup_homing()

    def _launch_about(self) -> None:
        AboutDialog(self).exec()

    def _show_startup_guide_enabled(self) -> bool:
        return bool(
            self._settings.value(
                _QSETTINGS_SHOW_STARTUP_GUIDE,
                True,
                type=bool,
            )
        )

    def _set_show_startup_guide(self, enabled: bool) -> None:
        self._settings.setValue(_QSETTINGS_SHOW_STARTUP_GUIDE, bool(enabled))
        self._sync_settings()

    def _schedule_startup_guide(self) -> None:
        if self._startup_guide_scheduled:
            return
        self._startup_guide_scheduled = True
        if self._show_startup_guide_enabled():
            self._defer_window_callback(350, self._launch_startup_guide_if_enabled)

    def _launch_startup_guide_if_enabled(self) -> None:
        if getattr(self, "_login_pending", False):
            self._guide_after_login = True  # show it once the operator has signed in
            return
        if self._show_startup_guide_enabled():
            self._launch_startup_guide()

    def _start_session(self) -> None:
        """Startup in VB6's order: sign in, home the motors, then the sample files."""
        self._login_pending = True
        try:
            signed_in = self._launch_login()
        finally:
            self._login_pending = False
        destination, self._open_after_login = getattr(self, "_open_after_login", None), None
        if destination:
            if signed_in:
                self._offer_startup_homing()
            self._guide_after_login = False
            self._open_transition_destination(destination)
            return
        if signed_in:
            self._offer_startup_homing()
            self.navigate_to("queue")  # VB6 opened its sample registry here
        if getattr(self, "_guide_after_login", False):
            self._guide_after_login = False
            self._launch_startup_guide_if_enabled()

    def _offer_startup_homing(self) -> None:
        """VB6 Magnetometer_Initialize: home the lift, then ask before homing the XY stage.

        Unlike VB6, nothing moves until the operator answers Yes.
        """
        self._homing_after_safety_check = False
        if self.config.general.nocomm is not False or self._shutdown_cleanup_requested:
            return
        if self._startup_safety_running:
            self._homing_after_safety_check = True
            return
        self._homing_after_recovery = self._pending_hardware_status().kind != "none"
        if self._homing_after_recovery:
            # Recover first; homing is offered afterwards. A run that stopped, or a RAPID that was
            # force-quit during one, starts with the shutdown checklist. The banner covers the rest.
            if self._run_to_shut_down() is not None:
                self.shutdown_interrupted_queue()
            return
        try:
            reason = self._calibration_admission_reason()
            if reason:
                raise HardwareError(reason)
            if not isinstance(self._dc_motor_backend, DCMotorBackendAdapter):
                raise HardwareError("The motors are unavailable. Check the station settings.")
            xy_table = self._dc_motor_backend.check_station_homing()
        except Exception as exc:
            self.set_status(f"The motors were not homed. {exc}")
            return
        if not ask_to_home(self, xy_table):
            self.set_status("The motors were not homed. Start Changer homes them, or use Diagnostics > DC Motors.")
            return
        opened = []

        def factory(owner):
            opened.append(StartupHomingDialog(owner, backend=self._dc_motor_backend,
                                              layout=self._dc_motor_backend.homing_layout()))
            return opened[0]

        self._run_owned_dialog("changer", "startup_homing", factory)
        if opened:
            message = opened[0].outcome
            opened[0].deleteLater()
            self.set_status(message)
            self.log_event(message)
            if not opened[0].homed and not opened[0].stopped:
                self.notify("Homing error!", message, CODE_RED)  # VB6 mailed this too

    def _launch_startup_guide(self) -> None:
        dialog = self._startup_guide_dialog
        if dialog is None:
            dialog = StartupGuideDialog(
                self,
                show_at_startup=self._show_startup_guide_enabled(),
            )
            dialog.show_at_startup_changed.connect(self._set_show_startup_guide)
            dialog.open_settings_requested.connect(lambda: self._open_startup_guide_panel(4))
            dialog.open_queue_requested.connect(lambda: self._open_startup_guide_panel(1))
            self._startup_guide_dialog = dialog
        else:
            dialog.set_show_at_startup(self._show_startup_guide_enabled())
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def _open_startup_guide_panel(self, index: int) -> None:
        self._nav_select(index)
        if self._startup_guide_dialog is not None:
            self._startup_guide_dialog.hide()

    def _launch_debug_console(self) -> None:
        docked = self._stack.spec("tool:debug")
        if docked is not None:
            self._stack.open("tool:debug")
            return
        if not hasattr(self, "_debug_dlg") or not self._debug_dlg.isVisible():
            self._debug_dlg = DebugConsoleDialog(
                self,
                snapshot_provider=self._diagnostic_status_lines,
            )
            self._debug_dlg.setModal(False)
        self._present_tool(self._debug_dlg, "tool:debug", "Debug Console", icon="🐞")

    def _diagnostic_status_lines(self):
        return collect_diagnostic_status(
            {
                "Vacuum": self._vacuum_backend,
                "AF Demag": self._af_demag_backend,
                "IRM/ARM": self._irm_arm_backend,
                "SQUID": self._squid_backend,
                "Susceptibility": self._susceptibility_backend,
                "DC Motors": self._dc_motor_backend,
            }
        )

    @QtCore.Slot()
    def _refresh_dashboard_diagnostics(self) -> None:
        """Refresh the dashboard from the same backend snapshot used by Debug."""
        if not hasattr(self, "_dashboard"):
            return
        if self._shown_safety_status is not None and self._shown_safety_status.kind != "none":
            status = self._pending_hardware_status()
            if status != self._shown_safety_status:
                self._show_pending_recovery(status)
        lines = self._diagnostic_status_lines()
        self._dashboard.update_diagnostics(lines)
        self._companion_diagnostics = [
            {"name": line.name, "state": self._companion_instrument_state(line)}
            for line in lines
        ]

    @staticmethod
    def _companion_instrument_state(line) -> str:
        if line.fault:
            return "fault"
        if line.simulated:
            return "simulated"
        return "connected" if line.connected else "disconnected"

    def _start_companion_sharing(self) -> None:
        if self._companion is None:
            bridge = CompanionBridge(self._companion_state, self._dispatch_companion_command, self)
            try:
                bridge.start()
            except OSError as exc:
                bridge.deleteLater()
                QtWidgets.QMessageBox.warning(self, "Mobile Companion", f"Unable to start sharing. {exc}")
                return
            self._companion = bridge
            self._companion_control_action.setEnabled(True)
            self._companion_stop_action.setEnabled(True)
            self.log_event("Mobile Companion status sharing started.")

        dialog = self._companion_dialog
        if dialog is None:
            from .dialogs.companion_pairing import CompanionPairingDialog

            dialog = CompanionPairingDialog(
                self,
                self._companion,
                address=load_station_address(self._companion_settings_path()),
                save_address=self._save_companion_address,
                control_action=self._companion_control_action,
                stop_sharing=self._stop_companion_sharing,
            )
            dialog.setAttribute(QtCore.Qt.WidgetAttribute.WA_DeleteOnClose)
            dialog.destroyed.connect(self._forget_companion_dialog)
            self._companion_dialog = dialog
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    @staticmethod
    def _companion_settings_path() -> Path:
        return AppConfig.default_path().with_name("companion.json")

    def _save_companion_address(self, address: str) -> None:
        try:
            save_station_address(self._companion_settings_path(), address)
        except OSError as exc:
            self.set_status(f"Mobile Companion address not saved: {exc}")
            return
        self.log_event(f"Mobile Companion phone address set to {address}.")

    def _forget_companion_dialog(self, *_args) -> None:
        self._companion_dialog = None

    def _stop_companion_sharing(self) -> None:
        bridge = getattr(self, "_companion", None)
        if bridge is None:
            return
        self._companion = None
        dialog = self._companion_dialog
        if dialog is not None:
            self._companion_dialog = None
            dialog.close()
        bridge.stop()
        bridge.deleteLater()
        self._companion_control_action.setChecked(False)
        self._companion_control_action.setEnabled(False)
        self._companion_stop_action.setEnabled(False)
        self.log_event("Mobile Companion sharing stopped.")

    def _set_companion_control(self, enabled: bool) -> None:
        if self._companion is not None:
            self._companion.control_enabled = enabled
            self._companion.publish()
            self.log_event(f"Mobile Companion workflow control {'enabled' if enabled else 'disabled'}.")

    def _companion_state(self) -> tuple[int, dict]:
        active = self._queue_active or self._measurement.is_active()
        paused = self._queue_paused or self._measurement_is_paused()
        control_available = (not self._shutdown_cleanup_requested and self._queue_pending_finalize is None
                             and QtWidgets.QApplication.activeModalWidget() is None)
        available = (
            active and control_available
            and self._workflow_state not in {"halted", "error", "complete"}
        )
        commands = ["resume" if paused else "pause", "halt"] if available else []
        panel = self._instrument_panel
        baseline = panel.baseline_action() if control_available else None
        if baseline:
            commands.append(baseline)
        reading, positions = self._instrument_monitor.snapshot()
        squid = None
        if reading is not None:
            observed, sample = reading
            squid = {"timestamp": sample.timestamp, "source": sample.source[:120], "simulated": sample.simulated,
                     "volts": sample.volts, "moment_emu": sample.moment_emu,
                     "stale": monotonic() - observed > 3}
        cup = self._active_measurement_cup()
        calibration = self._calibration_panel.autocal_companion_status()
        if control_available and self._companion_can_stop_autocal():
            commands.append("stop_af_calibration")
        state = {
            "station": str(self.config.general.lab_name)[:120],
            "mode": "simulation" if self.config.general.nocomm else "hardware",
            "phase": "paused" if paused and available else self._workflow_state,
            "sample": self._current_sample[:120] if self._current_sample != "UNKNOWN" else "",
            "step": self._current_step[:120] if self._current_step != "—" else "",
            "treatment": self._current_treatment[:120] if self._current_treatment != "—" else "",
            "elapsed": self._elapsed_run_text(),
            "allowed_commands": commands,
            "diagnostics": self._companion_diagnostics,
            "source_cup": {"number": cup[0], "specimen": cup[1][:120]} if cup else None,
            "instrument": {"motion": panel.companion_motion(positions), "squid": squid,
                           "baseline": panel.baseline_status(),
                           "af_calibration": calibration},
        }
        if hasattr(self, "_twin_reader"):
            try:
                state["instrument"]["twin"] = encode_twin(
                    render_state(self._twin_reader.snapshot(), now_s=self._twin_now()))
            except Exception:
                state["instrument"]["twin"] = None
        return self._companion_run_epoch, state

    def _companion_can_stop_autocal(self):
        return (not self._shutdown_cleanup_requested and self._queue_pending_finalize is None
                and not install_in_progress(self)
                and QtWidgets.QApplication.activeModalWidget() is None
                and self._calibration_panel.autocal_can_stop())

    def _dispatch_companion_command(self, action: str) -> None:
        if install_in_progress(self):
            raise RuntimeError("RAPID is installing an update.")
        if action == "stop_af_calibration":
            if (self._companion is None or not self._companion.control_enabled
                    or not self._companion_can_stop_autocal()):
                raise RuntimeError("The AF sweep cannot be stopped from Companion right now.")
            self._calibration_panel.stop_autocal()
            self.log_event("Mobile Companion requested AF calibration stop.")
            return
        if action in {"start_baseline", "stop_baseline"}:
            if not self._instrument_panel.set_baseline_recording(action == "start_baseline"):
                raise RuntimeError("The requested baseline state is unavailable.")
            self.log_event(f"Mobile Companion requested {action.replace('_', ' ')}.")
            return
        handlers = {
            "pause": self._flow_pause_requested,
            "resume": self._flow_resume_requested,
            "halt": self._flow_halt_requested,
        }
        handlers[action]()
        self.log_event(f"Mobile Companion requested workflow {action}.")

    def _launch_step_monitor(self) -> None:
        docked = self._stack.spec("tool:step")
        if docked is not None:
            self._stack.open("tool:step")
            return
        if not hasattr(self, "_step_dlg") or not self._step_dlg.isVisible():
            self._step_dlg = StepMonitorDialog(self)
            self._step_dlg.setModal(False)
            self._feed_step_monitor()
        self._present_tool(self._step_dlg, "tool:step", "Step Monitor", icon="📟")

    def _launch_data_viewer(self) -> None:
        try:
            launch = resolve_tool_launch(
                module="data_viewer",
                source_root=Path(__file__).resolve().parents[2],
                source_relative="data_viewer/main.py",
            )
        except ToolUnavailableError as exc:
            QtWidgets.QMessageBox.warning(
                self,
                "Data Review",
                f"Data Review is not installed correctly.\n\n{exc}",
            )
            return

        if (
            hasattr(self, "_data_viewer_proc")
            and getattr(self, "_data_viewer_proc")
            and self._data_viewer_proc.poll() is None
        ):
            QtWidgets.QMessageBox.information(
                self,
                "Data Review",
                "Data Review window is already running.",
            )
            return

        try:
            self._data_viewer_proc = subprocess.Popen(
                list(launch.command),
                cwd=str(launch.cwd) if launch.cwd is not None else None,
            )
        except OSError as exc:
            QtWidgets.QMessageBox.warning(
                self,
                "Data Review",
                f"Unable to launch data review utility:\n{exc}",
            )
            self._data_viewer_proc = None
            return

        self.set_status(f"Data Review launched from {launch.source} in a separate window.")

    def _launch_webcam(self) -> None:
        if not hasattr(self, "_webcam_dlg"):
            self._webcam_dlg = WebcamDialog(self)
        self._present_tool(self._webcam_dlg, "tool:webcam", "Webcam Monitor", icon="📷")

    def _help_entries(self) -> list:
        """Everything Help can find, read from the live menus and panels so it is never out of date."""
        entries = [entry for entry in menu_entries(self.menuBar()) if entry.title != "Search RAPID…"]
        calibration = self._calibration_panel

        def open_procedure(key):
            self._nav_select(5)
            calibration.set_procedure(key)

        box = calibration._procedure
        for index in range(box.count()):
            entries.append(SearchEntry(box.itemText(index), "Calibration", "Calibration Center",
                                       lambda key=box.itemData(index): open_procedure(key)))
        for index, name in enumerate(("Dashboard", "Sample Queue", "Sequence", "Live Measurement", "Settings",
                                      "Calibration Center")):
            entries += panel_entries(self._stack.widget(index), name, lambda i=index: self._nav_select(i),
                                     kind="Setting" if name == "Settings" else "Panel")
        return entries + vb6_entries(self._open_transition_destination) + guide_entries(
            lambda title, body: GuideSection(title, body, self).show())

    def _open_help_search(self, text: str = "") -> None:
        HelpSearchDialog(self, self._help_entries(), text if isinstance(text, str) else "").open()

    def _launch_transition_help(self) -> None:
        if not hasattr(self, "_transition_help_dlg"):
            self._transition_help_dlg = TransitionHelpDialog(self)
            self._transition_help_dlg.destination_requested.connect(
                self._open_transition_destination
            )
        self._transition_help_dlg.show()
        self._transition_help_dlg.raise_()
        self._transition_help_dlg.activateWindow()

    def _open_transition_destination(self, destination: str) -> None:
        panel_destinations = {
            "dashboard",
            "queue",
            "sequence",
            "measure",
            "settings",
            "calibration",
        }
        if destination in panel_destinations:
            self.navigate_to(destination)
            return
        launchers = {
            "dc_motors": self._launch_dc_motors,
            "tray_survey": self._launch_tray_survey,
            "squid_height": lambda: self._launch_squid_height_survey(),
            "xy_alignment": lambda: self._launch_xy_alignment(),
            "vacuum": self._launch_vacuum,
            "squid": self._launch_squid,
            "irm": self._launch_irm,
            "af": self._launch_af,
            "debug": self._launch_debug_console,
            "step_monitor": self._launch_step_monitor,
            "vrm": self._launch_vrm,
            "webcam": self._launch_webcam,
            "login": self._change_operator,
            "quick_start": self._launch_startup_guide,
        }
        launcher = launchers.get(destination)
        if launcher is not None:
            launcher()

    # ── Public API for panels ─────────────────────────────────────────────────
    def navigate_to(self, key: str) -> None:
        mapping = {
            "dashboard": 0,
            "queue": 1,
            "sequence": 2,
            "measure": 3,
            "settings": 4,
            "calibration": 5,
        }
        if key in mapping:
            self._nav_select(mapping[key])

    def _export_legacy_af_xml(self) -> None:
        from .legacy_reports import write_af_xml_log

        backends = (self._af_demag_backend, getattr(self._measurement_backend, "_af_demag", None))
        entries = [entry for backend in dict.fromkeys(backends)
                   for entry in getattr(backend, "ramp_xml_entries", lambda: ())()]
        if not entries:
            self.set_status("No completed ADwin ramps are available in this session.")
            return
        target, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Save AF Ramp XML", "", "XML (*.xml)")
        if target:
            try:
                write_af_xml_log(target, sorted(entries, key=lambda entry: entry.get("ramp_started")))
                self.set_status(f"Exported {len(entries)} AF ramps.")
            except Exception as exc:
                QtWidgets.QMessageBox.warning(self, "Legacy AF Ramp XML", str(exc))

    def _export_legacy_reports(self) -> None:
        from .legacy_reports import export_measurement_reports

        source, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, "Choose Published Measurement Provenance", "", "Provenance (provenance.json)")
        if not source:
            return
        target, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, "Save Paginated Measurement Report", "", "Text report (*.txt)")
        if target:
            try:
                count = export_measurement_reports(source, target)
                self.set_status(f"Exported the paginated report and {count} treatment STAT tables.")
            except (OSError, ValueError, KeyError, TypeError) as exc:
                QtWidgets.QMessageBox.warning(self, "Legacy Measurement Reports", str(exc))

    def _roundtrip_rockmag_csv(self) -> None:
        from .rockmag_legacy import load_legacy_routine, save_legacy_routine

        source, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Import Legacy Rockmag Routine", "", "CSV (*.csv)")
        if not source:
            return
        try:
            steps = load_legacy_routine(source)
            target, _ = QtWidgets.QFileDialog.getSaveFileName(
                self, f"Export {len(steps)} Rockmag Steps", str(Path(source).with_stem(Path(source).stem + "-export")),
                "CSV (*.csv)")
            if target:
                save_legacy_routine(target, steps)
                self.set_status(f"Exported {len(steps)} legacy Rockmag steps.")
        except (OSError, ValueError) as exc:
            QtWidgets.QMessageBox.warning(self, "Legacy Rockmag Routine", str(exc))

    def _tray_configuration(self):
        from .queue_station import QueueStationGeometry

        return QueueStationGeometry.from_config(self.config, use_xy_table=self.config.motor_station.use_xy_table)

    def _loading_geometry(self):
        """The station's tray, or in No-Comm the standard 100-cup tray when none is calibrated."""
        from .queue_station import QueueStationGeometry

        try:
            return self._tray_configuration()
        except ValueError:
            if not self.config.general.nocomm or self.config.motor_station.use_xy_table is False:
                raise
            return QueueStationGeometry("Standard tray", True, 1, 100, 46, 1.0)

    def _open_sample_loading(self) -> None:
        self._show_queue_page(0)

    def _show_queue_page(self, index: int) -> None:
        self._nav_select(1)
        self._sample_queue.show_page(index)

    def _tray_rows(self):
        from .panels.sample_queue import _parse_hole

        rows = self._sample_queue.row_snapshot()
        samples = []
        for index, row in enumerate(rows):
            hole, error = _parse_hole(row["position"])
            if error:
                raise ValueError(error)
            samples.append(QueueSample(row["sample_name"], row["sample_set"], hole,
                                       source_file=row.get("source_file", ""), row_id=str(index)))
        return rows, samples

    def _place_queue_registry(self) -> None:
        if self._has_active_automation():
            self.set_status("Finish active automation before placing a registry.")
            return
        dialog = SampleSelectDialog(self)
        if dialog.exec() != QtWidgets.QDialog.DialogCode.Accepted or dialog.registrations is None:
            return
        try:
            geometry = self._loading_geometry()
            first, ok = QtWidgets.QInputDialog.getInt(self, "Place Registry", "Starting slot",
                                                       geometry.slot_min, geometry.slot_min, geometry.slot_max)
            if not ok:
                return
            count = self._place_files([LoadedFile(dialog.source_path, dialog.registrations, dialog.queue_defaults)],
                                      first, ascending=self._sample_queue._order_radios[0].isChecked())
            self._nav_select(1)
            self._sample_queue.show_page(1)
            if count:
                self.set_status(f"Placed {count} specimens. Review the assignments before loading the tray.")
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, "Place Registry", str(exc))

    def _place_files(self, files, first: int, *, ascending: bool) -> int:
        """Give the samples in ``files`` their cups and return how many were added."""
        if self._has_active_automation():
            raise ValueError("Wait for the run to finish before adding samples.")
        planned = []
        for file in files:
            treatment = file.defaults.resolve_treatment(" → ".join(self._sequence_labels) or "NRM")
            options = dict(treatment=treatment, source_file=str(file.path.resolve()), do_up=file.defaults.do_up,
                           do_both=file.defaults.do_both, avg_steps=file.defaults.avg_steps)
            planned.extend((entry, options) for entry in file.registrations.entries)
        count = self._sample_queue.place_samples(planned, self._loading_geometry(), first, ascending=ascending)
        if count:
            self._save_queue_state()
        return count

    def _shift_queue_slots(self) -> None:
        from .tray_operations import shift_assignments

        if self._has_active_automation():
            self.set_status("Finish active automation before shifting slots.")
            return
        try:
            geometry = self._tray_configuration()
            request, ok = QtWidgets.QInputDialog.getText(
                self, "Shift Slot Assignments", "Enter first slot, last slot, signed offset")
            if not ok or self._has_active_automation():
                return
            first, last, offset = (int(value) for value in request.split(","))
            rows, samples = self._tray_rows()
            shifted = shift_assignments(samples, geometry, first, last, offset)
            for row, old, new in zip(rows, samples, shifted):
                if old.hole != new.hole:
                    row["position"] = f"A{new.hole}"
            self._sample_queue._edit(f"Moved cups {first} to {last} by {offset}", rows)
            self._save_queue_state()
            self._nav_select(1)
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, "Shift Slot Assignments", str(exc))

    def _select_queue_reruns(self) -> None:
        from .tray_operations import scan_saved_error_angles

        if self._has_active_automation():
            self.set_status("Finish active automation before selecting saved-data reruns.")
            return
        threshold, ok = QtWidgets.QInputDialog.getDouble(
            self, "Select Reruns", "Saved error angle threshold (degrees)", 8.0, 0.0, 999.9, 1)
        if not ok or self._has_active_automation():
            return
        try:
            rows, samples = self._tray_rows()
            directory = self.config.general.data_dir or Path.home() / "RAPID_data"
            candidates = [sample for sample, row in zip(samples, rows) if row["status"] in {"Done", "Error"}]
            selected, unreadable = scan_saved_error_angles(candidates, threshold, data_dir=directory)
            selected_rows = [rows[int(sample.row_id)] for sample in selected]
            if selected_rows and QtWidgets.QMessageBox.question(
                self, "Select Reruns",
                f"Set {len(selected_rows)} samples with errors above {threshold:g}° to Pending? "
                f"{len(unreadable)} saved files could not be read.",
            ) == QtWidgets.QMessageBox.StandardButton.Yes and not self._has_active_automation():
                for row in selected_rows:
                    row["status"] = "Pending"
                self._sample_queue.load_rows(rows)
                self._save_queue_state()
                self._nav_select(1)
            elif not selected_rows:
                self.set_status(f"No saved error exceeded {threshold:g}°. Unreadable files: {len(unreadable)}.")
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, "Select Reruns", str(exc))

    def _load_sample_from_index(self) -> bool:
        """Load a real sample index and add one operator-selected row to the queue."""

        if self._has_active_automation():
            self.set_status("Wait for active automation to finish before adding indexed specimens.")
            return False
        dialog = SampleSelectDialog(self)
        if dialog.exec() != QtWidgets.QDialog.DialogCode.Accepted:
            return False
        record = dialog.selected_record
        if record is None or not record["sample_name"].strip():
            QtWidgets.QMessageBox.warning(
                self,
                "Load Sample Index",
                "Select a specimen before adding it to the queue.",
            )
            return False

        source_file = str(dialog.source_path.resolve()) if dialog.source_path is not None else ''
        try:
            defaults = dialog.queue_defaults
            treatment = defaults.resolve_treatment(" → ".join(self._sequence_labels) or "NRM")
            options = dict(do_up=defaults.do_up, do_both=defaults.do_both, avg_steps=defaults.avg_steps)
            self._sample_queue.check_index_queue_settings(source_file, treatment, **options)
        except ValueError as exc:
            QtWidgets.QMessageBox.warning(self, "Sample Index Defaults", str(exc))
            return False
        default_position = str(self._sample_queue.next_cup())
        position, accepted = QtWidgets.QInputDialog.getText(
            self,
            "Changer Position",
            f"Changer position for {record['sample_name']}:",
            QtWidgets.QLineEdit.EchoMode.Normal,
            default_position,
        )
        if not accepted:
            return False
        if self._has_active_automation():
            self.set_status("An operation started while selecting the specimen. Add it when the station is idle.")
            return False
        position = position.strip()
        if not position:
            QtWidgets.QMessageBox.warning(
                self,
                "Changer Position",
                "A changer position is required; the sample was not added.",
            )
            return False

        sample_set = record["formation"].strip() or record["location"].strip()
        if not self._sample_queue.make_room(position, record["sample_name"], sample_set, source_file):
            return False
        self._sample_queue.add_sample(
            position=position,
            name=record["sample_name"],
            sample_set=sample_set,
            treatment=treatment,
            source_file=source_file,
            **options,
        )
        if dialog.registrations is not None:
            self.sample_registrations = dialog.registrations
        self._measurement.set_specimen_context(
            record["sample_name"],
            depth=record["depth_cm"] or "—",
            treatment=treatment,
        )
        self._nav_select(1)
        self._save_queue_state()
        source = dialog.source_path.name if dialog.source_path is not None else "sample index"
        self.set_status(
            f"Added {record['sample_name']} at {position} from {source}; review the queue before running."
        )
        return True

    def set_status(self, text: str) -> None:
        self._sb_status.setText(text)

    # ── Email notices (VB6 frmSendMail.MailNotification) ─────────────────────
    @staticmethod
    def _notifications_path() -> Path:
        return AppConfig.default_path().with_name("notifications.json")

    def _notice_context(self) -> dict:
        general = self.config.general
        return {
            "operator": general.operator,
            "sample": getattr(self, "_current_sample", "") if getattr(self, "_current_sample", "") not in ("", "UNKNOWN") else "",
            "step": getattr(self, "_current_step", "") if getattr(self, "_current_step", "") not in ("", "\u2014") else "",
            "station": general.lab_name,
        }

    def notify(self, subject: str, body: str, code: str = CODE_GREEN) -> bool:
        """Send an email notice in the background; never blocks or raises."""
        notifier = getattr(self, "_notifier", None)
        if notifier is None:
            return False
        try:
            return notifier.notify(
                subject,
                body,
                code,
                context=self._notice_context(),
                operator_email=getattr(self.config.general, "operator_email", ""),
            )
        except Exception:  # noqa: BLE001 - a notice must never disturb a run
            return False

    def _notify_queue_terminal(self, state: str | None, reason: str | None) -> None:
        detail = reason or ""
        if state == "complete":
            self.notify("Measurement run complete", detail or "The sample queue finished.", CODE_GREEN)
        elif state == "halted":
            self.notify("Measurement run halted", detail or "The sample queue was stopped.", CODE_ORANGE)
        elif state == "error":
            self.notify("Measurement run error", (detail or "The sample queue stopped with an error.")
                        + "\n\nThe station was returned to its safe state where possible; check RAPID before restarting.",
                        CODE_RED)

    def _notify_manual_sample_finished(self, aborted: bool, sample: str) -> None:
        had_error = bool(getattr(self._measurement, "take_last_run_error", lambda: False)())
        if aborted:
            self.notify("Measurement stopped", f"Measurement of {sample} was stopped before completion.", CODE_ORANGE)
        elif had_error:
            self.notify("Measurement error", f"Measurement of {sample} ended with an error.", CODE_RED)
        else:
            # VB6 frmMagnetometerControl: "Sample done. Please remove sample." (CodeOrange)
            self.notify("Sample done", f"Sample {sample} done. Please remove sample.", CODE_ORANGE)

    def _instrument_busy(self) -> bool:
        """A run, or a hardware window that is working. An idle window doesn't count."""
        return bool(self._has_active_automation() or self._startup_safety_running or any(
            getattr(dialog, "_thread", None) is not None for dialog in self._owned_dialogs.values()))

    def _data_sync_finished(self, ok: bool, message: str) -> None:
        self.log_event(message)
        if not ok:
            self.set_status(f"Data sync: {message}")

    def _launch_data_sync(self) -> None:
        dialog = DataSyncDialog(self, self._data_sync, busy=self._instrument_busy)
        dialog.exec()
        dialog.deleteLater()

    def _launch_notifications(self) -> None:
        dialog = NotificationsDialog(
            self,
            self._notifier.settings,
            settings_path=self._notifications_path(),
            log_path=self._notifications_path().with_name("notifications.log"),
            operator_email=getattr(self.config.general, "operator_email", ""),
        )
        if dialog.exec() == QtWidgets.QDialog.DialogCode.Accepted:
            self._notifier.settings = dialog.saved_settings
            state = "on" if dialog.saved_settings.email_enabled else "off"
            self.set_status(f"Email notifications saved ({state}).")

    def set_sample(self, name: str) -> None:
        self._current_sample = name or "UNKNOWN"
        self._publish_twin_workflow()
        self._sb_sample.setText(f"Sample: {name}")
        self._sample_hdr.setText(f"Sample: {name}")
        self._sync_dashboard_run_state()

    def set_step(self, step: str) -> None:
        self._current_step = step or "—"
        self._current_treatment = step or "—"
        self._publish_twin_workflow()
        self._step_hdr.setText(f"Step: {step}")
        self._sync_dashboard_run_state()

    def set_position(self, pos: str) -> None:
        self._sb_pos.setText(f"Pos: {pos}")

    def _note_run(self, action: str, *args, **kwargs) -> None:
        """Tell the command queue and run log. They only display, so a fault there never stops a run."""
        record = getattr(self, '_run_record', None)
        if record is None:
            return
        try:
            getattr(record, action)(*args, **kwargs)
        except Exception:
            logging.getLogger(__name__).exception('Could not update the run log')

    @QtCore.Slot()
    def _feed_step_monitor(self) -> None:
        dialog, record = getattr(self, '_step_dlg', None), self._run_record
        if dialog is None or not shiboken6.isValid(dialog) or not record.rows:
            return
        row = record.rows[record.current] if record.current >= 0 else None
        done = sum(state == 'Done' for state in record.states)
        if row is None:
            dialog.update_step(progress=done, total=len(record.rows))
        else:
            dialog.update_step(row.describe(), row.steps or '—', f'Cup {row.hole}' if row.hole.isdigit() else row.hole or '—',
                               done, len(record.rows))

    @QtCore.Slot(str)
    def _log_to_step_monitor(self, line: str) -> None:
        dialog = getattr(self, '_step_dlg', None)
        if dialog is not None and shiboken6.isValid(dialog):
            dialog.log(line.split('  ', 1)[-1])

    def set_flow_state(self, state: str) -> None:
        """Update the top-of-screen workflow label from a phase name."""
        before = getattr(self, '_workflow_state', None)
        if getattr(self, '_queue_active', False) and 'paused' in (before, state) and before != state:
            if state == 'paused' or state in ('running', 'positioning', 'measuring'):
                self._note_run('log', 'Paused' if state == 'paused' else 'Resumed')
        self._workflow_state = state
        self._publish_twin_workflow()
        retry_action = getattr(self, '_retry_queue_close_action', None)
        if retry_action is not None:
            retry_action.setEnabled(self._queue_native_session is not None and not self._queue_active
                and self._queue_command_thread is None and not self._measurement.is_active())
        icons = {
            "running": "◉  Running",
            "paused": "⏸  Paused",
            "halted": "■  Halted",
            "idle": "◎  Idle",
            "preflight": "⏳  Preflight",
            "loading": "⤴  Loading",
            "treating": "⚙  Treating",
            "positioning": "🎯  Positioning",
            "measuring": "📈  Measuring",
            "validating": "✓  Validating",
            "saving": "💾  Saving",
            "returning": "↩  Returning",
            "complete": "✅  Complete",
            "error": "⚠  Error",
        }
        names = {
            "running": "flowRunning",
            "paused": "flowPaused",
            "halted": "flowHalted",
            "idle": "flowIdle",
            "preflight": "flowPreflight",
            "loading": "flowLoading",
            "treating": "flowTreating",
            "positioning": "flowPositioning",
            "measuring": "flowMeasuring",
            "validating": "flowValidating",
            "saving": "flowSaving",
            "returning": "flowReturning",
            "complete": "flowComplete",
            "error": "flowError",
        }
        if self._status_override_active:
            self._flow_lbl.setText("◇  Status Override")
            self._flow_lbl.setObjectName("flowOverride")
        else:
            self._flow_lbl.setText(icons.get(state, state))
            self._flow_lbl.setObjectName(names.get(state, "flowRunning"))
        failed = state == 'error' and not self._status_override_active
        self._flow_lbl.set_clickable(failed)
        self._flow_lbl.setToolTip('Click to see what went wrong and fix it' if failed else 'Run state')
        if state == 'error':
            self._error_reason = ''
            QtCore.QTimer.singleShot(0, self, self._keep_error_reason)  # callers set the status text next
        self._flow_lbl.style().unpolish(self._flow_lbl)
        self._flow_lbl.style().polish(self._flow_lbl)
        for action_name, checked_state in (
            ("_flow_running_action", "running"),
            ("_flow_paused_action", "paused"),
            ("_flow_halted_action", "halted"),
        ):
            action = getattr(self, action_name, None)
            if action is not None:
                action.setChecked(state == checked_state)
        self._sync_dashboard_run_state()

    def _elapsed_run_text(self) -> str:
        if self._run_start_time is None:
            return "00:00:00"
        seconds = max(0, int((datetime.now() - self._run_start_time).total_seconds()))
        hours, remainder = divmod(seconds, 3600)
        minutes, seconds = divmod(remainder, 60)
        return f"{hours:02d}:{minutes:02d}:{seconds:02d}"

    def _sync_dashboard_run_state(self) -> None:
        if not hasattr(self, "_dashboard"):
            return
        self._dashboard.update_run_state(
            self._workflow_state.replace("_", " ").title(),
            self._current_sample if self._current_sample != "UNKNOWN" else "—",
            self._current_step,
            self._current_treatment,
            self._elapsed_run_text(),
        )

    def _measurement_is_paused(self) -> bool:
        worker = getattr(self._measurement, "_worker", None)
        return bool(worker is not None and getattr(worker, "is_paused", False))

    def _flow_resume_requested(self, _checked: bool = False) -> None:
        if self._queue_paused or self._measurement_is_paused():
            self.toggle_queue_pause()
            return
        if self._has_active_automation():
            self.set_status("Workflow is already running.")
        else:
            self.set_status("No paused workflow to resume. Start from Queue or Live Measurement.")

    def _flow_pause_requested(self, _checked: bool = False) -> None:
        if not self._has_active_automation():
            self.set_status("No active workflow to pause.")
            self.set_flow_state(self._workflow_state)
            return
        if self._queue_paused or self._measurement_is_paused():
            self.set_status("Workflow is already paused.")
            self.set_flow_state("paused")
            return
        self.toggle_queue_pause()

    def _flow_halt_requested(self, _checked: bool = False) -> None:
        self._on_header_halt()
        self.set_flow_state(self._workflow_state)

    def _toggle_status_override(self, enabled: bool) -> None:
        """Mirror VB6 Code Grey as a visual-only maintenance indicator."""
        self._status_override_active = bool(enabled)
        self.set_flow_state(self._workflow_state)
        if enabled:
            self.set_status(
                "Status color override enabled. Hardware interlocks and preflight remain enforced."
            )
            self.log_event("Visual status override enabled; safety behavior unchanged.")
        else:
            self.set_status("Status color override cleared.")
            self.log_event("Visual status override cleared.")

    def toggle_queue_pause(self) -> None:
        """Pause or resume active queue automation."""
        if not self._queue_active:
            if hasattr(self._measurement, "is_active") and self._measurement.is_active():
                if hasattr(self._measurement, "toggle_pause"):
                    self._measurement.toggle_pause()
                elif hasattr(self._measurement, "pause_run"):
                    self._measurement.pause_run()
            return

        self._queue_paused = not self._queue_paused
        if self._queue_paused:
            if hasattr(self._measurement, "toggle_pause"):
                self._measurement.toggle_pause()
            self.set_flow_state("paused")
            self.set_status("Queue paused.")
            return

        self._queue_paused = False
        if hasattr(self._measurement, "toggle_pause"):
            self._measurement.toggle_pause()
        self.set_status("Queue resumed.")
        self._run_next_queue_command()

    def halt_measurement(self) -> None:
        """Stop active measurement and queue automation in a single action."""
        self._queue_paused = False
        if hasattr(self._measurement, "halt_run"):
            self._measurement.halt_run()
        if getattr(getattr(self, '_calibration_panel', None), 'rod_scan_active', False):
            self._calibration_panel.stop_rod_scan()
        transverse = getattr(self, '_owned_dialogs', {}).get('transverse_probe')
        if transverse is not None and transverse.active:
            transverse.stop()
        self.cancel_queue_run("Queue halted by user.")

    def _on_header_pause(self) -> None:
        if self._queue_active or (hasattr(self._measurement, "is_active") and self._measurement.is_active()):
            self.toggle_queue_pause()
        else:
            self.set_status("No active measurement to pause.")

    def _on_header_halt(self) -> None:
        if hasattr(self._measurement, "is_active") and self._measurement.is_active():
            self.halt_measurement()
            self.set_flow_state("halted")
        elif (self._queue_active or self._queue_preparation is not None or self._queue_starting
              or getattr(getattr(self, '_calibration_panel', None), 'rod_scan_active', False)
              or getattr(getattr(self, '_owned_dialogs', {}).get('transverse_probe'), 'active', False)):
            self.halt_measurement()
        else:
            self.set_status("No active run to halt.")

    def log_event(self, text: str) -> None:
        self._dashboard.append_log(text)


# ── Helpers ───────────────────────────────────────────────────────────────────
def _vline() -> QtWidgets.QFrame:
    f = QtWidgets.QFrame()
    f.setFrameShape(QtWidgets.QFrame.VLine)
    f.setStyleSheet("color: rgba(122,2,25,0.18); margin: 6px 2px;")
    return f


def _apply_desktop_theme(app: QtWidgets.QApplication) -> None:
    apply_liquid_glass_theme(app)
    app.setStyleSheet(app.styleSheet() + _EXTRA_CSS)
    apply_main_glass_theme(app)
    apply_tiling_theme(app)
    apply_macos_glass_theme(app)  # last: the macOS glass layer wins


def main(*, open_after_login: str | None = None) -> int:
    from rapidpy_common.af_history import start_history_writer
    from rapidpy_common.gui_gc import install as install_gui_thread_gc

    start_history_writer()
    from rapidpy_common.updates import add_update_button, update_config

    app = QtWidgets.QApplication(sys.argv)
    # Queue and measurement workers must never free cyclic Qt garbage.
    install_gui_thread_gc(app)
    last_crash = previous_crash_summary()
    status_sink: dict = {}
    install_error_logging(lambda text: status_sink["window"].set_status(text) if "window" in status_sink else None)
    apply_window_bounds_guard(app)
    _apply_desktop_theme(app)
    assets_dir = main_assets_dir()
    icon_name, _icon_path = select_main_icon(assets_dir)
    if not icon_name:
        icon_name = "rapid_main_icon.png"
    # Taskbar + title bar: the packaged icon, grouped under RAPID's own ID.
    set_app_icon(app, icon_name, assets_dir, app_id=APP_USER_MODEL_ID)
    splash = splash_screen()
    if splash is not None:
        splash.show()
        app.processEvents()
    window = MainWindow()
    window._updater = add_update_button(
        window, update_config(), busy_reason=lambda: busy_reason(window), allow_install=True,
    )
    window._login_pending = True  # the Quick Start guide waits for sign-in
    window._open_after_login = open_after_login
    set_app_icon(window, icon_name, assets_dir)
    screen = app.primaryScreen()
    if screen is not None:
        window.setWindowState(QtCore.Qt.WindowState.WindowNoState)
        compact_w, compact_h = _clamp_main_window_size(
            screen.availableGeometry(),
            (window.width(), window.height()),
        )
        allow_maximize(window)
        window.resize(min(window.width(), compact_w), min(window.height(), compact_h))
        window._fit_window_to_current_screen()
        window._defer_window_callback(75, window._fit_window_to_current_screen)
    window.show()
    window._updater.start()
    if splash is not None:
        splash.finish(window)
    status_sink["window"] = window
    # VB6 frmLogin: every session starts by identifying the operator.
    QtCore.QTimer.singleShot(250, window._start_session)
    if last_crash:
        QtCore.QTimer.singleShot(400, lambda: QtWidgets.QMessageBox.warning(
            window,
            "RAPID closed unexpectedly",
            "The previous RAPID session ended with a crash. The technical details were saved in\n"
            f"{log_directory()}\n\nPlease include that folder when reporting the problem.",
        ))

    def _enforce_startup_fit() -> None:
        # If restore/load paths briefly re-expand on the way in, enforce the
        # compact guard immediately after first paint and when monitor metrics
        # have not yet fully settled.
        active = window.screen() or app.primaryScreen()
        if active is None or window.isMinimized() or window.isMaximized() or window.isFullScreen():
            return
        compact_w, compact_h = _clamp_main_window_size(
            active.availableGeometry(),
            (window.width(), window.height()),
        )
        allow_maximize(window)
        window.resize(min(window.width(), compact_w), min(window.height(), compact_h))
        window._fit_window_to_current_screen()

    for delay_ms in (0, 150, 350, 750, 1400):
        window._defer_window_callback(delay_ms, _enforce_startup_fit)
    return exec_with_closeout(window)
