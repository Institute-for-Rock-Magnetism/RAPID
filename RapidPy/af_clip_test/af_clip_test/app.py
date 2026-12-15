from __future__ import annotations

import csv
import json
import math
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
)
from rapidpy_common.af_history import firing_context, run_observed  # noqa: E402
from rapidpy_common.glass import (  # noqa: E402
    GLASS,
    apply_glass_shadow,
    apply_glassmorphism_theme,
    install_glass_shell,
    set_status_chip,
    style_glass_plot,
)
from rapidpy_common.dense_plot import DensePlot, WAVEFORM_HINT, waveform_curve  # noqa: E402
from rapidpy_common.ui import (  # noqa: E402
    apply_window_bounds_guard,
    load_app_icon,
    set_app_icon,
)
from rapidpy_common.af_diagnostic_safety import af_diagnostic_operation  # noqa: E402
from RapidPy.af_tuner.af_safety import AfSafety, coil_limits, ramp_board, stable_backend  # noqa: E402

APP_ID = "af_clip_test"


def _set_semantic_chip(
    label: QtWidgets.QLabel,
    text: str,
    level: str = "neutral",
    *,
    accessible_name: str = "Status",
) -> None:
    set_status_chip(label, text, level)
    if level == "unavailable":
        label.setProperty("status", level)
        style = label.style()
        style.unpolish(label)
        style.polish(label)
    label.setAccessibleName(accessible_name)
    label.setAccessibleDescription(f"{level.title()} state: {text}")


def _color_to_status_level(color: str, text: str) -> str:
    lowered_color = color.strip().lower()
    lowered_text = text.strip().lower()
    if lowered_color in ("#0f766e", "#14532d", "#15803d"):
        return "ready"
    if lowered_color in ("#991b1b", "#b91c1c", "#7f1d1d"):
        return "error"
    if lowered_color in ("#1a237e", "#713f12", "#7a0219"):
        return "active"
    if lowered_color in ("#b45309", "#7c2d12"):
        return "warning"
    if any(token in lowered_text for token in ("not connected", "unknown", "unavailable", "not run")):
        return "unavailable"
    return "neutral"


_AF_CLIP_TEST_QSS = f"""
QWidget#glassBackdrop QFrame#glassHeader {{
    border-radius: 15px;
}}
QWidget#glassBackdrop QLabel#glassHeaderTitle {{
    color: {GLASS.maroon};
    font-size: 18px;
    font-weight: 780;
}}
QWidget#glassBackdrop QLabel#glassHeaderSubtitle {{
    color: {GLASS.muted};
    font-size: 11px;
}}
QWidget#glassBackdrop QLabel#statusChip {{
    font-size: 10.5px;
    padding: 3px 8px;
    min-height: 20px;
    border-radius: 9px;
    font-weight: 700;
}}
QWidget#glassBackdrop QFrame#glassHeader QLabel#statusChip {{
    font-size: 11px;
    padding: 4px 10px;
}}
QWidget#glassBackdrop QLabel#statusChip[status="unavailable"] {{
    color: #5b494d;
    background: rgba(242, 232, 230, 0.90);
    border: 1px solid rgba(122, 2, 25, 0.24);
}}
QWidget#glassBackdrop QFrame#telemetryStrip {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 255, 255, 0.84), stop:1 rgba(255, 255, 255, 0.58));
    border: 1px solid rgba(255, 255, 255, 0.94);
    border-bottom: 1px solid rgba(122, 2, 25, 0.20);
    border-radius: 14px;
}}
QWidget#glassBackdrop QFrame#telemetryCell {{
    background: rgba(255, 255, 255, 0.66);
    border: 1px solid rgba(122, 2, 25, 0.14);
    border-radius: 10px;
}}
QWidget#glassBackdrop QFrame#telemetryCellHighlight {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
        stop:0 rgba(255, 252, 240, 0.94), stop:1 rgba(254, 243, 214, 0.78));
    border: 1.5px solid rgba(180, 118, 12, 0.48);
    border-radius: 10px;
}}
QWidget#glassBackdrop QLabel#telemetryKey {{
    color: {GLASS.muted};
    font-size: 9px;
    font-weight: 740;
    letter-spacing: 0.7px;
}}
QWidget#glassBackdrop QLabel#telemetryValue {{
    color: #261E21;
    font-family: Consolas, "Cascadia Mono", monospace;
    font-size: 13px;
    font-weight: 760;
}}
QWidget#glassBackdrop QLabel#telemetryHero {{
    color: {GLASS.maroon};
    font-family: Consolas, "Cascadia Mono", monospace;
    font-size: 13px;
    font-weight: 800;
}}
QWidget#glassBackdrop QFrame#card {{
    border-radius: 15px;
}}
QWidget#glassBackdrop QLabel#cardTitle {{
    color: {GLASS.maroon};
    font-size: 13px;
    font-weight: 760;
}}
QWidget#glassBackdrop QLabel#sectionHeader {{
    color: {GLASS.maroon};
    font-size: 11px;
    font-weight: 750;
    letter-spacing: 0.4px;
}}
QWidget#glassBackdrop QLabel#fieldLabel {{
    color: #261E21;
    font-weight: 600;
    font-size: 11px;
}}
QWidget#glassBackdrop QLabel#hintText {{
    color: {GLASS.muted};
    font-size: 10.5px;
}}
QWidget#glassBackdrop QLabel#savedReadout {{
    background: rgba(255, 255, 255, 0.80);
    border: 1px solid rgba(122, 2, 25, 0.16);
    border-radius: 8px;
    padding: 3px 7px;
    color: #261E21;
    font-family: Consolas, "Cascadia Mono", monospace;
    font-size: 11.5px;
    font-weight: 720;
}}
QWidget#glassBackdrop QLabel#plotSummary {{
    background: rgba(255, 252, 248, 0.84);
    border: 1px solid rgba(122, 2, 25, 0.22);
    border-radius: 9px;
    padding: 5px 10px;
    color: #261E21;
    font-size: 11px;
    font-weight: 560;
}}
QWidget#glassBackdrop QFrame#plotContainer {{
    background: rgba(255, 255, 255, 0.66);
    border: 1px solid rgba(122, 2, 25, 0.16);
    border-radius: 11px;
}}
QWidget#glassBackdrop QGroupBox {{
    background: rgba(255, 255, 255, 0.56);
    border: 1px solid rgba(255, 255, 255, 0.88);
    border-bottom-color: rgba(122, 2, 25, 0.14);
    border-radius: 12px;
    margin-top: 2px;
    padding: 22px 7px 6px 7px;
    font-size: 11.5px;
    font-weight: 700;
}}
QWidget#glassBackdrop QGroupBox::title {{
    subcontrol-origin: border;
    subcontrol-position: top left;
    top: 6px;
    left: 10px;
    padding: 0 2px;
    background: transparent;
    color: {GLASS.maroon};
    font-weight: 700;
}}
QWidget#glassBackdrop QLineEdit,
QWidget#glassBackdrop QSpinBox,
QWidget#glassBackdrop QDoubleSpinBox {{
    min-height: 18px;
    min-width: 0px;
    padding: 2px 7px;
    border-radius: 8px;
    color: #261E21;
    font-size: 11.5px;
}}
QWidget#glassBackdrop QSpinBox,
QWidget#glassBackdrop QDoubleSpinBox {{
    padding-right: 24px;
}}
QWidget#glassBackdrop QSpinBox#hwSpin {{
    padding: 2px 22px 2px 5px;
}}
QWidget#glassBackdrop QPushButton {{
    min-height: 22px;
    padding: 4px 11px;
    border-radius: 9px;
    font-weight: 620;
    font-size: 11.5px;
}}
QWidget#glassBackdrop QPushButton#compactBtn {{
    min-height: 21px;
    padding: 3px 9px;
    border-radius: 8px;
    font-size: 11px;
}}
QWidget#glassBackdrop QPushButton#accent {{
    color: #fff9eb;
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #8E0420, stop:1 {GLASS.maroon_dark});
    border: 1px solid rgba(255, 255, 255, 0.45);
    font-weight: 740;
    padding: 6px 15px;
    min-height: 26px;
}}
QWidget#glassBackdrop QPushButton#accent:hover:enabled {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #A30829, stop:1 #630016);
}}
QWidget#glassBackdrop QPushButton#accent:focus {{
    border: 2px solid {GLASS.gold};
}}
QWidget#glassBackdrop QPushButton#accent[running="true"] {{
    color: #451a03;
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #FDE047, stop:1 #FDB515);
    border: 1.5px solid #B45309;
    font-weight: 800;
}}
QWidget#glassBackdrop QPushButton#accent[running="true"]:hover {{
    background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #FEF08A, stop:1 #F59E0B);
}}
QWidget#glassBackdrop QPushButton#safetyRecover {{
    color: #FFF9EB;
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #B91C1C, stop:1 {GLASS.maroon_dark});
    border: 1px solid rgba(255, 255, 255, 0.40);
    border-radius: 9px;
    padding: 6px 14px;
    min-height: 26px;
    font-weight: 750;
}}
QWidget#glassBackdrop QPushButton#safetyRecover:hover:enabled {{
    color: #fff9eb;
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #DC2626, stop:1 #6B0218);
    border-color: rgba(255, 255, 255, 0.55);
}}
QWidget#glassBackdrop QPushButton#safetyRecover:focus:enabled {{
    border: 2px solid {GLASS.gold};
}}
QWidget#glassBackdrop QPushButton#safetyRecover:disabled {{
    color: rgba(127, 29, 29, 0.50);
    background: rgba(254, 226, 226, 0.42);
    border: 1px dashed rgba(185, 28, 28, 0.34);
    font-weight: 600;
}}
QWidget#glassBackdrop QPushButton#connectAction {{
    color: #fff9eb;
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 {GLASS.maroon}, stop:1 {GLASS.maroon_dark});
    border: 1px solid rgba(255, 255, 255, 0.36);
    font-weight: 700;
}}
QWidget#glassBackdrop QPushButton#connectAction:hover:enabled {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #95132a, stop:1 #5f0214);
}}
QWidget#glassBackdrop QPushButton#connectAction:disabled {{
    color: rgba(255, 249, 235, 0.72);
    background: rgba(122, 2, 25, 0.36);
}}
QWidget#glassBackdrop QRadioButton#coilChoice {{
    background: rgba(255, 255, 255, 0.88);
    color: #261E21;
    border: 1px solid rgba(122, 2, 25, 0.26);
    border-radius: 9px;
    padding: 5px 11px;
    font-weight: 700;
    font-size: 11.5px;
    min-height: 20px;
    spacing: 0px;
}}
QWidget#glassBackdrop QRadioButton#coilChoice:hover {{
    background: rgba(255, 255, 255, 0.98);
    border-color: rgba(122, 2, 25, 0.55);
}}
QWidget#glassBackdrop QRadioButton#coilChoice:checked {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 {GLASS.maroon}, stop:1 {GLASS.maroon_dark});
    color: #fff9eb;
    border: 1px solid rgba(255, 255, 255, 0.38);
}}
QWidget#glassBackdrop QRadioButton#coilChoice:focus {{
    border: 2px solid {GLASS.gold};
}}
QWidget#glassBackdrop QRadioButton#coilChoice:disabled {{
    background: rgba(233, 228, 217, 0.78);
    color: #71615b;
    border: 1px solid rgba(122, 2, 25, 0.14);
}}
QWidget#glassBackdrop QRadioButton#coilChoice::indicator {{
    width: 0px;
    height: 0px;
    border: none;
    background: transparent;
    margin: 0px;
    padding: 0px;
}}
QWidget#glassBackdrop QCheckBox#lockChoice {{
    background: rgba(255, 255, 255, 0.88);
    color: #261E21;
    border: 1px solid rgba(122, 2, 25, 0.28);
    border-radius: 9px;
    padding: 5px 10px;
    font-weight: 700;
    font-size: 11.5px;
    min-height: 20px;
    spacing: 0px;
}}
QWidget#glassBackdrop QCheckBox#lockChoice:hover {{
    border-color: rgba(122, 2, 25, 0.52);
    background: rgba(255, 255, 255, 0.98);
}}
QWidget#glassBackdrop QCheckBox#lockChoice:checked {{
    background: rgba(253, 181, 21, 0.40);
    color: {GLASS.maroon_dark};
    border: 1px solid #b45309;
}}
QWidget#glassBackdrop QCheckBox#lockChoice:focus {{
    border: 2px solid {GLASS.maroon};
}}
QWidget#glassBackdrop QCheckBox#lockChoice:disabled {{
    background: rgba(233, 228, 217, 0.78);
    color: #71615b;
    border: 1px solid rgba(122, 2, 25, 0.14);
}}
QWidget#glassBackdrop QCheckBox#lockChoice::indicator {{
    width: 0px;
    height: 0px;
    border: none;
    background: transparent;
    margin: 0px;
    padding: 0px;
}}
QWidget#glassBackdrop QPlainTextEdit#console {{
    background: rgba(32, 22, 26, 0.88);
    color: #fff2c9;
    border: 1px solid rgba(253, 181, 21, 0.28);
    border-radius: 10px;
    padding: 5px 8px;
    font-family: Consolas, "Cascadia Mono", monospace;
    font-size: 11px;
}}
QStatusBar {{
    background: rgba(250, 244, 238, 0.95);
    border-top: 1px solid rgba(122, 2, 25, 0.16);
    color: #261E21;
    font-size: 11px;
    padding-left: 8px;
    padding-right: 8px;
}}
QStatusBar::item {{
    border: none;
}}
"""


@dataclass(slots=True)
class CoilTuningConfig:
    axial_res_freq: float = 877.0
    axial_max_ramp: float = 0.5
    axial_max_monitor: float = 0.5
    trans_res_freq: float = 324.0
    trans_max_ramp: float = 0.5
    trans_max_monitor: float = 0.5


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
class ClipTestConfig:
    min_amp_v: float = 0.0
    max_amp_v: float = 10.0
    sine_freq_hz: float = 877.0
    scan_points: int = 21
    io_rate_hz: float = 25000.0
    duration_ms: int = 220
    ramp_up_slope_vps: float = 200.0
    ramp_down_slope_vps: float = 200.0
    ramp_down_periods: int = 2


@dataclass(slots=True)
class ClipPoint:
    ramp_voltage_v: float
    monitor_amplitude_v: float
    residual_rms_v: float


@dataclass(slots=True)
class ClipScanResult:
    coil: str
    sine_freq_hz: float
    avg_points: list[ClipPoint]
    up_points: list[ClipPoint]
    down_points: list[ClipPoint]
    suggested_point: ClipPoint | None
    preview_capture: AdwinDenseCaptureResult | None


COIL_CONFIG_PATH = Path.home() / ".rapidpy_af_tuner.json"
BACKEND_CONFIG_PATH = Path.home() / ".rapidpy_af_backend.json"
CLIP_TEST_CONFIG_PATH = Path.home() / ".rapidpy_af_clip_test.json"


def _default_process_file() -> str:
    from rapidpy_common.adwin_af import default_sineout_process_file
    return default_sineout_process_file()


def _assets_dir() -> Path:
    return Path(__file__).resolve().parents[1] / "assets"


def _copy_config(obj):
    return type(obj)(**asdict(obj))


def load_dataclass(path: Path, cls):
    if not path.exists():
        return cls()
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        values = asdict(cls())
        for key in values:
            if key in payload:
                values[key] = payload[key]
        if cls is BackendConfig:
            values["legacy_relay_settings"] = relay_migration_settings(payload)
        return cls(**values)
    except (OSError, TypeError, json.JSONDecodeError):
        return cls()


def save_dataclass(path: Path, obj) -> None:
    try:
        payload = asdict(obj)
        preserve_relay_migration(payload.pop("legacy_relay_settings", None))
        path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    except (OSError, ValueError, RuntimeError):
        return


def _linspace(start: float, stop: float, count: int) -> list[float]:
    if count <= 1:
        return [float(stop)]
    step = (float(stop) - float(start)) / float(count - 1)
    return [float(start) + step * index for index in range(count)]


def _fit_sine_metrics(samples: list[float], timestep_s: float, freq_hz: float) -> tuple[float, float]:
    if len(samples) < 12 or timestep_s <= 0 or freq_hz <= 0:
        return float("nan"), float("nan")
    values = np.asarray(samples, dtype=float)
    if not np.isfinite(values).all():
        return float("nan"), float("nan")
    time_s = np.arange(values.size, dtype=float) * float(timestep_s)
    omega = 2.0 * math.pi * float(freq_hz)
    design = np.column_stack((np.ones_like(time_s), np.sin(omega * time_s), np.cos(omega * time_s)))
    try:
        coeffs, *_ = np.linalg.lstsq(design, values, rcond=None)
    except np.linalg.LinAlgError:
        return float("nan"), float("nan")
    fit = design @ coeffs
    amplitude = float(np.hypot(coeffs[1], coeffs[2]))
    residual_rms = float(np.sqrt(np.mean(np.square(values - fit))))
    return amplitude, residual_rms


def _combine_passes(amplitudes: list[float], up_points: list[ClipPoint], down_points: list[ClipPoint]) -> list[ClipPoint]:
    up_map = {round(point.ramp_voltage_v, 6): point for point in up_points}
    down_map = {round(point.ramp_voltage_v, 6): point for point in down_points}
    combined: list[ClipPoint] = []
    for amplitude in amplitudes:
        key = round(amplitude, 6)
        monitors: list[float] = []
        residuals: list[float] = []
        for point in (up_map.get(key), down_map.get(key)):
            if point is None:
                continue
            if math.isfinite(point.monitor_amplitude_v):
                monitors.append(point.monitor_amplitude_v)
            if math.isfinite(point.residual_rms_v):
                residuals.append(point.residual_rms_v)
        combined.append(
            ClipPoint(
                ramp_voltage_v=amplitude,
                monitor_amplitude_v=float(np.mean(monitors)) if monitors else float("nan"),
                residual_rms_v=float(np.mean(residuals)) if residuals else float("nan"),
            )
        )
    return combined


def _suggest_limit(points: list[ClipPoint]) -> ClipPoint | None:
    valid = [
        point
        for point in points
        if math.isfinite(point.monitor_amplitude_v) and math.isfinite(point.residual_rms_v)
    ]
    if not valid:
        return None

    baseline_count = max(3, min(6, len(valid)))
    baseline = float(np.median([point.residual_rms_v for point in valid[:baseline_count]]))
    threshold = max(baseline * 3.0, baseline + 0.01)
    safe_points = [point for point in valid if point.residual_rms_v <= threshold]
    if safe_points:
        return safe_points[-1]
    return min(valid, key=lambda point: point.residual_rms_v)


class AutoClipWorker(QtCore.QObject):
    progress = QtCore.Signal(str)
    result_ready = QtCore.Signal(object)
    finished = QtCore.Signal()
    settled = QtCore.Signal()
    failed = QtCore.Signal(str)

    def __init__(
        self,
        backend: BackendConfig,
        limits: AdwinCoilLimits,
        coil: str,
        config: ClipTestConfig,
        parent: QtCore.QObject | None = None,
        *, history_warning=None, firmware_version=None,
    ) -> None:
        super().__init__(parent)
        self._backend = _copy_config(backend)
        self._limits = limits
        self._coil = coil
        self._config = _copy_config(config)
        self._stop = False
        self._history_warning = history_warning
        self._firmware_version = firmware_version

    def stop(self) -> None:
        self._stop = True

    @QtCore.Slot()
    def run(self) -> None:
        try:
            if self._stop:
                raise InterruptedError("Clipping test cancelled before output initialization.")
            if (not math.isfinite(self._config.min_amp_v) or not math.isfinite(self._config.max_amp_v)
                    or not 0 <= self._config.min_amp_v < self._config.max_amp_v <= 10
                    or isinstance(self._config.scan_points, bool) or not isinstance(self._config.scan_points, int)
                    or not 2 <= self._config.scan_points <= 501):
                raise AdwinError("Clipping scan requires 2..501 points and an explicit increasing voltage range within 0..10 V.")
            board = ramp_board(self._backend)
            board.require_confirmed_wiring()
            controller = AdwinAFController(board=board, limits=self._limits)

            amplitudes = _linspace(self._config.min_amp_v, self._config.max_amp_v, self._config.scan_points)
            duration_s = max(
                float(self._config.duration_ms) / 1000.0,
                max(6.0 / max(self._config.sine_freq_hz, 0.1), 0.08),
            )

            up_points: list[ClipPoint] = []
            down_points: list[ClipPoint] = []
            preview_capture: AdwinDenseCaptureResult | None = None

            operation = {"action": "clipping_scan", "owner_app": APP_ID,
                         "coil": self._coil, "config": asdict(self._config)}
            with af_diagnostic_operation(controller, operation) as observations:
                self.session_controller = controller
                for pass_name, sweep in (("up", amplitudes), ("down", list(reversed(amplitudes)))):
                    point_total = len(sweep)
                    for index, amplitude in enumerate(sweep, start=1):
                        if self._stop:
                            raise AdwinError("Clipping test stopped by user.")
                        request = AdwinDenseCaptureRequest(
                                sine_freq_hz=self._config.sine_freq_hz,
                                amplitude_v=amplitude,
                                io_rate_hz=self._config.io_rate_hz,
                                duration_s=duration_s,
                                dac_chan=board.ramp_dac_chan,
                                adc_chan=board.monitor_adc_chan,
                                ramp_mode=3,
                                ramp_up_slope_vps=self._config.ramp_up_slope_vps,
                                ramp_down_slope_vps=self._config.ramp_down_slope_vps,
                                ramp_down_periods=self._config.ramp_down_periods,
                                active_coil=self._coil,
                                diagnostic_ceiling_v=self._config.max_amp_v,
                            )
                        with firing_context(sweep_direction=pass_name, pass_index=index):
                            capture = run_observed(controller, controller.run_dense_loopback, request, source="af_clip_test",
                                                   operation="clipping_scan", should_stop=lambda: self._stop,
                                                   warning=self._history_warning, firmware_version=self._firmware_version)
                        observations.append({"pass": pass_name, "request": asdict(request), "capture": asdict(capture)})
                        monitor_amp_v, residual_rms_v = _fit_sine_metrics(
                            capture.adc_v,
                            capture.timestep_s,
                            self._config.sine_freq_hz,
                        )
                        point = ClipPoint(amplitude, monitor_amp_v, residual_rms_v)
                        if pass_name == "up":
                            up_points.append(point)
                            if index == point_total:
                                preview_capture = capture
                        else:
                            down_points.append(point)
                        self.progress.emit(
                            f"Clip {pass_name} {index}/{point_total}: ramp {amplitude:.3f} V, "
                            f"monitor {monitor_amp_v:.4f} V, residual {residual_rms_v:.5f} V RMS"
                        )

            avg_points = _combine_passes(amplitudes, up_points, down_points)
            suggested_point = _suggest_limit(avg_points)
            if self._stop:
                raise InterruptedError("Clipping test stopped; output cleanup verified.")
            self.result_ready.emit(
                ClipScanResult(
                    coil=self._coil,
                    sine_freq_hz=self._config.sine_freq_hz,
                    avg_points=avg_points,
                    up_points=up_points,
                    down_points=down_points,
                    suggested_point=suggested_point,
                    preview_capture=preview_capture,
                )
            )
            self.finished.emit()
        except Exception as exc:
            self.failed.emit(str(exc))
        finally:
            self.settled.emit()


class MainWindow(QtWidgets.QMainWindow):
    history_warning = QtCore.Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("RapidPy AF Clip Test")

        self._coil_config = load_dataclass(COIL_CONFIG_PATH, CoilTuningConfig)
        self._backend_config = load_dataclass(BACKEND_CONFIG_PATH, BackendConfig)
        if not self._backend_config.process_file:
            self._backend_config.process_file = _default_process_file()
        self._backend_config = stable_backend(self._backend_config)
        self._clip_test_config = load_dataclass(CLIP_TEST_CONFIG_PATH, ClipTestConfig)

        self._fit_ramp_by_coil = {
            "axial": self._coil_config.axial_max_ramp,
            "transverse": self._coil_config.trans_max_ramp,
        }
        self._fit_monitor_by_coil = {
            "axial": self._coil_config.axial_max_monitor,
            "transverse": self._coil_config.trans_max_monitor,
        }

        self._ctrl: AdwinAFController | None = None
        self._connected = False
        self._last_version = 0
        self._worker_thread: QtCore.QThread | None = None
        self._close_after_cleanup = False
        self._worker: AutoClipWorker | None = None
        self._last_result: ClipScanResult | None = None

        self._safety = AfSafety(
            self, APP_ID,
            saved_board=lambda: ramp_board(load_dataclass(BACKEND_CONFIG_PATH, BackendConfig)),
            saved_limits=lambda: coil_limits(load_dataclass(COIL_CONFIG_PATH, CoilTuningConfig)),
            controller=lambda **config: AdwinAFController(**config),
            stop_workers=self._stop_workers,
        )
        self._build_ui()
        self._setup_tab_order()
        self.history_warning.connect(self._append)
        self._load_into_widgets()
        self._set_coil_locked(False, announce=False)
        self._set_backend_status("Not connected", "#6c5a53")
        self._set_comm_summary("Communication check not run yet.", "#6c5a53")
        self._set_relay_status("Relay controls OFF. Board not yet read.", "#6c5a53")
        self._clear_plot_state()

        set_app_icon(self, "af_clip_test_icon.ico", _assets_dir())
        self.setMinimumSize(960, 640)
        self.resize(1280, 800)
        self._fit_to_screen()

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
        self._set_compact_layout(self.width() < 1120)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if hasattr(self, "_compact_tabs"):
            self._set_compact_layout(self.width() < 1120)

    def _set_compact_layout(self, compact) -> None:
        if self._compact_layout == compact:
            return
        focused = self.focusWidget()
        self._compact_layout = compact
        if hasattr(self, "_saved_telemetry_cell"):
            self._saved_telemetry_cell.setVisible(not compact)
        if compact:
            self._compact_tabs.addTab(self._controls_scroll, "Controls")
            self._compact_tabs.addTab(self._plot_card, "Plots and Console")
            self._splitter.hide()
            self._compact_tabs.show()
        else:
            while self._compact_tabs.count():
                self._compact_tabs.removeTab(0)
            self._splitter.addWidget(self._controls_scroll)
            self._splitter.addWidget(self._plot_card)
            self._compact_tabs.hide()
            self._controls_scroll.show()
            self._plot_card.show()
            self._splitter.show()
            left_w = max(470, min(560, int(self.width() * 0.40)))
            self._splitter.setSizes([left_w, max(540, self.width() - left_w)])
        if focused is not None:
            if focused.isVisibleTo(self):
                focused.setFocus()
            elif compact:
                self._compact_tabs.tabBar().setFocus()
            else:
                self._controls_scroll.setFocus()

    @staticmethod
    def _make_card(title: str, *, shadow: bool = True) -> tuple[QtWidgets.QFrame, QtWidgets.QVBoxLayout, QtWidgets.QHBoxLayout]:
        frame = QtWidgets.QFrame()
        frame.setObjectName("card")
        if shadow:
            apply_glass_shadow(frame, blur=22, offset_y=5, alpha=26)
        layout = QtWidgets.QVBoxLayout(frame)
        layout.setContentsMargins(11, 8, 11, 8)
        layout.setSpacing(6)
        header_row = QtWidgets.QHBoxLayout()
        header_row.setSpacing(8)
        lbl = QtWidgets.QLabel(title)
        lbl.setObjectName("cardTitle")
        header_row.addWidget(lbl)
        header_row.addStretch(1)
        layout.addLayout(header_row)
        return frame, layout, header_row

    def _build_telemetry_strip(self) -> QtWidgets.QFrame:
        strip = QtWidgets.QFrame()
        strip.setObjectName("telemetryStrip")
        apply_glass_shadow(strip, blur=20, offset_y=4, alpha=24)
        lay = QtWidgets.QHBoxLayout(strip)
        lay.setContentsMargins(10, 6, 10, 6)
        lay.setSpacing(8)

        def make_cell(
            key_text: str,
            value_widget: QtWidgets.QWidget,
            *,
            highlight: bool = False,
        ) -> QtWidgets.QFrame:
            cell = QtWidgets.QFrame()
            cell.setObjectName("telemetryCellHighlight" if highlight else "telemetryCell")
            cl = QtWidgets.QVBoxLayout(cell)
            cl.setContentsMargins(10, 4, 10, 4)
            cl.setSpacing(1)
            k = QtWidgets.QLabel(key_text)
            k.setObjectName("telemetryKey")
            cl.addWidget(k)
            cl.addWidget(value_widget)
            return cell

        self._live_coil_readout = QtWidgets.QLabel("Axial · 877.00 Hz")
        self._live_coil_readout.setObjectName("telemetryValue")
        self._live_coil_readout.setAccessibleName("Active coil and resonance frequency")
        self._live_coil_readout.setMinimumWidth(0)
        lay.addWidget(make_cell("ACTIVE COIL", self._live_coil_readout))

        self._live_saved_readout = QtWidgets.QLabel("0.5000 V ramp  |  0.5000 V mon")
        self._live_saved_readout.setObjectName("telemetryValue")
        self._live_saved_readout.setAccessibleName("Saved coil voltage limits")
        self._live_saved_readout.setMinimumWidth(0)
        self._saved_telemetry_cell = make_cell("SAVED LIMITS", self._live_saved_readout)
        lay.addWidget(self._saved_telemetry_cell)

        self._live_suggested_readout = QtWidgets.QLabel("0.5000 V ramp  |  0.5000 V mon")
        self._live_suggested_readout.setObjectName("telemetryHero")
        self._live_suggested_readout.setAccessibleName("Last stored or suggested coil limits")
        self._live_suggested_readout.setMinimumWidth(0)
        lay.addWidget(make_cell("LAST STORED OR SUGGESTED", self._live_suggested_readout, highlight=True))

        lay.addStretch(1)

        self.run_clip_btn = QtWidgets.QPushButton("Start Clipping Auto-Test")
        self.run_clip_btn.setObjectName("accent")
        self.run_clip_btn.setProperty("running", False)
        self.run_clip_btn.setToolTip(
            "Start the automated up/down ramp-voltage clipping sweep, or stop an active scan safely."
        )
        self.run_clip_btn.setAccessibleName("Start or stop clipping auto-test")
        lay.addWidget(self.run_clip_btn)

        self.relays_off_btn = QtWidgets.QPushButton("Recover Outputs Off")
        self.relays_off_btn.setObjectName("safetyRecover")
        self.relays_off_btn.setToolTip(
            "Stop ADwin processes, zero the ramp DAC output, and verify all AF coil relays are cleared."
        )
        self.relays_off_btn.setAccessibleName("Recover outputs off and clear AF relays")
        lay.addWidget(self.relays_off_btn)

        return strip

    def _build_ui(self) -> None:
        self.setStyleSheet(_AF_CLIP_TEST_QSS)

        root = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        self.header = install_glass_shell(
            self,
            root,
            title="AF Clip Test",
            subtitle="Sweep ramp voltage up and down, fit monitor sine residual RMS, and verify safe AF coil limits.",
            badge="RapidPy",
            margins=8,
        )
        if isinstance(self.header.layout(), QtWidgets.QHBoxLayout):
            self.header.layout().setContentsMargins(14, 6, 12, 6)
        if self.centralWidget() is not None and self.centralWidget().layout() is not None:
            self.centralWidget().layout().setSpacing(6)
            self.centralWidget().layout().insertWidget(1, self._safety.banner)
        self._file_menu = self.menuBar().addMenu("File")
        self._file_menu.addAction("Exit", self.close)
        icon = load_app_icon("af_clip_test_icon.ico", _assets_dir())
        if not icon.isNull() and isinstance(self.header.layout(), QtWidgets.QHBoxLayout):
            mark = QtWidgets.QLabel()
            mark.setPixmap(icon.pixmap(32, 32))
            mark.setFixedSize(32, 32)
            mark.setAccessibleName("AF Clip Test icon")
            self.header.layout().insertWidget(0, mark)

        splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)
        splitter.setHandleWidth(7)
        self._splitter = splitter
        self._compact_layout = False
        self._compact_tabs = QtWidgets.QTabWidget()
        self._compact_tabs.setAccessibleName("Compact workspace view selector")
        self._compact_tabs.hide()
        layout.addWidget(self._build_telemetry_strip())
        layout.addWidget(self._compact_tabs, stretch=1)
        layout.addWidget(splitter, stretch=1)

        left_scroll = QtWidgets.QScrollArea()
        left_scroll.setObjectName("panelScroll")
        left_scroll.setWidgetResizable(True)
        left_scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        left_scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        left_scroll.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        left_scroll.setMinimumHeight(100)
        left_scroll.setMinimumWidth(460)
        left_scroll.setMaximumWidth(620)

        left_host = QtWidgets.QWidget()
        left_layout = QtWidgets.QVBoxLayout(left_host)
        left_layout.setContentsMargins(2, 1, 6, 4)
        left_layout.setSpacing(7)

        clip_card = self._build_clip_card()
        backend_card = self._build_backend_card()
        left_layout.addWidget(clip_card)
        left_layout.addWidget(backend_card)
        left_layout.addStretch(1)
        left_scroll.setWidget(left_host)

        right_splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Vertical)
        right_splitter.setChildrenCollapsible(False)
        right_splitter.setHandleWidth(6)
        plot_panel = self._build_plot_card()
        console_card = self._build_console_card()
        right_splitter.addWidget(plot_panel)
        right_splitter.addWidget(console_card)
        right_splitter.setStretchFactor(0, 5)
        right_splitter.setStretchFactor(1, 1)
        right_splitter.setSizes([545, 115])

        self._controls_scroll = left_scroll
        self._plot_card = right_splitter
        splitter.addWidget(left_scroll)
        splitter.addWidget(right_splitter)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([515, 745])

        status_bar = self.statusBar()
        status_bar.setSizeGripEnabled(True)
        self._status_bar_right = QtWidgets.QLabel("Axial coil · ADwin not connected")
        self._status_bar_right.setObjectName("hintText")
        self._status_bar_right.setAccessibleName("Active coil and ADwin connection summary")
        status_bar.addPermanentWidget(self._status_bar_right)
        status_bar.showMessage("Ready. Connect and probe ADwin before starting an automated clipping scan.")

    def _build_clip_card(self) -> QtWidgets.QFrame:
        frame, layout, _header_row = self._make_card("Coil Selection, Limits & Scan Setup")

        # Quick connection bar (board + relay status & 1-click probe/comm check)
        quick_comm_row = QtWidgets.QGridLayout()
        quick_comm_row.setHorizontalSpacing(6)
        quick_comm_row.setVerticalSpacing(5)
        quick_comm_row.setColumnStretch(0, 1)
        quick_comm_row.setColumnStretch(1, 1)

        self.quick_backend_status = QtWidgets.QLabel("Not connected")
        self.quick_backend_status.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.quick_backend_status.setWordWrap(True)
        self.quick_backend_status.setMinimumWidth(0)
        self.quick_backend_status.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Preferred
        )

        self.quick_relay_status = QtWidgets.QLabel("Relay state unknown")
        self.quick_relay_status.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.quick_relay_status.setWordWrap(True)
        self.quick_relay_status.setMinimumWidth(0)
        self.quick_relay_status.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Preferred
        )

        self.quick_connect_btn = QtWidgets.QPushButton("Connect / Probe")
        self.quick_connect_btn.setObjectName("connectAction")
        self.quick_connect_btn.setToolTip("Probe the configured ADwin board without changing outputs.")
        self.quick_connect_btn.setAccessibleName("Connect and probe ADwin board")
        self.quick_check_btn = QtWidgets.QPushButton("Check Comm")
        self.quick_check_btn.setObjectName("compactBtn")
        self.quick_check_btn.setToolTip("Read board version, relay word, and monitor ADC snapshot.")
        self.quick_check_btn.setAccessibleName("Check ADwin communication")

        quick_comm_row.addWidget(self.quick_backend_status, 0, 0)
        quick_comm_row.addWidget(self.quick_relay_status, 0, 1)
        quick_comm_row.addWidget(self.quick_connect_btn, 1, 0)
        quick_comm_row.addWidget(self.quick_check_btn, 1, 1)
        layout.addLayout(quick_comm_row)

        # Coil selection row
        coil_row = QtWidgets.QHBoxLayout()
        coil_row.setSpacing(6)
        self.coil_group = QtWidgets.QButtonGroup(self)
        self.axial_radio = QtWidgets.QRadioButton("Axial Coil")
        self.trans_radio = QtWidgets.QRadioButton("Transverse Coil")
        self.axial_radio.setObjectName("coilChoice")
        self.trans_radio.setObjectName("coilChoice")
        self.axial_radio.setAccessibleName("Select Axial AF coil")
        self.trans_radio.setAccessibleName("Select Transverse AF coil")
        self.axial_radio.setChecked(True)
        self.coil_group.addButton(self.axial_radio)
        self.coil_group.addButton(self.trans_radio)

        self.chk_lock_coils = QtWidgets.QCheckBox("Lock Coil")
        self.chk_lock_coils.setObjectName("lockChoice")
        self.chk_lock_coils.setToolTip("Prevent accidental switching between Axial and Transverse coils.")
        self.chk_lock_coils.setAccessibleName("Lock active coil selection")

        coil_row.addWidget(self.axial_radio, 1)
        coil_row.addWidget(self.trans_radio, 1)
        coil_row.addWidget(self.chk_lock_coils)
        layout.addLayout(coil_row)

        self.status = QtWidgets.QLabel("Ready")
        self.status.setObjectName("statusChip")
        self.status.setProperty("status", "neutral")
        self.status.setAccessibleName("Latest clipping test status")
        self.status.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.status.setWordWrap(True)
        layout.addWidget(self.status)

        # Active Coil Limits group
        limits_box = QtWidgets.QGroupBox("Active Coil Limits")
        limits_layout = QtWidgets.QVBoxLayout(limits_box)
        limits_layout.setContentsMargins(6, 4, 6, 6)
        limits_layout.setSpacing(5)

        saved_grid = QtWidgets.QGridLayout()
        saved_grid.setHorizontalSpacing(6)
        saved_grid.setVerticalSpacing(2)
        for col, heading in enumerate(("Saved Resonance", "Saved Max Ramp", "Saved Max Monitor")):
            lbl = QtWidgets.QLabel(heading)
            lbl.setObjectName("hintText")
            lbl.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
            saved_grid.addWidget(lbl, 0, col)

        self.saved_res_freq = QtWidgets.QLabel("0.0000 Hz")
        self.saved_res_freq.setObjectName("savedReadout")
        self.saved_res_freq.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.saved_res_freq.setAccessibleName("Saved coil resonance frequency")
        self.saved_max_ramp = QtWidgets.QLabel("0.0000 V")
        self.saved_max_ramp.setObjectName("savedReadout")
        self.saved_max_ramp.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.saved_max_ramp.setAccessibleName("Saved maximum ramp voltage")
        self.saved_max_monitor = QtWidgets.QLabel("0.0000 V")
        self.saved_max_monitor.setObjectName("savedReadout")
        self.saved_max_monitor.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.saved_max_monitor.setAccessibleName("Saved maximum monitor voltage")
        saved_grid.addWidget(self.saved_res_freq, 1, 0)
        saved_grid.addWidget(self.saved_max_ramp, 1, 1)
        saved_grid.addWidget(self.saved_max_monitor, 1, 2)
        limits_layout.addLayout(saved_grid)

        suggested_grid = QtWidgets.QGridLayout()
        suggested_grid.setHorizontalSpacing(6)
        suggested_grid.setVerticalSpacing(2)
        suggested_grid.setColumnStretch(0, 1)
        suggested_grid.setColumnStretch(1, 1)
        suggested_grid.setColumnStretch(2, 0)

        lbl_fit_ramp = QtWidgets.QLabel("Suggested Max Ramp (V)")
        lbl_fit_ramp.setObjectName("fieldLabel")
        self.fit_max_ramp = QtWidgets.QDoubleSpinBox()
        self.fit_max_ramp.setRange(0.0, 10.0)
        self.fit_max_ramp.setDecimals(4)
        self.fit_max_ramp.setAlignment(QtCore.Qt.AlignmentFlag.AlignRight)
        self.fit_max_ramp.setToolTip("Suggested safe ramp voltage limit (0.0000–10.0000 V)")
        self.fit_max_ramp.setAccessibleName("Suggested maximum ramp voltage in volts")
        lbl_fit_ramp.setBuddy(self.fit_max_ramp)

        lbl_fit_mon = QtWidgets.QLabel("Suggested Max Monitor (V)")
        lbl_fit_mon.setObjectName("fieldLabel")
        self.fit_max_monitor = QtWidgets.QDoubleSpinBox()
        self.fit_max_monitor.setRange(0.0, 10.0)
        self.fit_max_monitor.setDecimals(4)
        self.fit_max_monitor.setAlignment(QtCore.Qt.AlignmentFlag.AlignRight)
        self.fit_max_monitor.setToolTip("Suggested safe monitor amplitude limit (0.0000–10.0000 V)")
        self.fit_max_monitor.setAccessibleName("Suggested maximum monitor voltage in volts")
        lbl_fit_mon.setBuddy(self.fit_max_monitor)

        self.save_limits_btn = QtWidgets.QPushButton("Save Active Limits")
        self.save_limits_btn.setObjectName("compactBtn")
        self.save_limits_btn.setToolTip("Persist the suggested max ramp and monitor voltages for the selected coil.")
        self.save_limits_btn.setAccessibleName("Save active coil limits")

        suggested_grid.addWidget(lbl_fit_ramp, 0, 0)
        suggested_grid.addWidget(lbl_fit_mon, 0, 1)
        suggested_grid.addWidget(self.fit_max_ramp, 1, 0)
        suggested_grid.addWidget(self.fit_max_monitor, 1, 1)
        suggested_grid.addWidget(self.save_limits_btn, 1, 2)
        limits_layout.addLayout(suggested_grid)
        layout.addWidget(limits_box)

        # Auto Clipping Test parameters (2-column compact form with explicit units)
        scan_box = QtWidgets.QGroupBox("Auto Clipping Test")
        scan_grid = QtWidgets.QGridLayout(scan_box)
        scan_grid.setContentsMargins(6, 4, 6, 6)
        scan_grid.setHorizontalSpacing(8)
        scan_grid.setVerticalSpacing(4)
        scan_grid.setColumnStretch(0, 1)
        scan_grid.setColumnStretch(1, 1)

        self.min_clip_amp = QtWidgets.QDoubleSpinBox()
        self.min_clip_amp.setRange(0.0, 10.0)
        self.min_clip_amp.setDecimals(4)
        self.min_clip_amp.setAlignment(QtCore.Qt.AlignmentFlag.AlignRight)
        self.min_clip_amp.setToolTip("Starting ramp voltage for clipping sweep (0.0000–10.0000 V)")
        self.min_clip_amp.setAccessibleName("Scan start voltage in volts")

        self.max_clip_amp = QtWidgets.QDoubleSpinBox()
        self.max_clip_amp.setRange(0.0, 10.0)
        self.max_clip_amp.setDecimals(4)
        self.max_clip_amp.setAlignment(QtCore.Qt.AlignmentFlag.AlignRight)
        self.max_clip_amp.setToolTip("Maximum ramp voltage for clipping sweep (0.0000–10.0000 V)")
        self.max_clip_amp.setAccessibleName("Scan maximum voltage in volts")

        self.clip_freq = QtWidgets.QDoubleSpinBox()
        self.clip_freq.setRange(0.001, 5000.0)
        self.clip_freq.setDecimals(4)
        self.clip_freq.setAlignment(QtCore.Qt.AlignmentFlag.AlignRight)
        self.clip_freq.setToolTip("Sine wave frequency used during clipping scan (0.001–5000 Hz)")
        self.clip_freq.setAccessibleName("Clipping sine frequency in hertz")

        self.scan_points = QtWidgets.QSpinBox()
        self.scan_points.setRange(3, 200)
        self.scan_points.setAlignment(QtCore.Qt.AlignmentFlag.AlignRight)
        self.scan_points.setToolTip("Number of amplitude steps per pass (3–200 points)")
        self.scan_points.setAccessibleName("Number of ramp scan points")

        self.io_rate = QtWidgets.QDoubleSpinBox()
        self.io_rate.setRange(500.0, 50000.0)
        self.io_rate.setDecimals(1)
        self.io_rate.setAlignment(QtCore.Qt.AlignmentFlag.AlignRight)
        self.io_rate.setToolTip("ADwin dense loopback sample rate (500.0–50000.0 Hz)")
        self.io_rate.setAccessibleName("Board IO sample rate in hertz")

        self.duration_ms = QtWidgets.QSpinBox()
        self.duration_ms.setRange(50, 5000)
        self.duration_ms.setAlignment(QtCore.Qt.AlignmentFlag.AlignRight)
        self.duration_ms.setToolTip("Steady-state capture window per amplitude step (50–5000 ms)")
        self.duration_ms.setAccessibleName("Steady capture duration in milliseconds")

        self.ramp_up_slope = QtWidgets.QDoubleSpinBox()
        self.ramp_up_slope.setRange(0.1, 100000.0)
        self.ramp_up_slope.setDecimals(2)
        self.ramp_up_slope.setAlignment(QtCore.Qt.AlignmentFlag.AlignRight)
        self.ramp_up_slope.setToolTip("Amplitude ramp-up rate (0.10–100000.00 V/s)")
        self.ramp_up_slope.setAccessibleName("Ramp up slope in volts per second")

        self.ramp_down_slope = QtWidgets.QDoubleSpinBox()
        self.ramp_down_slope.setRange(0.1, 100000.0)
        self.ramp_down_slope.setDecimals(2)
        self.ramp_down_slope.setAlignment(QtCore.Qt.AlignmentFlag.AlignRight)
        self.ramp_down_slope.setToolTip("Amplitude ramp-down rate (0.10–100000.00 V/s)")
        self.ramp_down_slope.setAccessibleName("Ramp down slope in volts per second")

        self.ramp_down_periods = QtWidgets.QSpinBox()
        self.ramp_down_periods.setRange(1, 20)
        self.ramp_down_periods.setAlignment(QtCore.Qt.AlignmentFlag.AlignRight)
        self.ramp_down_periods.setToolTip("Sine periods used to ramp down smoothly (1–20 periods)")
        self.ramp_down_periods.setAccessibleName("Ramp down periods")

        def add_param(row: int, col: int, text: str, widget: QtWidgets.QWidget) -> None:
            box = QtWidgets.QVBoxLayout()
            box.setContentsMargins(0, 0, 0, 0)
            box.setSpacing(2)
            lbl = QtWidgets.QLabel(text)
            lbl.setObjectName("fieldLabel")
            lbl.setBuddy(widget)
            box.addWidget(lbl)
            box.addWidget(widget)
            scan_grid.addLayout(box, row, col)

        add_param(0, 0, "Scan Start Voltage (V)", self.min_clip_amp)
        add_param(0, 1, "Scan Max Voltage (V)", self.max_clip_amp)
        add_param(1, 0, "Clipping Sine Freq (Hz)", self.clip_freq)
        add_param(1, 1, "Ramp Points", self.scan_points)
        add_param(2, 0, "Board IO Rate (Hz)", self.io_rate)
        add_param(2, 1, "Steady Capture (ms)", self.duration_ms)
        add_param(3, 0, "Ramp Up Slope (V/s)", self.ramp_up_slope)
        add_param(3, 1, "Ramp Down Slope (V/s)", self.ramp_down_slope)
        add_param(4, 0, "Ramp Down Periods", self.ramp_down_periods)

        hint = QtWidgets.QLabel(
            "Sweeps ramp up & down, fits monitor sine per step, and averages both passes to suggest a safe limit."
        )
        hint.setObjectName("hintText")
        hint.setWordWrap(True)
        scan_grid.addWidget(hint, 4, 1, alignment=QtCore.Qt.AlignmentFlag.AlignBottom)
        layout.addWidget(scan_box)

        self.coil_group.buttonClicked.connect(self._on_coil_changed)
        self.chk_lock_coils.toggled.connect(self._on_lock_toggled)
        self.quick_connect_btn.clicked.connect(self._connect_backend)
        self.quick_check_btn.clicked.connect(self._check_communication)
        self.run_clip_btn.clicked.connect(self._toggle_clip_test)
        self.save_limits_btn.clicked.connect(self._save_active_limits)

        return frame

    def _build_backend_card(self) -> QtWidgets.QFrame:
        frame, layout, _header_row = self._make_card("ADwin Backend & Relay Mapping")

        status_row = QtWidgets.QHBoxLayout()
        status_row.setSpacing(6)
        self.backend_status = QtWidgets.QLabel("Not connected")
        self.backend_status.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.backend_status.setWordWrap(True)
        self.backend_status.setMinimumWidth(0)
        self.backend_status.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Preferred
        )
        self.relay_status = QtWidgets.QLabel("Relay state unknown.")
        self.relay_status.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.relay_status.setWordWrap(True)
        self.relay_status.setMinimumWidth(0)
        self.relay_status.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Preferred
        )
        status_row.addWidget(self.backend_status, 1)
        status_row.addWidget(self.relay_status, 1)
        layout.addLayout(status_row)

        self.comm_summary = QtWidgets.QLabel("Communication check not run yet.")
        self.comm_summary.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.comm_summary.setWordWrap(True)
        self.comm_summary.setMinimumWidth(0)
        self.comm_summary.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Preferred
        )
        layout.addWidget(self.comm_summary)

        # Compact 5-column hardware channel / relay bit strip
        hw_grid = QtWidgets.QGridLayout()
        hw_grid.setHorizontalSpacing(5)
        hw_grid.setVerticalSpacing(2)
        for col in range(5):
            hw_grid.setColumnStretch(col, 1)

        self.board_num = QtWidgets.QSpinBox()
        self.board_num.setObjectName("hwSpin")
        self.board_num.setRange(1, 64)
        self.board_num.setAlignment(QtCore.Qt.AlignmentFlag.AlignRight)
        self.board_num.setToolTip("ADwin device number (1–64)")
        self.board_num.setAccessibleName("ADwin board number")

        self.ramp_chan = QtWidgets.QSpinBox()
        self.ramp_chan.setObjectName("hwSpin")
        self.ramp_chan.setRange(1, 128)
        self.ramp_chan.setAlignment(QtCore.Qt.AlignmentFlag.AlignRight)
        self.ramp_chan.setToolTip("ADwin ramp DAC output channel (1–128)")
        self.ramp_chan.setAccessibleName("Ramp DAC channel number")

        self.monitor_chan = QtWidgets.QSpinBox()
        self.monitor_chan.setObjectName("hwSpin")
        self.monitor_chan.setRange(1, 128)
        self.monitor_chan.setAlignment(QtCore.Qt.AlignmentFlag.AlignRight)
        self.monitor_chan.setToolTip("ADwin monitor ADC input channel (1–128)")
        self.monitor_chan.setAccessibleName("Monitor ADC channel number")

        self.relay_wiring = RelayWiringSummary(legacy=self._backend_config.legacy_relay_settings)

        for col, (text, widget) in enumerate(
            (
                ("Board #", self.board_num),
                ("DAC Ch", self.ramp_chan),
                ("ADC Ch", self.monitor_chan),
            )
        ):
            lbl = QtWidgets.QLabel(text)
            lbl.setObjectName("fieldLabel")
            lbl.setBuddy(widget)
            hw_grid.addWidget(lbl, 0, col)
            hw_grid.addWidget(widget, 1, col)
        layout.addLayout(hw_grid)
        layout.addWidget(self.relay_wiring)

        # File path fields
        path_form = QtWidgets.QFormLayout()
        path_form.setSpacing(4)
        self.bin_folder = QtWidgets.QLineEdit()
        self.bin_folder.setPlaceholderText("ADwin BTL/Bin folder")
        self.bin_folder.setAccessibleName("ADwin bin and boot folder path")
        self.boot_file = QtWidgets.QLineEdit()
        self.boot_file.setPlaceholderText("ADwin9.btl")
        self.boot_file.setAccessibleName("ADwin boot firmware filename")
        self.process_file = QtWidgets.QLineEdit()
        self.process_file.setPlaceholderText("VB6/ADwin/sineout.T91")
        self.process_file.setAccessibleName("ADwin process file path")

        self.btn_browse_bin = QtWidgets.QPushButton("Browse…")
        self.btn_browse_boot = QtWidgets.QPushButton("Browse…")
        self.btn_browse_process = QtWidgets.QPushButton("Browse…")
        for btn, acc in (
            (self.btn_browse_bin, "Browse for ADwin bin folder"),
            (self.btn_browse_boot, "Browse for ADwin boot file"),
            (self.btn_browse_process, "Browse for ADwin process file"),
        ):
            btn.setObjectName("compactBtn")
            btn.setFixedWidth(68)
            btn.setAccessibleName(acc)
        for line in (self.bin_folder, self.boot_file, self.process_file):
            line.setMinimumWidth(0)

        bin_row = QtWidgets.QHBoxLayout()
        bin_row.setSpacing(5)
        bin_row.addWidget(self.bin_folder, 1)
        bin_row.addWidget(self.btn_browse_bin)
        boot_row = QtWidgets.QHBoxLayout()
        boot_row.setSpacing(5)
        boot_row.addWidget(self.boot_file, 1)
        boot_row.addWidget(self.btn_browse_boot)
        process_row = QtWidgets.QHBoxLayout()
        process_row.setSpacing(5)
        process_row.addWidget(self.process_file, 1)
        process_row.addWidget(self.btn_browse_process)

        lbl_bin = QtWidgets.QLabel("Bin Folder")
        lbl_bin.setObjectName("fieldLabel")
        lbl_bin.setBuddy(self.bin_folder)
        lbl_boot = QtWidgets.QLabel("Boot File")
        lbl_boot.setObjectName("fieldLabel")
        lbl_boot.setBuddy(self.boot_file)
        lbl_proc = QtWidgets.QLabel("Process File")
        lbl_proc.setObjectName("fieldLabel")
        lbl_proc.setBuddy(self.process_file)
        path_form.addRow(lbl_bin, bin_row)
        path_form.addRow(lbl_boot, boot_row)
        path_form.addRow(lbl_proc, process_row)
        layout.addLayout(path_form)

        buttons = QtWidgets.QGridLayout()
        buttons.setSpacing(5)
        self.connect_btn = QtWidgets.QPushButton("Connect / Probe")
        self.connect_btn.setObjectName("connectAction")
        self.connect_btn.setAccessibleName("Connect and probe ADwin backend")
        self.check_comm_btn = QtWidgets.QPushButton("Check Communication")
        self.check_comm_btn.setObjectName("compactBtn")
        self.check_comm_btn.setAccessibleName("Check ADwin communication snapshot")
        self.apply_relay_btn = QtWidgets.QPushButton("Test Active Relay")
        self.apply_relay_btn.setObjectName("compactBtn")
        self.apply_relay_btn.setAccessibleName("Test active coil relay readback")
        self.save_backend_btn = QtWidgets.QPushButton("Save Backend")
        self.save_backend_btn.setObjectName("compactBtn")
        self.save_backend_btn.setAccessibleName("Save ADwin backend settings")
        buttons.addWidget(self.connect_btn, 0, 0)
        buttons.addWidget(self.check_comm_btn, 0, 1)
        buttons.addWidget(self.apply_relay_btn, 1, 0)
        buttons.addWidget(self.save_backend_btn, 1, 1)
        layout.addLayout(buttons)

        hint = QtWidgets.QLabel(
            "Reuses the shared RAPID ADwin process file and relay mapping from AF Tuner."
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
        frame, layout, _header_row = self._make_card("Run Console")

        self.console = QtWidgets.QPlainTextEdit()
        self.console.setObjectName("console")
        self.console.setReadOnly(True)
        self.console.setMinimumHeight(68)
        self.console.setPlaceholderText("Scan progress, communication snapshots, and limit saves appear here…")
        self.console.setAccessibleName("Clipping test run log console")
        self.console.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Expanding)
        layout.addWidget(self.console, stretch=1)
        return frame

    def _build_plot_card(self) -> QtWidgets.QFrame:
        frame, layout, top_row = self._make_card("Clipping Curve & Waveform Preview", shadow=False)

        self.save_plot_btn = QtWidgets.QPushButton("Save Plot")
        self.save_plot_btn.setObjectName("compactBtn")
        self.save_plot_btn.setAccessibleName("Save plot image as PNG")
        self.save_csv_btn = QtWidgets.QPushButton("Save CSV")
        self.save_csv_btn.setObjectName("compactBtn")
        self.save_csv_btn.setAccessibleName("Export clipping scan results to CSV")
        self.clear_plot_btn = QtWidgets.QPushButton("Clear Plot")
        self.clear_plot_btn.setObjectName("compactBtn")
        self.clear_plot_btn.setAccessibleName("Clear clipping and waveform plots")
        top_row.addWidget(self.save_plot_btn)
        top_row.addWidget(self.save_csv_btn)
        top_row.addWidget(self.clear_plot_btn)

        self.plot_summary = QtWidgets.QLabel(
            "No clipping scan loaded yet. Run the clip test to populate the RMS and monitor curves, then save new limits if the result looks correct."
        )
        self.plot_summary.setObjectName("plotSummary")
        self.plot_summary.setAccessibleName("Clipping scan result summary")
        self.plot_summary.setWordWrap(True)
        layout.addWidget(self.plot_summary)

        self.plot_splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Vertical)
        self.plot_splitter.setChildrenCollapsible(False)
        self.plot_splitter.setHandleWidth(6)
        layout.addWidget(self.plot_splitter, stretch=1)

        clip_container = QtWidgets.QFrame()
        clip_container.setObjectName("plotContainer")
        clip_wrap = QtWidgets.QVBoxLayout(clip_container)
        clip_wrap.setContentsMargins(4, 2, 4, 2)
        self.clip_plot = pg.PlotWidget()
        self.clip_plot.setAccessibleName("Clipping curve plot: residual RMS and monitor amplitude vs ramp voltage")
        self.clip_plot.setMinimumHeight(145)
        clip_wrap.addWidget(self.clip_plot)

        wave_container = QtWidgets.QFrame()
        wave_container.setObjectName("plotContainer")
        wave_wrap = QtWidgets.QVBoxLayout(wave_container)
        wave_wrap.setContentsMargins(4, 2, 4, 2)
        self.wave_plot = pg.PlotWidget()
        self.wave_plot.setAccessibleName("Highest-voltage waveform preview plot: DAC and ADC voltage vs time")
        self.wave_plot.setMinimumHeight(120)
        wave_wrap.addWidget(self.wave_plot)
        wave_hint = QtWidgets.QLabel(WAVEFORM_HINT)
        wave_hint.setObjectName("hintText")
        wave_wrap.addWidget(wave_hint)

        self.plot_splitter.addWidget(clip_container)
        self.plot_splitter.addWidget(wave_container)
        self.plot_splitter.setStretchFactor(0, 3)
        self.plot_splitter.setStretchFactor(1, 2)
        self.plot_splitter.setSizes([260, 175])

        self._configure_plot_widget(self.clip_plot)
        self._configure_plot_widget(self.wave_plot)

        clip_item = self.clip_plot.getPlotItem()
        clip_item.setTitle("Clipping Curve (Residual RMS & Monitor Amplitude vs Ramp Voltage)", color="#261E21", size="10pt")
        clip_item.setLabel("left", "Residual RMS", units="V", color=GLASS.teal)
        clip_item.setLabel("bottom", "Ramp Voltage", units="V", color="#261E21")
        clip_item.showAxis("right")
        clip_item.getAxis("right").setLabel("Monitor Amplitude", units="V", color=GLASS.maroon)
        clip_item.getAxis("left").setTextPen(pg.mkPen(GLASS.teal))
        clip_item.getAxis("left").setPen(pg.mkPen(GLASS.teal))
        clip_item.getAxis("right").setTextPen(pg.mkPen(GLASS.maroon))
        clip_item.getAxis("right").setPen(pg.mkPen(GLASS.maroon))
        clip_item.addLegend(offset=(12, 10), brush=pg.mkBrush(255, 255, 255, 205), pen=pg.mkPen(122, 2, 25, 50))

        self.monitor_view = pg.ViewBox()
        clip_item.scene().addItem(self.monitor_view)
        clip_item.getAxis("right").linkToView(self.monitor_view)
        self.monitor_view.setXLink(clip_item.vb)
        clip_item.vb.sigResized.connect(self._sync_clip_views)

        self.residual_curve = clip_item.plot(
            name="Residual RMS",
            pen=pg.mkPen(GLASS.teal, width=2.4),
            symbol="o",
            symbolSize=5,
            symbolBrush=GLASS.teal,
        )
        self.monitor_curve = pg.PlotCurveItem(name="Monitor Amplitude", pen=pg.mkPen(GLASS.maroon, width=2.4))
        self.monitor_view.addItem(self.monitor_curve)
        self.residual_curve.setClipToView(True)

        wave_item = self.wave_plot.getPlotItem()
        wave_item.setTitle("Highest-Voltage Waveform Preview (DAC Drive vs ADC Monitor)", color="#261E21", size="10pt")
        wave_item.setLabel("left", "Voltage", units="V", color="#261E21")
        wave_item.setLabel("bottom", "Time", units="ms", color="#261E21")
        wave_item.addLegend(offset=(12, 10), brush=pg.mkBrush(255, 255, 255, 205), pen=pg.mkPen(122, 2, 25, 50))
        self.wave_dac_curve = waveform_curve(self.wave_plot, name="DAC", pen=pg.mkPen(GLASS.maroon))
        self.wave_adc_curve = waveform_curve(self.wave_plot, name="ADC", pen=pg.mkPen(GLASS.teal))
        self._dense_wave = DensePlot(self.wave_plot)
        self._dense_wave.loaded.connect(self._dense_wave.fit)
        self._dense_wave.failed.connect(lambda message: self._append(f"[ERROR] Waveform plot: {message}"))

        self.save_plot_btn.clicked.connect(self._save_plot_image)
        self.save_csv_btn.clicked.connect(self._save_plot_csv)
        self.clear_plot_btn.clicked.connect(self._clear_plot_state)

        return frame

    def _configure_plot_widget(self, plot: pg.PlotWidget) -> None:
        style_glass_plot(plot)
        item = plot.getPlotItem()
        item.getAxis("left").enableAutoSIPrefix(False)
        item.getAxis("bottom").enableAutoSIPrefix(False)

    def _setup_tab_order(self) -> None:
        order = (
            self._compact_tabs.tabBar(),
            self._controls_scroll,
            self.axial_radio,
            self.trans_radio,
            self.chk_lock_coils,
            self.quick_connect_btn,
            self.quick_check_btn,
            self.fit_max_ramp,
            self.fit_max_monitor,
            self.min_clip_amp,
            self.max_clip_amp,
            self.clip_freq,
            self.scan_points,
            self.io_rate,
            self.duration_ms,
            self.ramp_up_slope,
            self.ramp_down_slope,
            self.ramp_down_periods,
            self.run_clip_btn,
            self.save_limits_btn,
            self.board_num,
            self.bin_folder,
            self.btn_browse_bin,
            self.boot_file,
            self.btn_browse_boot,
            self.process_file,
            self.btn_browse_process,
            self.ramp_chan,
            self.monitor_chan,
            self.relay_wiring,
            self.connect_btn,
            self.check_comm_btn,
            self.apply_relay_btn,
            self.relays_off_btn,
            self.save_backend_btn,
            self.console,
            self.save_plot_btn,
            self.save_csv_btn,
            self.clear_plot_btn,
        )
        for first, second in zip(order, order[1:]):
            self.setTabOrder(first, second)

    def _update_live_telemetry(self) -> None:
        coil = self._active_coil_name()
        coil_label = coil.title()
        lock_tag = " (Locked)" if self.chk_lock_coils.isChecked() else ""
        self._live_coil_readout.setText(f"{coil_label}{lock_tag} · {self._active_saved_freq():.2f} Hz")
        self._live_saved_readout.setText(
            f"{self._active_saved_ramp_limit():.4f} V ramp  |  {self._active_saved_monitor_limit():.4f} V mon"
        )
        self._live_suggested_readout.setText(
            f"{self._fit_ramp_by_coil[coil]:.4f} V ramp  |  {self._fit_monitor_by_coil[coil]:.4f} V mon"
        )
        conn_word = f"ADwin connected (v{self._last_version})" if (self._connected and self._last_version) else (
            "ADwin connected" if self._connected else "ADwin not connected"
        )
        if hasattr(self, "_status_bar_right"):
            self._status_bar_right.setText(f"{coil_label} coil · {conn_word}")

    def _sync_clip_views(self) -> None:
        clip_item = self.clip_plot.getPlotItem()
        self.monitor_view.setGeometry(clip_item.vb.sceneBoundingRect())
        self.monitor_view.linkedViewChanged(clip_item.vb, self.monitor_view.XAxis)

    def _is_axial(self) -> bool:
        return self.axial_radio.isChecked()

    def _active_coil_name(self) -> str:
        return "axial" if self._is_axial() else "transverse"

    def _active_saved_freq(self) -> float:
        return self._coil_config.axial_res_freq if self._is_axial() else self._coil_config.trans_res_freq

    def _active_saved_ramp_limit(self) -> float:
        return self._coil_config.axial_max_ramp if self._is_axial() else self._coil_config.trans_max_ramp

    def _active_saved_monitor_limit(self) -> float:
        return self._coil_config.axial_max_monitor if self._is_axial() else self._coil_config.trans_max_monitor

    def _runtime_limits(self) -> AdwinCoilLimits:
        return coil_limits(self._coil_config)

    def _append(self, text: str) -> None:
        stamp = QtCore.QDateTime.currentDateTime().toString("HH:mm:ss")
        self.console.appendPlainText(f"[{stamp}] {text}")
        scrollbar = self.console.verticalScrollBar()
        scrollbar.setValue(scrollbar.maximum())
        self.status.setText(text)

    def _set_backend_status(self, text: str, color: str) -> None:
        level = _color_to_status_level(color, text)
        _set_semantic_chip(self.backend_status, text, level, accessible_name="ADwin backend connection status")
        _set_semantic_chip(self.quick_backend_status, text, level, accessible_name="Quick ADwin connection status")
        if hasattr(self, "header") and self._worker is None:
            _set_semantic_chip(self.header.status_chip, text, level, accessible_name="AF Clip Test connection status")
        self._update_live_telemetry()

    def _set_comm_summary(self, text: str, color: str) -> None:
        level = _color_to_status_level(color, text)
        _set_semantic_chip(self.comm_summary, text, level, accessible_name="ADwin communication check summary")

    def _set_relay_status(self, text: str, color: str) -> None:
        level = _color_to_status_level(color, text)
        _set_semantic_chip(self.relay_status, text, level, accessible_name="AF coil relay status")
        _set_semantic_chip(self.quick_relay_status, text, level, accessible_name="Quick AF coil relay status")

    def _set_busy(self, busy: bool) -> None:
        for button in (
            self.connect_btn,
            self.check_comm_btn,
            self.quick_connect_btn,
            self.quick_check_btn,
            self.apply_relay_btn,
            self.relays_off_btn,
            self.save_backend_btn,
            self.save_limits_btn,
        ):
            button.setEnabled(not busy)
        self.run_clip_btn.setText("Stop Clipping Test") if busy else self.run_clip_btn.setText("Start Clipping Auto-Test")
        self.run_clip_btn.setProperty("running", busy)
        style = self.run_clip_btn.style()
        style.unpolish(self.run_clip_btn)
        style.polish(self.run_clip_btn)
        if hasattr(self, "header"):
            if busy:
                _set_semantic_chip(
                    self.header.status_chip,
                    f"Scanning {self._active_coil_name()} coil",
                    "active",
                    accessible_name="AF Clip Test status",
                )
            else:
                _set_semantic_chip(
                    self.header.status_chip,
                    self.backend_status.text(),
                    self.backend_status.property("status"),
                    accessible_name="AF Clip Test connection status",
                )

    def _load_into_widgets(self) -> None:
        self.board_num.setValue(self._backend_config.board_num)
        self.bin_folder.setText(self._backend_config.bin_folder)
        self.boot_file.setText(self._backend_config.boot_file)
        self.process_file.setText(self._backend_config.process_file or _default_process_file())
        self.ramp_chan.setValue(self._backend_config.ramp_dac_chan)
        self.monitor_chan.setValue(self._backend_config.monitor_adc_chan)
        self.relay_wiring.refresh()

        self.min_clip_amp.setValue(self._clip_test_config.min_amp_v)
        self.max_clip_amp.setValue(self._clip_test_config.max_amp_v)
        self.clip_freq.setValue(self._active_saved_freq())
        self.scan_points.setValue(self._clip_test_config.scan_points)
        self.io_rate.setValue(self._clip_test_config.io_rate_hz)
        self.duration_ms.setValue(self._clip_test_config.duration_ms)
        self.ramp_up_slope.setValue(self._clip_test_config.ramp_up_slope_vps)
        self.ramp_down_slope.setValue(self._clip_test_config.ramp_down_slope_vps)
        self.ramp_down_periods.setValue(self._clip_test_config.ramp_down_periods)
        self._refresh_limit_widgets()

    def _refresh_limit_widgets(self) -> None:
        coil = self._active_coil_name()
        self.saved_res_freq.setText(f"{self._active_saved_freq():.4f} Hz")
        self.saved_max_ramp.setText(f"{self._active_saved_ramp_limit():.4f} V")
        self.saved_max_monitor.setText(f"{self._active_saved_monitor_limit():.4f} V")
        self.fit_max_ramp.setValue(float(self._fit_ramp_by_coil[coil]))
        self.fit_max_monitor.setValue(float(self._fit_monitor_by_coil[coil]))
        self.clip_freq.setValue(self._active_saved_freq())
        self._update_live_telemetry()

    def _build_backend_from_widgets(self) -> BackendConfig:
        return stable_backend(BackendConfig(
            board_num=self.board_num.value(),
            bin_folder=self.bin_folder.text().strip(),
            boot_file=self.boot_file.text().strip() or "ADwin9.btl",
            process_file=self.process_file.text().strip() or _default_process_file(),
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
        self._update_live_telemetry()
        if announce:
            self._append("Coil selection locked." if locked else "Coil selection unlocked.")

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
        self._backend_config = self._build_backend_from_widgets()
        save_dataclass(BACKEND_CONFIG_PATH, self._backend_config)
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

    def _on_lock_toggled(self, checked: bool) -> None:
        self._set_coil_locked(checked)

    def _on_coil_changed(self, *_args) -> None:
        if self.chk_lock_coils.isChecked():
            return
        self._refresh_limit_widgets()
        self._update_comm_snapshot(log_result=False)

    def _toggle_clip_test(self) -> None:
        if self._worker is not None:
            self._worker.stop()
            self._append("Stopping clipping test...")
            return
        self._start_clip_test()

    def _start_clip_test(self) -> None:
        self._safety.prepare_output(self._launch_clip_test)

    def _launch_clip_test(self) -> None:
        min_amp = self.min_clip_amp.value()
        max_amp = self.max_clip_amp.value()
        freq_hz = self.clip_freq.value()
        if min_amp >= max_amp:
            QtWidgets.QMessageBox.warning(
                self,
                "Invalid Scan Range",
                "Scan start voltage must be lower than the scan max voltage.",
            )
            return
        if freq_hz <= 0:
            QtWidgets.QMessageBox.warning(
                self,
                "Invalid Frequency",
                "Clipping sine frequency must be greater than zero.",
            )
            return
        self._clip_test_config.min_amp_v = min_amp
        self._clip_test_config.max_amp_v = max_amp
        self._clip_test_config.sine_freq_hz = freq_hz
        self._clip_test_config.scan_points = self.scan_points.value()
        self._clip_test_config.io_rate_hz = self.io_rate.value()
        self._clip_test_config.duration_ms = self.duration_ms.value()
        self._clip_test_config.ramp_up_slope_vps = self.ramp_up_slope.value()
        self._clip_test_config.ramp_down_slope_vps = self.ramp_down_slope.value()
        self._clip_test_config.ramp_down_periods = self.ramp_down_periods.value()
        save_dataclass(CLIP_TEST_CONFIG_PATH, self._clip_test_config)

        self._backend_config = self._build_backend_from_widgets()
        worker = AutoClipWorker(
            backend=self._backend_config,
            limits=self._runtime_limits(),
            coil=self._active_coil_name(),
            config=self._clip_test_config,
            history_warning=self.history_warning.emit,
            firmware_version=self._last_version,
        )
        thread = QtCore.QThread(self)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.progress.connect(self._append)
        worker.result_ready.connect(self._on_clip_result_ready)
        worker.failed.connect(self._on_worker_failed)
        worker.settled.connect(thread.quit)
        thread.finished.connect(self._on_worker_settled)

        self._worker = worker
        self._worker_thread = thread
        self._set_busy(True)
        self._append(
            f"Starting clipping test for {self._active_coil_name()} coil at {freq_hz:.4f} Hz over {self.scan_points.value()} ramp points."
        )
        thread.start()

    def _on_clip_result_ready(self, result: ClipScanResult) -> None:
        self._last_result = result
        if result.suggested_point is not None:
            self._fit_ramp_by_coil[result.coil] = result.suggested_point.ramp_voltage_v
            self._fit_monitor_by_coil[result.coil] = result.suggested_point.monitor_amplitude_v
            if result.coil == self._active_coil_name():
                self.fit_max_ramp.setValue(result.suggested_point.ramp_voltage_v)
                self.fit_max_monitor.setValue(result.suggested_point.monitor_amplitude_v)
                self._update_live_telemetry()
        self._refresh_clip_plot()
        self._refresh_wave_plot()
        if result.suggested_point is not None:
            self.plot_summary.setText(
                f"Suggested limit for {result.coil.title()} coil: ramp {result.suggested_point.ramp_voltage_v:.4f} V, "
                f"monitor {result.suggested_point.monitor_amplitude_v:.4f} V, residual {result.suggested_point.residual_rms_v:.5f} V RMS."
            )
            self._append(
                f"Clipping test complete. Suggested {result.coil} limit: ramp {result.suggested_point.ramp_voltage_v:.4f} V, "
                f"monitor {result.suggested_point.monitor_amplitude_v:.4f} V."
            )
        else:
            self.plot_summary.setText("Clipping test complete, but no valid points were available to suggest a new limit.")
            self._append("Clipping test complete, but no valid points were available to suggest a new limit.")

    def _on_worker_failed(self, message: str) -> None:
        lowered = message.lower()
        if "stopped by user" in lowered:
            self._append(message)
            return
        self._append(f"[ERROR] Clipping test failed: {message}")

    @QtCore.Slot()
    def _on_worker_settled(self) -> None:
        self._safety.report_worker_cleanup()
        self._cleanup_worker()

    def _cleanup_worker(self) -> None:
        if self._worker_thread is not None:
            self._worker_thread.deleteLater()
        if self._worker is not None:
            self._worker.deleteLater()
        self._worker_thread = None
        self._worker = None
        self._set_busy(False)
        if self._close_after_cleanup:
            QtCore.QTimer.singleShot(0, self.close)

    def _stop_workers(self) -> bool:
        if self._worker_thread is None:
            return True
        self._close_after_cleanup = True
        self._worker.stop()
        return False

    def closeEvent(self, event) -> None:
        event.ignore()
        if self._worker_thread is not None:
            self._stop_workers()
            self._append("Stopping clipping test; waiting for verified output cleanup before closing.")
            return
        self._safety.closeout.handle_close(event)
        self._close_after_cleanup = False

    def _refresh_clip_plot(self) -> None:
        if self._last_result is None:
            self.residual_curve.setData([], [])
            self.monitor_curve.setData([], [])
            return
        ramp_v = [point.ramp_voltage_v for point in self._last_result.avg_points]
        residual_v = [point.residual_rms_v for point in self._last_result.avg_points]
        monitor_v = [point.monitor_amplitude_v for point in self._last_result.avg_points]
        self.residual_curve.setData(ramp_v, residual_v)
        self.monitor_curve.setData(ramp_v, monitor_v)
        self.clip_plot.getPlotItem().enableAutoRange()
        self.monitor_view.enableAutoRange()

    def _refresh_wave_plot(self) -> None:
        if self._last_result is None or self._last_result.preview_capture is None:
            self._dense_wave.clear()
            return
        capture = self._last_result.preview_capture
        self._dense_wave.load_capture(capture.time_s, (
            (self.wave_dac_curve, capture.dac_v), (self.wave_adc_curve, capture.adc_v),
        ), time_scale=1000)

    def _save_active_limits(self) -> None:
        coil = self._active_coil_name()
        ramp_limit = self.fit_max_ramp.value()
        monitor_limit = self.fit_max_monitor.value()
        if ramp_limit <= 0 or monitor_limit <= 0:
            QtWidgets.QMessageBox.warning(
                self,
                "Invalid Limits",
                "Suggested max ramp and max monitor values must both be positive before saving.",
            )
            return
        self._fit_ramp_by_coil[coil] = ramp_limit
        self._fit_monitor_by_coil[coil] = monitor_limit
        if coil == "axial":
            self._coil_config.axial_max_ramp = ramp_limit
            self._coil_config.axial_max_monitor = monitor_limit
        else:
            self._coil_config.trans_max_ramp = ramp_limit
            self._coil_config.trans_max_monitor = monitor_limit
        save_dataclass(COIL_CONFIG_PATH, self._coil_config)
        self._refresh_limit_widgets()
        self._append(
            f"Saved {coil} clip limits: max ramp {ramp_limit:.4f} V, max monitor {monitor_limit:.4f} V."
        )

    def _clear_plot_state(self) -> None:
        self._last_result = None
        self.residual_curve.setData([], [])
        self.monitor_curve.setData([], [])
        self._dense_wave.clear()
        self.plot_summary.setText(
            "No clipping scan loaded yet. Run the clip test to populate the RMS and monitor curves, then save new limits if the result looks correct."
        )

    def _save_plot_image(self) -> None:
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self,
            "Save Plot Image",
            str(Path.home() / "af_clip_test.png"),
            "PNG image (*.png)",
        )
        if not path:
            return
        if not self.plot_splitter.grab().save(path):
            self._append(f"[ERROR] Failed to save plot image: {path}")
            return
        self._append(f"Saved plot image to {path}")

    def _save_plot_csv(self) -> None:
        if self._last_result is None:
            QtWidgets.QMessageBox.information(self, "No Data", "Run a clipping test before exporting CSV data.")
            return
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self,
            "Save Clip CSV",
            str(Path.home() / "af_clip_test.csv"),
            "CSV files (*.csv)",
        )
        if not path:
            return
        up_map = {round(point.ramp_voltage_v, 6): point for point in self._last_result.up_points}
        down_map = {round(point.ramp_voltage_v, 6): point for point in self._last_result.down_points}
        try:
            with open(path, "w", newline="", encoding="utf-8") as handle:
                writer = csv.writer(handle)
                writer.writerow(
                    [
                        "ramp_voltage_v",
                        "avg_monitor_amplitude_v",
                        "avg_residual_rms_v",
                        "up_monitor_amplitude_v",
                        "up_residual_rms_v",
                        "down_monitor_amplitude_v",
                        "down_residual_rms_v",
                    ]
                )
                for point in self._last_result.avg_points:
                    key = round(point.ramp_voltage_v, 6)
                    up_point = up_map.get(key)
                    down_point = down_map.get(key)
                    writer.writerow(
                        [
                            f"{point.ramp_voltage_v:.6f}",
                            f"{point.monitor_amplitude_v:.6f}" if math.isfinite(point.monitor_amplitude_v) else "",
                            f"{point.residual_rms_v:.6f}" if math.isfinite(point.residual_rms_v) else "",
                            f"{up_point.monitor_amplitude_v:.6f}" if up_point and math.isfinite(up_point.monitor_amplitude_v) else "",
                            f"{up_point.residual_rms_v:.6f}" if up_point and math.isfinite(up_point.residual_rms_v) else "",
                            f"{down_point.monitor_amplitude_v:.6f}" if down_point and math.isfinite(down_point.monitor_amplitude_v) else "",
                            f"{down_point.residual_rms_v:.6f}" if down_point and math.isfinite(down_point.residual_rms_v) else "",
                        ]
                    )
            self._append(f"Saved clip CSV to {path}")
        except OSError as exc:
            self._append(f"[ERROR] Failed to save clip CSV: {exc}")


def main() -> int:
    from rapidpy_common.af_history import start_history_writer
    from rapidpy_common.safety_ui import exec_with_closeout, lock_app_instance

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv)
    lock = lock_app_instance(APP_ID)
    if lock is None:
        return 1
    start_history_writer()
    apply_window_bounds_guard(app)
    apply_glassmorphism_theme(app)
    set_app_icon(app, "af_clip_test_icon.ico", _assets_dir())
    window = MainWindow()
    set_app_icon(window, "af_clip_test_icon.ico", _assets_dir())
    window.show()
    return exec_with_closeout(window)
