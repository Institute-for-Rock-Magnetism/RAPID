"""History browser widget for inspecting and archiving VRM sessions."""

from __future__ import annotations

import bisect
import math
import threading
from collections.abc import Callable
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

from rapidpy_common.plots import pg
from rapidpy_common.safety_ui import LifecycleRunner
from rapidpy_common.widgets import ContentComboBox
from PySide6 import QtCore, QtGui, QtWidgets

from . import archive as _archive
from .config import load_config
from .designs.common import choose_ui_font
from .designs.umn_soft import (
    apply_plot_theme,
    build_stylesheet,
    get_palette,
    make_theme_toggle,
    make_unit_toggle,
    normalize_theme,
    resolve_theme,
    sync_theme_toggle,
    sync_unit_toggle,
)
from .dock_utils import (
    LAYOUT_KEY_HISTORY,
    LAYOUT_KEY_HISTORY_GEOMETRY,
    LAYOUT_KEY_HISTORY_VERSION,
    LAYOUT_VERSION,
    PLOT_MODE_KEY_HISTORY,
    create_dock_host,
    make_dock_widget,
    make_layout_menu_button,
    refresh_dock_title_bars,
    restore_dock_layout,
    save_dock_layout,
)
from .plot_widget import MultiAxisPlotWidget
from .history import (
    SessionReport,
    VrmSessionData,
    VrmSessionSummary,
    load_session,
    scan_folders,
    session_report,
    summarize,
)
from .models import normalize_display_unit
from .summary_html import render_message_html, render_session_report_html

_SHORT_ID_LEN = 8

HISTORY_DOCK_OBJECT_NAMES: tuple[str, ...] = (
    "dock_history_sessions",
    "dock_history_plot",
    "dock_history_summary",
)


class _HistoryJob(QtCore.QObject):
    """Keep one worker and only the latest pending request. Never join on close."""

    ready = QtCore.Signal(object)

    def __init__(self, parent):
        super().__init__(parent)
        self._runner = LifecycleRunner(self)
        self._runner.finished.connect(self._finished)
        self._pending = None
        self._discard = False

    def submit(self, work):
        self._discard = False
        if not self._runner.start(work):
            self._pending = work

    def cancel(self):
        self._discard = True
        self._pending = None

    def _finished(self, result):
        if self._pending is not None:
            work, self._pending = self._pending, None
            self._runner.start(work)
        elif not self._discard:
            self.ready.emit(result)


def _load_detail(summary: VrmSessionSummary):
    data = load_session(summary)
    return data, session_report(data)


class _ElidedLabel(QtWidgets.QLabel):
    """Single-line QLabel that elides long paths in the middle without awkward line breaks."""

    def __init__(self, text: str = "", parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(text, parent)
        self._full_text = text
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Preferred)

    def setText(self, text: str) -> None:  # noqa: N802
        self._full_text = text
        self._update_elided()

    def resizeEvent(self, event: QtGui.QResizeEvent) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._update_elided()

    def _update_elided(self) -> None:
        metrics = self.fontMetrics()
        elided = metrics.elidedText(
            self._full_text,
            QtCore.Qt.TextElideMode.ElideMiddle,
            max(self.width(), 40),
        )
        super().setText(elided)


def _format_local_start(summary: VrmSessionSummary) -> tuple[str, str]:
    """Return ``(short_display, full_tooltip)`` for a session's local start time."""
    if summary.session_start_utc is not None:
        local_dt = summary.session_start_utc.astimezone()
        return local_dt.strftime("%Y-%m-%d %H:%M"), local_dt.strftime("%Y-%m-%d %H:%M:%S %Z").strip()
    if summary.modified_utc and summary.modified_utc.year > 1:
        local_dt = summary.modified_utc.astimezone()
        return (
            local_dt.strftime("%Y-%m-%d %H:%M"),
            f"File modified {local_dt.strftime('%Y-%m-%d %H:%M:%S')} (start time unavailable)",
        )
    return "\u2014", "Start time unavailable"


def _format_duration(summary: VrmSessionSummary) -> str:
    if summary.session_start_utc is None or summary.session_end_utc is None:
        return "\u2014"
    seconds = max(0.0, (summary.session_end_utc - summary.session_start_utc).total_seconds())
    if seconds < 60:
        return f"{seconds:.0f} s" if seconds >= 10 else f"{seconds:.1f} s"
    minutes, rem_s = divmod(int(round(seconds)), 60)
    if minutes < 60:
        return f"{minutes}m {rem_s:02d}s"
    hours, rem_m = divmod(minutes, 60)
    if hours < 48:
        return f"{hours}h {rem_m:02d}m"
    days, rem_h = divmod(hours, 24)
    return f"{days}d {rem_h:02d}h"


def _status_badge_spec(summary: VrmSessionSummary) -> tuple[str, str]:
    """Return ``(display_text, qss_object_name)`` for the session status pill."""
    status = summary.status
    if status in ("recording", "finalizing"):
        return status.capitalize(), "statusBadgeOpen"
    if status == "open/interrupted":
        return "Open / Int.", "statusBadgeOpen"
    if status == "unreadable":
        return "Unreadable", "statusBadgeUnreadable"
    outcome = summary.outcome
    if outcome == "operator_stopped":
        return "Stopped", "statusBadgeOk"
    if outcome == "window_closed":
        return "Closed", "statusBadgeNeutral"
    if outcome in {"error", "aborted"}:
        return outcome.capitalize(), "statusBadgeUnreadable"
    return outcome, "statusBadgeNeutral"


def _session_key(summary: VrmSessionSummary) -> tuple[str, str, str, int]:
    return (
        str(summary.csv_path or ""),
        str(summary.manifest_path or ""),
        summary.session_id,
        summary.csv_offset,
    )


def _nearest_time_index(times: list[float], target: float) -> int:
    pos = bisect.bisect_left(times, target)
    if pos <= 0:
        return 0
    if pos >= len(times):
        return len(times) - 1
    before = pos - 1
    return before if (target - times[before]) <= (times[pos] - target) else pos


def _can_archive(summary: VrmSessionSummary | None, archive_dir: Path | None) -> tuple[bool, str]:
    if archive_dir is None or not str(archive_dir).strip():
        return False, "archive_dir is not configured. Set archive_dir in VRM logger config to enable archiving."
    if summary is None:
        return False, "Select a completed session to archive."
    if summary.status == "unreadable":
        return False, summary.reason or "Cannot archive an unreadable session."
    if summary.status == "open/interrupted" or summary.manifest_path is None or summary.manifest is None:
        return False, "Cannot archive an open/interrupted session without a finalized manifest."
    return (
        True,
        "Archive this completed session to the archive directory "
        "(new live sessions archive automatically when stopped).",
    )


class HistoryView(QtWidgets.QWidget):
    """Browse recorded VRM sessions, inspect baseline-subtracted decay plots, and archive older runs."""

    theme_changed = QtCore.Signal(str)
    sessions_changed = QtCore.Signal(object)
    recording_updated = QtCore.Signal(object)
    scan_started = QtCore.Signal()
    _archive_finished = QtCore.Signal(str)
    archive_completed = QtCore.Signal(str)

    def __init__(
        self,
        root: Path | str,
        archive_dir: Path | str | None = None,
        *,
        theme: str | None = None,
        include_simulated: bool = False,
        show_theme_toggle: bool = True,
        show_header_bar: bool | None = None,
        auto_refresh: bool = True,
        persist_layout: bool | None = None,
        persist_mode: bool | None = None,
        layout_settings: QtCore.QSettings | None = None,
        current_calibration: Callable[[], tuple[float, float, float, float]] | None = None,
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._root = Path(root)
        self._roots = (self._root,)
        self._scan = _HistoryJob(self)
        self._scan.ready.connect(self._scan_finished)
        self._detail = _HistoryJob(self)
        self._detail.ready.connect(self._detail_finished)
        self._recording: VrmSessionSummary | None = None
        self._table_pending = False
        self._archive_message = ""
        self._archive_dir: Path | None = (
            Path(archive_dir) if archive_dir is not None and str(archive_dir).strip() else None
        )
        self._include_simulated = bool(include_simulated)
        self._show_theme_toggle = bool(show_theme_toggle)
        self._show_header_bar = (
            bool(show_theme_toggle) if show_header_bar is None else bool(show_header_bar)
        )
        self._persist_layout = (parent is None) if persist_layout is None else bool(persist_layout)
        self._persist_mode = self._persist_layout if persist_mode is None else bool(persist_mode)
        self._layout_settings = layout_settings
        self._current_calibration = current_calibration
        self._using_current_calibration = False
        self._theme: str = resolve_theme() if theme is None else normalize_theme(theme)

        self._sessions: list[VrmSessionSummary] = []
        self._selected_summary: VrmSessionSummary | None = None
        self._selected_data: VrmSessionData | None = None
        self._current_report: SessionReport | None = None
        self._fallback_summary_state: tuple[str, str, str, str | None, Path | None] | None = None
        self._collapsed_sections: set[str] = set()

        self._archiving = False
        self._archive_thread: threading.Thread | None = None
        self._archive_finished.connect(
            self._on_archive_finished,
            QtCore.Qt.ConnectionType.QueuedConnection,
        )

        self._light_btn: QtWidgets.QPushButton | None = None
        self._dark_btn: QtWidgets.QPushButton | None = None
        self.layout_btn: QtWidgets.QPushButton | None = None
        self.layout_menu: QtWidgets.QMenu | None = None
        self.panels_menu: QtWidgets.QMenu | None = None
        self.reset_layout_action: QtGui.QAction | None = None

        self._build_ui()
        if self._persist_layout:
            self.restore_layout(settings=self._layout_settings, include_geometry=(parent is None))
        self.set_theme(self._theme, apply_app_stylesheet=(parent is None))
        if auto_refresh:
            self.refresh()
        else:
            self._update_archive_button()

    def set_display_unit(self, unit: str) -> None:
        self.unit_combo.setCurrentText(normalize_display_unit(unit))

    def display_unit(self) -> str:
        return self.unit_combo.currentText()

    def refresh_current_calibration(self) -> None:
        if self._using_current_calibration:
            self._render_plot()

    def set_root_dir(self, root: Path | str) -> None:
        self.set_roots(Path(root), [])

    def set_roots(self, current: Path, remembered: list[str]) -> bool:
        roots = tuple(dict.fromkeys([current, *map(Path, remembered)]))
        if roots == self._roots:
            return False
        self._scan.cancel()
        self._root, self._roots = current, roots
        self.root_label.setText(str(current) if len(roots) == 1 else "Current and recent CSV folders")
        self.root_label.setToolTip("\n".join(map(str, roots)))
        return True

    def set_archive_dir(self, archive_dir: Path | str | None) -> None:
        self._archive_dir = (
            Path(archive_dir) if archive_dir is not None and str(archive_dir).strip() else None
        )
        self._update_archive_button()

    @property
    def root_dir(self) -> Path:
        return self._root

    @property
    def archive_dir(self) -> Path | None:
        return self._archive_dir

    @property
    def current_theme(self) -> str:
        return self._theme

    @property
    def sessions(self) -> list[VrmSessionSummary]:
        return list(self._sessions)

    @property
    def selected_summary(self) -> VrmSessionSummary | None:
        return self._selected_summary

    @property
    def selected_report(self) -> SessionReport | None:
        return self._current_report

    @property
    def docks(self) -> tuple[QtWidgets.QDockWidget, ...]:
        return (self.sessions_dock, self.plot_dock, self.summary_dock)

    def _build_ui(self) -> None:
        palette = get_palette(self._theme)

        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # Optional standalone header bar (hidden when embedded in MainWindow's unified header)
        if self._show_header_bar:
            header_bar = QtWidgets.QFrame(self)
            header_bar.setObjectName("workspaceHeader")
            hdr_outer = QtWidgets.QVBoxLayout(header_bar)
            hdr_outer.setContentsMargins(0, 0, 0, 0)
            hdr_outer.setSpacing(0)

            gold_bar = QtWidgets.QFrame(header_bar)
            gold_bar.setObjectName("goldRule")
            gold_bar.setFixedHeight(3)
            hdr_outer.addWidget(gold_bar)

            hdr_row = QtWidgets.QHBoxLayout()
            hdr_row.setContentsMargins(14, 6, 14, 6)
            hdr_row.setSpacing(10)

            title = QtWidgets.QLabel("Session History", header_bar)
            title.setObjectName("title")
            hdr_row.addWidget(title)
            hdr_row.addStretch(1)

            (
                self.layout_btn,
                self.layout_menu,
                self.panels_menu,
                self.reset_layout_action,
            ) = make_layout_menu_button(header_bar, on_reset=self.reset_layout)
            hdr_row.addWidget(self.layout_btn)

            if self._show_theme_toggle:
                div = QtWidgets.QFrame(header_bar)
                div.setObjectName("headerDivider")
                div.setFixedSize(1, 18)
                hdr_row.addWidget(div)
                toggle_frame, self._light_btn, self._dark_btn = make_theme_toggle(
                    self._theme,
                    self._on_toggle_clicked,
                    parent=header_bar,
                )
                hdr_row.addWidget(toggle_frame)

            hdr_outer.addLayout(hdr_row)
            outer.addWidget(header_bar)

        dock_container = QtWidgets.QWidget(self)
        dock_container.setObjectName("scrollHost")
        dock_lay = QtWidgets.QVBoxLayout(dock_container)
        dock_lay.setContentsMargins(8, 8, 8, 8)
        dock_lay.setSpacing(0)

        self.dock_window = create_dock_host("historyDockHost", dock_container)
        dock_lay.addWidget(self.dock_window, stretch=1)
        outer.addWidget(dock_container, stretch=1)

        # ---------------- Dock 1: Session List & Controls ----------------
        self.count_badge = QtWidgets.QLabel("0 sessions")
        self.count_badge.setObjectName("metaBadge")
        self.count_badge.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)

        left_body = QtWidgets.QFrame()
        left_body.setObjectName("dockBody")
        left_body.setMinimumWidth(260)
        left_lay = QtWidgets.QVBoxLayout(left_body)
        left_lay.setContentsMargins(10, 8, 10, 10)
        left_lay.setSpacing(7)

        self.root_label = _ElidedLabel(str(self._root))
        self.root_label.setObjectName("subtitle")
        self.root_label.setToolTip(str(self._root))
        left_lay.addWidget(self.root_label)

        self.session_table = QtWidgets.QTableWidget(0, 4)
        self.session_table.setObjectName("historyTable")
        self.session_table.setHorizontalHeaderLabels(["Start", "Duration", "Rows", "Status"])
        self.session_table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.session_table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)
        self.session_table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.session_table.setAlternatingRowColors(True)
        self.session_table.setShowGrid(False)
        self.session_table.verticalHeader().setVisible(False)
        self.session_table.verticalHeader().setDefaultSectionSize(32)
        self.session_table.setHorizontalScrollMode(QtWidgets.QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.session_table.setVerticalScrollMode(QtWidgets.QAbstractItemView.ScrollMode.ScrollPerPixel)

        header = self.session_table.horizontalHeader()
        header.setHighlightSections(False)
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QtWidgets.QHeaderView.ResizeMode.Fixed)
        self.session_table.setColumnWidth(3, 102)
        self.session_table.itemSelectionChanged.connect(self._on_selection_changed)
        left_lay.addWidget(self.session_table, stretch=1)

        btn_row = QtWidgets.QHBoxLayout()
        btn_row.setSpacing(6)
        self.refresh_btn = QtWidgets.QPushButton("Refresh")
        self.refresh_btn.setToolTip("Rescan the session folders")
        self.open_folder_btn = QtWidgets.QPushButton("Open Folder")
        self.open_folder_btn.setToolTip("Open the selected session folder in the file manager")
        self.archive_btn = QtWidgets.QPushButton("Archive now")
        self.archive_btn.setObjectName("secondaryAccent")
        self.archive_btn.setEnabled(False)

        self.refresh_btn.clicked.connect(self.refresh)
        self.open_folder_btn.clicked.connect(self.open_selected_folder)
        self.archive_btn.clicked.connect(self.archive_selected)

        btn_row.addWidget(self.refresh_btn)
        btn_row.addWidget(self.open_folder_btn)
        btn_row.addStretch()
        btn_row.addWidget(self.archive_btn)
        left_lay.addLayout(btn_row)

        self.status_label = QtWidgets.QLabel("Ready")
        self.status_label.setObjectName("status")
        self.status_label.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.status_label.setWordWrap(True)
        left_lay.addWidget(self.status_label)

        self.sessions_dock = make_dock_widget(
            "Session History",
            "dock_history_sessions",
            left_body,
            self.dock_window,
            icon_color=palette.text_secondary,
            grip_color=palette.dock_grip,
            extra_title_widgets=(self.count_badge,),
        )

        # ---------------- Dock 2: Session Plot ----------------
        self.checksum_badge = QtWidgets.QLabel("No selection")
        self.checksum_badge.setObjectName("metaBadge")
        self.unit_badge = QtWidgets.QLabel("Volts - Baseline (V)")
        self.unit_badge.setObjectName("unitBadge")

        plot_body = QtWidgets.QFrame()
        plot_body.setObjectName("dockBody")
        plot_body.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Expanding,
            QtWidgets.QSizePolicy.Policy.Expanding,
        )
        plot_lay = QtWidgets.QVBoxLayout(plot_body)
        plot_lay.setContentsMargins(10, 8, 10, 10)
        plot_lay.setSpacing(6)

        plot_hdr = QtWidgets.QHBoxLayout()
        plot_hdr.setSpacing(8)
        self.plot_header_layout = plot_hdr
        self.detail_title = _ElidedLabel("Session Detail")
        self.detail_title.setObjectName("plotTitle")
        self.detail_title.setToolTip("Session Detail")
        plot_hdr.addWidget(self.detail_title, stretch=1)
        self.unit_combo = ContentComboBox(plot_body)
        self.unit_combo.addItems(["Volts", "Moment"])
        self.unit_combo.setAccessibleName("History display units")
        self.unit_combo.setVisible(False)
        self.unit_combo.currentTextChanged.connect(self._render_plot)

        (
            self.unit_toggle_frame,
            self.unit_toggle_volts_btn,
            self.unit_toggle_moment_btn,
        ) = make_unit_toggle(
            self.unit_combo.currentText(),
            self.set_display_unit,
            parent=plot_body,
        )
        self.unit_toggle_group = self.unit_toggle_volts_btn.group()
        self.unit_combo.currentTextChanged.connect(
            lambda unit: sync_unit_toggle(
                self.unit_toggle_volts_btn,
                self.unit_toggle_moment_btn,
                unit,
            )
        )

        def _history_tooltip(t: float, x: float, y: float, z: float, unit_suffix: str) -> str:
            return (
                f"t = {t:.3f} s\n"
                f"dX: {x:+.5g} {unit_suffix}\n"
                f"dY: {y:+.5g} {unit_suffix}\n"
                f"dZ: {z:+.5g} {unit_suffix}"
            )

        self.plot_panel = MultiAxisPlotWidget(
            palette,
            overlay_left_label="Voltage - Baseline (V)",
            unit_suffix="V",
            settings_key=PLOT_MODE_KEY_HISTORY,
            persist_mode=self._persist_mode,
            settings=self._layout_settings,
            tooltip_formatter=_history_tooltip,
            handle_overlay_hover=True,
        )
        self.plot = self.plot_panel.plot_overlay
        self.curve_x = self.plot_panel.curve_x_overlay
        self.curve_y = self.plot_panel.curve_y_overlay
        self.curve_z = self.plot_panel.curve_z_overlay
        self.plot_x = self.plot_panel.plot_x
        self.plot_y = self.plot_panel.plot_y
        self.plot_z = self.plot_panel.plot_z
        self.plot_mode_separate_btn = self.plot_panel.separate_btn
        self.plot_mode_overlay_btn = self.plot_panel.overlay_btn
        self.plot_auto_btn = self.plot_panel.auto_btn

        for control in self.plot_panel.header_widgets():
            plot_hdr.addWidget(control)
        plot_hdr.addWidget(self.unit_toggle_frame)
        plot_lay.addLayout(plot_hdr)

        plot_frame = QtWidgets.QFrame()
        plot_frame.setObjectName("plotFrame")
        pf_lay = QtWidgets.QVBoxLayout(plot_frame)
        pf_lay.setContentsMargins(4, 4, 4, 4)
        pf_lay.addWidget(self.plot_panel)
        plot_lay.addWidget(plot_frame, stretch=1)

        self.plot_dock = make_dock_widget(
            "Session Plot",
            "dock_history_plot",
            plot_body,
            self.dock_window,
            icon_color=palette.text_secondary,
            grip_color=palette.dock_grip,
            extra_title_widgets=(self.checksum_badge, self.unit_badge),
        )

        # ---------------- Dock 3: Structured Session Summary ----------------
        self.copy_summary_btn = QtWidgets.QPushButton("Copy as text")
        self.copy_summary_btn.setObjectName("compactAction")
        self.copy_summary_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.copy_summary_btn.setToolTip("Copy plain-text session summary to the clipboard")
        self.copy_summary_btn.setEnabled(False)
        self.copy_summary_btn.clicked.connect(self.copy_summary_as_text)

        summary_body = QtWidgets.QFrame()
        summary_body.setObjectName("dockBody")
        summary_body.setMinimumHeight(120)
        sum_lay = QtWidgets.QVBoxLayout(summary_body)
        sum_lay.setContentsMargins(8, 8, 8, 8)
        sum_lay.setSpacing(0)

        self.summary_box = QtWidgets.QTextBrowser()
        self.summary_box.setObjectName("historySummary")
        self.summary_box.setReadOnly(True)
        self.summary_box.setOpenLinks(False)
        self.summary_box.setOpenExternalLinks(False)
        self.summary_box.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.summary_box.setWordWrapMode(QtGui.QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self.summary_box.setMinimumHeight(100)
        self.summary_box.anchorClicked.connect(self._on_summary_anchor_clicked)
        sum_lay.addWidget(self.summary_box, stretch=1)

        self.summary_dock = make_dock_widget(
            "Session Summary",
            "dock_history_summary",
            summary_body,
            self.dock_window,
            icon_color=palette.text_secondary,
            grip_color=palette.dock_grip,
            extra_title_widgets=(self.copy_summary_btn,),
        )

        self._apply_default_layout()
        if self.panels_menu is not None:
            for dock in self.docks:
                self.panels_menu.addAction(dock.toggleViewAction())

    def _apply_default_layout(self) -> None:
        """Arrange docks in the default layout: sessions left, plot right, summary below plot."""
        for dock in self.docks:
            dock.setFloating(False)
            self.dock_window.removeDockWidget(dock)

        self.dock_window.addDockWidget(QtCore.Qt.DockWidgetArea.LeftDockWidgetArea, self.sessions_dock)
        self.dock_window.addDockWidget(QtCore.Qt.DockWidgetArea.RightDockWidgetArea, self.plot_dock)
        self.dock_window.addDockWidget(QtCore.Qt.DockWidgetArea.RightDockWidgetArea, self.summary_dock)
        self.dock_window.splitDockWidget(
            self.plot_dock,
            self.summary_dock,
            QtCore.Qt.Orientation.Vertical,
        )

        for dock in self.docks:
            dock.show()

        self.dock_window.resizeDocks(
            [self.sessions_dock, self.plot_dock],
            [420, 960],
            QtCore.Qt.Orientation.Horizontal,
        )
        self.dock_window.resizeDocks(
            [self.plot_dock, self.summary_dock],
            [405, 395],
            QtCore.Qt.Orientation.Vertical,
        )

    def reset_layout(self) -> None:
        """Reset History view docks back to the default positions, sizes, and visibility."""
        self._apply_default_layout()

    def save_layout(
        self,
        *,
        settings: QtCore.QSettings | None = None,
        include_geometry: bool | None = None,
    ) -> None:
        """Persist the History dock state (and optional standalone geometry) to QSettings."""
        use_geom = (self.parent() is None) if include_geometry is None else bool(include_geometry)
        save_dock_layout(
            self.dock_window,
            LAYOUT_KEY_HISTORY,
            LAYOUT_KEY_HISTORY_VERSION,
            settings=settings if settings is not None else self._layout_settings,
            geometry_widget=self if use_geom else None,
            geometry_key=LAYOUT_KEY_HISTORY_GEOMETRY if use_geom else None,
            version=LAYOUT_VERSION,
        )

    def restore_layout(
        self,
        *,
        settings: QtCore.QSettings | None = None,
        include_geometry: bool | None = None,
    ) -> bool:
        """Restore saved History dock state from QSettings; discard stale versions."""
        use_geom = (self.parent() is None) if include_geometry is None else bool(include_geometry)
        restored = restore_dock_layout(
            self.dock_window,
            LAYOUT_KEY_HISTORY,
            LAYOUT_KEY_HISTORY_VERSION,
            settings=settings if settings is not None else self._layout_settings,
            geometry_widget=self if use_geom else None,
            geometry_key=LAYOUT_KEY_HISTORY_GEOMETRY if use_geom else None,
            version=LAYOUT_VERSION,
        )
        if not restored:
            self._apply_default_layout()
        return restored

    def cancel_jobs(self) -> None:
        self._scan.cancel()
        self._detail.cancel()

    def closeEvent(self, event: QtGui.QCloseEvent) -> None:  # noqa: N802
        self.cancel_jobs()
        if self._persist_layout:
            self.save_layout(settings=self._layout_settings, include_geometry=(self.parent() is None))
        super().closeEvent(event)

    def _on_toggle_clicked(self, chosen: str) -> None:
        self.set_theme(chosen, apply_app_stylesheet=True)

    def _apply_embedded_theme(self, theme: str) -> None:
        """Called by UMN Soft's apply_theme(window, theme) when embedded inside MainWindow."""
        self.set_theme(theme, apply_app_stylesheet=False)

    def set_theme(self, theme: str, *, apply_app_stylesheet: bool = True) -> str:
        """Switch HistoryView between UMN Soft 'light' and 'dark' themes at runtime."""
        resolved = normalize_theme(theme)
        self._theme = resolved
        palette = get_palette(resolved)

        if apply_app_stylesheet:
            app = QtWidgets.QApplication.instance()
            if app is not None:
                app.setStyle("Fusion")
                ui_font = choose_ui_font(9.2)
                app.setFont(ui_font)
                self.setFont(ui_font)
                app.setStyleSheet(build_stylesheet(palette))
            else:
                self.setStyleSheet(build_stylesheet(palette))

        if self._light_btn is not None and self._dark_btn is not None:
            sync_theme_toggle(self._light_btn, self._dark_btn, resolved)

        refresh_dock_title_bars(self, palette.text_secondary, palette.dock_grip)

        self.plot_panel.apply_palette(palette)

        self._render_summary()
        self.theme_changed.emit(resolved)
        return resolved

    apply_theme = set_theme

    def _render_summary(self) -> None:
        palette = get_palette(self._theme)
        scroll_bar = self.summary_box.verticalScrollBar()
        scroll_pos = scroll_bar.value() if scroll_bar is not None else 0

        if self._current_report is not None:
            html_doc = render_session_report_html(
                self._current_report,
                palette,
                collapsed_sections=self._collapsed_sections,
            )
        elif self._fallback_summary_state is not None:
            title, message, tone, badge_text, path = self._fallback_summary_state
            html_doc = render_message_html(
                title,
                message,
                palette,
                tone=tone,
                badge_text=badge_text,
                path=path,
            )
        else:
            html_doc = render_message_html(
                "Session Summary",
                "Select a session to inspect its timing, per-axis statistics, and integrity report.",
                palette,
                tone="neutral",
            )

        self.summary_box.setHtml(html_doc)
        if scroll_bar is not None:
            scroll_bar.setValue(min(scroll_pos, scroll_bar.maximum()))

    def _on_summary_anchor_clicked(self, url: QtCore.QUrl) -> None:
        raw = url.toString()
        if raw.startswith("toggle:"):
            section_id = raw.split(":", 1)[1].strip()
            if section_id:
                if section_id in self._collapsed_sections:
                    self._collapsed_sections.remove(section_id)
                else:
                    self._collapsed_sections.add(section_id)
                self._render_summary()

    def copy_summary_as_text(self) -> str:
        """Copy the plain-text ``summarize(data)`` output for the selected session to the clipboard."""
        if self._selected_data is None:
            return ""
        text = summarize(self._selected_data)
        clipboard = QtWidgets.QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(text)
        self.status_label.setText("Copied session summary to clipboard.")
        return text

    def refresh(self) -> None:
        """Snapshot the inputs on the GUI thread. Workers only touch files and data."""
        roots, simulated = self._roots, self._include_simulated
        self.scan_started.emit()
        self._scan.submit(lambda: scan_folders(roots, include_simulated=simulated))

    def _scan_finished(self, result) -> None:
        message, self._archive_message = self._archive_message, ""
        if isinstance(result, Exception):
            self.status_label.setText(f"Scan failed: {result}")
            self.sessions_changed.emit(self._sessions)
            return
        self._set_sessions(result)
        if message:
            self.status_label.setText(message)
            self.status_label.setToolTip(message)

    def set_recording(self, summary: VrmSessionSummary | None) -> None:
        self._recording = summary
        sessions = [s for s in self._sessions if s.status not in ("recording", "finalizing")]
        if summary is None and self._selected_summary and self._selected_summary.status == "recording":
            # Keep the selection until the new manifest arrives with the same session ID.
            sessions.insert(0, replace(self._selected_summary, status="finalizing"))
        self._set_sessions(sessions)

    def update_recording(self, count: int, elapsed: float) -> None:
        if self._recording is None:
            return
        self._recording = replace(
            self._recording, row_count=count,
            session_end_utc=self._recording.session_start_utc + timedelta(seconds=elapsed),
        )
        self._sessions[0] = self._recording
        if self._selected_summary and self._selected_summary.status == "recording":
            self._selected_summary = self._recording
        self.recording_updated.emit(self._recording)
        if not self._table_pending:
            self.session_table.item(0, 1).setText(_format_duration(self._recording))
            self.session_table.item(0, 2).setText(f"{count:,}")

    def _set_sessions(self, sessions: list[VrmSessionSummary]) -> None:
        if self._recording:
            # Replace just the unfinalized tail, preserving earlier manifests.
            sessions = [self._recording] + [
                s for s in sessions if s.manifest_path or s.csv_path != self._recording.csv_path
            ]
        self._sessions = sessions
        self._table_pending = True
        self.sessions_changed.emit(sessions)
        # Don't create table widgets or load the first CSV behind the Live page.
        if self._show_header_bar or not self.isHidden():
            self.populate_table()

    def populate_table(self, target: VrmSessionSummary | None = None) -> None:
        """Materialize the shared scan only when the History page needs it."""
        if not self._table_pending:
            if target is not None:
                self.select_session(_session_key(target))
            return
        self._table_pending = False
        previous = target or self._selected_summary
        previous_key = _session_key(previous) if previous else None
        sessions = self._sessions

        self.count_badge.setText(
            "1 session" if len(sessions) == 1 else f"{len(sessions)} sessions"
        )

        self.session_table.blockSignals(True)
        self.session_table.setRowCount(len(sessions))
        target_row = -1
        first_readable_row = -1

        for row_idx, summary in enumerate(sessions):
            if previous_key == _session_key(summary) or (
                previous and previous.status == "finalizing" and previous.session_id == summary.session_id
            ):
                target_row = row_idx
            if first_readable_row < 0 and summary.status != "unreadable":
                first_readable_row = row_idx

            start_text, start_tip = _format_local_start(summary)
            duration_text = _format_duration(summary)
            rows_text = "\u2014" if summary.row_count is None else f"{summary.row_count:,}"
            badge_text, badge_obj = _status_badge_spec(summary)

            if summary.status == "unreadable":
                row_tooltip = summary.reason or "Unreadable session file"
            elif summary.reason:
                row_tooltip = f"{summary.path.name} \u2014 {summary.reason}"
            else:
                row_tooltip = f"{summary.path.name} ({start_tip})"

            start_item = QtWidgets.QTableWidgetItem(start_text)
            dur_item = QtWidgets.QTableWidgetItem(duration_text)
            dur_item.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter)
            rows_item = QtWidgets.QTableWidgetItem(rows_text)
            rows_item.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter)
            status_item = QtWidgets.QTableWidgetItem("")

            for col, item in enumerate((start_item, dur_item, rows_item, status_item)):
                item.setToolTip(row_tooltip)
                self.session_table.setItem(row_idx, col, item)

            # Muted pill badge in the Status column (transparent to mouse so row click & tooltip work cleanly)
            badge_host = QtWidgets.QWidget()
            badge_host.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            badge_host.setStyleSheet("background: transparent;")
            badge_lay = QtWidgets.QHBoxLayout(badge_host)
            badge_lay.setContentsMargins(4, 2, 4, 2)
            badge_lay.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)

            badge_lbl = QtWidgets.QLabel(badge_text, badge_host)
            badge_lbl.setObjectName(badge_obj)
            badge_lbl.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
            badge_lbl.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
            badge_lay.addWidget(badge_lbl)
            self.session_table.setCellWidget(row_idx, 3, badge_host)

        self.session_table.blockSignals(False)

        if not sessions:
            self._clear_detail("No VRM sessions found in the selected folders.")
            self.status_label.setText("No sessions found")
            self.status_label.setToolTip(self.root_label.toolTip())
            self._update_archive_button()
            return

        if target_row < 0:
            target_row = first_readable_row if first_readable_row >= 0 else 0
        self.select_row(target_row)
        folder_name = self._root.name or str(self._root)
        if len(self._roots) > 1:
            folder_name = "current and recent folders"
        self.status_label.setText(
            f"Loaded {len(sessions)} session{'s' if len(sessions) != 1 else ''} from {folder_name}"
        )
        self.status_label.setToolTip(self.root_label.toolTip())

    def select_session(self, key: tuple[str, str, str, int]) -> bool:
        for row, summary in enumerate(self._sessions):
            if _session_key(summary) == key:
                if self._table_pending:
                    self.populate_table(summary)
                else:
                    self.select_row(row)
                return True
        return False

    def select_row(self, row_index: int) -> None:
        if 0 <= row_index < len(self._sessions):
            if self._table_pending:
                self.populate_table(self._sessions[row_index])
                return
            self.session_table.selectRow(row_index)
            self.session_table.scrollToItem(self.session_table.item(row_index, 0))
            if self._selected_summary is not self._sessions[row_index]:
                self._display_session(self._sessions[row_index])

    def _on_selection_changed(self) -> None:
        selected_rows = self.session_table.selectionModel().selectedRows()
        if not selected_rows:
            self._clear_detail("Select a session on the left to inspect its decay plot and summary.")
            self._update_archive_button()
            return
        row_idx = selected_rows[0].row()
        if 0 <= row_idx < len(self._sessions):
            self._display_session(self._sessions[row_idx])

    def _clear_detail(
        self,
        message: str,
        *,
        title: str = "Session Summary",
        tone: str = "neutral",
        badge_text: str | None = None,
        path: Path | None = None,
    ) -> None:
        self._detail.cancel()
        self._selected_summary = None
        self._selected_data = None
        self._current_report = None
        self._fallback_summary_state = (title, message, tone, badge_text, path)
        self.copy_summary_btn.setEnabled(False)
        self._clear_plot()
        self.detail_title.setText("Session Detail")
        self.detail_title.setToolTip("Session Detail")
        self.checksum_badge.setText("No selection")
        self._render_summary()

    def _display_session(self, summary: VrmSessionSummary) -> None:
        self._detail.cancel()
        self._selected_summary = summary
        self._selected_data = None
        self._current_report = None
        self.copy_summary_btn.setEnabled(False)
        self._update_archive_button()

        label_name = summary.path.name
        if summary.session_id:
            label_name = f"{label_name}  ({summary.session_id[:_SHORT_ID_LEN]})"
        self.detail_title.setText(label_name)
        self.detail_title.setToolTip(label_name)

        if summary.status == "unreadable":
            self._clear_plot()
            self.checksum_badge.setText("Unreadable")
            reason = summary.reason or "Session file could not be parsed."
            self._fallback_summary_state = (
                summary.path.name,
                reason,
                "rose",
                "Unreadable",
                summary.path,
            )
            self._render_summary()
            self.status_label.setText(f"Unreadable session: {reason}")
            return

        self._clear_plot()
        recording = summary.status == "recording"
        pending = recording or summary.status == "finalizing"
        label = summary.status.capitalize() if pending else "Loading…"
        self.checksum_badge.setText(label)
        self._fallback_summary_state = (
            summary.path.name, "Recording continues in Live." if recording else label,
            "neutral", label, summary.path,
        )
        self._render_summary()
        if not pending:
            self._detail.submit(lambda: _load_detail(summary))

    def _detail_finished(self, result) -> None:
        summary = self._selected_summary
        if summary is None:
            return
        if isinstance(result, Exception):
            exc = result
            self._clear_plot()
            self.checksum_badge.setText("Load error")
            self._fallback_summary_state = (
                summary.path.name,
                f"Unable to load session: {exc}",
                "rose",
                "Load Error",
                summary.path,
            )
            self._render_summary()
            self.status_label.setText(f"Could not load session: {exc}")
            return

        data, self._current_report = result
        self._selected_data = data
        self._fallback_summary_state = None
        self.copy_summary_btn.setEnabled(True)

        self._render_plot()

        if summary.status == "open/interrupted":
            self.checksum_badge.setText("Open / Interrupted")
        else:
            self.checksum_badge.setText(f"Checksum: {data.checksum_status}")

        self._render_summary()

    def _clear_plot(self) -> None:
        self._selected_data = None
        self._render_plot()

    def _moment_calibration(self) -> tuple[float, float, float, float]:
        manifest = self._selected_data.summary.manifest if self._selected_data else None
        recorded = (manifest or {}).get("calibration", {})
        try:
            x = float(recorded["x"])
            y = float(recorded["y"])
            z = float(recorded["z"])
            rf = float(recorded["range_factor"])
            if all(math.isfinite(value) for value in (x, y, z, rf)):
                return x, y, z, rf
        except (KeyError, TypeError, ValueError, OverflowError):
            pass
        self._using_current_calibration = True
        if self._current_calibration is not None:
            return self._current_calibration()
        config = load_config()
        return config.calibration_x, config.calibration_y, config.calibration_z, config.range_fact

    def _render_plot(self) -> None:
        unit = self.display_unit()
        self._using_current_calibration = False
        rows = self._selected_data.rows if self._selected_data else []
        times = [float(row["time_s"]) for row in rows]
        factors = (1.0, 1.0, 1.0)
        if unit == "Moment":
            if any(row["display_unit"] != unit for row in rows):
                cx, cy, cz, rf = self._moment_calibration()
                factors = (cx * rf, cy * rf, cz * rf)
            badge = "Moment - current calibration" if self._using_current_calibration else "Moment (emu)"
        else:
            badge = "Volts - Baseline (V)"

        # Units can change during recording. Use the display columns directly
        # for matching rows. To recover volts from moment, use raw - baseline
        # rather than dividing by a possibly zero or changed calibration.
        def components(axis: str, factor: float) -> list[float]:
            display, volts, baseline = f"{axis}_display", f"{axis}_volts", f"{axis}_baseline_v"
            values = []
            for row in rows:
                value = float(row[display])
                if row["display_unit"] != unit and math.isfinite(value):
                    if unit == "Moment":
                        value *= factor
                    else:
                        value = float(row[volts]) - float(row[baseline])
                values.append(value)
            return values

        xs, ys, zs = (components(axis, factor) for axis, factor in zip("xyz", factors))
        self.unit_badge.setText(badge)
        self.plot_panel.set_unit(unit)
        QtWidgets.QToolTip.hideText()
        self.plot_panel.set_data(times, xs, ys, zs, reset_view=True)

    def _update_archive_button(self) -> None:
        if self._archiving:
            self.archive_btn.setEnabled(False)
            self.archive_btn.setToolTip("Archiving session in background...")
            return
        enabled, tooltip = _can_archive(self._selected_summary, self._archive_dir)
        self.archive_btn.setEnabled(enabled)
        self.archive_btn.setToolTip(tooltip)

    def open_selected_folder(self) -> None:
        """Open the selected session's directory (or root) in the OS file explorer."""
        if self._selected_summary is not None:
            folder = self._selected_summary.path.parent
        else:
            folder = self._root
        url = QtCore.QUrl.fromLocalFile(str(folder.resolve()))
        opened = QtGui.QDesktopServices.openUrl(url)
        if opened:
            self.status_label.setText(f"Opened folder: {folder}")
        else:
            self.status_label.setText(f"Could not open folder: {folder}")

    def archive_selected(self) -> None:
        """Archive the currently selected completed session on a background worker thread."""
        if self._archiving:
            return
        summary = self._selected_summary
        enabled, reason = _can_archive(summary, self._archive_dir)
        if not enabled or summary is None or summary.manifest_path is None or self._archive_dir is None:
            self.status_label.setText(reason)
            return

        manifest_path = summary.manifest_path
        archive_dir = self._archive_dir
        self._archiving = True
        self.archive_btn.setEnabled(False)
        self.archive_btn.setToolTip("Archiving session in background...")
        self.status_label.setText("Archiving session...")

        def _run() -> None:
            message = _archive.archive_and_commit(manifest_path, archive_dir)
            try:
                self._archive_finished.emit(message)
            except RuntimeError:
                pass  # The widget may have been destroyed before completion.

        worker = threading.Thread(target=_run, name="VRM history archive", daemon=True)
        self._archive_thread = worker
        worker.start()

    @QtCore.Slot(str)
    def _on_archive_finished(self, message: str) -> None:
        self._archiving = False
        self._archive_thread = None
        self._archive_message = message
        self.refresh()
        self.status_label.setText(message)
        self.status_label.setToolTip(message)
        self._update_archive_button()
        self.archive_completed.emit(message)

__all__ = ["HISTORY_DOCK_OBJECT_NAMES", "HistoryView"]
