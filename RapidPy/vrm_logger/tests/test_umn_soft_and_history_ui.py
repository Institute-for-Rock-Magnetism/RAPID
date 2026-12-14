from __future__ import annotations

import csv
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest
from PySide6 import QtCore, QtGui, QtWidgets

from vrm_logger import app as vrm_app
from vrm_logger import archive as vrm_archive
from vrm_logger import dock_utils
from vrm_logger.designs import DESIGNS, get_design, resolve_theme
from vrm_logger.designs.umn_soft import (
    DARK_PALETTE,
    LIGHT_PALETTE,
    LIVE_DOCK_OBJECT_NAMES,
    apply_theme,
    current_theme,
)
from vrm_logger.history import load_session, summarize
from vrm_logger.history_view import HISTORY_DOCK_OBJECT_NAMES, HistoryView, _nearest_time_index
from vrm_logger.session_manifest import write_vrm_output_manifest


START = datetime(2026, 12, 8, 18, 0, 0, tzinfo=timezone.utc).timestamp()
HEADER = (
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
)


def _srgb_luminance(hex_color: str) -> float:
    raw = hex_color.lstrip("#")[:6]
    channels = [int(raw[i : i + 2], 16) / 255.0 for i in (0, 2, 4)]
    linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def _contrast_ratio(fg: str, bg: str) -> float:
    l1, l2 = _srgb_luminance(fg), _srgb_luminance(bg)
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


def _write_rows(path: Path, start: float, samples: list[tuple[float, float, float, float]], *, append: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    bx, by, bz = (0.01, -0.05, 1.0)
    with path.open("a" if append else "w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        if not append:
            writer.writerow(HEADER)
        for elapsed, dx, dy, dz in samples:
            local = datetime.fromtimestamp(start + elapsed).isoformat(sep=" ", timespec="milliseconds")
            writer.writerow((elapsed, local, bx + dx, by + dy, bz + dz, bx, by, bz, dx, dy, dz, "Volts"))


def _finalize(path: Path, session_id: str, start: float, count: int, *, mode: str = "new", duration: float = 60.0) -> Path:
    return write_vrm_output_manifest(
        path,
        session_id=session_id,
        session_start_epoch=start,
        session_end_epoch=start + duration,
        outcome="operator_stopped",
        row_count=count,
        write_mode=mode,
        interval_s=10.0,
        spacing_mode="Linear",
        display_unit="Volts",
        baseline_volts=(0.01, -0.05, 1.0),
        calibration={"x": -3.41, "y": -3.47, "z": -2.516, "range_factor": 1e-5},
        device_port="COM3",
        provenance="live_hardware",
    )


def _wait_until(qapp: QtWidgets.QApplication, predicate, timeout_s: float = 5.0) -> None:
    deadline = time.monotonic() + timeout_s
    while not predicate():
        qapp.processEvents()
        if time.monotonic() >= deadline:
            pytest.fail("Timed out waiting for Qt/worker condition")
        time.sleep(0.01)


@pytest.fixture
def qapp(monkeypatch, tmp_path):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("RAPID_CONFIG", str(tmp_path / "station.json"))
    monkeypatch.setattr("vrm_logger.config.CONFIG_FILE", tmp_path / "vrm.json")

    def unexpected_serial_client():
        pytest.fail("Tests must never open a real serial client")

    monkeypatch.setattr(vrm_app, "SquidSerialClient", unexpected_serial_client)
    ini_path = tmp_path / "test_layout_settings.ini"
    monkeypatch.setattr(
        dock_utils,
        "make_layout_settings",
        lambda: QtCore.QSettings(str(ini_path), QtCore.QSettings.Format.IniFormat),
    )
    application = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    yield application
    application.processEvents()


def test_design_registry_includes_umn_soft_without_breaking_1_to_5():
    assert set(DESIGNS) == {1, 2, 3, 4, 5, 6}
    assert get_design(1).slug == "refined_maroon"
    assert get_design(5).slug == "operator_dashboard"
    spec = get_design("umn_soft")
    assert spec is DESIGNS[6]
    assert spec.name == "UMN Soft"
    assert spec.themes == ("light", "dark")
    assert spec.default_theme == "light"
    assert spec.theme_cli_option == "--theme"
    assert spec.apply_theme is apply_theme


def test_resolve_theme_precedence():
    assert resolve_theme(env={}, argv=[]) == "light"
    assert resolve_theme(env={"VRM_THEME": "dark"}, argv=[]) == "dark"
    assert resolve_theme(env={"VRM_THEME": "DARK"}, argv=[]) == "dark"
    assert resolve_theme(env={"VRM_THEME": "dark"}, argv=["--theme", "light"]) == "light"
    assert resolve_theme(env={"VRM_THEME": "light"}, argv=["--theme=dark"]) == "dark"
    assert resolve_theme("dark", env={"VRM_THEME": "light"}, argv=["--theme", "light"]) == "dark"
    with pytest.raises(ValueError, match="Unknown VRM theme"):
        resolve_theme(env={"VRM_THEME": "neon"}, argv=[])


def test_palettes_meet_wcag_aa_contrast():
    for palette in (LIGHT_PALETTE, DARK_PALETTE):
        pairs = [
            (palette.text_primary, palette.canvas),
            (palette.text_primary, palette.card),
            (palette.text_primary, palette.section_bg),
            (palette.text_secondary, palette.card),
            (palette.text_secondary, palette.section_bg),
            (palette.maroon, palette.card),
            (palette.maroon, palette.section_bg),
            (palette.maroon_on_primary, palette.maroon_btn_bg),
            (palette.maroon_on_primary, palette.maroon_hover),
            (palette.gold_text, palette.gold_panel_bg),
            (palette.danger_text, palette.danger_bg),
            (palette.axis_text, palette.plot_bg),
            (palette.legend_text, palette.legend_bg),
            (palette.trace_x, palette.plot_bg),
            (palette.trace_y, palette.plot_bg),
            (palette.trace_z, palette.plot_bg),
            (palette.badge_ok_text, palette.badge_ok_bg),
            (palette.badge_open_text, palette.badge_open_bg),
            (palette.badge_unreadable_text, palette.badge_unreadable_bg),
        ]
        for fg, bg in pairs:
            assert _contrast_ratio(fg, bg) >= 4.5, (
                f"{palette.theme}: low contrast ({_contrast_ratio(fg, bg):.2f}:1) for {fg} on {bg}"
            )


def test_umn_soft_live_window_runtime_theme_switch(qapp, monkeypatch):
    monkeypatch.setenv("VRM_THEME", "light")
    window = vrm_app.MainWindow(design="umn_soft", force_simulated=True)
    try:
        assert current_theme(window) == "light"
        assert window.plot.backgroundBrush().color().name().lower() == LIGHT_PALETTE.plot_bg.lower()
        assert window.curve_x.opts["pen"].color().name().lower() == LIGHT_PALETTE.trace_x.lower()

        window.theme_toggle_dark_btn.click()
        qapp.processEvents()

        assert current_theme(window) == "dark"
        assert DARK_PALETTE.canvas in qapp.styleSheet()
        assert window.plot.backgroundBrush().color().name().lower() == DARK_PALETTE.plot_bg.lower()
        assert window.curve_x.opts["pen"].color().name().lower() == DARK_PALETTE.trace_x.lower()
        assert window.curve_y.opts["pen"].color().name().lower() == DARK_PALETTE.trace_y.lower()
        assert window.curve_z.opts["pen"].color().name().lower() == DARK_PALETTE.trace_z.lower()
        assert window._design_hooks.plot_label_style["color"] == DARK_PALETTE.axis_text

        window.theme_toggle_light_btn.click()
        qapp.processEvents()

        assert current_theme(window) == "light"
        assert LIGHT_PALETTE.canvas in qapp.styleSheet()
        assert window.plot.backgroundBrush().color().name().lower() == LIGHT_PALETTE.plot_bg.lower()
        assert window.curve_x.opts["pen"].color().name().lower() == LIGHT_PALETTE.trace_x.lower()
    finally:
        window.close()
        qapp.processEvents()


def test_history_view_displays_sessions_tooltips_plot_and_archives(qapp, tmp_path):
    root = tmp_path / "sessions"
    archive_dir = tmp_path / "archive"

    # Appended pair in one CSV
    shared = root / "series.csv"
    _write_rows(shared, START, [(0.0, 0.002, -0.001, 0.0005), (10.0, 0.0015, -0.0008, 0.0004)])
    _finalize(shared, "first-1111", START, 2, mode="new", duration=10.0)
    _write_rows(shared, START + 1000, [(0.0, 0.004, -0.002, 0.001), (20.0, 0.003, -0.0015, 0.0008)], append=True)
    _finalize(shared, "second-2222", START + 1000, 2, mode="append", duration=20.0)

    # Open session without manifest
    open_csv = root / "open.csv"
    _write_rows(open_csv, START + 2000, [(0.0, 0.001, -0.001, 0.0002)])
    os.utime(open_csv, (START + 2000, START + 2000))

    # Unreadable file
    bad_csv = root / "bad.csv"
    _write_rows(bad_csv, START + 500, [(0.0, 0.001, 0.0, 0.0)])
    with bad_csv.open("ab") as handle:
        handle.write(b"2.0,not_enough_columns\n")
    os.utime(bad_csv, (START + 500, START + 500))

    view = HistoryView(root, archive_dir, theme="light")
    try:
        _wait_until(qapp, lambda: view.session_table.rowCount() == 4)
        assert view.session_table.rowCount() == 4
        assert view.status_label.text() == "Loaded 4 sessions from sessions"
        by_status = {s.status: idx for idx, s in enumerate(view.sessions)}
        assert "open/interrupted" in by_status
        assert "unreadable" in by_status

        # Unreadable row: tooltip shows reason, Archive button disabled
        bad_idx = by_status["unreadable"]
        bad_summary = view.sessions[bad_idx]
        assert bad_summary.reason
        for col in range(4):
            assert bad_summary.reason in view.session_table.item(bad_idx, col).toolTip()
        view.select_row(bad_idx)
        assert not view.archive_btn.isEnabled()

        # Open session: Archive button disabled, still plots and summarizes
        open_idx = by_status["open/interrupted"]
        view.select_row(open_idx)
        _wait_until(qapp, lambda: view.selected_report is not None)
        assert not view.archive_btn.isEnabled()
        open_plain = view.summary_box.toPlainText()
        assert "Open / Interrupted" in open_plain
        assert "open/interrupted" in open_plain

        # Completed appended session: Archive button enabled, baseline-subtracted values plotted
        comp_idx = next(i for i, s in enumerate(view.sessions) if s.session_id == "second-2222")
        view.select_row(comp_idx)
        _wait_until(qapp, lambda: view.selected_report is not None)
        assert view.archive_btn.isEnabled()
        x_data, y_data = view.curve_x.getData()
        assert list(x_data) == pytest.approx([0.0, 20.0])
        assert list(y_data) == pytest.approx([0.004, 0.003])
        assert "Checksum: verified" in view.summary_box.toPlainText()

        # Archive now creates the archive CSV + manifest asynchronously and updates status line
        done: list[str] = []
        view.archive_completed.connect(done.append)
        view.archive_btn.click()
        _wait_until(qapp, lambda: bool(done))
        assert "Archived VRM session to" in view.status_label.text()
        archived_csvs = list(archive_dir.rglob("*.csv"))
        assert len(archived_csvs) == 1

        # Runtime theme switching updates plot background and traces without losing data
        view.set_theme("dark")
        assert view.current_theme == "dark"
        assert view.plot.backgroundBrush().color().name().lower() == DARK_PALETTE.plot_bg.lower()
        assert view.curve_x.opts["pen"].color().name().lower() == DARK_PALETTE.trace_x.lower()
        assert list(view.curve_x.getData()[1]) == pytest.approx([0.004, 0.003])
    finally:
        view.close()
        qapp.processEvents()


def test_nearest_time_index_bisect():
    times = [0.0, 5.0, 12.0, 25.0]
    assert _nearest_time_index(times, -3.0) == 0
    assert _nearest_time_index(times, 0.0) == 0
    assert _nearest_time_index(times, 2.4) == 0
    assert _nearest_time_index(times, 2.6) == 1
    assert _nearest_time_index(times, 8.5) == 1
    assert _nearest_time_index(times, 8.6) == 2
    assert _nearest_time_index(times, 100.0) == 3
    assert _nearest_time_index([4.2], 0.0) == 0
    assert _nearest_time_index([4.2], 9.0) == 0


def test_cli_parse_theme_and_help(capsys):
    args, qt_args = vrm_app._parse_cli_args(
        ["--design", "6", "--theme", "dark", "-platform", "offscreen"]
    )
    assert args.design == "6"
    assert args.theme == "dark"
    assert "--theme" not in qt_args
    assert "dark" not in qt_args
    assert qt_args == ["-platform", "offscreen"]

    args_eq, qt_args_eq = vrm_app._parse_cli_args(["--theme=LIGHT"])
    assert args_eq.design is None
    assert args_eq.theme == "light"
    assert qt_args_eq == []

    # VRM_THEME continues to work when --theme is omitted, and --theme overrides it.
    args_none, _ = vrm_app._parse_cli_args(["--design", "6"])
    assert args_none.theme is None
    assert resolve_theme(args_none.theme, env={"VRM_THEME": "dark"}, argv=()) == "dark"
    assert resolve_theme(args_eq.theme, env={"VRM_THEME": "dark"}, argv=()) == "light"

    with pytest.raises(SystemExit) as exc_help:
        vrm_app._parse_cli_args(["--help"])
    assert exc_help.value.code == 0
    help_text = capsys.readouterr().out
    assert "--theme {light,dark}" in help_text

    with pytest.raises(SystemExit) as exc_bad:
        vrm_app._parse_cli_args(["--theme", "neon"])
    assert exc_bad.value.code == 2


def test_history_view_mounted_only_for_umn_soft(qapp, tmp_path, monkeypatch):
    monkeypatch.setenv("VRM_THEME", "light")

    for design in (None, 1, 2, 3, 4, 5):
        win = vrm_app.MainWindow(design=design, force_simulated=True)
        try:
            assert win.history_view is None
            assert win.findChildren(HistoryView) == []
        finally:
            win.close()
            qapp.processEvents()

    # Design 6 (UMN Soft) mounts HistoryView, syncs theme, and respects empty archive_dir.
    sessions_dir = tmp_path / "lab_sessions"
    csv_path = sessions_dir / "sample.csv"
    _write_rows(csv_path, START, [(0.0, 0.002, -0.001, 0.0005), (5.0, 0.001, -0.0005, 0.0002)])
    _finalize(csv_path, "lab-0001", START, 2, mode="new", duration=5.0)

    win = vrm_app.MainWindow(design=6, theme="light", force_simulated=True)
    try:
        assert isinstance(win.history_view, HistoryView)
        assert win.active_view == "live"
        assert win.history_view.current_theme == "light"

        # Empty CSV output path falls back to current working directory.
        win.file_edit.setText("")
        win._config.output_file = ""
        assert win._history_root_dir() == Path.cwd()

        # Point CSV output path into our fixture folder and switch to History.
        win.file_edit.setText(str(csv_path))
        win.view_toggle_history_btn.click()
        qapp.processEvents()

        assert win.active_view == "history"
        assert win._view_stack.currentWidget() is win.history_view
        assert win.history_view.root_dir == sessions_dir
        _wait_until(qapp, lambda: len(win.history_view.sessions) == 1)
        assert len(win.history_view.sessions) == 1
        assert win.history_view.sessions[0].session_id == "lab-0001"

        # archive_dir is empty by default -> Archive now stays disabled with clear tooltip.
        assert not win.history_view.archive_btn.isEnabled()
        tip = win.history_view.archive_btn.toolTip().lower()
        assert "archive_dir" in tip and "not configured" in tip

        # Header theme toggle keeps HistoryView in sync.
        win.theme_toggle_dark_btn.click()
        qapp.processEvents()
        assert current_theme(win) == "dark"
        assert win.history_view.current_theme == "dark"
        assert win.history_view.plot.backgroundBrush().color().name().lower() == DARK_PALETTE.plot_bg.lower()

        # Switching back to Live works cleanly and keeps dark theme synced.
        win.view_toggle_live_btn.click()
        qapp.processEvents()
        assert win.active_view == "live"
        assert win._view_stack.currentWidget() is win._live_page
        assert win.plot.backgroundBrush().color().name().lower() == DARK_PALETTE.plot_bg.lower()
    finally:
        win.close()
        qapp.processEvents()


def test_history_archive_runs_archive_and_commit_off_gui_thread(qapp, tmp_path, monkeypatch):
    root = tmp_path / "sessions"
    archive_dir = tmp_path / "archive"
    csv_path = root / "run.csv"
    _write_rows(csv_path, START, [(0.0, 0.003, -0.002, 0.001), (10.0, 0.002, -0.001, 0.0005)])
    manifest = _finalize(csv_path, "arch-1234", START, 2, mode="new", duration=10.0)

    gui_tid = threading.get_ident()
    started = threading.Event()
    release = threading.Event()
    recorded: dict[str, object] = {}

    def fake_archive_and_commit(manifest_path: Path, target_archive_dir: str | Path) -> str:
        recorded["thread_id"] = threading.get_ident()
        recorded["manifest_path"] = manifest_path
        recorded["archive_dir"] = target_archive_dir
        started.set()
        release.wait(timeout=5.0)
        return "Archived VRM session to fake/path.csv (commit abc12345)"

    monkeypatch.setattr(vrm_archive, "archive_and_commit", fake_archive_and_commit)

    view = HistoryView(root, archive_dir, theme="light")
    try:
        _wait_until(qapp, lambda: view.selected_report is not None)
        assert view.archive_btn.isEnabled()

        refresh_calls = 0
        orig_refresh = view.refresh

        def tracked_refresh() -> None:
            nonlocal refresh_calls
            refresh_calls += 1
            orig_refresh()

        monkeypatch.setattr(view, "refresh", tracked_refresh)

        completed: list[str] = []
        view.archive_completed.connect(completed.append)

        view.archive_btn.click()
        assert started.wait(timeout=5.0), "Worker thread did not invoke archive_and_commit"
        assert not view.archive_btn.isEnabled()

        release.set()
        _wait_until(qapp, lambda: bool(completed))

        assert recorded["thread_id"] != gui_tid
        assert recorded["manifest_path"] == manifest
        assert Path(recorded["archive_dir"]) == archive_dir
        assert view.status_label.text() == "Archived VRM session to fake/path.csv (commit abc12345)"
        assert refresh_calls == 1
        assert view.archive_btn.isEnabled()
    finally:
        release.set()
        view.close()
        qapp.processEvents()


def test_switching_views_during_simulated_logging_keeps_logging_running(qapp, tmp_path, monkeypatch):
    monkeypatch.setenv("VRM_THEME", "light")
    win = vrm_app.MainWindow(design=6, force_simulated=True)
    try:
        out_csv = tmp_path / "sim_run.csv"
        win.file_edit.setText(str(out_csv))
        win.interval_spin.setValue(0.05)

        win._take_baseline()
        assert win._baseline_raw is not None

        win._start_logging()
        assert win._thread is not None and win._thread.isRunning()
        _wait_until(qapp, lambda: len(win._time) >= 1)

        samples_before_switch = len(win._time)

        # Switch to History while acquisition is running.
        win.view_toggle_history_btn.click()
        qapp.processEvents()
        assert win.active_view == "history"
        assert win._thread is not None and win._thread.isRunning()
        assert win._worker is not None

        # Acquisition continues collecting samples while History is visible.
        _wait_until(qapp, lambda: len(win._time) >= samples_before_switch + 2)
        assert win._thread is not None and win._thread.isRunning()

        # Switch back to Live; logging is still active.
        win.view_toggle_live_btn.click()
        qapp.processEvents()
        assert win.active_view == "live"
        assert win._thread is not None and win._thread.isRunning()

        # Stop logging and verify session finalization refreshes HistoryView automatically.
        win._stop_logging()
        _wait_until(qapp, lambda: win._thread is None)

        assert "Finalized VRM session manifest" in win.console_output.toPlainText()
        assert win.history_view is not None
        _wait_until(qapp, lambda: any(s.status == "operator_stopped" for s in win.history_view.sessions))
        assert len(win.history_view.sessions) >= 1
        assert any(s.status == "operator_stopped" for s in win.history_view.sessions)
    finally:
        win.close()
        qapp.processEvents()


def test_docks_exist_in_both_views_with_stable_object_names_and_panels_menu(qapp, tmp_path):
    win = vrm_app.MainWindow(design=6, theme="light", force_simulated=True)
    try:
        win.show()
        qapp.processEvents()

        # Live view docks exist with expected stable objectNames
        live_names = tuple(d.objectName() for d in win.live_docks)
        assert live_names == LIVE_DOCK_OBJECT_NAMES
        for dock in win.live_docks:
            assert isinstance(dock, QtWidgets.QDockWidget)
            assert win.live_dock_window.findChild(QtWidgets.QDockWidget, dock.objectName()) is dock

        # Closing/hiding a dock only hides it; Panels menu brings it back
        console_dock = win.live_dock_window.findChild(QtWidgets.QDockWidget, "dock_live_console")
        assert console_dock is not None
        assert not console_dock.isHidden()
        console_dock.close()
        qapp.processEvents()
        assert console_dock.isHidden()
        panel_actions = {a.text(): a for a in win.panels_menu.actions()}
        assert "Console" in panel_actions
        assert not panel_actions["Console"].isChecked()
        panel_actions["Console"].trigger()
        qapp.processEvents()
        assert not console_dock.isHidden()
        assert panel_actions["Console"].isChecked()

        # History view docks exist with expected stable objectNames
        assert win.history_view is not None
        hist_names = tuple(d.objectName() for d in win.history_view.docks)
        assert hist_names == HISTORY_DOCK_OBJECT_NAMES
        for dock in win.history_view.docks:
            assert isinstance(dock, QtWidgets.QDockWidget)
            assert win.history_view.dock_window.findChild(QtWidgets.QDockWidget, dock.objectName()) is dock

        # Switching to History updates the header Panels submenu to History's docks
        win.set_active_view("history")
        qapp.processEvents()
        hist_panel_titles = [a.text() for a in win.panels_menu.actions()]
        assert hist_panel_titles == ["Session History", "Session Plot", "Session Summary"]

        summary_dock = win.history_view.summary_dock
        summary_dock.close()
        qapp.processEvents()
        assert summary_dock.isHidden()
        next(a for a in win.panels_menu.actions() if a.text() == "Session Summary").trigger()
        qapp.processEvents()
        assert not summary_dock.isHidden()
    finally:
        win.close()
        qapp.processEvents()


def test_dock_layout_save_restore_roundtrip_and_stale_version_discarded(qapp, tmp_path):
    ini_file = tmp_path / "roundtrip_layout.ini"

    def make_store() -> QtCore.QSettings:
        return QtCore.QSettings(str(ini_file), QtCore.QSettings.Format.IniFormat)

    # 1. Rearrange HistoryView (summary below sessions in left column, hide plot) & save
    view1 = HistoryView(tmp_path, theme="light", auto_refresh=False, persist_layout=False)
    try:
        view1.resize(1320, 820)
        view1.show()
        qapp.processEvents()
        assert view1.dock_window.dockWidgetArea(view1.summary_dock) == QtCore.Qt.DockWidgetArea.RightDockWidgetArea

        view1.dock_window.removeDockWidget(view1.summary_dock)
        view1.dock_window.addDockWidget(QtCore.Qt.DockWidgetArea.LeftDockWidgetArea, view1.summary_dock)
        view1.dock_window.splitDockWidget(
            view1.sessions_dock,
            view1.summary_dock,
            QtCore.Qt.Orientation.Vertical,
        )
        view1.summary_dock.show()
        view1.plot_dock.hide()
        qapp.processEvents()
        assert view1.dock_window.dockWidgetArea(view1.summary_dock) == QtCore.Qt.DockWidgetArea.LeftDockWidgetArea
        view1.save_layout(settings=make_store(), include_geometry=True)
    finally:
        view1.close()
        qapp.processEvents()

    # 2. Fresh HistoryView restores the rearranged layout and hidden plot state
    view2 = HistoryView(tmp_path, theme="light", auto_refresh=False, persist_layout=False)
    try:
        view2.show()
        qapp.processEvents()
        assert view2.restore_layout(settings=make_store(), include_geometry=True) is True
        qapp.processEvents()
        assert view2.dock_window.dockWidgetArea(view2.summary_dock) == QtCore.Qt.DockWidgetArea.LeftDockWidgetArea
        assert view2.plot_dock.isHidden()
    finally:
        view2.close()
        qapp.processEvents()

    # 3. Live view round-trip: move Console under Plot on the right & hide Calibration
    win1 = vrm_app.MainWindow(design=6, theme="light", force_simulated=True, persist_layout=False)
    try:
        win1.show()
        qapp.processEvents()
        console_dock = win1.live_dock_window.findChild(QtWidgets.QDockWidget, "dock_live_console")
        plot_dock = win1.live_dock_window.findChild(QtWidgets.QDockWidget, "dock_live_plot")
        cal_dock = win1.live_dock_window.findChild(QtWidgets.QDockWidget, "dock_live_calibration")
        assert console_dock is not None and plot_dock is not None and cal_dock is not None

        win1.live_dock_window.removeDockWidget(console_dock)
        win1.live_dock_window.addDockWidget(QtCore.Qt.DockWidgetArea.RightDockWidgetArea, console_dock)
        win1.live_dock_window.splitDockWidget(plot_dock, console_dock, QtCore.Qt.Orientation.Vertical)
        console_dock.show()
        cal_dock.hide()
        qapp.processEvents()
        win1.save_workspace_layout(settings=make_store())
    finally:
        win1.close()
        qapp.processEvents()

    win2 = vrm_app.MainWindow(design=6, theme="light", force_simulated=True, persist_layout=False)
    try:
        win2.show()
        qapp.processEvents()
        live_ok, hist_ok = win2.restore_workspace_layout(settings=make_store())
        qapp.processEvents()
        assert live_ok is True
        assert hist_ok is True
        console2 = win2.live_dock_window.findChild(QtWidgets.QDockWidget, "dock_live_console")
        cal2 = win2.live_dock_window.findChild(QtWidgets.QDockWidget, "dock_live_calibration")
        assert win2.live_dock_window.dockWidgetArea(console2) == QtCore.Qt.DockWidgetArea.RightDockWidgetArea
        assert cal2.isHidden()
    finally:
        win2.close()
        qapp.processEvents()

    # 4. Stale layout version is discarded and defaults are restored
    stale_store = make_store()
    stale_store.setValue(dock_utils.LAYOUT_KEY_HISTORY_VERSION, dock_utils.LAYOUT_VERSION + 99)
    stale_store.setValue(dock_utils.LAYOUT_KEY_LIVE_VERSION, dock_utils.LAYOUT_VERSION + 99)
    stale_store.sync()

    view3 = HistoryView(tmp_path, theme="light", auto_refresh=False, persist_layout=False)
    try:
        view3.show()
        qapp.processEvents()
        assert view3.restore_layout(settings=make_store(), include_geometry=True) is False
        qapp.processEvents()
        assert view3.dock_window.dockWidgetArea(view3.summary_dock) == QtCore.Qt.DockWidgetArea.RightDockWidgetArea
        assert not view3.plot_dock.isHidden()
        assert not make_store().contains(dock_utils.LAYOUT_KEY_HISTORY)
    finally:
        view3.close()
        qapp.processEvents()

    win3 = vrm_app.MainWindow(design=6, theme="light", force_simulated=True, persist_layout=False)
    try:
        win3.show()
        qapp.processEvents()
        live_ok, _ = win3.restore_workspace_layout(settings=make_store())
        qapp.processEvents()
        assert live_ok is False
        console3 = win3.live_dock_window.findChild(QtWidgets.QDockWidget, "dock_live_console")
        cal3 = win3.live_dock_window.findChild(QtWidgets.QDockWidget, "dock_live_calibration")
        assert win3.live_dock_window.dockWidgetArea(console3) == QtCore.Qt.DockWidgetArea.LeftDockWidgetArea
        assert not cal3.isHidden()
        assert not make_store().contains(dock_utils.LAYOUT_KEY_LIVE)
    finally:
        win3.close()
        qapp.processEvents()


def test_reset_layout_restores_defaults_for_both_views(qapp, tmp_path):
    win = vrm_app.MainWindow(design=6, theme="light", force_simulated=True, persist_layout=False)
    try:
        win.show()
        qapp.processEvents()

        # Scramble Live view: move console to right, float calibration, hide connection
        conn_dock = win.live_dock_window.findChild(QtWidgets.QDockWidget, "dock_live_connection")
        cal_dock = win.live_dock_window.findChild(QtWidgets.QDockWidget, "dock_live_calibration")
        console_dock = win.live_dock_window.findChild(QtWidgets.QDockWidget, "dock_live_console")
        plot_dock = win.live_dock_window.findChild(QtWidgets.QDockWidget, "dock_live_plot")

        win.live_dock_window.removeDockWidget(console_dock)
        win.live_dock_window.addDockWidget(QtCore.Qt.DockWidgetArea.RightDockWidgetArea, console_dock)
        win.live_dock_window.splitDockWidget(plot_dock, console_dock, QtCore.Qt.Orientation.Vertical)
        console_dock.show()
        cal_dock.setFloating(True)
        conn_dock.hide()
        qapp.processEvents()

        win.reset_layout_action.trigger()
        qapp.processEvents()

        assert not conn_dock.isHidden()
        assert not cal_dock.isFloating()
        assert win.live_dock_window.dockWidgetArea(console_dock) == QtCore.Qt.DockWidgetArea.LeftDockWidgetArea
        assert win.live_dock_window.dockWidgetArea(plot_dock) == QtCore.Qt.DockWidgetArea.RightDockWidgetArea

        # Switch to History, scramble it, and trigger Reset layout from header menu
        win.set_active_view("history")
        qapp.processEvents()
        hv = win.history_view
        assert hv is not None

        hv.dock_window.removeDockWidget(hv.summary_dock)
        hv.dock_window.addDockWidget(QtCore.Qt.DockWidgetArea.LeftDockWidgetArea, hv.summary_dock)
        hv.dock_window.splitDockWidget(hv.sessions_dock, hv.summary_dock, QtCore.Qt.Orientation.Vertical)
        hv.summary_dock.show()
        hv.plot_dock.setFloating(True)
        hv.sessions_dock.hide()
        qapp.processEvents()

        win.reset_layout_action.trigger()
        qapp.processEvents()

        assert not hv.sessions_dock.isHidden()
        assert not hv.plot_dock.isFloating()
        assert hv.dock_window.dockWidgetArea(hv.sessions_dock) == QtCore.Qt.DockWidgetArea.LeftDockWidgetArea
        assert hv.dock_window.dockWidgetArea(hv.plot_dock) == QtCore.Qt.DockWidgetArea.RightDockWidgetArea
        assert hv.dock_window.dockWidgetArea(hv.summary_dock) == QtCore.Qt.DockWidgetArea.RightDockWidgetArea
    finally:
        win.close()
        qapp.processEvents()


def test_summary_html_per_axis_table_badges_collapsible_and_theme_switch(qapp, tmp_path):
    root = tmp_path / "sessions"
    shared = root / "series.csv"
    _write_rows(shared, START, [(0.0, 0.0024, -0.0012, 0.0006), (3600.0, 0.0012, -0.0006, 0.0003)])
    _finalize(shared, "first-aaaa1111", START, 2, mode="new", duration=3600.0)
    _write_rows(shared, START + 7200, [(0.0, 0.0030, -0.0015, 0.0005), (1800.0, 0.0020, -0.0010, 0.0004)], append=True)
    _finalize(shared, "second-bbbb2222", START + 7200, 2, mode="append", duration=1800.0)

    view = HistoryView(root, theme="light", persist_layout=False)
    try:
        assert isinstance(view.summary_box, QtWidgets.QTextBrowser)

        # Select the second (verified) session
        _wait_until(qapp, lambda: view.selected_report is not None)
        second_idx = next(i for i, s in enumerate(view.sessions) if s.session_id == "second-bbbb2222")
        view.select_row(second_idx)
        html_light = view.summary_box.toHtml()
        plain = view.summary_box.toPlainText()

        # Header badges (sage for stopped & verified)
        assert "Stopped" in plain
        assert "Checksum: verified" in plain
        assert LIGHT_PALETTE.badge_ok_bg.lower() in html_light.lower()

        # Per-axis table with X/Y/Z swatches matching LIGHT_PALETTE trace colours
        assert "Baseline" in plain
        assert "Std (noise)" in plain
        assert "Drift / h" in plain
        assert "Min" in plain and "Max" in plain
        assert LIGHT_PALETTE.trace_x.lower() in html_light.lower()
        assert LIGHT_PALETTE.trace_y.lower() in html_light.lower()
        assert LIGHT_PALETTE.trace_z.lower() in html_light.lower()
        assert LIGHT_PALETTE.console_bg.lower() in html_light.lower()
        assert "mV" in plain

        # Select the first (appended since) session -> gold checksum badge
        first_idx = next(i for i, s in enumerate(view.sessions) if s.session_id == "first-aaaa1111")
        view.select_row(first_idx)
        _wait_until(qapp, lambda: view.selected_report is not None)
        assert "Checksum: appended since" in view.summary_box.toPlainText()
        assert LIGHT_PALETTE.badge_open_bg.lower() in view.summary_box.toHtml().lower()

        # Switch back to second session and test theme switch light -> dark
        view.select_row(second_idx)
        _wait_until(qapp, lambda: view.selected_report is not None)
        view.set_theme("dark")
        html_dark = view.summary_box.toHtml()
        assert DARK_PALETTE.console_bg.lower() in html_dark.lower()
        assert DARK_PALETTE.trace_x.lower() in html_dark.lower()
        assert DARK_PALETTE.trace_y.lower() in html_dark.lower()
        assert DARK_PALETTE.trace_z.lower() in html_dark.lower()
        assert DARK_PALETTE.badge_ok_bg.lower() in html_dark.lower()

        # Collapsible section anchor toggles Timing body visibility
        assert "Mean interval" in view.summary_box.toPlainText()
        view._on_summary_anchor_clicked(QtCore.QUrl("toggle:timing"))
        assert "Mean interval" not in view.summary_box.toPlainText()
        view._on_summary_anchor_clicked(QtCore.QUrl("toggle:timing"))
        assert "Mean interval" in view.summary_box.toPlainText()
    finally:
        view.close()
        qapp.processEvents()


def test_copy_as_text_copies_plain_summarize_output_to_clipboard(qapp, tmp_path):
    root = tmp_path / "sessions"
    csv_path = root / "copy_test.csv"
    _write_rows(csv_path, START, [(0.0, 0.002, -0.001, 0.0005), (60.0, 0.0015, -0.0008, 0.0004)])
    _finalize(csv_path, "copy-9999", START, 2, mode="new", duration=60.0)

    bad_csv = root / "broken.csv"
    _write_rows(bad_csv, START + 100, [(0.0, 0.001, 0.0, 0.0)])
    with bad_csv.open("ab") as handle:
        handle.write(b"2.0,bad_row\n")

    view = HistoryView(root, theme="light", persist_layout=False)
    try:
        _wait_until(qapp, lambda: view.selected_report is not None)
        good_idx = next(i for i, s in enumerate(view.sessions) if s.session_id == "copy-9999")
        view.select_row(good_idx)
        assert view.copy_summary_btn.isEnabled()

        expected = summarize(load_session(view.sessions[good_idx]))
        view.copy_summary_btn.click()
        qapp.processEvents()
        assert QtWidgets.QApplication.clipboard().text() == expected

        bad_idx = next(i for i, s in enumerate(view.sessions) if s.status == "unreadable")
        view.select_row(bad_idx)
        assert not view.copy_summary_btn.isEnabled()
    finally:
        view.close()
        qapp.processEvents()


def test_moving_and_hiding_docks_during_simulated_logging_keeps_logging_running(qapp, tmp_path, monkeypatch):
    monkeypatch.setenv("VRM_THEME", "light")
    win = vrm_app.MainWindow(design=6, force_simulated=True, persist_layout=False)
    try:
        win.show()
        qapp.processEvents()

        out_csv = tmp_path / "dock_move_sim.csv"
        win.file_edit.setText(str(out_csv))
        win.interval_spin.setValue(0.05)

        win._take_baseline()
        assert win._baseline_raw is not None

        win._start_logging()
        assert win._thread is not None and win._thread.isRunning()
        _wait_until(qapp, lambda: len(win._time) >= 2)
        samples_before = len(win._time)

        # Move Console below Plot, float Calibration, hide Connection & Acquisition while logging
        conn_dock = win.live_dock_window.findChild(QtWidgets.QDockWidget, "dock_live_connection")
        acq_dock = win.live_dock_window.findChild(QtWidgets.QDockWidget, "dock_live_acquisition")
        cal_dock = win.live_dock_window.findChild(QtWidgets.QDockWidget, "dock_live_calibration")
        console_dock = win.live_dock_window.findChild(QtWidgets.QDockWidget, "dock_live_console")
        plot_dock = win.live_dock_window.findChild(QtWidgets.QDockWidget, "dock_live_plot")

        win.live_dock_window.removeDockWidget(console_dock)
        win.live_dock_window.addDockWidget(QtCore.Qt.DockWidgetArea.RightDockWidgetArea, console_dock)
        win.live_dock_window.splitDockWidget(plot_dock, console_dock, QtCore.Qt.Orientation.Vertical)
        console_dock.show()
        cal_dock.setFloating(True)
        conn_dock.hide()
        acq_dock.hide()
        qapp.processEvents()

        # Acquisition continues uninterrupted
        assert win._thread is not None and win._thread.isRunning()
        assert win._worker is not None
        _wait_until(qapp, lambda: len(win._time) >= samples_before + 3)

        # Reset layout while logging is still running -> still keeps logging
        win.reset_live_layout()
        qapp.processEvents()
        samples_mid = len(win._time)
        assert win._thread is not None and win._thread.isRunning()
        _wait_until(qapp, lambda: len(win._time) >= samples_mid + 2)

        # Stop cleanly and verify manifest finalization still works
        win._stop_logging()
        _wait_until(qapp, lambda: win._thread is None)
        assert "Finalized VRM session manifest" in win.console_output.toPlainText()
    finally:
        win.close()
        qapp.processEvents()


def test_live_unit_toggle_click_combo_sync_and_accessibility(qapp):
    win = vrm_app.MainWindow(design=6, theme="light", force_simulated=True, persist_layout=False)
    try:
        win.show()
        qapp.processEvents()

        v_btn = win.unit_toggle_volts_btn
        emu_btn = win.unit_toggle_moment_btn

        # Labels, tooltips, keyboard focusability, checkable exclusive group, and accessible names
        assert v_btn.text() == "V"
        assert emu_btn.text() == "emu"
        assert v_btn.toolTip() == "Show baseline-subtracted voltage"
        assert emu_btn.toolTip() == "Show calibrated moment (V \u00d7 calibration \u00d7 range factor)"
        for btn in (v_btn, emu_btn):
            assert btn.isCheckable()
            assert btn.accessibleName()
            assert btn.focusPolicy() == QtCore.Qt.FocusPolicy.StrongFocus
        assert v_btn.group() is not None
        assert v_btn.group() is emu_btn.group()
        assert v_btn.group().exclusive() is True

        # Existing Display Units combo remains visible in acquisition settings
        assert not win.unit_combo.isHidden()

        # Default AppConfig starts in Moment and toggle reflects it immediately
        assert win.display_unit() == "Moment"
        assert emu_btn.isChecked()
        assert not v_btn.isChecked()
        assert emu_btn.objectName() == "plotToggleActive"
        assert v_btn.objectName() == "plotToggleInactive"

        # Clicking the V segment switches to Volts and checks V
        v_btn.click()
        qapp.processEvents()
        assert win.display_unit() == "Volts"
        assert win.unit_combo.currentText() == "Volts"
        assert v_btn.isChecked()
        assert not emu_btn.isChecked()
        assert v_btn.objectName() == "plotToggleActive"
        assert emu_btn.objectName() == "plotToggleInactive"

        # Clicking the emu segment switches to Moment and checks the segment
        emu_btn.click()
        qapp.processEvents()
        assert win.display_unit() == "Moment"
        assert win.unit_combo.currentText() == "Moment"
        assert emu_btn.isChecked()
        assert not v_btn.isChecked()
        assert emu_btn.objectName() == "plotToggleActive"
        assert v_btn.objectName() == "plotToggleInactive"

        # Theme switch preserves active segment state
        apply_theme(win, "dark")
        qapp.processEvents()
        assert emu_btn.isChecked()
        assert emu_btn.objectName() == "plotToggleActive"

        # Changing unit_combo updates the segmented toggle back to V
        win.unit_combo.setCurrentText("Volts")
        qapp.processEvents()
        assert win.display_unit() == "Volts"
        assert v_btn.isChecked()
        assert not emu_btn.isChecked()
        assert v_btn.objectName() == "plotToggleActive"
        assert emu_btn.objectName() == "plotToggleInactive"

        # Direct on_units_changed hook keeps the toggle in sync
        win._design_hooks.on_units_changed("Moment")
        qapp.processEvents()
        assert emu_btn.isChecked()
        assert not v_btn.isChecked()
    finally:
        win.close()
        qapp.processEvents()


def test_history_unit_toggle_syncs_with_live_and_combo(qapp):
    win = vrm_app.MainWindow(design=6, theme="light", force_simulated=True, persist_layout=False)
    try:
        win.show()
        qapp.processEvents()

        hv = win.history_view
        assert hv is not None
        assert hv.unit_combo.isHidden()

        hv_v = hv.unit_toggle_volts_btn
        hv_emu = hv.unit_toggle_moment_btn
        assert hv_v.text() == "V"
        assert hv_emu.text() == "emu"
        assert hv_v.toolTip() == "Show baseline-subtracted voltage"
        assert hv_emu.toolTip() == "Show calibrated moment (V \u00d7 calibration \u00d7 range factor)"
        for btn in (hv_v, hv_emu):
            assert btn.isCheckable()
            assert btn.accessibleName()
            assert btn.focusPolicy() == QtCore.Qt.FocusPolicy.StrongFocus
        assert hv_v.group() is not None
        assert hv_v.group() is hv_emu.group()
        assert hv_v.group().exclusive() is True

        # Start in Volts so the live emu click exercises a real transition
        win.set_display_unit("Volts")
        qapp.processEvents()
        assert hv.display_unit() == "Volts"
        assert hv_v.isChecked()
        assert not hv_emu.isChecked()

        # Live emu click propagates to History toggle and hidden combo
        win.unit_toggle_moment_btn.click()
        qapp.processEvents()
        assert win.display_unit() == "Moment"
        assert hv.display_unit() == "Moment"
        assert hv.unit_combo.currentText() == "Moment"
        assert hv_emu.isChecked()
        assert not hv_v.isChecked()
        assert hv_emu.objectName() == "plotToggleActive"
        assert hv_v.objectName() == "plotToggleInactive"

        # History V click propagates back to Live toggle and combo
        win.set_active_view("history")
        qapp.processEvents()
        hv_v.click()
        qapp.processEvents()
        assert hv.display_unit() == "Volts"
        assert win.display_unit() == "Volts"
        assert win.unit_combo.currentText() == "Volts"
        assert hv_v.isChecked()
        assert not hv_emu.isChecked()
        assert win.unit_toggle_volts_btn.isChecked()
        assert not win.unit_toggle_moment_btn.isChecked()

        # Changing History's hidden unit_combo directly keeps both toggles in sync
        hv.unit_combo.setCurrentText("Moment")
        qapp.processEvents()
        assert hv_emu.isChecked()
        assert win.display_unit() == "Moment"
        assert win.unit_toggle_moment_btn.isChecked()
        assert not win.unit_toggle_volts_btn.isChecked()

        # Changing Live's unit_combo directly keeps History's toggle in sync
        win.unit_combo.setCurrentText("Volts")
        qapp.processEvents()
        assert hv.display_unit() == "Volts"
        assert hv_v.isChecked()
        assert not hv_emu.isChecked()
    finally:
        win.close()
        qapp.processEvents()
