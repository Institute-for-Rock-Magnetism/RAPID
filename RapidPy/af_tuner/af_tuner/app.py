from __future__ import annotations

import csv
import json
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np
from rapidpy_common.plots import pg
from PySide6 import QtCore, QtGui, QtWidgets


def _bootstrap_common_imports() -> None:
    root = Path(__file__).resolve().parents[2]
    for directory in (root, root.parent):
        if str(directory) not in sys.path:
            sys.path.insert(0, str(directory))


_bootstrap_common_imports()
from rapidpy_common.af_relay_settings import relay_migration_settings
from rapidpy_common.af_relay_widget import RelayWiringSummary
from rapidpy_common.relay_wiring import preserve_relay_migration
from rapidpy_common.adwin_af import (  # noqa: E402
    AdwinAFController,
    AdwinBoardConfig,
    AdwinCoilLimits,
    AdwinDenseCaptureRequest,
    AdwinDenseCaptureResult,
    AdwinError,
    AdwinRampRequest,
)
from rapidpy_common.glass import (  # noqa: E402
    GLASS,
    GlassBackdrop,
    apply_glass_shadow,
    apply_glassmorphism_theme,
    style_glass_plot,
)
from rapidpy_common.dense_plot import DensePlot, WAVEFORM_HINT, waveform_curve  # noqa: E402
from rapidpy_common.ui import (  # noqa: E402
    apply_window_bounds_guard,
    load_app_icon,
    set_app_icon,
)
from rapidpy_common.resources import asset_directory  # noqa: E402
from rapidpy_common.af_diagnostic_safety import af_diagnostic_operation  # noqa: E402
from rapidpy_common.af_history import coil_calibration, firing_context, run_observed  # noqa: E402
from rapidpy_common.af_readback_guard import AfCommissioningGuard, AfCommissioningSession, accepted_guard, load_guard_station  # noqa: E402
from RapidPy.af_tuner.af_safety import AfSafety, coil_limits, ramp_board, stable_backend  # noqa: E402
_ramp_board = ramp_board  # Name used before the shared safety module.

APP_ID = "af_tuner"

def _style_status(widget: QtWidgets.QLabel, text: str, level: str, accessible_name: str) -> None:
    widget.setObjectName("statusText")
    widget.setProperty("status", level)
    widget.setText(text)
    widget.setAccessibleName(accessible_name)
    widget.setAccessibleDescription(f"{level.title()} state. {text}")
    widget.style().unpolish(widget)
    widget.style().polish(widget)
    widget.update()


_MAROON = GLASS.maroon
_MAROON_DARK = GLASS.maroon_dark
_GOLD = GLASS.gold
_INK = GLASS.ink
_MUTED = GLASS.muted


AF_TUNER_QSS = f"""
QMainWindow#afTunerWindow {{
    background: #efe6e0;
}}
QWidget#glassBackdrop QFrame#afHeader {{
    background: qlineargradient(
        x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 255, 255, 0.86), stop:1 rgba(255, 252, 249, 0.72)
    );
    border: 1px solid rgba(122, 2, 25, 0.22);
    border-radius: 14px;
}}
QWidget#glassBackdrop QLabel#afHeaderTitle {{
    color: {_MAROON};
    font-size: 18px;
    font-weight: 780;
}}
QWidget#glassBackdrop QLabel#afHeaderSubtitle {{
    color: {_MUTED};
    font-size: 11px;
}}
QWidget#glassBackdrop QFrame#card {{
    background: qlineargradient(
        x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 255, 255, 0.86), stop:0.12 rgba(255, 253, 251, 0.78),
        stop:1 rgba(255, 251, 248, 0.70)
    );
    border: 1px solid rgba(255, 255, 255, 0.94);
    border-bottom-color: rgba(122, 2, 25, 0.16);
    border-radius: 14px;
}}
QWidget#glassBackdrop QLabel#cardTitle {{
    color: {_MAROON};
    font-size: 13.5px;
    font-weight: 760;
}}
QWidget#glassBackdrop QLabel#sectionHeader {{
    color: {_MUTED};
    font-size: 10px;
    font-weight: 740;
    letter-spacing: 0.7px;
}}
QWidget#glassBackdrop QLabel#hintText {{
    color: {_MUTED};
    font-size: 10.5px;
}}
QWidget#glassBackdrop QLabel#tableHdr {{
    color: {_MUTED};
    font-size: 10.5px;
    font-weight: 700;
}}
QWidget#glassBackdrop QLabel#fieldLabel {{
    color: {_INK};
    font-size: 11px;
    font-weight: 600;
}}
QWidget#glassBackdrop QLabel#statusText,
QWidget#glassBackdrop QLabel#statusChip {{
    color: #493b3e;
    background: rgba(255, 255, 255, 0.78);
    border: 1px solid rgba(73, 59, 62, 0.24);
    border-radius: 8px;
    padding: 3px 8px;
    font-size: 11px;
    font-weight: 680;
}}
QWidget#glassBackdrop QLabel#statusText[status="ready"],
QWidget#glassBackdrop QLabel#statusChip[status="ready"] {{
    color: #14532d;
    background: rgba(220, 252, 231, 0.88);
    border-color: rgba(21, 128, 61, 0.42);
}}
QWidget#glassBackdrop QLabel#statusText[status="active"],
QWidget#glassBackdrop QLabel#statusChip[status="active"] {{
    color: #713f12;
    background: rgba(254, 249, 195, 0.92);
    border-color: rgba(202, 138, 4, 0.48);
}}
QWidget#glassBackdrop QLabel#statusText[status="warning"],
QWidget#glassBackdrop QLabel#statusChip[status="warning"] {{
    color: #7c2d12;
    background: rgba(255, 237, 213, 0.92);
    border-color: rgba(180, 83, 9, 0.48);
}}
QWidget#glassBackdrop QLabel#statusText[status="error"],
QWidget#glassBackdrop QLabel#statusText[status="unavailable"],
QWidget#glassBackdrop QLabel#statusChip[status="error"],
QWidget#glassBackdrop QLabel#statusChip[status="unavailable"] {{
    color: #7f1d1d;
    background: rgba(254, 226, 226, 0.90);
    border-color: rgba(185, 28, 28, 0.48);
}}
QWidget#glassBackdrop QLabel#statusText[status="simulated"],
QWidget#glassBackdrop QLabel#statusChip[status="simulated"] {{
    color: #4c1d95;
    background: rgba(237, 233, 254, 0.92);
    border-color: rgba(109, 40, 217, 0.45);
}}
QWidget#glassBackdrop QFrame#telemetryTile {{
    background: qlineargradient(
        x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 255, 255, 0.95), stop:1 rgba(255, 249, 244, 0.82)
    );
    border: 1px solid rgba(122, 2, 25, 0.18);
    border-radius: 11px;
}}
QWidget#glassBackdrop QFrame#telemetryTile[accent="gold"] {{
    background: qlineargradient(
        x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 250, 235, 0.96), stop:1 rgba(255, 244, 214, 0.82)
    );
    border: 1px solid rgba(196, 138, 12, 0.45);
}}
QWidget#glassBackdrop QLabel#telemetryKey {{
    color: {_MUTED};
    font-size: 9.5px;
    font-weight: 740;
    letter-spacing: 0.7px;
}}
QWidget#glassBackdrop QLabel#telemetryVal {{
    color: {_MAROON_DARK};
    font-size: 19px;
    font-weight: 780;
}}
QWidget#glassBackdrop QLabel#telemetrySub {{
    color: {_MUTED};
    font-size: 10.5px;
}}
QWidget#glassBackdrop QLabel#plotSummary {{
    background: rgba(255, 251, 246, 0.88);
    border: 1px solid rgba(122, 2, 25, 0.20);
    border-radius: 9px;
    padding: 6px 10px;
    color: {_INK};
    font-size: 11.5px;
}}
QWidget#glassBackdrop QFrame#cardDivider {{
    background: rgba(122, 2, 25, 0.14);
    max-height: 1px;
    min-height: 1px;
    border: none;
}}
QWidget#glassBackdrop QFrame#plotSurface {{
    background: rgba(255, 253, 250, 0.90);
    border: 1px solid rgba(122, 2, 25, 0.16);
    border-radius: 11px;
}}
QWidget#glassBackdrop QLabel#plotTitle {{
    color: {_MAROON_DARK};
    font-size: 12px;
    font-weight: 700;
}}
QWidget#glassBackdrop QPushButton {{
    min-height: 20px;
    background: qlineargradient(
        x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 255, 255, 0.95), stop:1 rgba(250, 245, 242, 0.86)
    );
    color: {_INK};
    border: 1px solid rgba(122, 2, 25, 0.30);
    border-bottom-color: rgba(122, 2, 25, 0.42);
    border-radius: 8px;
    padding: 4px 10px;
    font-weight: 600;
}}
QWidget#glassBackdrop QPushButton:hover {{
    background: rgba(255, 255, 255, 0.99);
    border-color: rgba(122, 2, 25, 0.56);
}}
QWidget#glassBackdrop QPushButton:pressed {{
    background: rgba(242, 229, 225, 0.96);
}}
QWidget#glassBackdrop QPushButton:focus {{
    border: 2px solid {_MAROON};
}}
QWidget#glassBackdrop QPushButton:disabled {{
    color: rgba(56, 46, 48, 0.46);
    background: rgba(243, 238, 236, 0.65);
    border: 1px dashed rgba(122, 2, 25, 0.22);
}}
QWidget#glassBackdrop QPushButton#accent,
QWidget#glassBackdrop QPushButton#connectAction {{
    color: #fff9eb;
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #8E0420, stop:1 {_MAROON_DARK});
    border: 1px solid rgba(76, 0, 16, 0.72);
    font-weight: 700;
}}
QWidget#glassBackdrop QPushButton#accent:hover,
QWidget#glassBackdrop QPushButton#connectAction:hover {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #A30829, stop:1 #600014);
}}
QWidget#glassBackdrop QPushButton#accent:pressed,
QWidget#glassBackdrop QPushButton#connectAction:pressed {{
    background: {_MAROON_DARK};
}}
QWidget#glassBackdrop QPushButton#accent:focus,
QWidget#glassBackdrop QPushButton#connectAction:focus {{
    border: 2px solid {_GOLD};
}}
QWidget#glassBackdrop QPushButton#accent:disabled,
QWidget#glassBackdrop QPushButton#connectAction:disabled {{
    color: rgba(255, 249, 235, 0.68);
    background: rgba(122, 2, 25, 0.36);
    border: 1px solid rgba(122, 2, 25, 0.25);
}}
QWidget#glassBackdrop QPushButton#danger:enabled,
QWidget#glassBackdrop QPushButton#accent[running="true"] {{
    color: #ffffff;
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #c81e1e, stop:1 #991b1b);
    border: 1px solid #7f1d1d;
    font-weight: 750;
}}
QWidget#glassBackdrop QPushButton#danger:enabled:hover,
QWidget#glassBackdrop QPushButton#accent[running="true"]:hover {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #dc2626, stop:1 #b91c1c);
}}
QWidget#glassBackdrop QPushButton#danger:disabled {{
    color: #8b3a3a;
    background: rgba(254, 226, 226, 0.56);
    border: 1px solid rgba(185, 28, 28, 0.36);
    font-weight: 720;
}}
QWidget#glassBackdrop QRadioButton#coilChoice {{
    background: rgba(255, 255, 255, 0.90);
    color: {_INK};
    border: 1px solid rgba(122, 2, 25, 0.28);
    border-radius: 9px;
    padding: 5px 13px;
    font-weight: 700;
    spacing: 0px;
}}
QWidget#glassBackdrop QRadioButton#coilChoice:hover {{
    background: rgba(255, 255, 255, 0.98);
    border-color: rgba(122, 2, 25, 0.55);
}}
QWidget#glassBackdrop QRadioButton#coilChoice:checked {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #8E0420, stop:1 {_MAROON_DARK});
    color: #fff9eb;
    border: 1px solid {_MAROON_DARK};
}}
QWidget#glassBackdrop QRadioButton#coilChoice:focus {{
    border: 2px solid {_GOLD};
}}
QWidget#glassBackdrop QRadioButton#coilChoice:disabled {{
    background: rgba(239, 234, 231, 0.82);
    color: rgba(56, 46, 48, 0.48);
    border-color: rgba(122, 2, 25, 0.14);
}}
QWidget#glassBackdrop QRadioButton#coilChoice::indicator {{
    width: 0px;
    height: 0px;
    border: none;
    background: transparent;
}}
QWidget#glassBackdrop QCheckBox#lockChoice {{
    background: rgba(255, 255, 255, 0.90);
    color: {_INK};
    border: 1px solid rgba(122, 2, 25, 0.28);
    border-radius: 9px;
    padding: 5px 11px;
    font-weight: 680;
    spacing: 0px;
}}
QWidget#glassBackdrop QCheckBox#lockChoice:hover {{
    border-color: rgba(122, 2, 25, 0.55);
    background: rgba(255, 255, 255, 0.98);
}}
QWidget#glassBackdrop QCheckBox#lockChoice:checked {{
    background: #fff3d4;
    color: #51360d;
    border: 1px solid #b87b12;
}}
QWidget#glassBackdrop QCheckBox#lockChoice:focus {{
    border: 2px solid {_MAROON};
}}
QWidget#glassBackdrop QCheckBox#lockChoice::indicator {{
    width: 0px;
    height: 0px;
    border: none;
    background: transparent;
}}
QWidget#glassBackdrop QLineEdit,
QWidget#glassBackdrop QSpinBox,
QWidget#glassBackdrop QDoubleSpinBox {{
    min-height: 20px;
    background: rgba(255, 255, 255, 0.94);
    border: 1px solid rgba(122, 2, 25, 0.26);
    border-radius: 8px;
    padding: 3px 7px;
    color: {_INK};
    selection-background-color: {_MAROON};
    selection-color: #ffffff;
}}
QWidget#glassBackdrop QSpinBox,
QWidget#glassBackdrop QDoubleSpinBox {{
    padding-right: 26px;
}}
QWidget#glassBackdrop QDoubleSpinBox[readOnly="true"] {{
    background: rgba(246, 239, 235, 0.84);
    color: {_MUTED};
    border: 1px solid rgba(122, 2, 25, 0.14);
    padding-right: 8px;
}}
QWidget#glassBackdrop QLineEdit:focus,
QWidget#glassBackdrop QSpinBox:focus,
QWidget#glassBackdrop QDoubleSpinBox:focus {{
    border: 2px solid {_MAROON};
    background: #ffffff;
}}
QWidget#glassBackdrop QPlainTextEdit#console {{
    background: rgba(30, 22, 25, 0.90);
    color: #fff2c9;
    border: 1px solid rgba(253, 181, 21, 0.34);
    border-radius: 10px;
    padding: 6px 8px;
    font-family: Consolas, "Cascadia Mono", monospace;
    font-size: 11px;
    selection-background-color: {_MAROON};
}}
QWidget#glassBackdrop QSplitter::handle {{
    background: rgba(122, 2, 25, 0.08);
    border-radius: 3px;
}}
QWidget#glassBackdrop QSplitter::handle:hover {{
    background: rgba(122, 2, 25, 0.22);
}}
QStatusBar {{
    background: rgba(255, 252, 249, 0.90);
    border-top: 1px solid rgba(122, 2, 25, 0.18);
    color: {_INK};
    font-size: 11px;
    padding: 2px 8px;
}}
QStatusBar::item {{
    border: none;
}}
"""


def apply_af_tuner_theme(app: QtWidgets.QApplication) -> None:
    """Apply the shared RapidPy glassmorphism theme plus AF Tuner tokens."""
    apply_glassmorphism_theme(app)
    if AF_TUNER_QSS not in app.styleSheet():
        app.setStyleSheet(app.styleSheet() + AF_TUNER_QSS)


@dataclass(slots=True)
class CoilTuningConfig:
    axial_res_freq: float = 877.0
    axial_max_ramp: float = 0.5
    axial_max_monitor: float = 0.5
    trans_res_freq: float = 1000.0
    trans_max_ramp: float = 0.5
    trans_max_monitor: float = 0.5


@dataclass(slots=True)
class AutoTuneConfig:
    low_freq: float = 760.0
    high_freq: float = 1050.0
    step_freq: float = 5.0
    hold_ms: int = 500
    io_rate_hz: float = 25000.0


@dataclass(slots=True)
class ClipCaptureConfig:
    sine_freq_hz: float = 877.0
    amplitude_v: float = 0.5
    duration_ms: int = 220
    io_rate_hz: float = 25000.0
    ramp_up_slope_vps: float = 200.0
    ramp_down_slope_vps: float = 200.0
    ramp_down_periods: int = 2


@dataclass(slots=True)
class BackendConfig:
    board_num: int = 1
    bin_folder: str = ""
    boot_file: str = "ADwin9.btl"
    process_file: str = ""
    ramp_dac_chan: int = 1
    monitor_adc_chan: int = 1
    legacy_relay_settings: dict = field(default_factory=dict)


@dataclass(slots=True)
class SweepPoint:
    freq_hz: float
    monitor_peak_v: float
    ramp_peak_v: float
    points_per_period: float


@dataclass(slots=True)
class AutoTuneResult:
    best_freq_hz: float
    best_monitor_peak_v: float
    points: list[SweepPoint]


@dataclass(slots=True)
class CaptureEnvelope:
    label: str
    freq_hz: float
    amplitude_v: float
    capture: AdwinDenseCaptureResult
    observed_ramp_v: float
    observed_monitor_v: float


COIL_CONFIG_PATH = Path.home() / ".rapidpy_af_tuner.json"
BACKEND_CONFIG_PATH = Path.home() / ".rapidpy_af_backend.json"
AUTOTUNE_CONFIG_PATH = Path.home() / ".rapidpy_af_autotune.json"
CLIP_CAPTURE_PATH = Path.home() / ".rapidpy_af_clip_capture.json"


def _default_process_file() -> str:
    from rapidpy_common.adwin_af import default_sineout_process_file
    return default_sineout_process_file()


def _assets_dir() -> Path:
    return asset_directory(
        "af_tuner_assets",
        Path(__file__).resolve().parents[1] / "assets",
    )


def _copy_config(obj):
    return type(obj)(**asdict(obj))


def load_dataclass(path: Path, cls):
    if not path.exists():
        return cls()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        defaults = asdict(cls())
        for key in defaults:
            if key in data:
                defaults[key] = data[key]
        if cls is BackendConfig:
            defaults["legacy_relay_settings"] = relay_migration_settings(data)
        return cls(**defaults)
    except (OSError, json.JSONDecodeError, TypeError):
        return cls()


def save_dataclass(path: Path, obj) -> None:
    try:
        payload = asdict(obj)
        preserve_relay_migration(payload.pop("legacy_relay_settings", None))
        path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    except (OSError, ValueError, RuntimeError):
        return


class AutoTuneWorker(QtCore.QObject):
    progress = QtCore.Signal(str)
    finished = QtCore.Signal(object)
    failed = QtCore.Signal(str)

    def __init__(
        self,
        backend: BackendConfig,
        limits: AdwinCoilLimits,
        low_freq: float,
        high_freq: float,
        step_freq: float,
        hold_ms: int,
        io_rate_hz: float,
        ramp_peak_v: float,
        monitor_peak_v: float,
        coil: str,
        parent: QtCore.QObject | None = None,
        *, history_warning=None, firmware_version=None, commissioning=None,
    ) -> None:
        super().__init__(parent)
        self._backend = _copy_config(backend)
        self._limits = limits
        self._low = low_freq
        self._high = high_freq
        self._step = step_freq
        self._hold_ms = hold_ms
        self._io_rate_hz = io_rate_hz
        self._ramp_peak_v = ramp_peak_v
        self._monitor_peak_v = monitor_peak_v
        self._coil = coil
        self._abort = False
        self._history_warning = history_warning
        self._firmware_version = firmware_version
        self._commissioning = commissioning

    def prepare(self, confirm=None):
        board = ramp_board(self._backend)
        board.require_confirmed_wiring()
        duration_s = max(float(self._hold_ms) / 1000.0, 0.001)
        slope = self._ramp_peak_v / duration_s
        if not (0 < self._low <= self._high and self._step > 0 and self._low + self._step > self._low):
            raise ValueError("Sweep values must satisfy 0 < low <= high and step > 0.")
        station = load_guard_station(board)
        sweep = []
        freq = self._low
        while freq <= self._high + 1e-9:
            if self._abort:
                raise InterruptedError("Auto-tune cancelled before output initialization.")
            guard = accepted_guard(station, self._coil, freq, session=self._commissioning)
            if isinstance(guard, AfCommissioningGuard):
                guard.require_acknowledgement(confirm)
            request = AdwinRampRequest(
                slope_up=slope, slope_down=slope, peak_monitor_voltage=self._monitor_peak_v,
                sine_freq_hz=freq, ramp_peak_voltage=self._ramp_peak_v, active_coil=self._coil,
                ramp_mode=3, hold_ms=self._hold_ms, ramp_down_mode=1, io_rate_hz=self._io_rate_hz,
                noise_level=5,
            )
            guard.register_limits(request, self._limits.axial_ramp_max if self._coil == "axial" else self._limits.trans_ramp_max)
            sweep.append((request, guard))
            freq += self._step
        return board, sweep

    @QtCore.Slot()
    def run(self) -> None:
        try:
            if self._abort:
                raise InterruptedError("Auto-tune cancelled before output initialization.")
            board, sweep = self.prepare()
            controller = AdwinAFController(board=board, limits=self._limits)
            best_freq = self._low
            best_amp = -1.0
            points: list[SweepPoint] = []

            operation = {"action": "auto_tune_sweep", "owner_app": APP_ID,
                         "coil": self._coil, "low_hz": self._low, "high_hz": self._high,
                         "step_hz": self._step, "hold_ms": self._hold_ms, "io_rate_hz": self._io_rate_hz,
                         "ramp_peak_v": self._ramp_peak_v, "monitor_peak_v": self._monitor_peak_v}
            with af_diagnostic_operation(controller, operation) as observations:
                self.session_controller = controller
                for request, guard in sweep:
                    if self._abort:
                        raise InterruptedError("Auto-tune stopped by operator.")

                    freq = request.sine_freq_hz
                    self.progress.emit(f"Sweeping {freq:.4f} Hz…")
                    calibration = None if isinstance(guard, AfCommissioningGuard) else coil_calibration(
                        guard.source, list(zip(guard.monitor_v, guard.field_mT)))
                    with firing_context(pass_index=len(points) + 1):
                        result = run_observed(controller, controller.run_ramp, request, source="af_tuner",
                                              operation="auto_tune", should_cancel=lambda: self._abort,
                                              guard=guard, capture_waveform=True,
                                              calibration=calibration,
                                              warning=self._history_warning, firmware_version=self._firmware_version)
                    observations.append({"request": asdict(request), "result": asdict(result)})
                    points.append(
                        SweepPoint(
                            freq_hz=freq,
                            monitor_peak_v=result.monitor_peak_v,
                            ramp_peak_v=result.ramp_peak_v,
                            points_per_period=result.points_per_period,
                        )
                    )
                    self.progress.emit(
                        f"{freq:.4f} Hz -> monitor_peak={result.monitor_peak_v:.5f} V, "
                        f"ramp_peak={result.ramp_peak_v:.5f} V, {result.points_per_period:.1f} samples/cycle"
                    )
                    if result.monitor_peak_v > best_amp:
                        best_amp = result.monitor_peak_v
                        best_freq = freq

            self.finished.emit(
                AutoTuneResult(
                    best_freq_hz=best_freq,
                    best_monitor_peak_v=max(best_amp, 0.0),
                    points=points,
                )
            )
        except Exception as exc:
            self.failed.emit(str(exc))

    def abort(self) -> None:
        self._abort = True


class DenseCaptureWorker(QtCore.QObject):
    progress = QtCore.Signal(str)
    capture_ready = QtCore.Signal(object)
    finished = QtCore.Signal()
    failed = QtCore.Signal(str)

    def __init__(
        self,
        backend: BackendConfig,
        limits: AdwinCoilLimits,
        coil: str,
        freq_hz: float,
        amplitude_v: float,
        duration_ms: int,
        io_rate_hz: float,
        ramp_up_slope_vps: float,
        ramp_down_slope_vps: float,
        ramp_down_periods: int,
        label: str,
        parent: QtCore.QObject | None = None,
        *, history_warning=None, firmware_version=None, commissioning=None,
    ) -> None:
        super().__init__(parent)
        self._backend = _copy_config(backend)
        self._limits = limits
        self._coil = coil
        self._freq_hz = freq_hz
        self._amplitude_v = amplitude_v
        self._duration_ms = duration_ms
        self._io_rate_hz = io_rate_hz
        self._ramp_up_slope_vps = ramp_up_slope_vps
        self._ramp_down_slope_vps = ramp_down_slope_vps
        self._ramp_down_periods = ramp_down_periods
        self._label = label
        self._stop = False
        self._history_warning = history_warning
        self._firmware_version = firmware_version
        self._commissioning = commissioning

    def prepare(self, confirm=None):
        board = ramp_board(self._backend)
        board.require_confirmed_wiring()
        guard = accepted_guard(load_guard_station(board), self._coil, self._freq_hz, session=self._commissioning)
        if isinstance(guard, AfCommissioningGuard):
            guard.require_acknowledgement(confirm)
        return board, guard

    @QtCore.Slot()
    def run(self) -> None:
        try:
            if self._stop:
                raise InterruptedError("Capture cancelled before output initialization.")
            board, guard = self.prepare()
            controller = AdwinAFController(board=board, limits=self._limits)
            self.progress.emit(
                f"{self._label}: board-timed capture at {self._freq_hz:.3f} Hz, "
                f"{self._amplitude_v:.3f} V, {self._io_rate_hz:.0f} Hz IO rate"
            )
            request = AdwinDenseCaptureRequest(
                    sine_freq_hz=self._freq_hz,
                    amplitude_v=self._amplitude_v,
                    io_rate_hz=self._io_rate_hz,
                    duration_s=max(float(self._duration_ms) / 1000.0, 0.05),
                    dac_chan=board.ramp_dac_chan,
                    adc_chan=board.monitor_adc_chan,
                    noise_level=5,
                    ramp_mode=3,
                    ramp_up_slope_vps=self._ramp_up_slope_vps,
                    ramp_down_slope_vps=self._ramp_down_slope_vps,
                    ramp_down_periods=max(1, self._ramp_down_periods),
                    active_coil=self._coil,
                )
            operation = {"action": "dense_capture", "owner_app": APP_ID, "coil": self._coil, "request": asdict(request)}
            with af_diagnostic_operation(controller, operation) as observations:
                self.session_controller = controller
                with firing_context(step=self._label):
                    capture = run_observed(controller, controller.run_dense_loopback, request, source="af_tuner",
                                           operation="dense_capture", should_stop=lambda: self._stop, guard=guard,
                                           warning=self._history_warning, firmware_version=self._firmware_version)
                observations.append({"capture": asdict(capture)})
            self.capture_ready.emit(
                CaptureEnvelope(
                    label=self._label,
                    freq_hz=self._freq_hz,
                    amplitude_v=self._amplitude_v,
                    capture=capture,
                    observed_ramp_v=float(np.max(np.abs(capture.dac_v), initial=0.0)),
                    observed_monitor_v=float(np.max(np.abs(capture.adc_v), initial=0.0)),
                )
            )
            self.finished.emit()
        except Exception as exc:
            self.failed.emit(str(exc))

    def stop(self) -> None:
        self._stop = True


class MainWindow(QtWidgets.QMainWindow):
    history_warning = QtCore.Signal(str)
    commissioning_notice = QtCore.Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("afTunerWindow")
        self.setWindowTitle("RapidPy AF Tuner")
        self._commissioning = AfCommissioningSession(self.commissioning_notice.emit)

        self._coil_config = load_dataclass(COIL_CONFIG_PATH, CoilTuningConfig)
        self._runtime_coil_config = _copy_config(self._coil_config)
        self._backend_config = load_dataclass(BACKEND_CONFIG_PATH, BackendConfig)
        if not self._backend_config.process_file:
            self._backend_config.process_file = _default_process_file()
        self._backend_config = stable_backend(self._backend_config)
        self._autotune_config = load_dataclass(AUTOTUNE_CONFIG_PATH, AutoTuneConfig)
        self._clip_capture_config = load_dataclass(CLIP_CAPTURE_PATH, ClipCaptureConfig)

        self._ctrl: AdwinAFController | None = None
        self._connected = False
        self._last_version: int = 0
        self._worker_thread: QtCore.QThread | None = None
        self._close_after_cleanup = False
        self._worker: QtCore.QObject | None = None
        self._task_kind: str | None = None
        self._queued_capture_freq: float | None = None

        self._wave_time: list[float] = []
        self._wave_dac: list[float] = []
        self._wave_adc: list[float] = []
        self._sweep_freqs: list[float] = []
        self._sweep_monitor: list[float] = []
        self._sweep_ramp: list[float] = []
        self._last_export_kind = "waveform"

        self._safety = AfSafety(
            self, APP_ID,
            saved_board=lambda: ramp_board(load_dataclass(BACKEND_CONFIG_PATH, BackendConfig)),
            saved_limits=lambda: coil_limits(load_dataclass(COIL_CONFIG_PATH, CoilTuningConfig)),
            controller=lambda **config: AdwinAFController(**config),
            stop_workers=self._stop_workers,
        )
        self._build_ui()
        self.history_warning.connect(self._append)
        self.commissioning_notice.connect(self._show_commissioning)
        self._load_into_widgets()
        self._set_coil_locked(False, announce=False)
        self._set_backend_status("Not connected", "#6c5a53")
        self._set_comm_summary("Communication check not run yet.", "#6c5a53")
        self._set_relay_status("Relay controls OFF. Board not yet read.", "#6c5a53")
        self._reset_plot_view()

        compact_font = QtGui.QFont(self.font())
        compact_size = compact_font.pointSizeF()
        if compact_size > 0:
            compact_font.setPointSizeF(max(9.0, compact_size - 0.3))
            self.setFont(compact_font)

        set_app_icon(self, "af_tuner_icon.ico", _assets_dir())
        self.setMinimumSize(800, 620)
        self.resize(1680, 940)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        QtCore.QTimer.singleShot(0, self._safety.startup)

    def _fit_to_screen(self, screen=None) -> None:
        screen = screen or self.screen() or QtWidgets.QApplication.primaryScreen()
        if screen is None:
            return
        area = screen.availableGeometry()
        width, height = max(1, min(1680, int(area.width() * .92))), max(1, min(940, int(area.height() * .90)))
        self.setMinimumSize(min(800, width), min(620, height))
        self.setMaximumSize(area.width(), area.height())  # may grow to the work area
        self.resize(width, height)
        frame = self.frameGeometry()
        self.move(max(area.left(), min(frame.left(), area.right() - frame.width() + 1)),
                  max(area.top(), min(frame.top(), area.bottom() - frame.height() + 1)))
        self._set_compact_layout(self.width() < 1240)
        self._apply_splitter_proportions()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if hasattr(self, "_compact_tabs"):
            was_compact = self._compact_layout
            self._set_compact_layout(self.width() < 1240)
            if not self._compact_layout and (was_compact or not self._splitter_sized):
                self._apply_splitter_proportions()

    def _apply_splitter_proportions(self) -> None:
        if not hasattr(self, "_splitter") or self._compact_layout:
            return
        total = max(self.width() - 28, 900)
        left_w = min(560, max(480, int(total * 0.38)))
        right_w = max(460, total - left_w)
        self._splitter.setSizes([left_w, right_w])
        self._splitter_sized = True

    def _add_history_tab(self) -> None:
        """Add the firing-history browser; a failure here must never affect tuning."""
        try:
            from .history_view import AfHistoryView
            self._history_view = AfHistoryView(parent=self)
        except Exception as exc:  # noqa: BLE001 - history is optional for the tuner
            self._history_view = None
            placeholder = QtWidgets.QLabel(f"Firing history is unavailable: {exc}")
            placeholder.setWordWrap(True)
            self._workspace_tabs.addTab(placeholder, "History")
            return
        self._workspace_tabs.addTab(self._history_view, "History")

    def _set_compact_layout(self, compact) -> None:
        if self._compact_layout == compact:
            return
        self._compact_layout = compact
        if compact:
            self._compact_tabs.addTab(self._controls_scroll, "Controls")
            self._compact_tabs.addTab(self._plot_card, "Plots")
            self._splitter.hide()
            self._compact_tabs.show()
        else:
            while self._compact_tabs.count():
                self._compact_tabs.removeTab(0)
            self._splitter.addWidget(self._controls_scroll)
            self._splitter.addWidget(self._plot_card)
            self._compact_tabs.hide()
            self._splitter.show()
            self._apply_splitter_proportions()

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------
    @staticmethod
    def _configure_spinbox(
        widget: QtWidgets.QAbstractSpinBox,
        *,
        accessible_name: str,
        read_only: bool = False,
    ) -> None:
        widget.setAlignment(QtCore.Qt.AlignmentFlag.AlignRight)
        widget.setFont(QtGui.QFontDatabase.systemFont(QtGui.QFontDatabase.SystemFont.FixedFont))
        widget.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Fixed)
        widget.setMinimumWidth(96)
        widget.setAccessibleName(accessible_name)
        if read_only:
            widget.setReadOnly(True)
            widget.setButtonSymbols(QtWidgets.QAbstractSpinBox.ButtonSymbols.NoButtons)

    @staticmethod
    def _labeled_field(label_text: str, widget: QtWidgets.QWidget) -> QtWidgets.QWidget:
        box = QtWidgets.QWidget()
        col = QtWidgets.QVBoxLayout(box)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(3)
        lbl = QtWidgets.QLabel(label_text)
        lbl.setObjectName("fieldLabel")
        lbl.setBuddy(widget)
        col.addWidget(lbl)
        col.addWidget(widget)
        return box

    @staticmethod
    def _hairline_divider() -> QtWidgets.QFrame:
        line = QtWidgets.QFrame()
        line.setObjectName("cardDivider")
        line.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        return line

    @staticmethod
    def _card_frame(title_text: str, *, badge_text: str = "") -> tuple[QtWidgets.QFrame, QtWidgets.QVBoxLayout]:
        frame = QtWidgets.QFrame()
        frame.setObjectName("card")
        apply_glass_shadow(frame, blur=24, offset_y=5, alpha=28)
        layout = QtWidgets.QVBoxLayout(frame)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(6)
        hdr = QtWidgets.QHBoxLayout()
        hdr.setContentsMargins(0, 0, 0, 0)
        hdr.setSpacing(8)
        title = QtWidgets.QLabel(title_text)
        title.setObjectName("cardTitle")
        hdr.addWidget(title)
        hdr.addStretch(1)
        if badge_text:
            badge = QtWidgets.QLabel(badge_text)
            badge.setObjectName("sectionHeader")
            hdr.addWidget(badge)
        layout.addLayout(hdr)
        return frame, layout

    @staticmethod
    def _make_status_label(initial_text: str, accessible_name: str, level: str = "neutral") -> QtWidgets.QLabel:
        lbl = QtWidgets.QLabel()
        lbl.setWordWrap(True)
        lbl.setMinimumWidth(0)
        lbl.setAlignment(QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter)
        lbl.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Preferred)
        _style_status(lbl, initial_text, level, accessible_name)
        return lbl

    def _build_ui(self) -> None:
        backdrop = GlassBackdrop(self)
        self.setCentralWidget(backdrop)
        outer = QtWidgets.QVBoxLayout(backdrop)
        outer.setContentsMargins(12, 10, 12, 10)
        outer.setSpacing(10)

        # STOP and the status chips stay in the header above both tabs.
        self._workspace_tabs = QtWidgets.QTabWidget()
        self._workspace_tabs.setAccessibleName("Tuner and firing history")
        outer.addWidget(self._workspace_tabs, stretch=1)
        tuner_page = QtWidgets.QWidget()
        tuner_layout = QtWidgets.QVBoxLayout(tuner_page)
        tuner_layout.setContentsMargins(0, 0, 0, 0)
        self._workspace_tabs.addTab(tuner_page, "Tuner")

        splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)
        splitter.setHandleWidth(8)
        tuner_layout.addWidget(splitter, stretch=1)
        self._splitter = splitter
        self._splitter_sized = False
        self._compact_layout = False
        self._compact_tabs = QtWidgets.QTabWidget()
        self._compact_tabs.setAccessibleName("Workspace sections")
        self._compact_tabs.hide()
        tuner_layout.addWidget(self._compact_tabs, stretch=1)

        left_scroll = QtWidgets.QScrollArea()
        left_scroll.setObjectName("panelScroll")
        left_scroll.setWidgetResizable(True)
        left_scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        left_scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        left_scroll.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        left_scroll.setMinimumHeight(100)

        left_host = QtWidgets.QWidget()
        left_layout = QtWidgets.QVBoxLayout(left_host)
        left_layout.setContentsMargins(2, 2, 6, 6)
        left_layout.setSpacing(8)

        for card in self._build_tuner_cards():
            left_layout.addWidget(card)
        left_layout.addWidget(self._build_backend_card())
        left_layout.addWidget(self._build_console_card())
        left_layout.addStretch(1)
        left_scroll.setWidget(left_host)

        plot_card = self._build_plot_card()
        self._controls_scroll = left_scroll
        self._plot_card = plot_card

        splitter.addWidget(left_scroll)
        splitter.addWidget(plot_card)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([520, 1100])

        outer.insertWidget(0, self._build_header_bar())
        outer.insertWidget(1, self._safety.banner)
        self._add_history_tab()
        self.auto_tune_btn.clicked.connect(self._toggle_autotune)
        self.capture_btn.clicked.connect(self._toggle_capture)

        status_bar = self.statusBar()
        status_bar.setSizeGripEnabled(False)
        status_bar.showMessage("Ready")
        self._file_menu = self.menuBar().addMenu("File")
        self._file_menu.addAction("Exit", self.close)

        self.setStyleSheet(AF_TUNER_QSS)

    def _build_header_bar(self) -> QtWidgets.QFrame:
        frame = QtWidgets.QFrame()
        frame.setObjectName("afHeader")
        apply_glass_shadow(frame, blur=24, offset_y=5, alpha=26)
        header = QtWidgets.QVBoxLayout(frame)
        header.setContentsMargins(14, 8, 12, 8)
        header.setSpacing(6)
        row = QtWidgets.QHBoxLayout()
        row.setSpacing(10)
        header.addLayout(row)

        icon = load_app_icon("af_tuner_icon.ico", _assets_dir())
        icon_lbl = QtWidgets.QLabel()
        icon_lbl.setPixmap(icon.pixmap(34, 34))
        icon_lbl.setFixedSize(36, 36)
        icon_lbl.setAccessibleName("AF Coil Tuner icon")
        row.addWidget(icon_lbl)

        title_col = QtWidgets.QVBoxLayout()
        title_col.setContentsMargins(0, 0, 0, 0)
        title_col.setSpacing(1)
        title = QtWidgets.QLabel("AF Coil Tuner")
        title.setObjectName("afHeaderTitle")
        subtitle = QtWidgets.QLabel(
            "ADwin resonance sweep, voltage limits, relay safety checks, and board-timed firing capture"
        )
        subtitle.setObjectName("afHeaderSubtitle")
        subtitle.setWordWrap(True)
        title_col.addWidget(title)
        title_col.addWidget(subtitle)
        row.addLayout(title_col, stretch=1)

        fixed = (QtWidgets.QSizePolicy.Policy.Fixed, QtWidgets.QSizePolicy.Policy.Fixed)
        self._header_conn_chip = QtWidgets.QLabel()
        self._header_conn_chip.setSizePolicy(*fixed)
        _style_status(self._header_conn_chip, "Not connected", "unavailable", "ADwin connection status")
        row.addWidget(self._header_conn_chip)

        self._commissioning_status = QtWidgets.QLabel()
        self._commissioning_status.setWordWrap(True)
        self._commissioning_status.setMaximumWidth(310)
        self._commissioning_status.hide()
        row.addWidget(self._commissioning_status)

        self._header_op_chip = QtWidgets.QLabel()
        self._header_op_chip.setSizePolicy(*fixed)
        _style_status(self._header_op_chip, "Idle", "neutral", "Operation state")
        row.addWidget(self._header_op_chip)

        actions = QtWidgets.QHBoxLayout()
        actions.addStretch(1)
        self.auto_tune_btn = QtWidgets.QPushButton("Start Auto-Tune")
        self.auto_tune_btn.setAccessibleName("Start or stop auto-tune frequency sweep")
        self.capture_btn = QtWidgets.QPushButton("Run Clip / Firing Capture")
        self.capture_btn.setAccessibleName("Start or stop clip and firing capture")
        for button in (self.auto_tune_btn, self.capture_btn):
            button.setObjectName("accent")
            button.setMinimumHeight(30)
            actions.addWidget(button)
        header.addLayout(actions)
        return frame

    def _build_tuner_cards(self) -> list[QtWidgets.QFrame]:
        cards: list[QtWidgets.QFrame] = []

        # --- Card 1: Coil Selection & Quick Connection ---
        coil_card, coil_layout = self._card_frame("Coil & Connection", badge_text="STEP 1")
        coil_row = QtWidgets.QHBoxLayout()
        coil_row.setSpacing(8)
        self.coil_group = QtWidgets.QButtonGroup(self)
        self.axial_radio = QtWidgets.QRadioButton("Axial Coil")
        self.trans_radio = QtWidgets.QRadioButton("Transverse Coil")
        self.axial_radio.setObjectName("coilChoice")
        self.trans_radio.setObjectName("coilChoice")
        self.axial_radio.setMinimumHeight(30)
        self.trans_radio.setMinimumHeight(30)
        self.axial_radio.setAccessibleName("Select Axial AF coil")
        self.trans_radio.setAccessibleName("Select Transverse AF coil")
        self.axial_radio.setChecked(True)
        self.coil_group.addButton(self.axial_radio)
        self.coil_group.addButton(self.trans_radio)
        self.chk_lock_coils = QtWidgets.QCheckBox("Lock Coil Selection")
        self.chk_lock_coils.setObjectName("lockChoice")
        self.chk_lock_coils.setMinimumHeight(30)
        self.chk_lock_coils.setAccessibleName("Lock active coil selection")
        coil_row.addWidget(self.axial_radio)
        coil_row.addWidget(self.trans_radio)
        coil_row.addStretch(1)
        coil_row.addWidget(self.chk_lock_coils)
        coil_layout.addLayout(coil_row)

        quick_grid = QtWidgets.QGridLayout()
        quick_grid.setHorizontalSpacing(8)
        quick_grid.setVerticalSpacing(6)
        quick_grid.setColumnStretch(0, 1)
        quick_grid.setColumnStretch(1, 1)

        self.quick_backend_status = self._make_status_label("Not connected", "ADwin connection status", "unavailable")
        self.quick_relay_status = self._make_status_label("Relay state unknown.", "ADwin relay status", "neutral")
        self.status = self._make_status_label("Ready", "Latest operator status")

        self.quick_connect_btn = QtWidgets.QPushButton("Connect / Probe")
        self.quick_connect_btn.setObjectName("connectAction")
        self.quick_connect_btn.setMinimumHeight(30)
        self.quick_connect_btn.setAccessibleName("Connect and probe ADwin board")
        self.quick_check_btn = QtWidgets.QPushButton("Check Comm")
        self.quick_check_btn.setMinimumHeight(30)
        self.quick_check_btn.setAccessibleName("Check ADwin communication and readback")

        quick_grid.addWidget(self.quick_backend_status, 0, 0)
        quick_grid.addWidget(self.quick_relay_status, 0, 1)
        quick_grid.addWidget(self.status, 1, 0, 1, 2)
        quick_grid.addWidget(self.quick_connect_btn, 2, 0)
        quick_grid.addWidget(self.quick_check_btn, 2, 1)
        coil_layout.addLayout(quick_grid)
        cards.append(coil_card)

        # --- Card 2: Resonance & Voltage Limits ---
        limits_card, limits_layout = self._card_frame("Resonance & Voltage Limits", badge_text="STEP 2")
        limits_grid = QtWidgets.QGridLayout()
        limits_grid.setHorizontalSpacing(8)
        limits_grid.setVerticalSpacing(6)
        limits_grid.setColumnStretch(0, 0)
        limits_grid.setColumnStretch(1, 1)
        limits_grid.setColumnStretch(2, 1)

        for col_idx, heading in enumerate(("Parameter", "Saved", "Runtime")):
            lbl = QtWidgets.QLabel(heading)
            lbl.setObjectName("tableHdr")
            if col_idx == 1:
                lbl.setAlignment(QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter)
                lbl.setContentsMargins(0, 0, 8, 0)
            elif col_idx == 2:
                lbl.setAlignment(QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter)
                lbl.setContentsMargins(0, 0, 26, 0)
            limits_grid.addWidget(lbl, 0, col_idx)

        self.old_freq = QtWidgets.QDoubleSpinBox()
        self.old_freq.setDecimals(4)
        self.old_freq.setRange(0.0, 250000.0)
        self._configure_spinbox(self.old_freq, accessible_name="Saved resonance frequency in Hz", read_only=True)

        self.new_freq = QtWidgets.QDoubleSpinBox()
        self.new_freq.setRange(0.001, 250000.0)
        self.new_freq.setDecimals(4)
        self._configure_spinbox(self.new_freq, accessible_name="Runtime resonance frequency in Hz")

        self.old_ramp = QtWidgets.QDoubleSpinBox()
        self.old_ramp.setDecimals(4)
        self.old_ramp.setRange(0.0, 10.0)
        self._configure_spinbox(self.old_ramp, accessible_name="Saved max ramp voltage in volts", read_only=True)

        self.new_ramp = QtWidgets.QDoubleSpinBox()
        self.new_ramp.setRange(0.001, 10.0)
        self.new_ramp.setDecimals(4)
        self._configure_spinbox(self.new_ramp, accessible_name="Runtime max ramp voltage in volts")

        self.old_monitor = QtWidgets.QDoubleSpinBox()
        self.old_monitor.setDecimals(4)
        self.old_monitor.setRange(0.0, 10.0)
        self._configure_spinbox(self.old_monitor, accessible_name="Saved max monitor voltage in volts", read_only=True)

        self.new_monitor = QtWidgets.QDoubleSpinBox()
        self.new_monitor.setRange(0.001, 10.0)
        self.new_monitor.setDecimals(4)
        self._configure_spinbox(self.new_monitor, accessible_name="Runtime max monitor voltage in volts")

        for row_idx, (param_label, old_w, new_w) in enumerate(
            (
                ("Resonance Freq (Hz)", self.old_freq, self.new_freq),
                ("Max Ramp (V)", self.old_ramp, self.new_ramp),
                ("Max Monitor (V)", self.old_monitor, self.new_monitor),
            ),
            start=1,
        ):
            lbl = QtWidgets.QLabel(param_label)
            lbl.setObjectName("fieldLabel")
            lbl.setBuddy(new_w)
            limits_grid.addWidget(lbl, row_idx, 0)
            limits_grid.addWidget(old_w, row_idx, 1)
            limits_grid.addWidget(new_w, row_idx, 2)
        limits_layout.addLayout(limits_grid)
        limits_layout.addWidget(self._hairline_divider())

        buttons = QtWidgets.QGridLayout()
        buttons.setHorizontalSpacing(8)
        buttons.setVerticalSpacing(6)
        self.apply_freq_btn = QtWidgets.QPushButton("Apply Freq")
        self.apply_freq_btn.setToolTip("Apply runtime resonance frequency for this session without saving to disk.")
        self.apply_freq_btn.setAccessibleName("Apply runtime resonance frequency")
        self.apply_volt_btn = QtWidgets.QPushButton("Apply Max Volt")
        self.apply_volt_btn.setToolTip("Apply runtime max ramp and monitor voltages for this session without saving to disk.")
        self.apply_volt_btn.setAccessibleName("Apply runtime max ramp and monitor voltages")
        self.save_freq_btn = QtWidgets.QPushButton("Save Freq")
        self.save_freq_btn.setToolTip("Apply and persist resonance frequency to local config (~/.rapidpy_af_tuner.json).")
        self.save_freq_btn.setAccessibleName("Save resonance frequency to local config")
        self.save_volt_btn = QtWidgets.QPushButton("Save Max Volt")
        self.save_volt_btn.setToolTip("Apply and persist max ramp and monitor voltages to local config (~/.rapidpy_af_tuner.json).")
        self.save_volt_btn.setAccessibleName("Save max ramp and monitor voltages to local config")
        buttons.addWidget(self.apply_freq_btn, 0, 0)
        buttons.addWidget(self.apply_volt_btn, 0, 1)
        buttons.addWidget(self.save_freq_btn, 1, 0)
        buttons.addWidget(self.save_volt_btn, 1, 1)
        limits_layout.addLayout(buttons)
        cards.append(limits_card)

        # --- Card 3: Auto-Tune Sweep ---
        sweep_card, sweep_layout = self._card_frame("Auto-Tune Sweep", badge_text="SWEEP")
        sweep_grid = QtWidgets.QGridLayout()
        sweep_grid.setHorizontalSpacing(10)
        sweep_grid.setVerticalSpacing(6)
        sweep_grid.setColumnStretch(0, 1)
        sweep_grid.setColumnStretch(1, 1)

        self.low_freq = QtWidgets.QDoubleSpinBox()
        self.low_freq.setRange(0.001, 5000.0)
        self.low_freq.setDecimals(4)
        self._configure_spinbox(self.low_freq, accessible_name="Auto-tune sweep low frequency in Hz")

        self.high_freq = QtWidgets.QDoubleSpinBox()
        self.high_freq.setRange(0.001, 5000.0)
        self.high_freq.setDecimals(4)
        self._configure_spinbox(self.high_freq, accessible_name="Auto-tune sweep high frequency in Hz")

        self.step_freq = QtWidgets.QDoubleSpinBox()
        self.step_freq.setRange(0.001, 1000.0)
        self.step_freq.setDecimals(4)
        self._configure_spinbox(self.step_freq, accessible_name="Auto-tune sweep frequency step in Hz")

        self.hold_ms = QtWidgets.QSpinBox()
        self.hold_ms.setRange(0, 60000)
        self._configure_spinbox(self.hold_ms, accessible_name="Auto-tune peak hang time in milliseconds")

        self.io_rate = QtWidgets.QDoubleSpinBox()
        self.io_rate.setRange(500.0, 50000.0)
        self.io_rate.setDecimals(1)
        self._configure_spinbox(self.io_rate, accessible_name="Auto-tune board IO rate in Hz")

        sweep_grid.addWidget(self._labeled_field("Sweep Low (Hz)", self.low_freq), 0, 0)
        sweep_grid.addWidget(self._labeled_field("Sweep High (Hz)", self.high_freq), 0, 1)
        sweep_grid.addWidget(self._labeled_field("Step Size (Hz)", self.step_freq), 1, 0)
        sweep_grid.addWidget(self._labeled_field("Peak Hang (ms)", self.hold_ms), 1, 1)
        sweep_grid.addWidget(self._labeled_field("Board IO Rate (Hz)", self.io_rate), 2, 0)
        sweep_layout.addLayout(sweep_grid)

        self.autotune_hint = QtWidgets.QLabel(
            "Axial tuning often lands near 877 Hz (~28.5 samples/cycle at 25 kHz IO rate for a clear board-timed preview)."
        )
        self.autotune_hint.setObjectName("hintText")
        self.autotune_hint.setWordWrap(True)
        sweep_layout.addWidget(self.autotune_hint)
        cards.append(sweep_card)

        # --- Card 4: Clip / Firing Capture ---
        capture_card, capture_layout = self._card_frame("Clip / Firing Capture", badge_text="CAPTURE")
        capture_grid = QtWidgets.QGridLayout()
        capture_grid.setHorizontalSpacing(10)
        capture_grid.setVerticalSpacing(6)
        capture_grid.setColumnStretch(0, 1)
        capture_grid.setColumnStretch(1, 1)

        self.clip_freq = QtWidgets.QDoubleSpinBox()
        self.clip_freq.setRange(1.0, 5000.0)
        self.clip_freq.setDecimals(4)
        self._configure_spinbox(self.clip_freq, accessible_name="Capture sine frequency in Hz")

        self.clip_amp = QtWidgets.QDoubleSpinBox()
        self.clip_amp.setRange(0.001, 10.0)
        self.clip_amp.setDecimals(4)
        self._configure_spinbox(self.clip_amp, accessible_name="Capture target amplitude in volts")

        self.clip_duration_ms = QtWidgets.QSpinBox()
        self.clip_duration_ms.setRange(50, 60000)
        self._configure_spinbox(self.clip_duration_ms, accessible_name="Capture steady time in milliseconds")

        self.clip_io_rate = QtWidgets.QDoubleSpinBox()
        self.clip_io_rate.setRange(500.0, 50000.0)
        self.clip_io_rate.setDecimals(1)
        self._configure_spinbox(self.clip_io_rate, accessible_name="Capture board IO rate in Hz")

        self.clip_ramp_up = QtWidgets.QDoubleSpinBox()
        self.clip_ramp_up.setRange(0.1, 100000.0)
        self.clip_ramp_up.setDecimals(2)
        self._configure_spinbox(self.clip_ramp_up, accessible_name="Capture ramp up slope in volts per second")

        self.clip_ramp_down = QtWidgets.QDoubleSpinBox()
        self.clip_ramp_down.setRange(0.1, 100000.0)
        self.clip_ramp_down.setDecimals(2)
        self._configure_spinbox(self.clip_ramp_down, accessible_name="Capture ramp down slope in volts per second")

        self.clip_down_periods = QtWidgets.QSpinBox()
        self.clip_down_periods.setRange(1, 20)
        self._configure_spinbox(self.clip_down_periods, accessible_name="Capture ramp down periods in cycles")

        capture_grid.addWidget(self._labeled_field("Capture Freq (Hz)", self.clip_freq), 0, 0)
        capture_grid.addWidget(self._labeled_field("Target Amp (V)", self.clip_amp), 0, 1)
        capture_grid.addWidget(self._labeled_field("Steady Time (ms)", self.clip_duration_ms), 1, 0)
        capture_grid.addWidget(self._labeled_field("Capture IO Rate (Hz)", self.clip_io_rate), 1, 1)
        capture_grid.addWidget(self._labeled_field("Ramp Up Slope (V/s)", self.clip_ramp_up), 2, 0)
        capture_grid.addWidget(self._labeled_field("Ramp Down Slope (V/s)", self.clip_ramp_down), 2, 1)
        capture_grid.addWidget(self._labeled_field("Ramp Down Periods (cycles)", self.clip_down_periods), 3, 0)
        capture_layout.addLayout(capture_grid)

        self.capture_hint = QtWidgets.QLabel(
            "Uses the ADwin-side dense capture path so the waveform reflects board timing rather than host polling."
        )
        self.capture_hint.setObjectName("hintText")
        self.capture_hint.setWordWrap(True)
        capture_layout.addWidget(self.capture_hint)
        cards.append(capture_card)

        self.coil_group.buttonClicked.connect(self._on_coil_changed)
        self.chk_lock_coils.toggled.connect(self._on_lock_toggled)
        self.quick_connect_btn.clicked.connect(self._connect_backend)
        self.quick_check_btn.clicked.connect(self._check_communication)
        self.apply_freq_btn.clicked.connect(self._apply_freq)
        self.apply_volt_btn.clicked.connect(self._apply_volts)
        self.save_freq_btn.clicked.connect(self._save_freq)
        self.save_volt_btn.clicked.connect(self._save_volts)
        return cards

    def _build_backend_card(self) -> QtWidgets.QFrame:
        frame, layout = self._card_frame("ADwin Backend & Safety Recovery", badge_text="HARDWARE")

        self.backend_status = self._make_status_label("Not connected", "ADwin backend status", "unavailable")
        self.comm_summary = self._make_status_label("Communication check not run yet.", "ADwin communication summary", "neutral")
        self.relay_status = self._make_status_label("Relay state unknown.", "ADwin relay readback status", "unavailable")
        layout.addWidget(self.backend_status)
        layout.addWidget(self.comm_summary)
        layout.addWidget(self.relay_status)

        num_grid = QtWidgets.QGridLayout()
        num_grid.setHorizontalSpacing(8)
        num_grid.setVerticalSpacing(6)
        num_grid.setColumnStretch(0, 1)
        num_grid.setColumnStretch(1, 1)
        num_grid.setColumnStretch(2, 1)

        self.board_num = QtWidgets.QSpinBox()
        self.board_num.setRange(1, 64)
        self._configure_spinbox(self.board_num, accessible_name="ADwin board number")
        self.board_num.setMinimumWidth(72)

        self.ramp_chan = QtWidgets.QSpinBox()
        self.ramp_chan.setRange(1, 128)
        self._configure_spinbox(self.ramp_chan, accessible_name="Ramp DAC channel number")
        self.ramp_chan.setMinimumWidth(72)

        self.monitor_chan = QtWidgets.QSpinBox()
        self.monitor_chan.setRange(1, 128)
        self._configure_spinbox(self.monitor_chan, accessible_name="Monitor ADC channel number")
        self.monitor_chan.setMinimumWidth(72)

        self.relay_wiring = RelayWiringSummary(legacy=self._backend_config.legacy_relay_settings)

        num_grid.addWidget(self._labeled_field("Board #", self.board_num), 0, 0)
        num_grid.addWidget(self._labeled_field("Ramp DAC Chan", self.ramp_chan), 0, 1)
        num_grid.addWidget(self._labeled_field("Monitor ADC Chan", self.monitor_chan), 0, 2)
        layout.addLayout(num_grid)
        layout.addWidget(self.relay_wiring)

        self.bin_folder = QtWidgets.QLineEdit()
        self.bin_folder.setPlaceholderText("ADwin Bin / BTL directory")
        self.bin_folder.setAccessibleName("ADwin bin folder path")
        self.bin_folder.setMinimumWidth(0)
        self.boot_file = QtWidgets.QLineEdit()
        self.boot_file.setPlaceholderText("ADwin9.btl")
        self.boot_file.setAccessibleName("ADwin boot file name")
        self.boot_file.setMinimumWidth(0)
        self.process_file = QtWidgets.QLineEdit()
        self.process_file.setPlaceholderText("Path to sineout.T91")
        self.process_file.setAccessibleName("ADwin compiled process file path")
        self.process_file.setMinimumWidth(0)

        self.btn_browse_bin = QtWidgets.QPushButton("Browse…")
        self.btn_browse_boot = QtWidgets.QPushButton("Browse…")
        self.btn_browse_process = QtWidgets.QPushButton("Browse…")
        self.btn_browse_bin.setAccessibleName("Browse ADwin bin folder")
        self.btn_browse_boot.setAccessibleName("Browse ADwin boot file")
        self.btn_browse_process.setAccessibleName("Browse ADwin process file")
        for btn in (self.btn_browse_bin, self.btn_browse_boot, self.btn_browse_process):
            btn.setMinimumWidth(78)

        paths_form = QtWidgets.QFormLayout()
        paths_form.setSpacing(6)
        paths_form.setFieldGrowthPolicy(QtWidgets.QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        for label_text, edit, browse_btn in (
            ("Bin Folder", self.bin_folder, self.btn_browse_bin),
            ("Boot File", self.boot_file, self.btn_browse_boot),
            ("Process File", self.process_file, self.btn_browse_process),
        ):
            row_w = QtWidgets.QWidget()
            row_l = QtWidgets.QHBoxLayout(row_w)
            row_l.setContentsMargins(0, 0, 0, 0)
            row_l.setSpacing(6)
            row_l.addWidget(edit, stretch=1)
            row_l.addWidget(browse_btn)
            paths_form.addRow(label_text, row_w)
        layout.addLayout(paths_form)

        buttons = QtWidgets.QGridLayout()
        buttons.setHorizontalSpacing(8)
        buttons.setVerticalSpacing(6)
        self.connect_btn = QtWidgets.QPushButton("Connect / Probe")
        self.connect_btn.setObjectName("connectAction")
        self.connect_btn.setAccessibleName("Connect and probe ADwin board")
        self.check_comm_btn = QtWidgets.QPushButton("Check Communication")
        self.check_comm_btn.setAccessibleName("Run ADwin communication check")
        self.apply_relay_btn = QtWidgets.QPushButton("Test Active Relay")
        self.apply_relay_btn.setAccessibleName("Test active coil relay and verify clear")
        self.relays_off_btn = QtWidgets.QPushButton("Recover Outputs Off")
        self.relays_off_btn.setObjectName("danger")
        self.relays_off_btn.setAccessibleName("Recover AF outputs off and clear relays")
        self.save_backend_btn = QtWidgets.QPushButton("Save Backend")
        self.save_backend_btn.setAccessibleName("Save ADwin backend configuration")
        buttons.addWidget(self.connect_btn, 0, 0)
        buttons.addWidget(self.check_comm_btn, 0, 1)
        buttons.addWidget(self.apply_relay_btn, 1, 0)
        buttons.addWidget(self.relays_off_btn, 1, 1)
        buttons.addWidget(self.save_backend_btn, 2, 0, 1, 2)
        layout.addLayout(buttons)

        hint = QtWidgets.QLabel(
            "Use compiled process file sineout.T91 for sweeps and dense firing capture. Save Backend persists channel and relay mappings."
        )
        hint.setObjectName("hintText")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        self.btn_browse_bin.clicked.connect(self._browse_bin_folder)
        self.btn_browse_boot.clicked.connect(self._browse_boot_file)
        self.btn_browse_process.clicked.connect(self._browse_process_file)
        self.connect_btn.clicked.connect(self._connect_backend)
        self.check_comm_btn.clicked.connect(self._check_communication)
        self.apply_relay_btn.clicked.connect(self._safety.test_relay)
        self.relays_off_btn.clicked.connect(self._all_relays_off)
        self.save_backend_btn.clicked.connect(self._save_backend)

        return frame

    def _build_console_card(self) -> QtWidgets.QFrame:
        frame, layout = self._card_frame("Run Console", badge_text="LOG")
        self.console = QtWidgets.QPlainTextEdit()
        self.console.setObjectName("console")
        self.console.setReadOnly(True)
        self.console.setMinimumHeight(130)
        self.console.setAccessibleName("AF Tuner run console log")
        self.console.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Preferred,
            QtWidgets.QSizePolicy.Policy.Expanding,
        )
        layout.addWidget(self.console, stretch=1)
        return frame

    def _make_telemetry_tile(
        self,
        key: str,
        value: str,
        sub: str,
        *,
        gold: bool = False,
        monospace: bool = True,
    ) -> tuple[QtWidgets.QFrame, QtWidgets.QLabel, QtWidgets.QLabel]:
        tile = QtWidgets.QFrame()
        tile.setObjectName("telemetryTile")
        if gold:
            tile.setProperty("accent", "gold")
        col = QtWidgets.QVBoxLayout(tile)
        col.setContentsMargins(10, 7, 10, 7)
        col.setSpacing(2)
        k_lbl = QtWidgets.QLabel(key)
        k_lbl.setObjectName("telemetryKey")
        v_lbl = QtWidgets.QLabel(value)
        v_lbl.setObjectName("telemetryVal")
        if monospace:
            v_lbl.setFont(QtGui.QFontDatabase.systemFont(QtGui.QFontDatabase.SystemFont.FixedFont))
        v_lbl.setAccessibleName(f"{key} readout")
        s_lbl = QtWidgets.QLabel(sub)
        s_lbl.setObjectName("telemetrySub")
        col.addWidget(k_lbl)
        col.addWidget(v_lbl)
        col.addWidget(s_lbl)
        return tile, v_lbl, s_lbl

    def _build_plot_card(self) -> QtWidgets.QFrame:
        frame = QtWidgets.QFrame()
        frame.setObjectName("card")
        apply_glass_shadow(frame, blur=28, offset_y=7, alpha=32)
        layout = QtWidgets.QVBoxLayout(frame)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(10)

        # --- Live Operator Telemetry Strip (largest & top) ---
        telemetry_row = QtWidgets.QHBoxLayout()
        telemetry_row.setSpacing(8)
        coil_tile, self._tel_coil_val, self._tel_coil_sub = self._make_telemetry_tile(
            "ACTIVE COIL", "AXIAL", "Unlocked", gold=True, monospace=False
        )
        freq_tile, self._tel_freq_val, self._tel_freq_sub = self._make_telemetry_tile(
            "RUNTIME RESONANCE", "877.0000 Hz", "Saved 877.0000 Hz"
        )
        ramp_tile, self._tel_ramp_val, self._tel_ramp_sub = self._make_telemetry_tile(
            "MAX RAMP LIMIT", "0.5000 V", "Saved 0.5000 V"
        )
        mon_tile, self._tel_mon_val, self._tel_mon_sub = self._make_telemetry_tile(
            "MAX MONITOR LIMIT", "0.5000 V", "Saved 0.5000 V"
        )
        for tile in (coil_tile, freq_tile, ramp_tile, mon_tile):
            telemetry_row.addWidget(tile, stretch=1)
        layout.addLayout(telemetry_row)
        layout.addWidget(self._hairline_divider())

        # --- Plot Header & Export Actions ---
        top_row = QtWidgets.QHBoxLayout()
        top_row.setSpacing(8)
        title_box = QtWidgets.QVBoxLayout()
        title_box.setContentsMargins(0, 0, 0, 0)
        title_box.setSpacing(1)
        title = QtWidgets.QLabel("Live Waveforms & Auto-Tune Sweep")
        title.setObjectName("cardTitle")
        help_lbl = QtWidgets.QLabel(
            "Sweep chart: Left-drag zooms · Right-drag pans · Double-click resets"
        )
        help_lbl.setObjectName("hintText")
        help_lbl.setWordWrap(True)
        title_box.addWidget(title)
        title_box.addWidget(help_lbl)
        top_row.addLayout(title_box, stretch=1)

        self.save_plot_btn = QtWidgets.QPushButton("Save Plot")
        self.save_plot_btn.setAccessibleName("Save active plot as image")
        self.save_csv_btn = QtWidgets.QPushButton("Save CSV")
        self.save_csv_btn.setAccessibleName("Export capture or sweep data to CSV")
        self.clear_plot_btn = QtWidgets.QPushButton("Clear Plot")
        self.clear_plot_btn.setAccessibleName("Clear waveform and sweep plots")
        top_row.addWidget(self.save_plot_btn)
        top_row.addWidget(self.save_csv_btn)
        top_row.addWidget(self.clear_plot_btn)
        layout.addLayout(top_row)

        self.plot_summary = QtWidgets.QLabel(
            "No capture loaded yet. Auto-tune fills the response chart and clip/firing capture fills the waveform chart."
        )
        self.plot_summary.setObjectName("plotSummary")
        self.plot_summary.setWordWrap(True)
        self.plot_summary.setAccessibleName("Capture and sweep summary")
        layout.addWidget(self.plot_summary)

        self.plot_splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Vertical)
        self.plot_splitter.setChildrenCollapsible(False)
        self.plot_splitter.setHandleWidth(6)
        layout.addWidget(self.plot_splitter, stretch=1)

        self.wave_plot = self._create_plot_widget(
            "Time", "Voltage", "ms", "V", accessible_name="Board-timed firing capture waveform plot"
        )
        self.sweep_plot = self._create_plot_widget(
            "Frequency", "Peak Voltage", "Hz", "V", accessible_name="Auto-tune frequency sweep response plot"
        )
        self.sweep_plot.setMinimumHeight(180)

        wave_box = self._wrap_plot_surface("Board-Timed Firing Capture — DAC Output vs. ADC Monitor", self.wave_plot)
        wave_hint = QtWidgets.QLabel(WAVEFORM_HINT)
        wave_hint.setObjectName("hintText")
        wave_box.layout().addWidget(wave_hint)
        sweep_box = self._wrap_plot_surface("Auto-Tune Frequency Sweep Response", self.sweep_plot)
        self.plot_splitter.addWidget(wave_box)
        self.plot_splitter.addWidget(sweep_box)
        self.plot_splitter.setStretchFactor(0, 3)
        self.plot_splitter.setStretchFactor(1, 2)
        self.plot_splitter.setSizes([480, 280])

        legend_brush = pg.mkBrush(255, 252, 248, 228)
        legend_pen = pg.mkPen(122, 2, 25, 45)
        self.wave_plot.addLegend(offset=(12, 10), brush=legend_brush, pen=legend_pen)
        self.wave_dac_curve = waveform_curve(self.wave_plot, name="DAC out", pen=pg.mkPen("#0f766e"))
        self.wave_adc_curve = waveform_curve(self.wave_plot, name="ADC in", pen=pg.mkPen("#b45309"))
        self._dense_wave = DensePlot(self.wave_plot, reset=self._reset_wave_plot_view)
        self._dense_wave.loaded.connect(self._reset_wave_plot_view)
        self._dense_wave.failed.connect(lambda message: self._append(f"[ERROR] Waveform plot: {message}"))

        self.sweep_plot.addLegend(offset=(12, 10), brush=legend_brush, pen=legend_pen)
        self.sweep_monitor_curve = self.sweep_plot.plot(
            name="Monitor peak",
            pen=pg.mkPen(_MAROON, width=2.2),
            symbol="o",
            symbolSize=5,
            symbolBrush=_MAROON,
            symbolPen=None,
        )
        self.sweep_ramp_curve = self.sweep_plot.plot(
            name="Ramp peak",
            pen=pg.mkPen("#c9a227", width=1.6, style=QtCore.Qt.PenStyle.DashLine),
            symbol=None,
        )
        self.sweep_monitor_curve.setClipToView(True)
        self.sweep_monitor_curve.setDownsampling(auto=True, method="peak")
        self.sweep_ramp_curve.setClipToView(True)
        self.sweep_ramp_curve.setDownsampling(auto=True, method="peak")

        self.sweep_plot.scene().sigMouseClicked.connect(lambda event: self._on_plot_mouse_clicked(self.sweep_plot, event))

        self.save_plot_btn.clicked.connect(self._save_plot_image)
        self.save_csv_btn.clicked.connect(self._save_plot_csv)
        self.clear_plot_btn.clicked.connect(self._clear_plots)
        self._reset_plot_view()
        return frame

    @staticmethod
    def _wrap_plot_surface(title_text: str, plot: pg.PlotWidget) -> QtWidgets.QFrame:
        surface = QtWidgets.QFrame()
        surface.setObjectName("plotSurface")
        col = QtWidgets.QVBoxLayout(surface)
        col.setContentsMargins(10, 8, 10, 8)
        col.setSpacing(4)
        lbl = QtWidgets.QLabel(title_text)
        lbl.setObjectName("plotTitle")
        col.addWidget(lbl)
        col.addWidget(plot, stretch=1)
        return surface

    def _create_plot_widget(
        self,
        bottom_label: str,
        left_label: str,
        bottom_units: str,
        left_units: str,
        *,
        accessible_name: str = "Plot",
    ) -> pg.PlotWidget:
        plot = pg.PlotWidget()
        plot.setAccessibleName(accessible_name)
        style_glass_plot(plot)
        plot.setBackground("#fffcf8")
        plot.showGrid(x=True, y=True, alpha=0.22)
        plot.setMouseEnabled(x=True, y=True)
        plot.getViewBox().setMouseMode(pg.ViewBox.RectMode)
        plot.getPlotItem().setMenuEnabled(False)
        plot.getPlotItem().setClipToView(True)
        plot.getPlotItem().setDownsampling(mode="peak")
        axis_pen = pg.mkPen("#7a6864", width=1)
        text_pen = pg.mkPen(_INK)
        for axis_name in ("bottom", "left"):
            axis = plot.getAxis(axis_name)
            axis.setPen(axis_pen)
            axis.setTextPen(text_pen)
            axis.enableAutoSIPrefix(False)
        label_style = {"color": _INK, "font-size": "11px", "font-weight": "600"}
        plot.setLabel("bottom", bottom_label, units=bottom_units, **label_style)
        plot.setLabel("left", left_label, units=left_units, **label_style)
        return plot

    # ------------------------------------------------------------------
    # Data and status helpers
    # ------------------------------------------------------------------
    @staticmethod
    def _semantic_level_for_color(color: str, text: str) -> str:
        c = color.strip().lower()
        lower_text = text.strip().lower()
        if c in {"#991b1b", "#b91c1c", "#7f1d1d"} or "failed" in lower_text or "error" in lower_text:
            return "error"
        if "unknown" in lower_text or "not run" in lower_text:
            return "neutral"
        if "unavailable" in lower_text or "not connected" in lower_text or "not established" in lower_text:
            return "unavailable"
        if c in {"#0f766e", "#14532d", "#15803d"}:
            return "ready"
        if c in {"#1a237e", "#713f12", "#ca8a04"}:
            return "active"
        return "neutral"

    def _refresh_telemetry(self) -> None:
        if not hasattr(self, "_tel_coil_val"):
            return
        coil_title = self._active_coil_name().upper()
        locked = self.chk_lock_coils.isChecked()
        self._tel_coil_val.setText(coil_title)
        self._tel_coil_sub.setText("Locked" if locked else "Unlocked · selectable")

        if self._is_axial():
            saved_f = self._coil_config.axial_res_freq
            run_f = self._runtime_coil_config.axial_res_freq
            saved_r = self._coil_config.axial_max_ramp
            run_r = self._runtime_coil_config.axial_max_ramp
            saved_m = self._coil_config.axial_max_monitor
            run_m = self._runtime_coil_config.axial_max_monitor
        else:
            saved_f = self._coil_config.trans_res_freq
            run_f = self._runtime_coil_config.trans_res_freq
            saved_r = self._coil_config.trans_max_ramp
            run_r = self._runtime_coil_config.trans_max_ramp
            saved_m = self._coil_config.trans_max_monitor
            run_m = self._runtime_coil_config.trans_max_monitor

        self._tel_freq_val.setText(f"{run_f:.4f} Hz")
        self._tel_freq_sub.setText(f"Saved {saved_f:.4f} Hz")
        self._tel_ramp_val.setText(f"{run_r:.4f} V")
        self._tel_ramp_sub.setText(f"Saved {saved_r:.4f} V")
        self._tel_mon_val.setText(f"{run_m:.4f} V")
        self._tel_mon_sub.setText(f"Saved {saved_m:.4f} V")

    def _is_axial(self) -> bool:
        return self.axial_radio.isChecked()

    def _active_coil_name(self) -> str:
        return "axial" if self._is_axial() else "transverse"

    def _runtime_limits(self) -> AdwinCoilLimits:
        return coil_limits(self._runtime_coil_config)

    def _active_runtime_freq(self) -> float:
        return (
            self._runtime_coil_config.axial_res_freq
            if self._is_axial()
            else self._runtime_coil_config.trans_res_freq
        )

    def _active_saved_freq(self) -> float:
        return self._coil_config.axial_res_freq if self._is_axial() else self._coil_config.trans_res_freq

    def _append(self, text: str) -> None:
        stamp = QtCore.QDateTime.currentDateTime().toString("HH:mm:ss")
        self.console.appendPlainText(f"[{stamp}] {text}")
        scrollbar = self.console.verticalScrollBar()
        scrollbar.setValue(scrollbar.maximum())
        if text.startswith("[ERROR]"):
            level = "error"
        elif text.startswith("[WARNING]") or "stopping" in text.lower():
            level = "warning"
        elif self._task_kind is not None:
            level = "active"
        else:
            level = "neutral"
        _style_status(self.status, text, level, accessible_name="Latest operator status")
        self.statusBar().showMessage(text)

    def _set_backend_status(self, text: str, color: str) -> None:
        level = self._semantic_level_for_color(color, text)
        _style_status(self.backend_status, text, level, accessible_name="ADwin backend status")
        if hasattr(self, "quick_backend_status"):
            _style_status(self.quick_backend_status, text, level, accessible_name="ADwin connection status")
        if hasattr(self, "_header_conn_chip"):
            _style_status(self._header_conn_chip, text, level, accessible_name="ADwin connection status")
        if hasattr(self, "_header_op_chip") and self._task_kind is None:
            op_level = "ready" if self._connected else "neutral"
            _style_status(self._header_op_chip, "Idle", op_level, accessible_name="Operation state")

    def _set_comm_summary(self, text: str, color: str) -> None:
        level = self._semantic_level_for_color(color, text)
        _style_status(self.comm_summary, text, level, accessible_name="ADwin communication summary")

    def _set_relay_status(self, text: str, color: str) -> None:
        level = self._semantic_level_for_color(color, text)
        _style_status(self.relay_status, text, level, accessible_name="ADwin relay readback status")
        if hasattr(self, "quick_relay_status"):
            _style_status(self.quick_relay_status, text, level, accessible_name="ADwin relay status")

    def _set_busy(self, busy: bool) -> None:
        self.auto_tune_btn.setEnabled(True)
        self.capture_btn.setEnabled(True)
        self.connect_btn.setEnabled(not busy)
        self.check_comm_btn.setEnabled(not busy)
        self.quick_connect_btn.setEnabled(not busy)
        self.quick_check_btn.setEnabled(not busy)
        self.apply_relay_btn.setEnabled(not busy)
        self.relays_off_btn.setEnabled(not busy)
        self.save_backend_btn.setEnabled(not busy)
        sweep_running = busy and self._task_kind == "sweep"
        capture_running = busy and self._task_kind == "capture"
        if sweep_running:
            self.auto_tune_btn.setText("Stop Auto-Tune")
            self.capture_btn.setEnabled(False)
            if hasattr(self, "_header_op_chip"):
                _style_status(self._header_op_chip, "Auto-tune sweep", "active", accessible_name="Operation state")
        elif capture_running:
            self.capture_btn.setText("Stop Capture")
            self.auto_tune_btn.setEnabled(False)
            if hasattr(self, "_header_op_chip"):
                _style_status(self._header_op_chip, "Firing capture", "active", accessible_name="Operation state")
        else:
            self.auto_tune_btn.setText("Start Auto-Tune")
            self.capture_btn.setText("Run Clip / Firing Capture")
            if hasattr(self, "_header_op_chip"):
                op_level = "ready" if self._connected else "neutral"
                _style_status(self._header_op_chip, "Idle", op_level, accessible_name="Operation state")

        for btn, running in ((self.auto_tune_btn, sweep_running), (self.capture_btn, capture_running)):
            btn.setProperty("running", running)
            btn.style().unpolish(btn)
            btn.style().polish(btn)

    def _load_into_widgets(self) -> None:
        if self._is_axial():
            self.old_freq.setValue(self._coil_config.axial_res_freq)
            self.new_freq.setValue(self._runtime_coil_config.axial_res_freq)
            self.old_ramp.setValue(self._coil_config.axial_max_ramp)
            self.new_ramp.setValue(self._runtime_coil_config.axial_max_ramp)
            self.old_monitor.setValue(self._coil_config.axial_max_monitor)
            self.new_monitor.setValue(self._runtime_coil_config.axial_max_monitor)
        else:
            self.old_freq.setValue(self._coil_config.trans_res_freq)
            self.new_freq.setValue(self._runtime_coil_config.trans_res_freq)
            self.old_ramp.setValue(self._coil_config.trans_max_ramp)
            self.new_ramp.setValue(self._runtime_coil_config.trans_max_ramp)
            self.old_monitor.setValue(self._coil_config.trans_max_monitor)
            self.new_monitor.setValue(self._runtime_coil_config.trans_max_monitor)

        self.low_freq.setValue(self._autotune_config.low_freq)
        self.high_freq.setValue(self._autotune_config.high_freq)
        self.step_freq.setValue(self._autotune_config.step_freq)
        self.hold_ms.setValue(self._autotune_config.hold_ms)
        self.io_rate.setValue(self._autotune_config.io_rate_hz)

        self.clip_freq.setValue(self._active_runtime_freq())
        self.clip_amp.setValue(self._clip_capture_config.amplitude_v)
        self.clip_duration_ms.setValue(self._clip_capture_config.duration_ms)
        self.clip_io_rate.setValue(self._clip_capture_config.io_rate_hz)
        self.clip_ramp_up.setValue(self._clip_capture_config.ramp_up_slope_vps)
        self.clip_ramp_down.setValue(self._clip_capture_config.ramp_down_slope_vps)
        self.clip_down_periods.setValue(self._clip_capture_config.ramp_down_periods)

        self.board_num.setValue(self._backend_config.board_num)
        self.bin_folder.setText(self._backend_config.bin_folder)
        self.boot_file.setText(self._backend_config.boot_file)
        self.process_file.setText(self._backend_config.process_file or _default_process_file())
        self.ramp_chan.setValue(self._backend_config.ramp_dac_chan)
        self.monitor_chan.setValue(self._backend_config.monitor_adc_chan)
        self.relay_wiring.refresh()
        self._refresh_telemetry()

    def _build_backend_from_widgets(self) -> BackendConfig:
        process_path = self.process_file.text().strip() or _default_process_file()
        return stable_backend(BackendConfig(
            board_num=self.board_num.value(),
            bin_folder=self.bin_folder.text().strip(),
            boot_file=self.boot_file.text().strip() or "ADwin9.btl",
            process_file=process_path,
            ramp_dac_chan=self.ramp_chan.value(),
            monitor_adc_chan=self.monitor_chan.value(),
            legacy_relay_settings=self._backend_config.legacy_relay_settings,
        ))

    def _set_coil_locked(self, locked: bool, announce: bool = True) -> None:
        self.chk_lock_coils.blockSignals(True)
        self.chk_lock_coils.setChecked(locked)
        self.chk_lock_coils.blockSignals(False)
        self.axial_radio.setEnabled(not locked or self.axial_radio.isChecked())
        self.trans_radio.setEnabled(not locked or self.trans_radio.isChecked())
        self._refresh_telemetry()
        if announce:
            self._append("Coil selection locked." if locked else "Coil selection unlocked.")

    # ------------------------------------------------------------------
    # Backend actions
    # ------------------------------------------------------------------
    def _browse_bin_folder(self) -> None:
        start = self.bin_folder.text().strip() or str(Path.home())
        path = QtWidgets.QFileDialog.getExistingDirectory(self, "Select ADwin Bin/BTL Folder", start)
        if path:
            self.bin_folder.setText(path)

    def _browse_boot_file(self) -> None:
        start = self.bin_folder.text().strip() or str(Path.home())
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self,
            "Select ADwin Boot File",
            start,
            "ADwin boot files (*.btl);;All files (*)",
        )
        if not path:
            return
        file_path = Path(path)
        self.bin_folder.setText(str(file_path.parent))
        self.boot_file.setText(file_path.name)

    def _browse_process_file(self) -> None:
        start = self.process_file.text().strip() or str(Path.home())
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self,
            "Select ADwin Process File",
            start,
            "ADwin process files (*.T9* *.T91 *.abp);;All files (*)",
        )
        if path:
            self.process_file.setText(path)

    def _connect_backend(self) -> None:
        self._backend_config = self._build_backend_from_widgets()
        if not self._backend_config.process_file:
            QtWidgets.QMessageBox.warning(
                self,
                "Missing Process File",
                "The ADwin process file is not set. Point it at VB6/ADwin/sineout.T91 before connecting.",
            )
            return
        try:
            controller = AdwinAFController(
                board=ramp_board(self._backend_config),
                limits=self._runtime_limits(),
            )
            try:
                version = controller.test_version()
                self._safety.remember(controller)
            except Exception:
                version = 0
            # Connecting probes the existing board. Relay/boot/output actions
            # require a journaled diagnostic operation, never an eager connect.
            relay_word = controller.get_digout()
            self._safety.remember(controller)
            self._last_version = version
            self._ctrl = controller
            self._connected = True
            if self._last_version:
                self._set_backend_status(f"Connected (v{self._last_version})", "#0f766e")
            else:
                self._set_backend_status("Connected (I/O ready)", "#0f766e")
            self._append(
                f"ADwin probed on board {self._backend_config.board_num}; observed relay word 0x{relay_word:02X}."
            )
            self._update_comm_snapshot(log_result=False, relay_word=relay_word)
        except Exception as exc:
            self._ctrl = None
            self._connected = False
            self._last_version = 0
            self._set_backend_status("Connection failed", "#991b1b")
            self._set_comm_summary("Communication not established.", "#991b1b")
            self._set_relay_status("Relay state unavailable.", "#991b1b")
            self._append(f"[ERROR] ADwin connection probe failed: {exc}")

    def _check_communication(self) -> None:
        if self._ctrl is None:
            self._connect_backend()
            if self._ctrl is None:
                return
        self._update_comm_snapshot(log_result=True)

    def _update_comm_snapshot(self, log_result: bool, relay_word: int | None = None) -> None:
        if self._ctrl is None:
            self._set_comm_summary("Communication not established.", "#991b1b")
            self._set_relay_status("Relay state unavailable.", "#991b1b")
            return

        try:
            try:
                version = self._ctrl.test_version()
            except Exception:
                version = 0
            digout_word = self._ctrl.get_digout() if relay_word is None else relay_word
            logical = self._ctrl.board.output_wiring.logical_mask(digout_word)
            adc_v = self._ctrl.get_adc(self.monitor_chan.value())
            self._last_version = max(self._last_version, version)
            version_text = f"v{version}" if version else "I/O ready"
            self._set_comm_summary(
                f"Board {self.board_num.value()} responding: {version_text}, ADC ch{self.monitor_chan.value()} = {adc_v:+.4f} V",
                "#0f766e",
            )
            self._set_relay_status(
                f"Requested coil: {self._active_coil_name().title()} | Digout = 0x{digout_word:02X} (engaged mask 0x{logical:02X})",
                "#1a237e" if logical else "#0f766e",
            )
            if log_result:
                self._append(
                    f"Communication established: board={self.board_num.value()} {version_text}, "
                    f"digout=0x{digout_word:02X} (engaged mask 0x{logical:02X}), adc={adc_v:+.4f} V"
                )
        except Exception as exc:
            self._set_comm_summary("Communication check failed.", "#991b1b")
            self._set_relay_status("Relay state unavailable.", "#991b1b")
            if log_result:
                self._append(f"[ERROR] Communication check failed: {exc}")

    def _save_backend(self) -> None:
        cfg = self._build_backend_from_widgets()
        self._backend_config = cfg
        save_dataclass(BACKEND_CONFIG_PATH, cfg)
        self._append("Saved ADwin backend settings.")

    def _apply_relays(self) -> None:
        """Run the journaled relay test after output admission."""
        if self._ctrl is None:
            self._connect_backend()
            if self._ctrl is None:
                return
        try:
            self._ctrl.reload_confirmed_wiring(operation_active=self._worker is not None)
            board = ramp_board(self._build_backend_from_widgets())
            board.require_confirmed_wiring()
            if board.board_num != self._ctrl.board.board_num:
                self._connect_backend()
                if self._ctrl is None:
                    return
            if board != self._ctrl.board:
                self._ctrl.board = board
            self._ctrl.limits = self._runtime_limits()
            operation = {"action": "relay_test", "owner_app": APP_ID, "coil": self._active_coil_name()}
            with af_diagnostic_operation(self._ctrl, operation) as observations:
                self._ctrl.recover_safe_field()
                relay_word = self._ctrl.set_af_relays(self._active_coil_name(), one_chan_on=True)
                if self._ctrl.get_digout() != relay_word:
                    raise RuntimeError("Selected coil relay readback did not match.")
                observations.append({"selected_relay_word": relay_word, **board.output_wiring.evidence(relay_word)})
            self._update_comm_snapshot(log_result=False, relay_word=board.output_wiring.safe_off_word)
            self._append(f"AF {self._active_coil_name()} relay test completed (word 0x{relay_word:02X}); outputs cleared and verified.")
        except Exception as exc:
            self._append(f"[ERROR] Relay update failed: {exc}")

    def _all_relays_off(self) -> None:
        self._safety.recover_now()

    # ------------------------------------------------------------------
    # Coil and value actions
    # ------------------------------------------------------------------
    def _on_lock_toggled(self, checked: bool) -> None:
        self._set_coil_locked(checked)

    def _on_coil_changed(self, *_args) -> None:
        if self.chk_lock_coils.isChecked():
            return
        self._load_into_widgets()
        self._update_comm_snapshot(log_result=False)

    def _apply_freq(self) -> None:
        freq = self.new_freq.value()
        if freq <= 0:
            QtWidgets.QMessageBox.warning(self, "Invalid Frequency", "Resonance frequency must be positive.")
            return
        if self._is_axial():
            self._runtime_coil_config.axial_res_freq = freq
        else:
            self._runtime_coil_config.trans_res_freq = freq
        self.clip_freq.setValue(freq)
        self._refresh_telemetry()
        self._append(f"Applied {self._active_coil_name()} resonance frequency: {freq:.4f} Hz")

    def _apply_volts(self) -> None:
        ramp = self.new_ramp.value()
        monitor = self.new_monitor.value()
        if ramp <= 0 or monitor <= 0:
            QtWidgets.QMessageBox.warning(self, "Invalid Voltages", "Max ramp and monitor voltages must be positive.")
            return
        if self._is_axial():
            self._runtime_coil_config.axial_max_ramp = ramp
            self._runtime_coil_config.axial_max_monitor = monitor
        else:
            self._runtime_coil_config.trans_max_ramp = ramp
            self._runtime_coil_config.trans_max_monitor = monitor
        self._refresh_telemetry()
        self._append(
            f"Applied {self._active_coil_name()} runtime max voltages: ramp={ramp:.4f} V, monitor={monitor:.4f} V"
        )

    def _save_freq(self) -> None:
        self._apply_freq()
        freq = self.new_freq.value()
        if self._is_axial():
            self._coil_config.axial_res_freq = freq
            self.old_freq.setValue(freq)
        else:
            self._coil_config.trans_res_freq = freq
            self.old_freq.setValue(freq)
        save_dataclass(COIL_CONFIG_PATH, self._coil_config)
        self._refresh_telemetry()
        self._append("Frequency saved to local config.")

    def _save_volts(self) -> None:
        self._apply_volts()
        ramp = self.new_ramp.value()
        monitor = self.new_monitor.value()
        if self._is_axial():
            self._coil_config.axial_max_ramp = ramp
            self._coil_config.axial_max_monitor = monitor
            self.old_ramp.setValue(ramp)
            self.old_monitor.setValue(monitor)
        else:
            self._coil_config.trans_max_ramp = ramp
            self._coil_config.trans_max_monitor = monitor
            self.old_ramp.setValue(ramp)
            self.old_monitor.setValue(monitor)
        save_dataclass(COIL_CONFIG_PATH, self._coil_config)
        self._refresh_telemetry()
        self._append("Max voltages saved to local config.")

    # ------------------------------------------------------------------
    # Task launchers
    # ------------------------------------------------------------------
    @QtCore.Slot(str)
    def _show_commissioning(self, message):
        previous = self._commissioning_status.text()
        text = f"{previous}\n{message}" if previous else message
        _style_status(self._commissioning_status, text, "warning", "AF readback guard status")
        self._commissioning_status.show()

    def _admit_firing(self, worker):
        def confirm(message):
            buttons = QtWidgets.QMessageBox.StandardButton
            return QtWidgets.QMessageBox.question(
                self, "AF readback guard", message + "\n\nAcknowledge commissioning for this app session?",
                buttons.Yes | buttons.No, buttons.No,
            ) == buttons.Yes

        try:
            worker.prepare(confirm)
        except ValueError as exc:
            self._append(str(exc))
            return False
        return True

    def _toggle_autotune(self) -> None:
        if self._task_kind == "sweep" and isinstance(self._worker, AutoTuneWorker):
            self._worker.abort()
            self._append("Stopping auto-tune…")
            return
        if self._task_kind is not None:
            self._append("Another ADwin operation is already running.")
            return
        self._safety.prepare_output(self._start_autotune)

    def _start_autotune(self) -> None:
        low = self.low_freq.value()
        high = self.high_freq.value()
        step = self.step_freq.value()
        if low <= 0 or high <= 0 or step <= 0 or high < low:
            QtWidgets.QMessageBox.warning(
                self,
                "Invalid Sweep",
                "Sweep values must satisfy 0 < low <= high and step > 0.",
            )
            return

        self._apply_freq()
        self._apply_volts()
        self._save_backend()
        self._autotune_config.low_freq = low
        self._autotune_config.high_freq = high
        self._autotune_config.step_freq = step
        self._autotune_config.hold_ms = self.hold_ms.value()
        self._autotune_config.io_rate_hz = self.io_rate.value()
        save_dataclass(AUTOTUNE_CONFIG_PATH, self._autotune_config)

        worker = AutoTuneWorker(
            backend=self._backend_config,
            limits=self._runtime_limits(),
            low_freq=low,
            high_freq=high,
            step_freq=step,
            hold_ms=self.hold_ms.value(),
            io_rate_hz=self.io_rate.value(),
            ramp_peak_v=self.new_ramp.value(),
            monitor_peak_v=self.new_monitor.value(),
            coil=self._active_coil_name(),
            history_warning=self.history_warning.emit,
            firmware_version=self._last_version,
            commissioning=self._commissioning,
        )
        if not self._admit_firing(worker) or self._safety.busy:
            return
        thread = QtCore.QThread(self)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.progress.connect(self._append)
        worker.finished.connect(self._on_autotune_finished)
        worker.failed.connect(self._on_task_failed)
        worker.finished.connect(thread.quit)
        worker.failed.connect(thread.quit)
        thread.finished.connect(self._on_worker_settled)

        self._task_kind = "sweep"
        self._worker = worker
        self._worker_thread = thread
        self._queued_capture_freq = None
        self._set_busy(True)
        self._set_coil_locked(True)
        self._append("Auto-tune started.")
        thread.start()

    def _toggle_capture(self) -> None:
        if self._task_kind == "capture" and isinstance(self._worker, DenseCaptureWorker):
            self._worker.stop()
            self._append("Stopping firing capture…")
            return
        if self._task_kind is not None:
            self._append("Another ADwin operation is already running.")
            return
        self._start_capture(
            freq_hz=self.clip_freq.value(),
            label="Clip / firing capture",
        )

    def _start_capture(self, freq_hz: float, label: str) -> None:
        self._safety.prepare_output(lambda: self._launch_capture(freq_hz, label))

    def _launch_capture(self, freq_hz: float, label: str) -> None:
        if freq_hz <= 0 or self.clip_amp.value() <= 0:
            QtWidgets.QMessageBox.warning(self, "Invalid Capture", "Capture frequency and amplitude must be positive.")
            return

        self._apply_volts()
        self._save_backend()
        self._clip_capture_config.sine_freq_hz = freq_hz
        self._clip_capture_config.amplitude_v = self.clip_amp.value()
        self._clip_capture_config.duration_ms = self.clip_duration_ms.value()
        self._clip_capture_config.io_rate_hz = self.clip_io_rate.value()
        self._clip_capture_config.ramp_up_slope_vps = self.clip_ramp_up.value()
        self._clip_capture_config.ramp_down_slope_vps = self.clip_ramp_down.value()
        self._clip_capture_config.ramp_down_periods = self.clip_down_periods.value()
        save_dataclass(CLIP_CAPTURE_PATH, self._clip_capture_config)

        worker = DenseCaptureWorker(
            backend=self._backend_config,
            limits=self._runtime_limits(),
            coil=self._active_coil_name(),
            freq_hz=freq_hz,
            amplitude_v=self.clip_amp.value(),
            duration_ms=self.clip_duration_ms.value(),
            io_rate_hz=self.clip_io_rate.value(),
            ramp_up_slope_vps=self.clip_ramp_up.value(),
            ramp_down_slope_vps=self.clip_ramp_down.value(),
            ramp_down_periods=self.clip_down_periods.value(),
            label=label,
            history_warning=self.history_warning.emit,
            firmware_version=self._last_version,
            commissioning=self._commissioning,
        )
        if not self._admit_firing(worker) or self._safety.busy:
            return
        thread = QtCore.QThread(self)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.progress.connect(self._append)
        worker.capture_ready.connect(self._on_capture_ready)
        worker.finished.connect(self._on_capture_finished)
        worker.failed.connect(self._on_task_failed)
        worker.finished.connect(thread.quit)
        worker.failed.connect(thread.quit)
        thread.finished.connect(self._on_worker_settled)

        self._task_kind = "capture"
        self._worker = worker
        self._worker_thread = thread
        self._set_busy(True)
        self._set_coil_locked(True)
        self._append(
            f"{label} started at {freq_hz:.4f} Hz; {self.clip_io_rate.value():.0f} Hz IO rate = "
            f"{self.clip_io_rate.value() / max(freq_hz, 0.1):.1f} samples/cycle."
        )
        thread.start()

    # ------------------------------------------------------------------
    # Task callbacks
    # ------------------------------------------------------------------
    @QtCore.Slot(object)
    def _on_autotune_finished(self, result: object) -> None:
        tune_result = result if isinstance(result, AutoTuneResult) else None
        if tune_result is None:
            return
        self._sweep_freqs = [point.freq_hz for point in tune_result.points]
        self._sweep_monitor = [point.monitor_peak_v for point in tune_result.points]
        self._sweep_ramp = [point.ramp_peak_v for point in tune_result.points]
        self._refresh_sweep_plot()
        if tune_result.best_freq_hz > 0:
            self.new_freq.setValue(tune_result.best_freq_hz)
            self._runtime_coil_config.axial_res_freq = (
                tune_result.best_freq_hz if self._is_axial() else self._runtime_coil_config.axial_res_freq
            )
            self._runtime_coil_config.trans_res_freq = (
                tune_result.best_freq_hz if not self._is_axial() else self._runtime_coil_config.trans_res_freq
            )
            self.clip_freq.setValue(tune_result.best_freq_hz)
            self._queued_capture_freq = tune_result.best_freq_hz
        self._refresh_telemetry()
        self._last_export_kind = "sweep"
        self.plot_summary.setText(
            f"Auto-tune sweep completed. Best frequency = {tune_result.best_freq_hz:.4f} Hz, "
            f"best monitor peak = {tune_result.best_monitor_peak_v:.5f} V. A board-timed waveform preview will run next."
        )
        self._append(
            f"Auto-tune completed. Best freq={tune_result.best_freq_hz:.5f} Hz, "
            f"monitor_peak={tune_result.best_monitor_peak_v:.6f} V"
        )

    @QtCore.Slot(object)
    def _on_capture_ready(self, payload: object) -> None:
        envelope = payload if isinstance(payload, CaptureEnvelope) else None
        if envelope is None:
            return
        capture = envelope.capture
        self._wave_time = capture.time_s
        self._wave_dac = capture.dac_v
        self._wave_adc = capture.adc_v
        self._refresh_wave_plot()
        observed_ramp = envelope.observed_ramp_v
        observed_monitor = envelope.observed_monitor_v
        self.new_ramp.setValue(observed_ramp)
        self.new_monitor.setValue(observed_monitor)
        self._last_export_kind = "waveform"
        self.plot_summary.setText(
            f"{envelope.label}: {len(capture.time_s)} points, dt={capture.timestep_s * 1000.0:.3f} ms, "
            f"{capture.points_per_period:.1f} samples/cycle. Observed ramp={observed_ramp:.4f} V, "
            f"monitor={observed_monitor:.4f} V loaded into the runtime fields for review."
        )
        self._append(
            f"{envelope.label} captured {len(capture.time_s)} points; dt={capture.timestep_s * 1000.0:.3f} ms, "
            f"samples/cycle={capture.points_per_period:.1f}."
        )

    @QtCore.Slot()
    def _on_capture_finished(self) -> None:
        self._append("ADwin firing capture finished.")

    @QtCore.Slot(str)
    def _on_task_failed(self, message: str) -> None:
        if not self._close_after_cleanup:
            QtWidgets.QMessageBox.critical(self, "ADwin Operation Error", message)
        self._append(f"[ERROR] {message}")
        self._queued_capture_freq = None

    @QtCore.Slot()
    def _on_worker_settled(self) -> None:
        self._safety.report_worker_cleanup()
        self._cleanup_worker()

    @QtCore.Slot()
    def _cleanup_worker(self) -> None:
        finished_kind = self._task_kind
        if self._worker_thread is not None:
            self._worker_thread.deleteLater()
        if self._worker is not None:
            self._worker.deleteLater()
        self._worker_thread = None
        self._worker = None
        self._task_kind = None
        self._set_busy(False)
        self._set_coil_locked(False, announce=False)

        queued = self._queued_capture_freq
        self._queued_capture_freq = None
        if self._close_after_cleanup:
            QtCore.QTimer.singleShot(0, self.close)
            return
        if finished_kind == "sweep" and queued is not None:
            QtCore.QTimer.singleShot(0, lambda: self._start_capture(queued, "Best-frequency waveform preview"))

    def _stop_workers(self) -> bool:
        self._queued_capture_freq = None
        if self._worker_thread is None:
            return True
        self._close_after_cleanup = True
        if isinstance(self._worker, AutoTuneWorker):
            self._worker.abort()
        elif isinstance(self._worker, DenseCaptureWorker):
            self._worker.stop()
        return False

    def closeEvent(self, event) -> None:
        event.ignore()
        if self._worker_thread is not None:
            MainWindow._stop_workers(self)
            self._append("Stopping diagnostic; waiting for verified output cleanup before closing.")
            return
        self._safety.closeout.handle_close(event)
        self._close_after_cleanup = False

    # ------------------------------------------------------------------
    # Plot helpers
    # ------------------------------------------------------------------
    def _refresh_wave_plot(self) -> None:
        self._dense_wave.load_capture(self._wave_time, (
            (self.wave_dac_curve, self._wave_dac), (self.wave_adc_curve, self._wave_adc),
        ), time_scale=1000)

    def _refresh_sweep_plot(self) -> None:
        self.sweep_monitor_curve.setData(self._sweep_freqs, self._sweep_monitor)
        self.sweep_ramp_curve.setData(self._sweep_freqs, self._sweep_ramp)
        self._reset_sweep_plot_view()

    def _clear_plots(self) -> None:
        self._wave_time = []
        self._wave_dac = []
        self._wave_adc = []
        self._sweep_freqs.clear()
        self._sweep_monitor.clear()
        self._sweep_ramp.clear()
        self._dense_wave.clear()
        self.sweep_monitor_curve.setData([], [])
        self.sweep_ramp_curve.setData([], [])
        self.plot_summary.setText("Plots cleared.")
        self._reset_plot_view()

    def _reset_plot_view(self) -> None:
        self._reset_wave_plot_view()
        self._reset_sweep_plot_view()

    def _reset_wave_plot_view(self) -> None:
        if self._dense_wave.series:
            self._dense_wave.fit()
            return
        duration_ms = max(float(self.clip_duration_ms.value()), 50.0)
        amplitude = max(self.clip_amp.value(), self.new_monitor.value(), self.new_ramp.value(), 0.5)
        y_pad = max(0.25, amplitude * 1.25)
        self.wave_plot.setXRange(0.0, duration_ms, padding=0.01)
        self.wave_plot.setYRange(-y_pad, y_pad, padding=0.04)

    def _reset_sweep_plot_view(self) -> None:
        low = min(self.low_freq.value(), self.high_freq.value())
        high = max(self.low_freq.value(), self.high_freq.value())
        peak = max(self._sweep_monitor + self._sweep_ramp + [self.new_monitor.value(), 0.5])
        self.sweep_plot.setXRange(low, high if high > low else low + 1.0, padding=0.03)
        self.sweep_plot.setYRange(0.0, peak * 1.2, padding=0.05)

    def _on_plot_mouse_clicked(self, plot: pg.PlotWidget, event) -> None:
        if not event.double():
            return
        if plot.getViewBox().sceneBoundingRect().contains(event.scenePos()):
            plot.enableAutoRange(axis=pg.ViewBox.XYAxes, enable=True)
            plot.getViewBox().autoRange()
            plot.enableAutoRange(axis=pg.ViewBox.XYAxes, enable=False)

    def _capture_basename(self, stem: str) -> str:
        stamp = QtCore.QDateTime.currentDateTime().toString("yyyyMMdd-HHmmss")
        return f"af-tuner-{stem}-{stamp}"

    def _save_plot_image(self) -> None:
        target = self.wave_plot if self._wave_time else self.sweep_plot
        if not self._wave_time and not self._sweep_freqs:
            self._append("[WARNING] No plot data is loaded yet.")
            return
        if target is self.wave_plot and not self._dense_wave.series:
            self._append("[WARNING] The waveform is not ready to save.")
            return
        default_path = str(Path.home() / f"{self._capture_basename(self._last_export_kind)}.png")
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self,
            "Save AF tuner plot",
            default_path,
            "PNG image (*.png);;JPEG image (*.jpg *.jpeg);;All files (*)",
        )
        if not path:
            return
        if target is self.wave_plot:
            self._dense_wave.redraw()
        pixmap = target.grab()
        if not pixmap.save(path):
            self._append(f"[ERROR] Failed to save plot image: {path}")
            return
        self._append(f"Saved plot image: {path}")

    def _save_plot_csv(self) -> None:
        if self._wave_time:
            default_path = str(Path.home() / f"{self._capture_basename('waveform')}.csv")
            path, _ = QtWidgets.QFileDialog.getSaveFileName(
                self,
                "Save waveform CSV",
                default_path,
                "CSV files (*.csv);;All files (*)",
            )
            if not path:
                return
            with open(path, "w", newline="", encoding="utf-8") as handle:
                writer = csv.writer(handle)
                writer.writerow(["time_s", "dac_v", "adc_v"])
                writer.writerows(zip(self._wave_time, self._wave_dac, self._wave_adc))
            self._append(f"Saved waveform CSV: {path}")
            return

        if self._sweep_freqs:
            default_path = str(Path.home() / f"{self._capture_basename('sweep')}.csv")
            path, _ = QtWidgets.QFileDialog.getSaveFileName(
                self,
                "Save sweep CSV",
                default_path,
                "CSV files (*.csv);;All files (*)",
            )
            if not path:
                return
            with open(path, "w", newline="", encoding="utf-8") as handle:
                writer = csv.writer(handle)
                writer.writerow(["freq_hz", "monitor_peak_v", "ramp_peak_v"])
                writer.writerows(zip(self._sweep_freqs, self._sweep_monitor, self._sweep_ramp))
            self._append(f"Saved sweep CSV: {path}")
            return

        self._append("[WARNING] No plot data is loaded yet.")


def main() -> int:
    from rapidpy_common.af_history import start_history_writer
    from rapidpy_common.safety_ui import exec_with_closeout, lock_app_instance

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv)
    lock = lock_app_instance(APP_ID)
    if lock is None:
        return 1
    start_history_writer()
    pg.setConfigOptions(antialias=False, foreground="#4d3a39")
    apply_window_bounds_guard(app)
    apply_af_tuner_theme(app)
    set_app_icon(app, "af_tuner_icon.ico", _assets_dir())
    window = MainWindow()
    set_app_icon(window, "af_tuner_icon.ico", _assets_dir())
    window.show()
    return exec_with_closeout(window)
