from __future__ import annotations

import argparse
import csv
import math
import os
import random
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

# Configure offscreen Qt, system font directory, and sys.path before importing Qt.
os.environ["QT_QPA_PLATFORM"] = "offscreen"
if sys.platform == "win32" and not os.environ.get("QT_QPA_FONTDIR"):
    _win_fonts = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    if _win_fonts.is_dir():
        os.environ["QT_QPA_FONTDIR"] = str(_win_fonts)

_SCRIPT_PATH = Path(__file__).resolve()
_VRM_LOGGER_ROOT = _SCRIPT_PATH.parents[1]
_RAPIDPY_ROOT = _SCRIPT_PATH.parents[2]
for _entry in (str(_VRM_LOGGER_ROOT), str(_RAPIDPY_ROOT)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

from rapidpy_common.plots import pg
from PySide6 import QtCore, QtGui, QtWidgets

from vrm_logger.app import MainWindow
from vrm_logger.designs import DESIGNS, DesignSpec
from vrm_logger.designs.umn_soft import THEMES as UMN_THEMES
from vrm_logger.history_view import HistoryView
from vrm_logger.models import MeasurementSample
from vrm_logger.session_manifest import write_vrm_output_manifest

RESOLUTIONS: tuple[tuple[int, int], ...] = (
    (1440, 900),
    (1080, 700),
)

BASELINE_VOLTS: tuple[float, float, float] = (0.01102, -0.05948, 1.00215)

CSV_HEADER: tuple[str, ...] = (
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


def _generate_simulated_samples(
    count: int = 80,
    *,
    seed: int = 20261208,
    dt: float = 1.25,
    amp_scale: float = 1.0,
) -> list[MeasurementSample]:
    """Generate deterministic VRM decay samples around the target baseline."""
    rng = random.Random(seed)
    bx, by, bz = BASELINE_VOLTS
    samples: list[MeasurementSample] = []
    for idx in range(count):
        t = idx * dt
        # Distinct, realistic viscous remanent decay on each axis with ~1e-4 V noise.
        dx = amp_scale * (
            0.00245 * math.exp(-t / (34.0 * max(dt, 1.0)))
            + 0.00085
            - 0.00018 * math.log1p(t / (14.0 * max(dt, 1.0)))
        ) + rng.gauss(0.0, 9.5e-5)
        dy = amp_scale * (
            -0.00195 * math.exp(-t / (46.0 * max(dt, 1.0)))
            - 0.00065
            + 0.00012 * math.log1p(t / (18.0 * max(dt, 1.0)))
        ) + rng.gauss(0.0, 9.0e-5)
        dz = amp_scale * (
            0.00105 * math.exp(-t / (60.0 * max(dt, 1.0)))
            + 0.00008
            - 0.00009 * math.log1p(t / (22.0 * max(dt, 1.0)))
        ) + rng.gauss(0.0, 8.5e-5)
        samples.append(
            MeasurementSample(
                time_s=t,
                x_volts=bx + dx,
                y_volts=by + dy,
                z_volts=bz + dz,
            )
        )
    return samples


def _generate_step_samples(
    count: int = 80,
    *,
    seed: int = 20261209,
    dt: float = 1.25,
) -> list[MeasurementSample]:
    """Generate samples with a -31 V flux-jump step on X halfway through while Y/Z stay small."""
    base = _generate_simulated_samples(count, seed=seed, dt=dt, amp_scale=1.0)
    step_idx = count // 2
    bx, _, _ = BASELINE_VOLTS
    stepped: list[MeasurementSample] = []
    for idx, sample in enumerate(base):
        if idx < step_idx:
            # Before step: X near +0.008 V (small offset from baseline)
            x_val = sample.x_volts
        else:
            # At step: X drops to -31.0 V in one sample and stays there with tiny noise
            x_val = bx - 31.0 + (sample.x_volts - bx)
        stepped.append(
            MeasurementSample(
                time_s=sample.time_s,
                x_volts=x_val,
                y_volts=sample.y_volts,
                z_volts=sample.z_volts,
            )
        )
    return stepped


def _write_fixture_csv(
    path: Path,
    start_epoch: float,
    samples: list[MeasurementSample],
    *,
    append: bool = False,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    bx, by, bz = BASELINE_VOLTS
    with path.open("a" if append else "w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        if not append:
            writer.writerow(CSV_HEADER)
        for sample in samples:
            local_ts = datetime.fromtimestamp(start_epoch + sample.time_s).isoformat(
                sep=" ", timespec="milliseconds"
            )
            writer.writerow(
                (
                    f"{sample.time_s:.6f}",
                    local_ts,
                    f"{sample.x_volts:.9g}",
                    f"{sample.y_volts:.9g}",
                    f"{sample.z_volts:.9g}",
                    f"{bx:.9g}",
                    f"{by:.9g}",
                    f"{bz:.9g}",
                    f"{sample.x_volts - bx:.9g}",
                    f"{sample.y_volts - by:.9g}",
                    f"{sample.z_volts - bz:.9g}",
                    "Volts",
                )
            )


def _create_history_fixtures(root: Path) -> None:
    """Create synthetic VRM history fixtures in a temporary folder (never touches D:\\LongCore_data)."""
    base_start = datetime(2026, 12, 8, 15, 0, 0, tzinfo=timezone.utc).timestamp()
    calibration = {"x": -3.41, "y": -3.47, "z": -2.516, "range_factor": 1e-5}

    # 1. Standalone completed session (oldest)
    s1_path = root / "core_26A_run01.csv"
    s1_samples = _generate_simulated_samples(60, seed=101, dt=15.0, amp_scale=0.85)
    _write_fixture_csv(s1_path, base_start, s1_samples, append=False)
    write_vrm_output_manifest(
        s1_path,
        session_id="26a-run01-a4f8",
        session_start_epoch=base_start,
        session_end_epoch=base_start + s1_samples[-1].time_s,
        outcome="operator_stopped",
        row_count=len(s1_samples),
        write_mode="new",
        interval_s=15.0,
        spacing_mode="Linear",
        display_unit="Volts",
        baseline_volts=BASELINE_VOLTS,
        calibration=calibration,
        device_port="COM3",
        provenance="live_hardware",
    )

    # 2. Appended session pair sharing one CSV (first segment + appended second segment)
    series_path = root / "core_26B_series.csv"
    s2_start = base_start + 3600
    s2_samples = _generate_simulated_samples(48, seed=202, dt=15.0, amp_scale=1.10)
    _write_fixture_csv(series_path, s2_start, s2_samples, append=False)
    write_vrm_output_manifest(
        series_path,
        session_id="26b-seg1-c81e",
        session_start_epoch=s2_start,
        session_end_epoch=s2_start + s2_samples[-1].time_s,
        outcome="operator_stopped",
        row_count=len(s2_samples),
        write_mode="new",
        interval_s=15.0,
        spacing_mode="Linear",
        display_unit="Volts",
        baseline_volts=BASELINE_VOLTS,
        calibration=calibration,
        device_port="COM3",
        provenance="live_hardware",
    )

    s3_start = base_start + 7200
    s3_samples = _generate_simulated_samples(80, seed=303, dt=18.0, amp_scale=1.25)
    _write_fixture_csv(series_path, s3_start, s3_samples, append=True)
    write_vrm_output_manifest(
        series_path,
        session_id="26b-seg2-f30d",
        session_start_epoch=s3_start,
        session_end_epoch=s3_start + s3_samples[-1].time_s,
        outcome="operator_stopped",
        row_count=len(s3_samples),
        write_mode="append",
        interval_s=18.0,
        spacing_mode="Linear",
        display_unit="Volts",
        baseline_volts=BASELINE_VOLTS,
        calibration=calibration,
        device_port="COM3",
        provenance="live_hardware",
    )

    # 3. Open / interrupted session (CSV without finalized manifest + torn final line)
    open_path = root / "core_26C_open.csv"
    open_start = base_start + 10800
    open_samples = _generate_simulated_samples(32, seed=404, dt=10.0, amp_scale=0.95)
    _write_fixture_csv(open_path, open_start, open_samples, append=False)
    with open_path.open("ab") as handle:
        handle.write(b"330.0,2026-12-08 12:05:30.000,0.0124")
    os.utime(open_path, (open_start, open_start))

    # 4. Unreadable file (corrupted row so tooltip displays parse failure reason)
    bad_path = root / "core_26D_damaged.csv"
    bad_start = base_start + 5400
    bad_samples = _generate_simulated_samples(4, seed=505, dt=5.0, amp_scale=1.0)
    _write_fixture_csv(bad_path, bad_start, bad_samples, append=False)
    with bad_path.open("ab") as handle:
        handle.write(b"25.0,2026-12-08 10:30:25.000,not_a_float\n")
    os.utime(bad_path, (bad_start, bad_start))


def _populate_window(window: MainWindow, samples: list[MeasurementSample]) -> None:
    """Inject realistic simulated run state directly into widgets without touching serial."""
    window.port_combo.clear()
    window.port_combo.addItem("SIMULATED (No Serial)")
    window.port_combo.setCurrentIndex(0)
    window.port_combo.setEnabled(False)

    window.unit_combo.setCurrentText("Volts")
    window.interval_spin.setValue(1.250)
    window.spacing_combo.setCurrentText("Linear")
    window.ini_path_edit.setText("VB6/Paleomag_v3.INI")
    window.file_edit.setText("SIMULATED/vrm_decay_run_04.csv")

    # Reset console so timestamps and messages look tidy and realistic
    window.console_output.clear()
    window._append_console("Simulated SQUID ready (offscreen preview).")
    window._append_console(
        "Loaded calibration from INI: X=-3.41, Y=-3.47, Z=-2.516, RangeFact=1.00e-05"
    )

    # Inject baseline
    window._baseline_raw = BASELINE_VOLTS
    window._update_baseline_labels()
    bx, by, bz = BASELINE_VOLTS
    window._append_console(
        f"Baseline taken — X:{bx:+.4g}  Y:{by:+.4g}  Z:{bz:+.4g} V  (displayed in Volts)"
    )

    # Set a deterministic session start wall-clock epoch for the top axis
    session_start = datetime(2026, 12, 8, 11, 0, 0).timestamp()
    window._session_start_epoch = session_start
    window._abs_axis.set_session_start(session_start)

    # Reflect active logging button states cleanly
    window.baseline_btn.setEnabled(False)
    window.start_btn.setEnabled(False)
    window.stop_btn.setEnabled(True)
    if window._design_hooks and window._design_hooks.on_logging_state_changed:
        window._design_hooks.on_logging_state_changed(True)

    window._append_console("Logging to SIMULATED/vrm_decay_run_04.csv")
    window._set_status("Acquisition started · SIMULATED/vrm_decay_run_04.csv")

    # Inject all simulated samples directly into plot and readouts
    for sample in samples:
        window._handle_sample(sample)

    # Ensure plot auto-ranges tightly around all injected data
    plot_panel = getattr(window, "plot_panel", None)
    if plot_panel is not None:
        plot_panel.reset_auto_range()
    else:
        vb = window.plot.getViewBox()
        vb.autoRange(padding=0.06)


def _flush_events(app: QtWidgets.QApplication, rounds: int = 4) -> None:
    for _ in range(rounds):
        app.processEvents(QtCore.QEventLoop.ProcessEventsFlag.AllEvents)


def _capture_widget(
    app: QtWidgets.QApplication,
    widget: QtWidgets.QWidget,
    plot: pg.PlotWidget,
    width: int,
    height: int,
    out_path: Path,
) -> Path:
    widget.resize(width, height)
    _flush_events(app, 6)
    plot_panel = getattr(widget, "plot_panel", None)
    if plot_panel is not None:
        plot_panel.reset_auto_range()
    else:
        plot.getViewBox().autoRange(padding=0.06)
    _flush_events(app, 4)

    pixmap = widget.grab()
    if pixmap.width() != width or pixmap.height() != height:
        pixmap = pixmap.scaled(
            width,
            height,
            QtCore.Qt.AspectRatioMode.IgnoreAspectRatio,
            QtCore.Qt.TransformationMode.SmoothTransformation,
        )
    if not pixmap.save(str(out_path), "PNG"):
        raise RuntimeError(f"Failed to save preview image: {out_path}")
    return out_path


def render_design(
    app: QtWidgets.QApplication,
    spec: DesignSpec,
    samples: list[MeasurementSample],
    output_dir: Path,
) -> list[Path]:
    saved: list[Path] = []
    window = MainWindow(design=spec, force_simulated=True, persist_layout=False)
    window.setMaximumSize(16777215, 16777215)
    _populate_window(window, samples)
    window.show()
    _flush_events(app, 6)

    themes_to_render = spec.themes if (spec.themes and spec.apply_theme is not None) else (None,)
    for theme in themes_to_render:
        if theme is not None and spec.apply_theme is not None:
            spec.apply_theme(window, theme)
            _flush_events(app, 4)
        suffix = f"_{theme}" if theme is not None else ""
        for width, height in RESOLUTIONS:
            out_path = output_dir / f"design_{spec.number}_{spec.slug}{suffix}_{width}x{height}.png"
            saved.append(_capture_widget(app, window, window.plot, width, height, out_path))

    window.close()
    window.deleteLater()
    _flush_events(app, 4)
    return saved


def render_step_previews(
    app: QtWidgets.QApplication,
    spec: DesignSpec,
    output_dir: Path,
) -> list[Path]:
    """Render live design 6 previews with a synthetic -31 V step on X halfway through."""
    saved: list[Path] = []
    step_samples = _generate_step_samples(80)
    window = MainWindow(design=spec, force_simulated=True, persist_layout=False)
    window.setMaximumSize(16777215, 16777215)
    _populate_window(window, step_samples)
    window._append_console("Detected -31.0 V X-channel step at t = 50.0 s (Y/Z unaffected in Separate axes mode).")
    window.show()
    _flush_events(app, 6)

    for theme in UMN_THEMES:
        if spec.apply_theme is not None:
            spec.apply_theme(window, theme)
            _flush_events(app, 4)
        out_path = output_dir / f"design_{spec.number}_{spec.slug}_step_{theme}_1440x900.png"
        saved.append(_capture_widget(app, window, window.plot, 1440, 900, out_path))

    window.close()
    window.deleteLater()
    _flush_events(app, 4)
    return saved


def render_history_previews(
    app: QtWidgets.QApplication,
    output_dir: Path,
) -> list[Path]:
    saved: list[Path] = []
    with tempfile.TemporaryDirectory(prefix="vrm_history_preview_") as tmpdir:
        tmp_path = Path(tmpdir)
        fixture_root = tmp_path / "sessions"
        fixture_archive = tmp_path / "archive"
        _create_history_fixtures(fixture_root)

        widget = HistoryView(
            fixture_root,
            fixture_archive,
            theme="light",
            persist_layout=False,
        )
        widget.setWindowTitle("RapidPy VRM Logger — Session History")
        widget.setMaximumSize(16777215, 16777215)

        # Select the completed appended session so the plot, summary, and Archive button are active.
        timer = QtCore.QElapsedTimer()
        timer.start()
        while not widget.sessions and timer.elapsed() < 5000:
            _flush_events(app)
            QtCore.QThread.msleep(5)
        for idx, summary in enumerate(widget.sessions):
            if summary.session_id == "26b-seg2-f30d":
                widget.select_row(idx)
                break
        while widget.selected_report is None and timer.elapsed() < 5000:
            _flush_events(app)
            QtCore.QThread.msleep(5)

        widget.show()
        _flush_events(app, 6)

        for theme in UMN_THEMES:
            widget.set_theme(theme)
            _flush_events(app, 4)
            for width, height in RESOLUTIONS:
                out_path = output_dir / f"history_umn_soft_{theme}_{width}x{height}.png"
                saved.append(_capture_widget(app, widget, widget.plot, width, height, out_path))

        # Rearranged History preview: dock Session Summary below Session History in the left column.
        widget.dock_window.removeDockWidget(widget.summary_dock)
        widget.dock_window.addDockWidget(
            QtCore.Qt.DockWidgetArea.LeftDockWidgetArea,
            widget.summary_dock,
        )
        widget.dock_window.splitDockWidget(
            widget.sessions_dock,
            widget.summary_dock,
            QtCore.Qt.Orientation.Vertical,
        )
        widget.summary_dock.show()
        widget.resize(1440, 900)
        _flush_events(app, 6)
        widget.dock_window.resizeDocks(
            [widget.sessions_dock, widget.plot_dock],
            [560, 860],
            QtCore.Qt.Orientation.Horizontal,
        )
        widget.dock_window.resizeDocks(
            [widget.sessions_dock, widget.summary_dock],
            [330, 500],
            QtCore.Qt.Orientation.Vertical,
        )
        _flush_events(app, 6)

        for theme in UMN_THEMES:
            widget.set_theme(theme)
            _flush_events(app, 4)
            out_path = output_dir / f"history_umn_soft_rearranged_{theme}_1440x900.png"
            saved.append(_capture_widget(app, widget, widget.plot, 1440, 900, out_path))

        widget.close()
        widget.deleteLater()
        _flush_events(app, 4)
    return saved


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Render offscreen PNG previews of VRM Logger UI designs and History views."
    )
    parser.add_argument(
        "--output",
        required=True,
        help="Output directory for design_<N>_<slug>_<W>x<H>.png and history preview files.",
    )
    args = parser.parse_args(argv)

    output_dir = Path(args.output)
    output_dir.mkdir(parents=True, exist_ok=True)

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(["preview_designs"])
    if sys.platform == "win32":
        _win_fonts = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
        for _ttf in ("segoeui.ttf", "segoeuib.ttf", "consola.ttf", "consolab.ttf", "arial.ttf", "arialbd.ttf"):
            _font_file = _win_fonts / _ttf
            if _font_file.is_file():
                QtGui.QFontDatabase.addApplicationFont(str(_font_file))
    pg.setConfigOptions(antialias=True)

    samples = _generate_simulated_samples(80)
    all_saved: list[Path] = []
    for number in sorted(DESIGNS):
        spec = DESIGNS[number]
        saved = render_design(app, spec, samples, output_dir)
        all_saved.extend(saved)
        for path in saved:
            print(f"Saved {path}")

    if 6 in DESIGNS:
        step_saved = render_step_previews(app, DESIGNS[6], output_dir)
        all_saved.extend(step_saved)
        for path in step_saved:
            print(f"Saved {path}")

    history_saved = render_history_previews(app, output_dir)
    all_saved.extend(history_saved)
    for path in history_saved:
        print(f"Saved {path}")

    print(f"Rendered {len(all_saved)} previews to {output_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
