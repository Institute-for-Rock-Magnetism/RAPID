from __future__ import annotations

import csv
import json
import math
import time
from datetime import datetime, timezone
from pathlib import Path

from rapidpy_common.plots import pg
import pytest
from PySide6 import QtCore, QtGui, QtWidgets

from vrm_logger import app as vrm_app
from vrm_logger import dock_utils
from vrm_logger.designs.umn_soft import DARK_PALETTE, LIGHT_PALETTE
from vrm_logger.history_view import HistoryView
from vrm_logger.models import MeasurementSample
from vrm_logger.plot_widget import (
    PLOT_MODE_OVERLAY,
    PLOT_MODE_SEPARATE,
    compute_axis_bounds,
    compute_time_bounds,
)
from vrm_logger.session_manifest import write_vrm_output_manifest

START = datetime(2026, 12, 8, 12, 0, 0, tzinfo=timezone.utc).timestamp()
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


@pytest.fixture
def qapp(monkeypatch, tmp_path):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("RAPID_CONFIG", str(tmp_path / "station.json"))
    monkeypatch.setattr("vrm_logger.config.CONFIG_FILE", tmp_path / "vrm.json")

    def unexpected_serial_client():
        pytest.fail("Tests must never open a real serial client")

    monkeypatch.setattr(vrm_app, "SquidSerialClient", unexpected_serial_client)
    ini_path = tmp_path / "test_plot_settings.ini"
    monkeypatch.setattr(
        dock_utils,
        "make_layout_settings",
        lambda: QtCore.QSettings(str(ini_path), QtCore.QSettings.Format.IniFormat),
    )
    application = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    yield application
    application.processEvents()


def _write_history_session(path: Path, rows: list[tuple[float, float, float, float]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    bx, by, bz = (0.008, 0.0, 1.0)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(HEADER)
        for t, x_v, y_v, z_v in rows:
            local = datetime.fromtimestamp(START + t).isoformat(sep=" ", timespec="milliseconds")
            writer.writerow(
                (t, local, x_v, y_v, z_v, bx, by, bz, x_v - bx, y_v - by, z_v - bz, "Volts")
            )
    write_vrm_output_manifest(
        path,
        session_id="step-test-0001",
        session_start_epoch=START,
        session_end_epoch=START + (rows[-1][0] if rows else 0.0),
        outcome="operator_stopped",
        row_count=len(rows),
        write_mode="new",
        interval_s=1.0,
        spacing_mode="Linear",
        display_unit="Volts",
        baseline_volts=(bx, by, bz),
        calibration={"x": -3.41, "y": -3.47, "z": -2.516, "range_factor": 1e-5},
        device_port="COM3",
        provenance="live_hardware",
    )


def test_compute_axis_bounds_guards_flat_and_non_finite():
    # Flat zero trace gets +/- 1e-9 span
    lo, hi = compute_axis_bounds([0.0, 0.0, 0.0])
    assert math.isfinite(lo) and math.isfinite(hi)
    assert hi > lo
    assert lo < 0.0 < hi
    assert (hi - lo) == pytest.approx(2e-9)

    # Flat non-zero trace gets +/- 1% of |value|
    lo2, hi2 = compute_axis_bounds([1.0, 1.0, 1.0])
    assert lo2 == pytest.approx(0.99)
    assert hi2 == pytest.approx(1.01)

    # NaN and +/-inf are ignored
    lo3, hi3 = compute_axis_bounds([float("nan"), -2.0, float("inf"), 2.0, float("-inf")])
    assert lo3 < -2.0 and hi3 > 2.0
    assert (hi3 - lo3) == pytest.approx(4.0 * (1.0 + 2 * 0.06))

    # All non-finite returns None
    assert compute_axis_bounds([float("nan"), float("inf"), float("-inf")]) is None
    assert compute_time_bounds([float("nan")]) is None


@pytest.mark.parametrize("design", [None, 6])
def test_live_unit_toggle_renders_all_buffered_axes(qapp, design):
    win = vrm_app.MainWindow(design=design, force_simulated=True, persist_layout=False)
    try:
        win.set_display_unit("V")
        assert win.unit_combo.currentText() == win.display_unit() == "Volts"
        win._baseline_raw = (1.0, 2.0, 3.0)
        for i in (1, 2, 3):
            win._handle_sample(MeasurementSample(i, 1.0 + i, 2.0 - 2 * i, 3.0 + 3 * i))

        volts = ([1, 2, 3], [-2, -4, -6], [3, 6, 9])
        curves = (win.curve_x, win.curve_y, win.curve_z)
        if design == 6:
            separate_curves = (
                win.plot_panel.curve_x_sep, win.plot_panel.curve_y_sep, win.plot_panel.curve_z_sep
            )
            win.plot_x.setYRange(100, 200)
            assert win.plot_panel.auto_range_paused
        else:
            separate_curves = ()

        win.set_display_unit("emu")
        assert win.unit_combo.currentText() == win.display_unit() == "Moment"
        assert win.plot.getAxis("left").labelText == "Moment (emu)"
        for axis, (cal, buf, values) in enumerate(zip(
            (win.cal_x, win.cal_y, win.cal_z),
            (win._x_vals, win._y_vals, win._z_vals),
            volts,
        )):
            assert list(buf) == values
            expected = [v * cal.value() * win.range_fact_spin.value() for v in values]
            assert curves[axis].getData()[0].tolist() == [1, 2, 3]
            assert curves[axis].getData()[1] == pytest.approx(expected)
            if separate_curves:
                assert separate_curves[axis].getData()[1] == pytest.approx(expected)
        if design == 6:
            assert win.plot_panel.auto_range_enabled
            assert abs(win.plot_x.getViewBox().viewRange()[1][1]) < 0.001

        win.unit_combo.setCurrentText("Volts")
        assert win.display_unit() == "Volts"
        assert win.plot.getAxis("left").labelText == "Voltage (V)"
        for curve, expected in zip(curves + separate_curves, volts * (2 if separate_curves else 1)):
            assert curve.getData()[1] == pytest.approx(expected)
        assert win.value_z.text() == "Z: +9 V"
        assert win.baseline_z_label.text() == "Z: +3 V"
    finally:
        win.close()


def test_live_calibration_changes_render_all_points_and_readouts(qapp):
    win = vrm_app.MainWindow(design=6, force_simulated=True, persist_layout=False)
    try:
        win.set_display_unit("Moment")
        win._baseline_raw = (1.0, 2.0, 3.0)
        win._handle_sample(MeasurementSample(1.0, 2.0, 4.0, 7.0))
        win._handle_sample(MeasurementSample(2.0, 3.0, 6.0, 11.0))

        for spin, curve, factor in (
            (win.cal_x, win.plot_panel.curve_x_sep, -8.21),
            (win.cal_y, win.plot_panel.curve_y_sep, -8.34),
            (win.cal_z, win.plot_panel.curve_z_sep, -4.32),
        ):
            initial = curve.getData()[1].copy()
            old_factor = spin.value()
            spin.setValue(factor)
            assert curve.getData()[1] == pytest.approx(initial * factor / old_factor)

        win.range_fact_spin.setValue(2e-5)
        for curve, expected in zip(
            (win.curve_x, win.curve_y, win.curve_z),
            ([-0.0001642, -0.0003284], [-0.0003336, -0.0006672], [-0.0003456, -0.0006912]),
        ):
            assert curve.getData()[1] == pytest.approx(expected)
        assert win.value_x.text() == "X: -0.0003284 emu"
        assert win.baseline_x_label.text() == "X: -0.0001642 emu"
    finally:
        win.close()


def test_simulated_csv_records_unit_and_values_per_row(qapp, tmp_path, monkeypatch):
    win = vrm_app.MainWindow(force_simulated=True, persist_layout=False)

    def wait_until(condition):
        deadline = time.monotonic() + 5.0
        while not condition() and time.monotonic() < deadline:
            qapp.processEvents()
            time.sleep(0.01)
        assert condition()

    try:
        win.file_edit.setText(str(tmp_path / "toggle.csv"))
        win.interval_spin.setValue(0.05)
        monkeypatch.setattr(win._client, "take_baseline", lambda: (1.0, 2.0, 3.0))
        monkeypatch.setattr(win._client, "read_xyz_volts", lambda: (3.0, 1.0, 6.0))
        win.set_display_unit("Volts")
        win._take_baseline()
        win._start_logging()
        wait_until(lambda: len(win._time) >= 2)
        win.set_display_unit("Moment")
        win.cal_x.setValue(-8.21)
        wait_until(lambda: len(win._time) >= 4)
        win._stop_logging()
        wait_until(lambda: win._thread is None)

        [path] = tmp_path.rglob("toggle.csv")
        with path.open(newline="", encoding="utf-8") as handle:
            reader = csv.DictReader(handle)
            assert tuple(reader.fieldnames) == HEADER
            rows = list(reader)
        assert rows[0]["display_unit"] == "Volts"
        assert rows[-1]["display_unit"] == "Moment"
        assert [row["display_unit"] for row in rows] == sorted(
            (row["display_unit"] for row in rows), reverse=True
        )
        for row in rows:
            assert tuple(float(row[f"{axis}_volts"]) for axis in "xyz") == (3, 1, 6)
            values = tuple(float(row[f"{axis}_display"]) for axis in "xyz")
            expected = (2, -1, 3)
            if row["display_unit"] == "Moment":
                expected = (-0.0001642, 0.0000347, -0.00007548)
            assert values == pytest.approx(expected)

        [manifest_path] = tmp_path.rglob("*.vrm.json")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        assert manifest["calibration"]["x"] == vrm_app.AppConfig().calibration_x
        win.set_display_unit("Volts")
        assert win.curve_x.getData()[1] == pytest.approx([2] * len(rows))
    finally:
        win.close()


@pytest.mark.parametrize("recorded_calibration", [True, False])
def test_history_units_use_session_calibration_or_current_settings(qapp, tmp_path, recorded_calibration):
    _write_history_session(tmp_path / "history.csv", [(0, 1.008, -2, 4), (1, 2.008, -4, 7)])
    if not recorded_calibration:
        [manifest_path] = tmp_path.rglob("*.vrm.json")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        del manifest["calibration"]
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    win = vrm_app.MainWindow(design=6, force_simulated=True, persist_layout=False)
    try:
        win.file_edit.setText(str(tmp_path / "output.csv"))
        win.cal_x.setValue(-8.21)
        win.cal_y.setValue(-8.34)
        win.cal_z.setValue(-4.32)
        win.range_fact_spin.setValue(2e-5)
        win.set_display_unit("Volts")
        win.set_active_view("history")
        view = win.history_view
        assert view.selected_summary is not None
        view.set_display_unit("Moment")
        assert view.unit_combo.currentText() == win.display_unit() == "Moment"
        assert view.plot.getAxis("left").labelText == "Moment (emu)"
        curves = (view.curve_x, view.curve_y, view.curve_z)
        volts = ([1, 2], [-2, -4], [3, 6])
        if recorded_calibration:
            assert view.unit_badge.text() == "Moment (emu)"
            factors = (-3.41, -3.47, -2.516)
            rf = 1e-5
        else:
            assert view.unit_badge.text() == "Moment - current calibration"
            factors = (-8.21, -8.34, -4.32)
            rf = 2e-5
        for curve, values, factor in zip(curves, volts, factors):
            assert curve.getData()[1] == pytest.approx([v * factor * rf for v in values])

        win.cal_x.setValue(-10.0)
        expected = factors[0] if recorded_calibration else -10.0
        assert view.curve_x.getData()[1] == pytest.approx([v * expected * rf for v in volts[0]])
        view.unit_combo.setCurrentText("Volts")
        assert view.display_unit() == win.display_unit() == "Volts"
        assert view.plot.getAxis("left").labelText == "Voltage - Baseline (V)"
        for curve, values in zip(curves, volts):
            assert curve.getData()[1] == pytest.approx(values)
    finally:
        win.close()


def test_separate_axes_default_creates_three_linked_plots_and_compact_labels(qapp):
    win = vrm_app.MainWindow(design=6, theme="light", force_simulated=True, persist_layout=False)
    try:
        win.show()
        qapp.processEvents()

        panel = win.plot_panel
        assert panel.mode == PLOT_MODE_SEPARATE
        assert panel.stack.currentWidget() is panel.separate_page
        assert len(panel.separate_plots) == 3
        assert len({panel.plot_x, panel.plot_y, panel.plot_z}) == 3

        # X axis is linked across Y and Z plots to the top X plot
        vb_x = panel.plot_x.getViewBox()
        vb_y = panel.plot_y.getViewBox()
        vb_z = panel.plot_z.getViewBox()
        assert vb_y.linkedView(pg.ViewBox.XAxis) is vb_x
        assert vb_z.linkedView(pg.ViewBox.XAxis) is vb_x

        # Top absolute-time axis only on top plot; bottom Elapsed Time label only on bottom plot
        assert panel.plot_x.getAxis("top").isVisible()
        assert not panel.plot_y.getAxis("top").isVisible()
        assert not panel.plot_z.getAxis("top").isVisible()
        assert "Elapsed Time" in panel.plot_z.getAxis("bottom").labelText
        assert panel.plot_x.getAxis("bottom").labelText == ""
        assert panel.plot_y.getAxis("bottom").labelText == ""

        # Compact Y-axis labels reflect unit changes cleanly
        win.unit_combo.setCurrentText("Volts")
        qapp.processEvents()
        assert panel.plot_x.getAxis("left").labelText == "X (V)"
        assert panel.plot_y.getAxis("left").labelText == "Y (V)"
        assert panel.plot_z.getAxis("left").labelText == "Z (V)"

        win.unit_combo.setCurrentText("Moment")
        qapp.processEvents()
        assert panel.plot_x.getAxis("left").labelText == "X (emu)"
        assert panel.plot_y.getAxis("left").labelText == "Y (emu)"
        assert panel.plot_z.getAxis("left").labelText == "Z (emu)"

        # Theme switch updates all three separate plots
        win.apply_umn_theme("dark")
        qapp.processEvents()
        for plot, curve, expected_trace in (
            (panel.plot_x, panel.curve_x_sep, DARK_PALETTE.trace_x),
            (panel.plot_y, panel.curve_y_sep, DARK_PALETTE.trace_y),
            (panel.plot_z, panel.curve_z_sep, DARK_PALETTE.trace_z),
        ):
            assert plot.backgroundBrush().color().name().lower() == DARK_PALETTE.plot_bg.lower()
            assert curve.opts["pen"].color().name().lower() == expected_trace.lower()
    finally:
        win.close()
        qapp.processEvents()


def test_minus_31v_step_on_x_does_not_squash_y_or_z_in_live_and_history(qapp, tmp_path):
    # --- Live view (Design 6) ---
    win = vrm_app.MainWindow(design=6, theme="light", force_simulated=True, persist_layout=False)
    try:
        win.show()
        win.unit_combo.setCurrentText("Volts")
        win._baseline_raw = (0.0, 0.0, 0.0)
        qapp.processEvents()

        # First half: X near +0.008 V, Y near 0 V, Z near 1.0 V
        # Second half: X steps to -31.0 V in one sample and stays there
        rows: list[tuple[float, float, float, float]] = []
        for i in range(20):
            t = float(i)
            x_v = 0.008 + 0.0005 * (i % 3) if i < 10 else -31.0 + 0.001 * (i % 3)
            y_v = 0.0 + 0.002 * math.sin(i * 0.4)
            z_v = 1.0 + 0.0015 * math.cos(i * 0.3)
            rows.append((t, x_v, y_v, z_v))
            win._handle_sample(MeasurementSample(time_s=t, x_volts=x_v, y_volts=y_v, z_volts=z_v))
        qapp.processEvents()

        x_yrange = win.plot_x.getViewBox().viewRange()[1]
        y_yrange = win.plot_y.getViewBox().viewRange()[1]
        z_yrange = win.plot_z.getViewBox().viewRange()[1]

        # X range must include both -31.0 V and +0.008 V with padding
        assert x_yrange[0] < -31.0
        assert x_yrange[1] > 0.008

        # Y and Z ranges must stay tightly fitted to their small mV-scale traces
        y_span = y_yrange[1] - y_yrange[0]
        z_span = z_yrange[1] - z_yrange[0]
        assert 0.0 < y_span < 0.05
        assert y_yrange[0] < -0.0015 and y_yrange[1] > 0.0015
        assert 0.0 < z_span < 0.05
        assert z_yrange[0] < 0.999 and z_yrange[1] > 1.001
    finally:
        win.close()
        qapp.processEvents()

    # --- History view ---
    sessions_dir = tmp_path / "sessions"
    _write_history_session(sessions_dir / "step_run.csv", rows)
    view = HistoryView(sessions_dir, theme="light", persist_layout=False)
    try:
        view.show()
        deadline = time.monotonic() + 5
        while view.selected_report is None and time.monotonic() < deadline:
            qapp.processEvents()
            time.sleep(0.005)
        assert view.selected_report is not None
        qapp.processEvents()

        assert view.plot_panel.mode == PLOT_MODE_SEPARATE
        assert view.plot_y.getViewBox().linkedView(pg.ViewBox.XAxis) is view.plot_x.getViewBox()
        assert view.plot_z.getViewBox().linkedView(pg.ViewBox.XAxis) is view.plot_x.getViewBox()

        hx_yrange = view.plot_x.getViewBox().viewRange()[1]
        hy_yrange = view.plot_y.getViewBox().viewRange()[1]
        hz_yrange = view.plot_z.getViewBox().viewRange()[1]

        assert hx_yrange[0] < -31.0
        assert hx_yrange[1] > 0.0
        assert 0.0 < (hy_yrange[1] - hy_yrange[0]) < 0.05
        assert 0.0 < (hz_yrange[1] - hz_yrange[0]) < 0.05
    finally:
        view.close()
        qapp.processEvents()


def test_manual_set_yrange_pauses_autorange_shows_auto_btn_and_refit_restores(qapp):
    win = vrm_app.MainWindow(design=6, theme="light", force_simulated=True, persist_layout=False)
    try:
        win.show()
        win.unit_combo.setCurrentText("Volts")
        win._baseline_raw = (0.0, 0.0, 0.0)
        qapp.processEvents()

        for i in range(6):
            win._handle_sample(
                MeasurementSample(time_s=float(i), x_volts=0.1 * i, y_volts=0.01 * i, z_volts=-0.01 * i)
            )
        qapp.processEvents()

        assert win.plot_panel.auto_range_enabled is True
        assert not win.plot_auto_btn.isVisible()

        # Manual setYRange pauses auto-range and shows the 'Auto' button
        win.plot_x.setYRange(-1.0, 1.0, padding=0.0)
        qapp.processEvents()

        assert win.plot_panel.auto_range_paused is True
        assert win.plot_auto_btn.isVisible()

        # New sample outside manual range must NOT override user's paused range
        win._handle_sample(MeasurementSample(time_s=10.0, x_volts=-42.0, y_volts=0.05, z_volts=-0.05))
        qapp.processEvents()
        paused_range = win.plot_x.getViewBox().viewRange()[1]
        assert paused_range[0] > -5.0

        # Clicking 'Auto' restores auto-range, hides the button, and includes -42.0 V
        win.plot_auto_btn.click()
        qapp.processEvents()

        assert win.plot_panel.auto_range_enabled is True
        assert not win.plot_auto_btn.isVisible()
        restored_range = win.plot_x.getViewBox().viewRange()[1]
        assert restored_range[0] < -42.0
        assert restored_range[1] > 0.5

        # Subsequent live samples continue auto-scaling automatically
        win._handle_sample(MeasurementSample(time_s=12.0, x_volts=-60.0, y_volts=0.06, z_volts=-0.06))
        qapp.processEvents()
        assert win.plot_x.getViewBox().viewRange()[1][0] < -60.0

        # Double-click on a plot viewport also re-fits after a manual zoom
        win.plot_y.setYRange(-10.0, 10.0, padding=0.0)
        qapp.processEvents()
        assert win.plot_panel.auto_range_paused is True
        assert win.plot_auto_btn.isVisible()

        center = QtCore.QPointF(win.plot_y.viewport().rect().center())
        dbl = QtGui.QMouseEvent(
            QtCore.QEvent.Type.MouseButtonDblClick,
            center,
            center,
            QtCore.Qt.MouseButton.LeftButton,
            QtCore.Qt.MouseButton.LeftButton,
            QtCore.Qt.KeyboardModifier.NoModifier,
        )
        QtWidgets.QApplication.sendEvent(win.plot_y.viewport(), dbl)
        qapp.processEvents()

        assert win.plot_panel.auto_range_enabled is True
        assert not win.plot_auto_btn.isVisible()
        y_restored = win.plot_y.getViewBox().viewRange()[1]
        assert (y_restored[1] - y_restored[0]) < 0.2
    finally:
        win.close()
        qapp.processEvents()


def test_plot_mode_persists_in_qsettings_for_live_and_history(qapp, tmp_path):
    # Live view persistence
    win1 = vrm_app.MainWindow(design=6, theme="light", force_simulated=True, persist_layout=True)
    try:
        assert win1.plot_panel.mode == PLOT_MODE_SEPARATE
        win1.plot_mode_overlay_btn.click()
        qapp.processEvents()
        assert win1.plot_panel.mode == PLOT_MODE_OVERLAY
        assert win1.plot_panel.stack.currentWidget() is win1.plot_panel.overlay_page
    finally:
        win1.close()
        qapp.processEvents()

    win2 = vrm_app.MainWindow(design=6, theme="light", force_simulated=True, persist_layout=True)
    try:
        assert win2.plot_panel.mode == PLOT_MODE_OVERLAY
        assert win2.plot_panel.stack.currentWidget() is win2.plot_panel.overlay_page
        win2.plot_mode_separate_btn.click()
        qapp.processEvents()
        assert win2.plot_panel.mode == PLOT_MODE_SEPARATE
    finally:
        win2.close()
        qapp.processEvents()

    win3 = vrm_app.MainWindow(design=6, theme="light", force_simulated=True, persist_layout=True)
    try:
        assert win3.plot_panel.mode == PLOT_MODE_SEPARATE
    finally:
        win3.close()
        qapp.processEvents()

    # History view persistence
    hv1 = HistoryView(tmp_path, theme="light", auto_refresh=False, persist_layout=True)
    try:
        assert hv1.plot_panel.mode == PLOT_MODE_SEPARATE
        hv1.plot_mode_overlay_btn.click()
        qapp.processEvents()
        assert hv1.plot_panel.mode == PLOT_MODE_OVERLAY
    finally:
        hv1.close()
        qapp.processEvents()

    hv2 = HistoryView(tmp_path, theme="light", auto_refresh=False, persist_layout=True)
    try:
        assert hv2.plot_panel.mode == PLOT_MODE_OVERLAY
    finally:
        hv2.close()
        qapp.processEvents()


def test_flat_trace_and_nan_inf_get_sensible_nonzero_span(qapp):
    win = vrm_app.MainWindow(design=6, theme="light", force_simulated=True, persist_layout=False)
    try:
        win.show()
        win.unit_combo.setCurrentText("Volts")
        win._baseline_raw = (0.0, 0.0, 0.0)
        qapp.processEvents()

        # Constant flat traces on all 3 axes plus NaN/inf sample
        for t in (0.0, 1.0, 2.0, 3.0):
            win._handle_sample(MeasurementSample(time_s=t, x_volts=0.0, y_volts=1.0, z_volts=-5.0))
        win._handle_sample(
            MeasurementSample(
                time_s=4.0,
                x_volts=float("nan"),
                y_volts=float("inf"),
                z_volts=float("-inf"),
            )
        )
        qapp.processEvents()

        for plot, expected_val in (
            (win.plot_x, 0.0),
            (win.plot_y, 1.0),
            (win.plot_z, -5.0),
        ):
            lo, hi = plot.getViewBox().viewRange()[1]
            assert math.isfinite(lo) and math.isfinite(hi)
            assert hi > lo
            assert lo < expected_val < hi

        # Reset plot hook clears traces and ensures auto-range stays enabled
        win.plot_x.setYRange(-2.0, 2.0, padding=0.0)
        qapp.processEvents()
        assert win.plot_panel.auto_range_paused is True
        win._design_hooks.on_reset_plot()
        qapp.processEvents()
        assert win.plot_panel.auto_range_enabled is True
        assert not win.plot_auto_btn.isVisible()
    finally:
        win.close()
        qapp.processEvents()
